"""OpenVINO GPU (Intel Iris Xe) drop-in backend for MediaPipe HandLandmarker & FaceLandmarker."""

import math
import os
import zipfile
from types import SimpleNamespace

import cv2
import numpy as np
import openvino as ov


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40.0, 40.0)))


def _generate_ssd_anchors(input_size, strides, anchors_per_cell):
    """Generate MediaPipe BlazePalm / BlazeFace SSD anchor centers (cx, cy)."""
    anchors = []
    idx = 0
    while idx < len(strides):
        stride = strides[idx]
        count = 0
        while idx + count < len(strides) and strides[idx + count] == stride:
            count += 1
        grid = input_size // stride
        n_anchors = count * anchors_per_cell
        ys, xs = np.mgrid[0:grid, 0:grid]
        cx = (xs.astype(np.float32) + 0.5) / grid
        cy = (ys.astype(np.float32) + 0.5) / grid
        grid_pts = np.stack([cx, cy], axis=-1).reshape(-1, 2)
        anchors.append(np.repeat(grid_pts, n_anchors, axis=0))
        idx += count
    return np.concatenate(anchors, axis=0)


def _nms_boxes(boxes, scores, iou_thresh=0.3, max_out=2):
    """Pure-NumPy non-maximum suppression on [y1, x1, y2, x2] boxes."""
    if len(boxes) == 0:
        return []
    order = np.argsort(-scores)
    keep = []
    areas = np.maximum(0.0, boxes[:, 2] - boxes[:, 0]) * np.maximum(0.0, boxes[:, 3] - boxes[:, 1])
    while order.size > 0 and len(keep) < max_out:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        yy1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        xx1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        yy2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        xx2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.maximum(0.0, yy2 - yy1) * np.maximum(0.0, xx2 - xx1)
        union = areas[i] + areas[rest] - inter + 1e-6
        order = rest[(inter / union) <= iou_thresh]
    return keep


def _warp_roi_rgb(rgb, cx, cy, box_px, angle_rad, dst_size):
    """Extract an un-sheared rotated square ROI in pixel space and return (crop_f32_01, inv_matrix)."""
    h, w = rgb.shape[:2]
    cx_px = cx * w
    cy_px = cy * h
    half_px = max(box_px * 0.5, 4.0)
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)
    src_pts = np.array([
        [cx_px + (-half_px * cos_a + half_px * sin_a), cy_px + (-half_px * sin_a - half_px * cos_a)],
        [cx_px + ( half_px * cos_a + half_px * sin_a), cy_px + ( half_px * sin_a - half_px * cos_a)],
        [cx_px + ( half_px * cos_a - half_px * sin_a), cy_px + ( half_px * sin_a + half_px * cos_a)],
    ], dtype=np.float32)
    dst_pts = np.array([
        [0.0, 0.0],
        [float(dst_size), 0.0],
        [float(dst_size), float(dst_size)],
    ], dtype=np.float32)
    M = cv2.getAffineTransform(src_pts, dst_pts)
    crop = cv2.warpAffine(rgb, M, (dst_size, dst_size), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    M_inv = cv2.invertAffineTransform(M)
    crop_f32 = (crop.astype(np.float32) * (1.0 / 255.0))[None, ...]
    return crop_f32, M_inv


def _ensure_extracted_tflite(task_path, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    with zipfile.ZipFile(task_path) as z:
        for name in z.namelist():
            if name.endswith(".tflite"):
                dst = os.path.join(out_dir, name)
                if not os.path.exists(dst):
                    z.extract(name, out_dir)


def _create_ov_core(cache_dir):
    os.makedirs(cache_dir, exist_ok=True)
    core = ov.Core()
    core.set_property({"CACHE_DIR": cache_dir})
    return core


class OpenVINOHandLandmarker:
    """Drop-in replacement for MediaPipe HandLandmarker running on OpenVINO GPU (or CPU)."""

    def __init__(self, task_path, cache_dir, device="GPU", min_det_conf=0.28, min_track_conf=0.20):
        tflite_dir = os.path.join(cache_dir, "tflite")
        _ensure_extracted_tflite(task_path, tflite_dir)
        self._core = _create_ov_core(cache_dir)
        self._device = device if device in self._core.available_devices else "CPU"
        self._det_model = self._core.compile_model(
            self._core.read_model(os.path.join(tflite_dir, "hand_detector.tflite")), self._device
        )
        self._lm_model = self._core.compile_model(
            self._core.read_model(os.path.join(tflite_dir, "hand_landmarks_detector.tflite")), self._device
        )
        self._det_req = self._det_model.create_infer_request()
        self._lm_req = self._lm_model.create_infer_request()
        self._anchors = _generate_ssd_anchors(192, [8, 16, 16, 16], 2)  # 2016 anchors
        self._min_det = min_det_conf
        self._min_track = min_track_conf
        self._prev_roi = None  # (cx, cy, size, angle_rad)
        self._prev_2d = None
        self._prev_3d = None

    def _detect_palm_roi(self, rgb):
        h, w = rgb.shape[:2]
        scale = min(192.0 / w, 192.0 / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.zeros((192, 192, 3), dtype=np.uint8)
        pad_x = (192 - nw) // 2
        pad_y = (192 - nh) // 2
        canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = resized
        inp = (canvas.astype(np.float32) * (1.0 / 255.0))[None, ...]

        res = self._det_req.infer({0: inp})
        reg = res[self._det_model.output(0)][0]      # (2016, 18)
        logits = res[self._det_model.output(1)][0, :, 0]  # (2016,)
        scores = _sigmoid(logits)
        mask = scores >= self._min_det
        if not np.any(mask):
            return None

        sel_reg = reg[mask]
        sel_anc = self._anchors[mask]
        sel_scores = scores[mask]

        cx = sel_reg[:, 0] / 192.0 + sel_anc[:, 0]
        cy = sel_reg[:, 1] / 192.0 + sel_anc[:, 1]
        bw = sel_reg[:, 2] / 192.0
        bh = sel_reg[:, 3] / 192.0
        boxes = np.stack([cy - bh * 0.5, cx - bw * 0.5, cy + bh * 0.5, cx + bw * 0.5], axis=-1)
        keep = _nms_boxes(boxes, sel_scores, iou_thresh=0.3, max_out=1)
        if not keep:
            return None
        k = keep[0]

        # Keypoint 0 = wrist, keypoint 2 = middle MCP
        kp0_x = sel_reg[k, 4] / 192.0 + sel_anc[k, 0]
        kp0_y = sel_reg[k, 5] / 192.0 + sel_anc[k, 1]
        kp2_x = sel_reg[k, 8] / 192.0 + sel_anc[k, 0]
        kp2_y = sel_reg[k, 9] / 192.0 + sel_anc[k, 1]

        # Unpad back to original normalized image coordinates
        def unpad(nx, ny):
            return (nx * 192.0 - pad_x) / nw, (ny * 192.0 - pad_y) / nh

        ucx, ucy = unpad(cx[k], cy[k])
        ubw = bw[k] * 192.0 / nw
        ubh = bh[k] * 192.0 / nh
        ukp0_x, ukp0_y = unpad(kp0_x, kp0_y)
        ukp2_x, ukp2_y = unpad(kp2_x, kp2_y)

        # Target upright palm angle (wrist -> middle MCP points to -pi/2)
        dx = (ukp2_x - ukp0_x) * w
        dy = (ukp2_y - ukp0_y) * h
        angle = math.pi * 0.5 + math.atan2(dy, dx)
        # Shift center slightly up along palm axis and expand 2.6x for full hand ROI
        size = max(ubw * w, ubh * h) / max(w, h) * 2.6
        shift_x = (ukp2_x - ukp0_x) * 0.5
        shift_y = (ukp2_y - ukp0_y) * 0.5
        return (ucx + shift_x * 0.35, ucy + shift_y * 0.35, size, angle)

    def _roi_from_landmarks(self, lms, w, h):
        xs = [lm.x for lm in lms]
        ys = [lm.y for lm in lms]
        cx = (min(xs) + max(xs)) * 0.5
        cy = (min(ys) + max(ys)) * 0.5
        span = max((max(xs) - min(xs)) * w, (max(ys) - min(ys)) * h)
        size = max((span / max(w, h)) * 2.35, 0.22)
        dx = (lms[9].x - lms[0].x) * w
        dy = (lms[9].y - lms[0].y) * h
        angle = math.pi * 0.5 + math.atan2(dy, dx)
        if self._prev_roi is not None:
            pcx, pcy, psize, _ = self._prev_roi
            vx = cx - pcx
            vy = cy - pcy
            if math.hypot(vx, vy) >= 0.025:
                # Lead fast sweeps slightly so the hand stays inside the next frame's ROI crop
                cx = max(0.0, min(1.0, cx + vx * 0.45))
                cy = max(0.0, min(1.0, cy + vy * 0.45))
                size = max(size, min(0.65, 0.25 * psize + 0.75 * size * 1.15))
            else:
                cx = 0.25 * pcx + 0.75 * cx
                cy = 0.25 * pcy + 0.75 * cy
                size = 0.25 * psize + 0.75 * size
        return (cx, cy, size, angle)

    def detect_for_video(self, mp_image, timestamp_ms):
        rgb = mp_image.numpy_view()
        h, w = rgb.shape[:2]

        roi = self._prev_roi
        if roi is None:
            roi = self._detect_palm_roi(rgb)
        if roi is None:
            return SimpleNamespace(hand_landmarks=[], hand_world_landmarks=[], handedness=[])

        cx, cy, size, angle = roi
        box_px = size * max(w, h)
        crop, M_inv = _warp_roi_rgb(rgb, cx, cy, box_px, angle, 224)
        res = self._lm_req.infer({0: crop})

        raw_2d = res[self._lm_model.output(0)][0].reshape(21, 3)
        score = float(res[self._lm_model.output(1)][0, 0])
        if score > 1.0 or score < 0.0:
            score = float(_sigmoid(score))
        if score < self._min_track:
            # Tracking lost -> retry full palm detection once
            self._prev_roi = None
            self._prev_2d = None
            self._prev_3d = None
            roi = self._detect_palm_roi(rgb)
            if roi is None:
                return SimpleNamespace(hand_landmarks=[], hand_world_landmarks=[], handedness=[])
            cx, cy, size, angle = roi
            box_px = size * max(w, h)
            crop, M_inv = _warp_roi_rgb(rgb, cx, cy, box_px, angle, 224)
            res = self._lm_req.infer({0: crop})
            raw_2d = res[self._lm_model.output(0)][0].reshape(21, 3)
            score = float(res[self._lm_model.output(1)][0, 0])
            if score > 1.0 or score < 0.0:
                score = float(_sigmoid(score))
            if score < self._min_track:
                self._prev_roi = None
                self._prev_2d = None
                self._prev_3d = None
                return SimpleNamespace(hand_landmarks=[], hand_world_landmarks=[], handedness=[])

        handed_val = float(res[self._lm_model.output(2)][0, 0])
        if handed_val > 1.0 or handed_val < 0.0:
            handed_val = float(_sigmoid(handed_val))
        raw_3d = res[self._lm_model.output(3)][0].reshape(21, 3)

        # Project 224x224 landmark coords back to normalized image coords
        pts = np.ones((21, 3), dtype=np.float32)
        pts[:, :2] = raw_2d[:, :2]
        img_xy = pts @ M_inv.T
        cur_2d = np.column_stack([img_xy[:, 0] / w, img_xy[:, 1] / h, raw_2d[:, 2] / max(box_px, 1.0)]).astype(np.float32)

        # Rotate 3D world landmarks by +angle so world coords stay camera-aligned
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        cur_3d = np.empty((21, 3), dtype=np.float32)
        cur_3d[:, 0] = raw_3d[:, 0] * cos_a - raw_3d[:, 1] * sin_a
        cur_3d[:, 1] = raw_3d[:, 0] * sin_a + raw_3d[:, 1] * cos_a
        cur_3d[:, 2] = raw_3d[:, 2]

        # Velocity-adaptive landmark smoothing (matches MediaPipe's LandmarksSmoothingCalculator at high FPS)
        if self._prev_2d is not None:
            delta2d = float(np.mean(np.hypot(cur_2d[:, 0] - self._prev_2d[:, 0], cur_2d[:, 1] - self._prev_2d[:, 1])))
            alpha = min(0.90, 0.35 + delta2d * 18.0)
            cur_2d = alpha * cur_2d + (1.0 - alpha) * self._prev_2d
            cur_3d = alpha * cur_3d + (1.0 - alpha) * self._prev_3d
        self._prev_2d = cur_2d
        self._prev_3d = cur_3d

        hand_lm = [SimpleNamespace(x=float(cur_2d[i, 0]), y=float(cur_2d[i, 1]), z=float(cur_2d[i, 2])) for i in range(21)]
        world_lm = [SimpleNamespace(x=float(cur_3d[i, 0]), y=float(cur_3d[i, 1]), z=float(cur_3d[i, 2])) for i in range(21)]

        self._prev_roi = self._roi_from_landmarks(hand_lm, w, h)
        label = "Right" if handed_val >= 0.5 else "Left"
        return SimpleNamespace(
            hand_landmarks=[hand_lm],
            hand_world_landmarks=[world_lm],
            handedness=[[SimpleNamespace(category_name=label, score=handed_val)]],
        )

    def close(self):
        self._prev_roi = None
        self._prev_2d = None
        self._prev_3d = None


class OpenVINOFaceLandmarker:
    """Drop-in replacement for MediaPipe FaceLandmarker running on OpenVINO GPU (or CPU)."""

    # Canonical 3D face keypoints matching landmarks [1 (nose), 33 (R eye), 263 (L eye), 61 (R mouth), 291 (L mouth), 199 (chin)]
    _MODEL_3D_PTS = np.array([
        [0.0, 0.0, -20.0],
        [-30.0, -32.0, 0.0],
        [30.0, -32.0, 0.0],
        [-22.0, 30.0, -10.0],
        [22.0, 30.0, -10.0],
        [0.0, 60.0, -5.0],
    ], dtype=np.float64)
    _PNP_IDX = (1, 33, 263, 61, 291, 199)

    def __init__(self, task_path, cache_dir, device="GPU", min_det_conf=0.50, min_track_conf=0.45):
        tflite_dir = os.path.join(cache_dir, "tflite")
        _ensure_extracted_tflite(task_path, tflite_dir)
        self._core = _create_ov_core(cache_dir)
        self._device = device if device in self._core.available_devices else "CPU"
        self._det_model = self._core.compile_model(
            self._core.read_model(os.path.join(tflite_dir, "face_detector.tflite")), self._device
        )
        # Fix dynamic batch to 1 for GPU compilation
        lm_model = self._core.read_model(os.path.join(tflite_dir, "face_landmarks_detector.tflite"))
        lm_model.reshape({0: [1, 256, 256, 3]})
        self._lm_model = self._core.compile_model(lm_model, self._device)
        self._det_req = self._det_model.create_infer_request()
        self._lm_req = self._lm_model.create_infer_request()
        self._anchors = _generate_ssd_anchors(128, [8, 16, 16, 16], 2)  # 896 anchors
        self._min_det = min_det_conf
        self._min_track = min_track_conf
        self._prev_roi = None

    def _detect_face_roi(self, rgb):
        h, w = rgb.shape[:2]
        scale = min(128.0 / w, 128.0 / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.zeros((128, 128, 3), dtype=np.uint8)
        pad_x = (128 - nw) // 2
        pad_y = (128 - nh) // 2
        canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = resized
        inp = (canvas.astype(np.float32) * (1.0 / 127.5) - 1.0)[None, ...]

        res = self._det_req.infer({0: inp})
        reg = res[self._det_model.output(0)][0]
        logits = res[self._det_model.output(1)][0, :, 0]
        scores = _sigmoid(logits)
        mask = scores >= self._min_det
        if not np.any(mask):
            return None

        sel_reg = reg[mask]
        sel_anc = self._anchors[mask]
        sel_scores = scores[mask]
        cx = sel_reg[:, 0] / 128.0 + sel_anc[:, 0]
        cy = sel_reg[:, 1] / 128.0 + sel_anc[:, 1]
        bw = sel_reg[:, 2] / 128.0
        bh = sel_reg[:, 3] / 128.0
        boxes = np.stack([cy - bh * 0.5, cx - bw * 0.5, cy + bh * 0.5, cx + bw * 0.5], axis=-1)
        keep = _nms_boxes(boxes, sel_scores, iou_thresh=0.3, max_out=1)
        if not keep:
            return None
        k = keep[0]

        def unpad(nx, ny):
            return (nx * 128.0 - pad_x) / nw, (ny * 128.0 - pad_y) / nh

        ucx, ucy = unpad(cx[k], cy[k])
        ubw = bw[k] * 128.0 / nw
        ubh = bh[k] * 128.0 / nh
        kp0_x, kp0_y = unpad(sel_reg[k, 4] / 128.0 + sel_anc[k, 0], sel_reg[k, 5] / 128.0 + sel_anc[k, 1])
        kp1_x, kp1_y = unpad(sel_reg[k, 6] / 128.0 + sel_anc[k, 0], sel_reg[k, 7] / 128.0 + sel_anc[k, 1])
        angle = math.atan2((kp1_y - kp0_y) * h, (kp1_x - kp0_x) * w)
        size = max(ubw * w, ubh * h) / max(w, h) * 1.5
        return (ucx, ucy, size, angle)

    def _roi_from_landmarks(self, lms, w, h):
        xs = [lm.x for lm in lms[:468]]
        ys = [lm.y for lm in lms[:468]]
        cx = (min(xs) + max(xs)) * 0.5
        cy = (min(ys) + max(ys)) * 0.5
        size = max((max(xs) - min(xs)) * w, (max(ys) - min(ys)) * h) / max(w, h) * 1.35
        angle = math.atan2((lms[263].y - lms[33].y) * h, (lms[263].x - lms[33].x) * w)
        return (cx, cy, max(size, 0.15), angle)

    def detect_for_video(self, mp_image, timestamp_ms):
        rgb = mp_image.numpy_view()
        h, w = rgb.shape[:2]

        roi = self._prev_roi
        if roi is None:
            roi = self._detect_face_roi(rgb)
        if roi is None:
            return SimpleNamespace(face_landmarks=[], face_blendshapes=[], facial_transformation_matrixes=[])

        cx, cy, size, angle = roi
        box_px = size * max(w, h)
        crop, M_inv = _warp_roi_rgb(rgb, cx, cy, box_px, angle, 256)
        res = self._lm_req.infer({0: crop})
        face_flag = float(_sigmoid(res[self._lm_model.output(1)].reshape(-1)[0]))
        if face_flag < self._min_track:
            self._prev_roi = None
            roi = self._detect_face_roi(rgb)
            if roi is None:
                return SimpleNamespace(face_landmarks=[], face_blendshapes=[], facial_transformation_matrixes=[])
            cx, cy, size, angle = roi
            box_px = size * max(w, h)
            crop, M_inv = _warp_roi_rgb(rgb, cx, cy, box_px, angle, 256)
            res = self._lm_req.infer({0: crop})
            face_flag = float(_sigmoid(res[self._lm_model.output(1)].reshape(-1)[0]))
            if face_flag < self._min_track:
                return SimpleNamespace(face_landmarks=[], face_blendshapes=[], facial_transformation_matrixes=[])

        raw = res[self._lm_model.output(0)].reshape(478, 3)
        pts = np.ones((478, 3), dtype=np.float32)
        pts[:, :2] = raw[:, :2]
        img_xy = pts @ M_inv.T
        face_lm = [
            SimpleNamespace(
                x=float(img_xy[i, 0] / w),
                y=float(img_xy[i, 1] / h),
                z=float(raw[i, 2] / max(box_px, 1.0)),
            )
            for i in range(478)
        ]

        # Compute 4x4 orthonormal head rotation matrix in 256x256 square crop space for head_pose_angles()
        l_eye = raw[263].astype(np.float64)
        r_eye = raw[33].astype(np.float64)
        mid_eye = (l_eye + r_eye) * 0.5
        upper_lip = raw[13].astype(np.float64)
        x_axis = l_eye - r_eye
        x_axis /= max(np.linalg.norm(x_axis), 1e-6)
        y_axis = upper_lip - mid_eye
        y_axis -= np.dot(y_axis, x_axis) * x_axis
        y_axis /= max(np.linalg.norm(y_axis), 1e-6)
        z_axis = np.cross(x_axis, y_axis)
        z_axis /= max(np.linalg.norm(z_axis), 1e-6)
        mat4 = np.eye(4, dtype=np.float64)
        mat4[:3, 0] = x_axis
        mat4[:3, 1] = y_axis
        mat4[:3, 2] = z_axis

        self._prev_roi = self._roi_from_landmarks(face_lm, w, h)
        return SimpleNamespace(
            face_landmarks=[face_lm],
            face_blendshapes=[],
            facial_transformation_matrixes=[mat4],
        )

    def close(self):
        self._prev_roi = None
        self._prev_2d = None
        self._prev_3d = None
