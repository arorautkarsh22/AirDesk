import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import json
import math
import os
import queue
import sys
import threading
import time
import urllib.request

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions, vision

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CALIBRATION_PATH = os.path.join(BASE_DIR, "calibration.json")
FACE_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "face_landmarker/face_landmarker/float16/1/face_landmarker.task"
)
HAND_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
)

WINDOW_NAME = "AirDesk Camera Preview"

# Landmark indices per eye: (outer_corner, inner_corner, upper_lid, lower_lid, iris_center)
EYE_LANDMARKS = (
    (33, 133, 159, 145, 468),   # Subject's right eye
    (263, 362, 386, 374, 473),  # Subject's left eye
)

# Hand landmark indices for finger counting: (label, tip, dip, pip, mcp)
FINGER_LANDMARKS = (
    ("I", 8, 7, 6, 5),     # Index
    ("M", 12, 11, 10, 9),  # Middle
    ("R", 16, 15, 14, 13), # Ring
    ("P", 20, 19, 18, 17), # Pinky
)

# (finger_count, swipe_direction) -> (HUD label, hotkey tuple)
SWIPE_ACTIONS = {
    (2, "right"): ("Switch App", ("alt", "tab")),
    (2, "left"): ("Switch App Back", ("alt", "shift", "tab")),
    (3, "right"): ("Next Desktop", ("win", "ctrl", "right")),
    (3, "left"): ("Prev Desktop", ("win", "ctrl", "left")),
}

VK_MAP = {
    "alt": 0xA4,    # VK_LMENU
    "ctrl": 0xA2,   # VK_LCONTROL
    "shift": 0xA0,  # VK_LSHIFT
    "tab": 0x09,
    "win": 0x5B,
    "left": 0x25,
    "right": 0x27,
}
EXTENDED_VKS = {0x5B, 0x25, 0x27}  # VK_LWIN, VK_LEFT, VK_RIGHT require extended flag on Windows
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# Global hotkeys (Ctrl+Alt+<Key>) -> unified command names
GLOBAL_HOTKEYS = {
    1: (0x43, "calibrate_center"),  # C
    2: (0x54, "calibrate_top"),     # T
    3: (0x42, "calibrate_bottom"),  # B
    4: (0x41, "auto_calibrate"),    # A
    5: (0x50, "toggle_pause"),      # P
    6: (0x56, "toggle_preview"),    # V
    7: (0x4D, "toggle_hand_mode"),  # M
    8: (0x5A, "zero_finger"),       # Z
    9: (0x51, "quit"),              # Q
}

LOCAL_KEY_COMMANDS = {
    ord("c"): "calibrate_center",
    ord("t"): "calibrate_top",
    ord("b"): "calibrate_bottom",
    ord("a"): "auto_calibrate",
    ord("p"): "toggle_pause",
    ord(" "): "toggle_pause",
    ord("v"): "toggle_preview",
    ord("m"): "toggle_hand_mode",
    ord("z"): "zero_finger",
    ord("+"): "widen_dead_zone",
    ord("="): "widen_dead_zone",
    ord("-"): "narrow_dead_zone",
    ord("_"): "narrow_dead_zone",
    ord("i"): "toggle_invert",
    ord("q"): "quit",
}

# Performance tuning
ACTIVE_FPS = 24.0
CURSOR_FPS = 60.0              # Uncapped up to webcam native rate while moving finger cursor
IDLE_FPS = 6.0                 # Low CPU polling rate when user is away from camera
IDLE_TIMEOUT_SEC = 3.0
HAND_IDLE_POLL_STRIDE = 3      # Check for hand every Nth frame when no hand is active
FACE_CURSOR_POLL_STRIDE = 4    # Check attention every Nth frame while finger cursor is active
HAND_ACTIVE_HOLD_SEC = 1.5     # Keep full-rate hand tracking briefly after hand leaves
CURSOR_PAUSE_EYE_HOLD_SEC = 0.7  # Keep eye scroll paused briefly after lowering hand

# Attention / looking-at-screen & auto-calibration tuning
MAX_HEAD_YAW_DEG = 22.0        # Head turned further left/right -> away from screen
MAX_REL_PITCH_DEG = 20.0       # Head tilted up/down far from calibrated pitch -> away
MIN_H_GAZE_RATIO = 0.25        # Iris shifted far left/right inside eye -> looking off-screen
MAX_H_GAZE_RATIO = 0.75
EYES_CLOSED_AWAY_SEC = 0.40    # Closed eyes longer than a normal blink -> away
BLINK_SUPPRESS_SEC = 0.25      # Ignore gaze changes briefly after a blink finishes
BLINK_DROP_DELTA = 0.030       # Sudden eye-openness drop that catches blink onset
AUTO_CALIB_SAMPLES = 20        # ~0.85s of steady frontal gaze to auto-calibrate
AUTO_CALIB_MAX_SPREAD = 0.015  # Max gaze variance allowed during auto-calibration
DRIFT_ADAPT_RATE = 0.05        # Slow posture-drift adaptation rate inside inner dead zone

# Gaze scroll tuning (upward eye travel to top bezel is smaller than downward travel)
DEFAULT_UP_DEAD_ZONE = 0.0085
DEFAULT_DOWN_DEAD_ZONE = 0.014
DEFAULT_UP_ACTIVE_SPAN = 0.015
DEFAULT_DOWN_ACTIVE_SPAN = 0.025
UP_DEAD_ZONE_FRACTION = 0.58   # Trigger UP smoothly in top ~42% above neutral
DOWN_DEAD_ZONE_FRACTION = 0.70 # Keep middle/down reading zone stable
MAX_SCROLL_PER_SEC = 2200.0    # Windows wheel units/sec at full gaze (120 = 1 standard notch)
MIN_WHEEL_STEP = 6             # Minimum wheel delta emitted per event for smooth scrolling

# Index-finger 180-deg joystick cursor & two-hand click tuning
JOYSTICK_DEAD_X_DEG = 12.0                # Stay still within +/- 12 deg of neutral horizontal angle
JOYSTICK_DEAD_Y_DEG = 12.0                # Stay still within +/- 12 deg of neutral vertical angle
JOYSTICK_SPAN_X_DEG = 35.0                # Horizontal tilt past deadzone for full cursor speed
JOYSTICK_SPAN_Y_DEG = 35.0                # Vertical tilt past deadzone for full cursor speed
FINGER_ZERO_SAMPLES = 6                   # ~0.2s steady hold when raising 1 finger to zero X/Y
FINGER_ZERO_MAX_SPREAD = 14.0             # Max angle spread allowed while auto-zeroing
FINGER_RESET_AWAY_SEC = 3.0               # Re-zero neutral finger angle & hand role if away longer
CURSOR_UNLOCK_SEC = 1.2                   # Unlock cursor hand role if pose=1 absent this long
CURSOR_LOCK_HOLD_SEC = 0.15               # Hold 1 finger briefly before locking cursor role
MAX_CURSOR_PX_PER_SEC = 450.0             # Linear px/sec (bypassing Windows mouse acceleration)
CLICK_HOLD_SEC = 0.24                     # Settling hold before firing 2/3-finger click
CLICK_COOLDOWN_SEC = 0.45
CLICK_RELEASE_SEC = 0.16                  # Reset click latch only after hand lowers/closes

# Open-palm Alt+Tab dial tuning
ALTTAB_OPEN_HOLD_SEC = 0.24               # Hold open palm briefly to show Alt+Tab menu
ALTTAB_RELEASE_SEC = 0.28                 # Close fist or lower hand to select & switch
ALTTAB_COOLDOWN_SEC = 0.45                # Suppress clicks/cursor briefly after releasing Alt+Tab
ALTTAB_DEAD_DEG = 14.0                    # Center deadzone keeping initial selection steady
ALTTAB_STEP_DEG = 15.0                    # Palm rotation angle per tab step
ALTTAB_HYST_DEG = 4.0                     # Angular hysteresis to prevent boundary chatter

# Swipe gesture tuning
SWIPE_WINDOW_SEC = 0.55
SWIPE_THRESHOLD = 0.10
SWIPE_COOLDOWN_SEC = 0.8
HAND_LOSS_GRACE_SEC = 0.25


def set_background_process_priority():
    """Lower process priority so foreground apps stay responsive while this runs in background."""
    kernel32 = ctypes.windll.kernel32
    PROCESS_SET_INFORMATION = 0x0200
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetPriorityClass.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(
        PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, os.getpid()
    )
    if handle:
        try:
            kernel32.SetPriorityClass(handle, BELOW_NORMAL_PRIORITY_CLASS)
        finally:
            kernel32.CloseHandle(handle)


def ensure_model(filename, url):
    """Return local path to a MediaPipe .task model, downloading it if missing."""
    path = os.path.join(BASE_DIR, filename)
    if not os.path.exists(path):
        print(f"Downloading {filename} model...")
        urllib.request.urlretrieve(url, path)
    return path


def open_camera(camera_index=0):
    """Open webcam at lightweight 640x360 resolution with minimal capture buffering."""
    cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(camera_index)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
    cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def load_calibration():
    """Load saved gaze calibration if present."""
    if not os.path.exists(CALIBRATION_PATH):
        return {}
    try:
        with open(CALIBRATION_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_calibration(state):
    """Persist current gaze calibration so background runs work immediately on restart."""
    payload = {
        "neutral_ratio": state["neutral_ratio"],
        "top_ratio": state["top_ratio"],
        "bottom_ratio": state["bottom_ratio"],
        "up_dead_zone": state["up_dead_zone"],
        "down_dead_zone": state["down_dead_zone"],
        "up_active_span": state["up_active_span"],
        "down_active_span": state["down_active_span"],
        "invert_scroll": state["invert_scroll"],
    }
    try:
        with open(CALIBRATION_PATH, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
    except OSError:
        pass


def reset_scroll_bounds(state):
    """Reset asymmetric UP/DOWN dead zones and active spans to defaults."""
    state["up_dead_zone"] = DEFAULT_UP_DEAD_ZONE
    state["down_dead_zone"] = DEFAULT_DOWN_DEAD_ZONE
    state["up_active_span"] = DEFAULT_UP_ACTIVE_SPAN
    state["down_active_span"] = DEFAULT_DOWN_ACTIVE_SPAN


class GlobalHotkeyListener:
    """Zero-polling Win32 RegisterHotKey listener running on a background thread."""

    def __init__(self, command_queue):
        self.command_queue = command_queue
        self._ready = threading.Event()
        self._thread_id = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        self._ready.wait(timeout=1.0)

    def stop(self):
        if self._thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(timeout=1.0)

    def _run(self):
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        registered = []
        mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT

        for hk_id, (vk, _) in GLOBAL_HOTKEYS.items():
            if user32.RegisterHotKey(None, hk_id, mods, vk):
                registered.append(hk_id)

        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    entry = GLOBAL_HOTKEYS.get(msg.wParam)
                    if entry is not None:
                        self.command_queue.put(entry[1])
        finally:
            for hk_id in registered:
                user32.UnregisterHotKey(None, hk_id)


def send_scroll(wheel_delta):
    """Send a non-blocking Windows vertical wheel event."""
    ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, ctypes.c_long(wheel_delta), 0)


def get_cursor_pos():
    """Return current Windows cursor position (x, y) in physical pixels, or None if unavailable."""
    pt = wintypes.POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return float(pt.x), float(pt.y)
    return None


def set_cursor_pos(x, y):
    """Move Windows mouse cursor directly without OS pointer acceleration."""
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(76)        # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)        # SM_YVIRTUALSCREEN
    vw = max(user32.GetSystemMetrics(78), 1)  # SM_CXVIRTUALSCREEN
    vh = max(user32.GetSystemMetrics(79), 1)  # SM_CYVIRTUALSCREEN
    cx = max(vx, min(vx + vw - 1, int(round(x))))
    cy = max(vy, min(vy + vh - 1, int(round(y))))
    user32.SetCursorPos(cx, cy)
    return float(cx), float(cy)


def send_mouse_click(button):
    """Send a Windows left or right mouse click at the current cursor position."""
    user32 = ctypes.windll.user32
    down_flag, up_flag = (
        (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
        if button == "left"
        else (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
    )
    user32.mouse_event(down_flag, 0, 0, 0, 0)
    time.sleep(0.015)
    user32.mouse_event(up_flag, 0, 0, 0, 0)


def key_down(key):
    """Press and hold a single Windows virtual key."""
    user32 = ctypes.windll.user32
    vk = VK_MAP[key]
    scan = user32.MapVirtualKeyW(vk, 0)
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
    user32.keybd_event(vk, scan, flags, 0)


def key_up(key):
    """Release a single Windows virtual key."""
    user32 = ctypes.windll.user32
    vk = VK_MAP[key]
    scan = user32.MapVirtualKeyW(vk, 0)
    flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
    user32.keybd_event(vk, scan, flags, 0)


def tap_key(key, hold_sec=0.015):
    """Press and release a single Windows virtual key."""
    key_down(key)
    time.sleep(hold_sec)
    key_up(key)


def send_hotkey(*keys):
    """Send a Windows key combination with staggered timing and extended-key flags."""
    for key in keys:
        key_down(key)
        time.sleep(0.015)
    time.sleep(0.02)
    for key in reversed(keys):
        key_up(key)
        time.sleep(0.01)


def landmark_dist(a, b):
    """Return 2D/3D Euclidean distance between two landmarks."""
    dz = getattr(a, "z", 0.0) - getattr(b, "z", 0.0)
    return math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + dz * dz)


def vector_cos(a, b, c):
    """Return cosine of angle between 2D/3D segments a->b and b->c."""
    v1x, v1y, v1z = b.x - a.x, b.y - a.y, getattr(b, "z", 0.0) - getattr(a, "z", 0.0)
    v2x, v2y, v2z = c.x - b.x, c.y - b.y, getattr(c, "z", 0.0) - getattr(b, "z", 0.0)
    len1 = math.sqrt(v1x * v1x + v1y * v1y + v1z * v1z)
    len2 = math.sqrt(v2x * v2x + v2y * v2y + v2z * v2z)
    denom = len1 * len2
    if denom < 1e-6:
        return 0.0
    return (v1x * v2x + v1y * v2y + v1z * v2z) / denom


def finger_tilt_angles(lm_3d):
    """Return 3D pointing angles (x_deg, y_deg) for a forward-pointing index finger (5 -> 8)."""
    base = lm_3d[5]
    dx = (0.75 * lm_3d[8].x + 0.25 * lm_3d[7].x) - base.x
    dy = (0.75 * lm_3d[8].y + 0.25 * lm_3d[7].y) - base.y
    dz = (0.75 * lm_3d[8].z + 0.25 * lm_3d[7].z) - base.z

    tx_deg = math.degrees(math.atan2(dx, max(math.hypot(dy, dz), 1e-6)))
    ty_deg = math.degrees(math.atan2(dy, max(math.hypot(dx, dz), 1e-6)))
    return tx_deg, ty_deg


def joystick_axis_velocity(angle_deg, dead_deg, span_deg):
    """Map a finger tilt angle to smooth px/s velocity, returning 0.0 inside deadzone."""
    if abs(angle_deg) <= dead_deg:
        return 0.0
    progress = min((abs(angle_deg) - dead_deg) / span_deg, 1.0)
    speed = MAX_CURSOR_PX_PER_SEC * (progress ** 2.2)
    return speed if angle_deg > 0 else -speed


class OneEuroFilter:
    """Speed-adaptive low-pass filter: steady when still, responsive on fast motion."""

    def __init__(self, min_cutoff=1.0, beta=25.0, d_cutoff=1.0):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.x_prev = None
        self.dx_prev = 0.0

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / max(dt, 1e-4))

    def reset(self):
        self.x_prev = None
        self.dx_prev = 0.0

    def filter(self, x, dt):
        if self.x_prev is None:
            self.x_prev = x
            self.dx_prev = 0.0
            return x
        dx = (x - self.x_prev) / max(dt, 1e-4)
        a_d = self._alpha(self.d_cutoff, dt)
        dx_hat = a_d * dx + (1.0 - a_d) * self.dx_prev
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        a = self._alpha(cutoff, dt)
        x_hat = a * x + (1.0 - a) * self.x_prev
        self.x_prev = x_hat
        self.dx_prev = dx_hat
        return x_hat


def eye_gaze_metrics(lm, outer_idx, inner_idx, upper_lid, lower_lid, iris, width, height):
    """Return vertical offset, horizontal ratio (0..1), openness, and iris pixel coords."""
    ax, ay = lm[outer_idx].x * width, lm[outer_idx].y * height
    bx, by = lm[inner_idx].x * width, lm[inner_idx].y * height
    if bx < ax:
        ax, ay, bx, by = bx, by, ax, ay

    dx, dy = bx - ax, by - ay
    eye_width_sq = max(dx * dx + dy * dy, 1.0)
    eye_width = math.sqrt(eye_width_sq)

    ix, iy = lm[iris].x * width, lm[iris].y * height
    v_offset = ((ix - ax) * (-dy) + (iy - ay) * dx) / eye_width_sq
    h_ratio = ((ix - ax) * dx + (iy - ay) * dy) / eye_width_sq
    openness = abs(lm[lower_lid].y * height - lm[upper_lid].y * height) / eye_width
    return v_offset, h_ratio, openness, (int(ix), int(iy))


def head_pose_angles(matrix):
    """Return (yaw_deg, pitch_deg) from a 4x4 facial transformation matrix."""
    r02 = float(matrix[0][2])
    r12 = float(matrix[1][2])
    r22 = float(matrix[2][2])
    yaw_deg = math.degrees(math.atan2(r02, r22))
    pitch_deg = math.degrees(math.atan2(-r12, math.hypot(r02, r22)))
    return yaw_deg, pitch_deg


def is_looking_at_screen(yaw_deg, pitch_deg, h_ratio, eyes_closed_dur, neutral_pitch):
    """Return (True, '') when user is facing and looking at the screen, else (False, reason)."""
    if eyes_closed_dur > EYES_CLOSED_AWAY_SEC:
        return False, "eyes closed"
    if abs(yaw_deg) > MAX_HEAD_YAW_DEG:
        return False, f"head turned ({yaw_deg:+.0f}d)"
    if neutral_pitch is not None:
        if abs(pitch_deg - neutral_pitch) > MAX_REL_PITCH_DEG:
            return False, f"head tilted ({pitch_deg - neutral_pitch:+.0f}d)"
    elif pitch_deg < -28.0 or pitch_deg > 30.0:
        return False, f"head tilted ({pitch_deg:+.0f}d)"
    if h_ratio < MIN_H_GAZE_RATIO or h_ratio > MAX_H_GAZE_RATIO:
        return False, "gaze off-side"
    return True, ""


def is_finger_extended(hand_lm, mcp_idx, pip_idx, dip_idx, tip_idx, palm_len, min_mid=0.25, min_out=0.55, min_reach=0.43):
    """Return True when a finger's 3D joint angles and knuckle-to-tip reach indicate extension."""
    c_mid = vector_cos(hand_lm[mcp_idx], hand_lm[pip_idx], hand_lm[dip_idx])
    c_out = vector_cos(hand_lm[pip_idx], hand_lm[dip_idx], hand_lm[tip_idx])
    reach = landmark_dist(hand_lm[mcp_idx], hand_lm[tip_idx]) / palm_len
    return c_mid > min_mid and c_out > min_out and reach > min_reach


def is_open_palm(hand_lm):
    """Return True only for a genuine 5-finger spread open palm (I, M, R, P + Thumb)."""
    palm_len = max(landmark_dist(hand_lm[0], hand_lm[9]), 1e-6)
    palm_width = max(landmark_dist(hand_lm[5], hand_lm[17]), 1e-6)
    thumb_out = (
        vector_cos(hand_lm[2], hand_lm[3], hand_lm[4]) > 0.70
        and landmark_dist(hand_lm[4], hand_lm[17]) > palm_width * 1.25
    )
    if not thumb_out:
        return False
    return all(
        is_finger_extended(hand_lm, mcp, pip, dip, tip, palm_len, min_mid=0.65, min_out=0.68, min_reach=0.52)
        for _, tip, dip, pip, mcp in FINGER_LANDMARKS
    )


def palm_rotation_deg(hand_lm):
    """Return signed 2D rotation angle (deg) of the palm from upright (wrist 0 -> middle MCP 9)."""
    dx = hand_lm[9].x - hand_lm[0].x
    dy = hand_lm[9].y - hand_lm[0].y
    return math.degrees(math.atan2(dx, -dy))


def is_hand_near_face_or_head(hand_lm, face_box, open_palm=False):
    """Return True when the hand is touching/scratching the face, chin, or head/scalp."""
    if face_box is None:
        return False
    fx_min, fx_max, fy_min, fy_max = face_box
    fw = max(fx_max - fx_min, 1e-4)
    fh = max(fy_max - fy_min, 1e-4)

    palm_2d = math.hypot(hand_lm[9].x - hand_lm[0].x, hand_lm[9].y - hand_lm[0].y)
    palm_w_2d = math.hypot(hand_lm[17].x - hand_lm[5].x, hand_lm[17].y - hand_lm[5].y)
    depth_ratio = max(palm_2d, palm_w_2d) / fw
    palm_cx = (hand_lm[0].x + hand_lm[9].x) * 0.5
    palm_cy = (hand_lm[0].y + hand_lm[9].y) * 0.5

    # Zone 1: Knuckles/palm up around forehead/scalp/temples (scratching head or hair)
    head_x0 = fx_min - 0.50 * fw
    head_x1 = fx_max + 0.50 * fw
    head_y0 = max(0.0, fy_min - 0.85 * fh)
    head_y1 = fy_min + 0.15 * fh
    knuckle_pts = (hand_lm[0], hand_lm[5], hand_lm[9], hand_lm[13], hand_lm[17])
    knuckle_head_hits = sum(1 for pt in knuckle_pts if head_x0 <= pt.x <= head_x1 and head_y0 <= pt.y <= head_y1)
    if head_x0 <= palm_cx <= head_x1 and palm_cy <= fy_min and depth_ratio <= 0.82:
        return True
    if knuckle_head_hits >= 2 and depth_ratio <= 0.80:
        return True
    if not open_palm:
        tip_pts = (hand_lm[4], hand_lm[8], hand_lm[12], hand_lm[16], hand_lm[20])
        tip_hits = sum(1 for pt in tip_pts if head_x0 <= pt.x <= head_x1 and head_y0 <= pt.y <= head_y1)
        if tip_hits >= 2 and depth_ratio <= 0.78:
            return True

    # Zone 2: Hand resting on chin/cheek/jaw or scratching face at face depth (not held forward)
    face_x0 = fx_min - 0.28 * fw
    face_x1 = fx_max + 0.28 * fw
    face_y0 = fy_min - 0.08 * fh
    face_y1 = fy_max + 0.18 * fh
    face_pts = (hand_lm[0], hand_lm[5], hand_lm[9], hand_lm[13], hand_lm[17], hand_lm[8], hand_lm[12], hand_lm[16])
    face_hits = sum(1 for pt in face_pts if face_x0 <= pt.x <= face_x1 and face_y0 <= pt.y <= face_y1)
    return face_hits >= 2 and depth_ratio <= 0.72 and not open_palm


def get_cursor_pose(hand_lm):
    """Return (pose_count, active_labels) for cursor mode using explicit I / M / R / P checks.

    Works consistently for both palm-facing (front) and dorsal-facing (back) hands, keeping
    1-finger cursor, 2-finger left click, 3-finger right click, and 5-finger open palm disjoint.
    """
    palm_len = max(landmark_dist(hand_lm[0], hand_lm[9]), 1e-6)
    i_up = is_finger_extended(hand_lm, 5, 6, 7, 8, palm_len, min_mid=0.05, min_reach=0.38)
    m_up = is_finger_extended(hand_lm, 9, 10, 11, 12, palm_len, min_mid=0.22, min_out=0.46, min_reach=0.44)
    p_up = is_finger_extended(hand_lm, 17, 18, 19, 20, palm_len, min_mid=0.65, min_out=0.68, min_reach=0.52)

    if i_up and m_up:
        if p_up and is_open_palm(hand_lm):
            return 0, []
        mid_reach = max(landmark_dist(hand_lm[9], hand_lm[12]), 1e-6)
        mid_wrist = max(landmark_dist(hand_lm[0], hand_lm[12]), 1e-6)
        ring_reach = landmark_dist(hand_lm[13], hand_lm[16])
        ring_wrist = landmark_dist(hand_lm[0], hand_lm[16])
        r_up = (
            is_finger_extended(hand_lm, 13, 14, 15, 16, palm_len, min_mid=0.20, min_out=0.42, min_reach=0.46)
            and (ring_reach / mid_reach) >= 0.64
            and (ring_wrist / mid_wrist) >= 0.70
        )
        if r_up:
            return 3, ["I", "M", "R"]
        return 2, ["I", "M"]
    if i_up and not p_up:
        return 1, ["I"]
    return 0, []


def get_extended_fingers(hand_lm):
    """Return raised finger labels ('T','I','M','R','P'), supporting forward-pointing hands."""
    palm_len = max(landmark_dist(hand_lm[0], hand_lm[9]), 1e-6)
    palm_width = max(landmark_dist(hand_lm[5], hand_lm[17]), 1e-6)
    raised = []

    if (
        vector_cos(hand_lm[2], hand_lm[3], hand_lm[4]) > 0.75
        and landmark_dist(hand_lm[4], hand_lm[5]) > palm_width * 0.95
        and landmark_dist(hand_lm[4], hand_lm[17]) > palm_width * 1.45
    ):
        raised.append("T")

    for label, tip_idx, dip_idx, pip_idx, mcp_idx in FINGER_LANDMARKS:
        if is_finger_extended(hand_lm, mcp_idx, pip_idx, dip_idx, tip_idx, palm_len):
            raised.append(label)

    return raised


def detect_swipe(history):
    """Return (finger_count, 'left'|'right') if history shows a horizontal 2- or 3-finger swipe."""
    valid = [entry for entry in history if entry[3] in (2, 3)]
    if len(valid) < 2:
        return None

    counts = Counter(entry[3] for entry in valid)
    top_count, _ = counts.most_common(1)[0]
    if len(counts) > 1 and counts[2] == counts[3]:
        gesture_fingers = valid[-1][3]
    else:
        gesture_fingers = top_count

    if counts[gesture_fingers] < len(valid) * 0.5:
        return None

    matching = [entry for entry in valid if entry[3] == gesture_fingers]
    if len(matching) < 2:
        return None

    t_old, x_old, y_old, _ = matching[0]
    t_now, x_now, y_now, _ = matching[-1]
    dt = t_now - t_old
    if dt <= 0 or dt > SWIPE_WINDOW_SEC:
        return None

    dx = x_now - x_old
    dy = y_now - y_old
    if abs(dx) >= SWIPE_THRESHOLD and abs(dx) > abs(dy) * 1.2:
        return gesture_fingers, ("right" if dx > 0 else "left")
    return None


def draw_gaze_gauge(frame, delta, up_dz, down_dz, up_span, down_span, paused):
    """Draw a vertical gaze indicator showing asymmetric UP/DOWN safe bands and live gaze."""
    h, w, _ = frame.shape
    x = w - 34
    top_y, bot_y = 40, h - 40
    mid_y = (top_y + bot_y) // 2
    half_h = (bot_y - top_y) // 2
    full_up = max(up_dz + up_span, 1e-4)
    full_down = max(down_dz + down_span, 1e-4)

    cv2.rectangle(frame, (x - 8, top_y), (x + 8, bot_y), (50, 50, 50), -1)
    up_dz_px = int(min(up_dz / full_up, 1.0) * half_h)
    down_dz_px = int(min(down_dz / full_down, 1.0) * half_h)
    cv2.rectangle(frame, (x - 8, mid_y - up_dz_px), (x + 8, mid_y + down_dz_px), (40, 140, 40), -1)
    cv2.line(frame, (x - 12, mid_y), (x + 12, mid_y), (200, 200, 200), 1)

    norm = max(-1.0, delta / full_up) if delta < 0 else min(1.0, delta / full_down)
    dot_y = int(mid_y + norm * half_h)
    in_neutral = -up_dz <= delta <= down_dz
    dot_color = (160, 160, 160) if paused else (0, 255, 255) if in_neutral else (0, 165, 255)
    cv2.circle(frame, (x, dot_y), 7, dot_color, -1)


def emit_status(tag, value):
    """Emit a machine-readable status line for the Windows tray wrapper."""
    if sys.stdout is not None:
        print(f"{tag}:{value}", flush=True)


class StdinCommandListener:
    """Reads line-delimited commands from stdin when managed by the tray app."""

    def __init__(self, command_queue):
        self.command_queue = command_queue
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def _run(self):
        if sys.stdin is None:
            return
        try:
            for line in sys.stdin:
                cmd = line.strip()
                if cmd:
                    self.command_queue.put(cmd)
        except OSError:
            pass


def hide_preview_window():
    """Close the preview window if open without disturbing the background loop."""
    try:
        cv2.destroyWindow(WINDOW_NAME)
    except cv2.error:
        pass


def handle_command(cmd, state):
    """Process a command from either a global hotkey or the preview window."""
    smoothed_ratio = state["smoothed_ratio"]
    if cmd == "quit":
        return False

    if cmd == "toggle_preview":
        state["show_preview"] = not state["show_preview"]
        if not state["show_preview"]:
            hide_preview_window()
        emit_status("PREVIEW", "ON" if state["show_preview"] else "OFF")
        print(f"Preview window {'SHOWN' if state['show_preview'] else 'HIDDEN'}")
        return True

    if cmd == "toggle_pause":
        state["scroll_paused"] = not state["scroll_paused"]
        state["scroll_velocity"] = 0.0
        state["scroll_accum"] = 0.0
        print(f"Eye scroll {'PAUSED' if state['scroll_paused'] else 'RESUMED'}")
        return True

    if cmd == "toggle_invert":
        state["invert_scroll"] = not state["invert_scroll"]
        save_calibration(state)
        emit_status("INVERT", "ON" if state["invert_scroll"] else "OFF")
        print(f"Invert scroll direction: {state['invert_scroll']}")
        return True

    if cmd == "toggle_hand_mode":
        state["hand_mode"] = "swipe" if state["hand_mode"] == "cursor" else "cursor"
        emit_status("HANDMODE", state["hand_mode"].upper())
        print(f"Hand mode switched to: {state['hand_mode'].upper()}")
        return True

    if cmd == "zero_finger":
        state["rezero_finger"] = True
        print("Re-zeroing finger 180-deg resting angle...")
        return True

    if cmd == "reset_hands":
        state["reset_hands"] = True
        print("Resetting hand role locks and Alt+Tab state...")
        return True

    if cmd == "widen_dead_zone":
        state["up_dead_zone"] = min(state["up_dead_zone"] * 1.15, 0.08)
        state["down_dead_zone"] = min(state["down_dead_zone"] * 1.15, 0.10)
        save_calibration(state)
        print(f"Widened dead_zone: UP -{state['up_dead_zone']:.4f} / DOWN +{state['down_dead_zone']:.4f}")
        return True

    if cmd == "narrow_dead_zone":
        state["up_dead_zone"] = max(state["up_dead_zone"] / 1.15, 0.003)
        state["down_dead_zone"] = max(state["down_dead_zone"] / 1.15, 0.004)
        save_calibration(state)
        print(f"Narrowed dead_zone: UP -{state['up_dead_zone']:.4f} / DOWN +{state['down_dead_zone']:.4f}")
        return True

    if cmd == "auto_calibrate":
        state["neutral_ratio"] = None
        state["neutral_pitch"] = None
        state["top_ratio"] = None
        state["bottom_ratio"] = None
        state["auto_mode"] = True
        reset_scroll_bounds(state)
        state["scroll_velocity"] = 0.0
        state["scroll_accum"] = 0.0
        state["auto_calib_samples"].clear()
        print("Restarting auto-calibration... look naturally at the screen.")
        return True

    if smoothed_ratio is None:
        print("Face not detected yet; look at the camera and try calibrating again.")
        return True

    if cmd == "calibrate_center":
        state["neutral_ratio"] = smoothed_ratio
        state["neutral_pitch"] = state["latest_pitch"]
        state["top_ratio"] = None
        state["bottom_ratio"] = None
        state["auto_mode"] = True
        reset_scroll_bounds(state)
        state["scroll_velocity"] = 0.0
        state["scroll_accum"] = 0.0
        save_calibration(state)
        print(f"Calibrated center neutral gaze: {state['neutral_ratio']:+.4f}")
    elif cmd == "calibrate_top":
        state["top_ratio"] = smoothed_ratio
        if state["neutral_ratio"] is not None and smoothed_ratio < state["neutral_ratio"] - 0.003:
            up_span = state["neutral_ratio"] - smoothed_ratio
            state["up_dead_zone"] = up_span * UP_DEAD_ZONE_FRACTION
            state["up_active_span"] = max(up_span - state["up_dead_zone"], 0.004)
            state["auto_mode"] = False
            state["scroll_velocity"] = 0.0
            state["scroll_accum"] = 0.0
            save_calibration(state)
            print(
                f"Calibrated TOP gaze: {smoothed_ratio:+.4f} "
                f"(UP triggers at -{state['up_dead_zone']:.4f})"
            )
        elif state["bottom_ratio"] is not None and state["bottom_ratio"] - smoothed_ratio > 0.008:
            span = state["bottom_ratio"] - smoothed_ratio
            state["neutral_ratio"] = (smoothed_ratio + state["bottom_ratio"]) * 0.5
            state["neutral_pitch"] = state["latest_pitch"]
            state["auto_mode"] = False
            half_span = span * 0.5
            state["up_dead_zone"] = half_span * UP_DEAD_ZONE_FRACTION
            state["down_dead_zone"] = half_span * DOWN_DEAD_ZONE_FRACTION
            state["up_active_span"] = max(half_span - state["up_dead_zone"], 0.004)
            state["down_active_span"] = max(half_span - state["down_dead_zone"], 0.004)
            save_calibration(state)
            print(f"Calibrated TOP & range around neutral {state['neutral_ratio']:+.4f}")
        else:
            print(
                f"Saved TOP gaze ({smoothed_ratio:+.4f}); look higher than center or press 'b' at bottom."
            )
    elif cmd == "calibrate_bottom":
        state["bottom_ratio"] = smoothed_ratio
        if state["neutral_ratio"] is not None and smoothed_ratio > state["neutral_ratio"] + 0.003:
            down_span = smoothed_ratio - state["neutral_ratio"]
            state["down_dead_zone"] = down_span * DOWN_DEAD_ZONE_FRACTION
            state["down_active_span"] = max(down_span - state["down_dead_zone"], 0.004)
            state["auto_mode"] = False
            state["scroll_velocity"] = 0.0
            state["scroll_accum"] = 0.0
            save_calibration(state)
            print(
                f"Calibrated BOTTOM gaze: {smoothed_ratio:+.4f} "
                f"(DOWN triggers at +{state['down_dead_zone']:.4f})"
            )
        elif state["top_ratio"] is not None and smoothed_ratio - state["top_ratio"] > 0.008:
            span = smoothed_ratio - state["top_ratio"]
            state["neutral_ratio"] = (state["top_ratio"] + smoothed_ratio) * 0.5
            state["neutral_pitch"] = state["latest_pitch"]
            state["auto_mode"] = False
            half_span = span * 0.5
            state["up_dead_zone"] = half_span * UP_DEAD_ZONE_FRACTION
            state["down_dead_zone"] = half_span * DOWN_DEAD_ZONE_FRACTION
            state["up_active_span"] = max(half_span - state["up_dead_zone"], 0.004)
            state["down_active_span"] = max(half_span - state["down_dead_zone"], 0.004)
            save_calibration(state)
            print(f"Calibrated BOTTOM & range around neutral {state['neutral_ratio']:+.4f}")
        else:
            print(
                f"Saved BOTTOM gaze ({smoothed_ratio:+.4f}); look lower than center or press 't' at top."
            )
    return True


def main():
    parser = argparse.ArgumentParser(description="Background eye-scroll & hand-gesture controller")
    parser.add_argument(
        "--background", "--no-preview", action="store_true",
        help="Start with the preview window hidden (use Ctrl+Alt+V to toggle it anytime).",
    )
    parser.add_argument(
        "--control-stdin", action="store_true",
        help="Read line-delimited commands from stdin (used by the Windows tray app).",
    )
    args = parser.parse_args()

    # Keep OpenCV single-threaded, DPI-aware cursor coords, and below-normal OS priority
    cv2.setNumThreads(1)
    ctypes.windll.user32.SetProcessDPIAware()
    set_background_process_priority()

    face_model_path = ensure_model("face_landmarker.task", FACE_MODEL_URL)
    hand_model_path = ensure_model("hand_landmarker.task", HAND_MODEL_URL)

    face_options = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=face_model_path),
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=0.5,
        min_face_presence_confidence=0.5,
        min_tracking_confidence=0.5,
        output_facial_transformation_matrixes=True,
    )
    hand_options = vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=hand_model_path),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=2,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        min_tracking_confidence=0.4,
    )

    saved = load_calibration()
    # Auto-calibrate neutral gaze fresh on startup so posture changes never trigger stale scrolling
    state = {
        "neutral_ratio": None,
        "neutral_pitch": None,
        "latest_pitch": None,
        "top_ratio": None,
        "bottom_ratio": None,
        "smoothed_ratio": None,
        "auto_mode": True,
        "auto_calib_samples": deque(maxlen=AUTO_CALIB_SAMPLES),
        "up_dead_zone": float(saved.get("up_dead_zone", DEFAULT_UP_DEAD_ZONE)),
        "down_dead_zone": float(saved.get("down_dead_zone", DEFAULT_DOWN_DEAD_ZONE)),
        "up_active_span": float(saved.get("up_active_span", DEFAULT_UP_ACTIVE_SPAN)),
        "down_active_span": float(saved.get("down_active_span", DEFAULT_DOWN_ACTIVE_SPAN)),
        "invert_scroll": bool(saved.get("invert_scroll", False)),
        "scroll_paused": False,
        "scroll_velocity": 0.0,
        "scroll_accum": 0.0,
        "hand_mode": "cursor",
        "rezero_finger": False,
        "reset_hands": False,
        "show_preview": not args.background,
    }

    print("Auto-calibration enabled: look naturally at the screen for ~1s on startup.")
    print("Global hotkeys (work from any app, even with preview hidden):")
    print("  Ctrl+Alt+A = re-auto-calibrate | Ctrl+Alt+C = center | Ctrl+Alt+T/B = top/bottom")
    print("  Ctrl+Alt+P = pause/resume      | Ctrl+Alt+M = hand mode | Ctrl+Alt+V = preview | Ctrl+Alt+Q = quit")
    print("Hand modes (toggle with Ctrl+Alt+M):")
    print("  Cursor (default): 1 finger = move cursor | OTHER hand 2 fingers = left click | OTHER hand 3 fingers = right click")
    print("  Swipe:            2-finger swipe = Alt+Tab | 3-finger swipe = switch desktop")

    cmd_queue = queue.SimpleQueue()
    hotkey_listener = GlobalHotkeyListener(cmd_queue)
    hotkey_listener.start()
    if args.control_stdin:
        StdinCommandListener(cmd_queue).start()
    emit_status("PREVIEW", "ON" if state["show_preview"] else "OFF")
    emit_status("INVERT", "ON" if state["invert_scroll"] else "OFF")
    emit_status("HANDMODE", state["hand_mode"].upper())
    last_emitted_state = None

    cap = open_camera(0)
    face_landmarker = vision.FaceLandmarker.create_from_options(face_options)
    hand_landmarker = vision.HandLandmarker.create_from_options(hand_options)
    hand_executor = ThreadPoolExecutor(max_workers=1)

    hand_history = deque()
    last_hand_seen = 0.0
    last_intent_hand_seen = 0.0
    last_face_box = None
    last_face_box_time = 0.0
    last_presence_time = time.monotonic()
    eyes_closed_since = None
    open_eye_baseline = None
    prev_openness = None
    pre_blink_ratios = deque(maxlen=4)
    blink_suppress_until = 0.0
    was_blinking = False
    was_looking_at_screen = True
    last_looking_at_screen = True
    last_away_reason = "no face"
    last_swipe_time = 0.0
    cursor_filter_x = OneEuroFilter(min_cutoff=0.75, beta=0.22, d_cutoff=1.0)
    cursor_filter_y = OneEuroFilter(min_cutoff=0.75, beta=0.22, d_cutoff=1.0)
    finger_zero_samples = deque(maxlen=FINGER_ZERO_SAMPLES)
    neutral_tilt_x = None
    neutral_tilt_y = None
    cursor_vx = 0.0
    cursor_vy = 0.0
    cursor_px_x = None
    cursor_px_y = None
    cursor_hand_label = None
    cursor_candidate_label = None
    cursor_candidate_start = 0.0
    last_cursor_hand_seen = 0.0
    click_pose_samples = deque()
    click_session_locked = False
    click_absent_since = None
    last_click_time = 0.0
    alttab_active = False
    alttab_hand_label = None
    alttab_open_start = None
    alttab_last_open_time = 0.0
    alttab_cooldown_until = 0.0
    alttab_neutral_yaw = 0.0
    alttab_prev_yaw = 0.0
    alttab_step = 0
    last_gesture_text = ""
    last_gesture_until = 0.0
    last_telemetry_time = 0.0
    fps_ema = 0.0
    live_eye_label = "CALIBRATING"
    live_gaze_delta = 0.0
    live_yaw_deg = 0.0
    live_pitch_deg = 0.0
    live_hands_desc = "None"
    live_tilt_desc = "-"
    live_alttab_desc = "OFF"
    last_timestamp_ms = -1
    prev_frame_time = time.monotonic()
    frame_index = 0

    try:
        running = True
        while running and cap.isOpened():
            loop_start = time.monotonic()
            ret, frame = cap.read()
            if not ret:
                break

            frame_index += 1
            frame = cv2.flip(frame, 1)
            h, w, _ = frame.shape
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

            mono_now = time.monotonic()
            dt = min(max(mono_now - prev_frame_time, 1e-3), 0.25)
            prev_frame_time = mono_now
            now = time.time()

            timestamp_ms = max(last_timestamp_ms + 1, int(mono_now * 1000))
            last_timestamp_ms = timestamp_ms

            # Throttle HandLandmarker when idle; throttle FaceLandmarker while using finger cursor
            hand_active = (now - last_hand_seen) <= HAND_ACTIVE_HOLD_SEC
            cursor_hold_active = (
                state["hand_mode"] == "cursor"
                and (now - last_hand_seen) <= CURSOR_PAUSE_EYE_HOLD_SEC
            )
            run_hand = hand_active or (frame_index % HAND_IDLE_POLL_STRIDE == 0)
            run_face = (not cursor_hold_active) or (frame_index % FACE_CURSOR_POLL_STRIDE == 0)

            if run_hand and run_face:
                hand_future = hand_executor.submit(hand_landmarker.detect_for_video, mp_image, timestamp_ms)
                results = face_landmarker.detect_for_video(mp_image, timestamp_ms)
                hand_results = hand_future.result()
            elif run_hand:
                results = None
                hand_results = hand_landmarker.detect_for_video(mp_image, timestamp_ms)
            else:
                results = face_landmarker.detect_for_video(mp_image, timestamp_ms)
                hand_results = None

            hand_has_landmarks = hand_results is not None and bool(hand_results.hand_landmarks)
            if hand_has_landmarks:
                last_hand_seen = now
            finger_cursor_active = alttab_active or (
                state["hand_mode"] == "cursor"
                and (now - last_intent_hand_seen) <= CURSOR_PAUSE_EYE_HOLD_SEC
            )

            show_preview = state["show_preview"]
            target_velocity = 0.0
            blink_suppressed = False
            looking_at_screen = last_looking_at_screen if results is None else False
            away_reason = last_away_reason if results is None else "no face"
            if results is None:
                live_eye_label = "HAND CURSOR" if finger_cursor_active else f"AWAY: {away_reason}" if not looking_at_screen else "ACTIVE"

            if results is not None and results.face_landmarks:
                lm = results.face_landmarks[0]
                fxs = [pt.x for pt in lm]
                fys = [pt.y for pt in lm]
                last_face_box = (min(fxs), max(fxs), min(fys), max(fys))
                last_face_box_time = mono_now

                offsets = []
                h_ratios = []
                opennesses = []
                for outer_idx, inner_idx, upper_lid, lower_lid, iris in EYE_LANDMARKS:
                    v_offset, h_ratio, openness, iris_pos = eye_gaze_metrics(
                        lm, outer_idx, inner_idx, upper_lid, lower_lid, iris, w, h
                    )
                    offsets.append(v_offset)
                    h_ratios.append(h_ratio)
                    opennesses.append(openness)
                    if show_preview:
                        cv2.circle(frame, iris_pos, 3, (0, 255, 0), -1)

                min_open = min(opennesses)
                blink_thresh = max(0.11, open_eye_baseline * 0.62) if open_eye_baseline is not None else 0.12
                closing_fast = prev_openness is not None and (prev_openness - min_open) > BLINK_DROP_DELTA
                eyes_open = min_open >= blink_thresh and not closing_fast
                prev_openness = min_open

                if eyes_open:
                    if open_eye_baseline is None:
                        if min_open > 0.12:
                            open_eye_baseline = min_open
                    elif min_open > 0.14 and abs(min_open - open_eye_baseline) < 0.06:
                        open_eye_baseline = 0.05 * min_open + 0.95 * open_eye_baseline
                    eyes_closed_since = None
                    eyes_closed_dur = 0.0
                else:
                    if eyes_closed_since is None:
                        eyes_closed_since = mono_now
                    eyes_closed_dur = mono_now - eyes_closed_since
                    blink_suppress_until = mono_now + BLINK_SUPPRESS_SEC
                    if not was_blinking and pre_blink_ratios:
                        # Roll back to pre-blink gaze so lid motion doesn't nudge scroll
                        state["smoothed_ratio"] = pre_blink_ratios[0]
                    state["scroll_velocity"] = 0.0
                    state["scroll_accum"] = 0.0

                was_blinking = not eyes_open
                blink_suppressed = (not eyes_open) or (mono_now < blink_suppress_until)

                if eyes_open and not blink_suppressed:
                    v_ratio = sum(offsets) / len(offsets)
                    prev_smoothed = state["smoothed_ratio"]
                    if prev_smoothed is None:
                        state["smoothed_ratio"] = v_ratio
                    else:
                        adaptive_alpha = min(0.45, 0.12 + abs(v_ratio - prev_smoothed) * 6.0)
                        state["smoothed_ratio"] = adaptive_alpha * v_ratio + (1 - adaptive_alpha) * prev_smoothed
                    pre_blink_ratios.append(state["smoothed_ratio"])

                avg_h_ratio = sum(h_ratios) / len(h_ratios)
                if results.facial_transformation_matrixes:
                    yaw_deg, pitch_deg = head_pose_angles(results.facial_transformation_matrixes[0])
                else:
                    yaw_deg, pitch_deg = 0.0, 0.0
                state["latest_pitch"] = pitch_deg
                live_yaw_deg = yaw_deg
                live_pitch_deg = pitch_deg

                looking_at_screen, away_reason = is_looking_at_screen(
                    yaw_deg, pitch_deg, avg_h_ratio, eyes_closed_dur, state["neutral_pitch"]
                )

                # Initial auto-calibration from steady frontal gaze (pause while using finger cursor)
                if state["neutral_ratio"] is None:
                    live_eye_label = "HAND CURSOR" if finger_cursor_active else (
                        f"CALIBRATING ({len(state['auto_calib_samples'])}/{AUTO_CALIB_SAMPLES})"
                        if looking_at_screen else f"AWAY: {away_reason}"
                    )
                    live_gaze_delta = 0.0
                    if (
                        not finger_cursor_active
                        and looking_at_screen
                        and not blink_suppressed
                        and state["smoothed_ratio"] is not None
                        and abs(yaw_deg) <= 15.0
                        and 0.33 <= avg_h_ratio <= 0.67
                    ):
                        samples = state["auto_calib_samples"]
                        samples.append((state["smoothed_ratio"], pitch_deg))
                        if len(samples) >= AUTO_CALIB_SAMPLES:
                            ratios = sorted(s[0] for s in samples)
                            if (ratios[-1] - ratios[0]) <= AUTO_CALIB_MAX_SPREAD:
                                pitches = sorted(s[1] for s in samples)
                                mid = len(ratios) // 2
                                state["neutral_ratio"] = ratios[mid]
                                state["neutral_pitch"] = pitches[mid]
                                state["auto_mode"] = True
                                save_calibration(state)
                                print(
                                    f"Auto-calibrated neutral gaze: {state['neutral_ratio']:+.4f} "
                                    f"(pitch={state['neutral_pitch']:+.1f}d)"
                                )
                    elif not blink_suppressed:
                        state["auto_calib_samples"].clear()

                    if show_preview:
                        count = len(state["auto_calib_samples"])
                        msg = (
                            "Auto-calib paused [HAND CURSOR]" if finger_cursor_active
                            else f"Auto-calibrating... ({count}/{AUTO_CALIB_SAMPLES})" if looking_at_screen
                            else f"Paused auto-calib [AWAY: {away_reason}]"
                        )
                        cv2.putText(frame, msg, (20, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 255), 2)
                elif state["smoothed_ratio"] is not None:
                    delta = state["smoothed_ratio"] - state["neutral_ratio"]
                    up_dz = state["up_dead_zone"]
                    down_dz = state["down_dead_zone"]
                    up_span = state["up_active_span"]
                    down_span = state["down_active_span"]

                    if not looking_at_screen:
                        scroll_label = f"AWAY: {away_reason}"
                    elif finger_cursor_active:
                        scroll_label = "HAND CURSOR"
                    elif blink_suppressed:
                        scroll_label = "BLINK"
                    elif state["scroll_paused"]:
                        scroll_label = "PAUSED"
                    else:
                        scroll_label = "NEUTRAL"
                        if delta < -up_dz or delta > down_dz:
                            direction = -1 if delta > 0 else 1
                            if state["invert_scroll"]:
                                direction *= -1
                            scroll_label = "UP" if direction > 0 else "DOWN"

                            if delta < -up_dz:
                                progress = min((abs(delta) - up_dz) / up_span, 1.0)
                            else:
                                progress = min((delta - down_dz) / down_span, 1.0)
                            target_velocity = direction * MAX_SCROLL_PER_SEC * (progress ** 1.5)
                        elif state["auto_mode"] and (-up_dz * 0.70 <= delta <= down_dz * 0.70):
                            # Gently adapt to slow posture shifts while reading inside the neutral band
                            drift_blend = 1.0 - math.exp(-dt * DRIFT_ADAPT_RATE)
                            state["neutral_ratio"] += (state["smoothed_ratio"] - state["neutral_ratio"]) * drift_blend
                            if state["neutral_pitch"] is not None:
                                state["neutral_pitch"] += (pitch_deg - state["neutral_pitch"]) * drift_blend

                    live_eye_label = scroll_label
                    live_gaze_delta = delta

                    if show_preview:
                        color = (160, 160, 160) if (not looking_at_screen or finger_cursor_active or blink_suppressed) else (255, 255, 0)
                        status = f"Delta: {delta:+.3f} (-{up_dz:.3f}/+{down_dz:.3f}) [{scroll_label}]"
                        cv2.putText(frame, status, (20, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.58, color, 2)
                        draw_gaze_gauge(
                            frame, delta, up_dz, down_dz, up_span, down_span,
                            state["scroll_paused"] or finger_cursor_active or blink_suppressed or not looking_at_screen,
                        )
            elif results is not None:
                eyes_closed_since = None
                prev_openness = None
                was_blinking = False
                state["auto_calib_samples"].clear()
                live_eye_label = "AWAY: no face"
                live_gaze_delta = 0.0
                if show_preview:
                    cv2.putText(
                        frame, "No face detected [AWAY]",
                        (20, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (160, 160, 160), 2,
                    )

            last_looking_at_screen = looking_at_screen
            last_away_reason = away_reason

            if looking_at_screen != was_looking_at_screen:
                was_looking_at_screen = looking_at_screen
                if not looking_at_screen:
                    print(f"Not looking at screen ({away_reason}) - scroll paused")
                else:
                    print("Looking at screen - active")

            if finger_cursor_active or blink_suppressed:
                state["scroll_velocity"] = 0.0
                state["scroll_accum"] = 0.0
            elif state["neutral_ratio"] is not None:
                rate = 8.0 if abs(target_velocity) > abs(state["scroll_velocity"]) else 14.0
                blend = 1.0 - math.exp(-dt * rate)
                state["scroll_velocity"] += (target_velocity - state["scroll_velocity"]) * blend

                if abs(state["scroll_velocity"]) < 5.0 and target_velocity == 0.0:
                    state["scroll_velocity"] = 0.0
                    state["scroll_accum"] = 0.0
                else:
                    state["scroll_accum"] += state["scroll_velocity"] * dt
                    if abs(state["scroll_accum"]) >= MIN_WHEEL_STEP:
                        step = int(state["scroll_accum"])
                        state["scroll_accum"] -= step
                        send_scroll(step)

            target_cursor_vx = 0.0
            target_cursor_vy = 0.0
            freeze_cursor = False

            if state["reset_hands"]:
                state["reset_hands"] = False
                if alttab_active:
                    key_up("alt")
                    alttab_active = False
                    alttab_hand_label = None
                    alttab_cooldown_until = mono_now + ALTTAB_COOLDOWN_SEC
                alttab_open_start = None
                cursor_hand_label = None
                cursor_candidate_label = None
                neutral_tilt_x = None
                neutral_tilt_y = None
                finger_zero_samples.clear()
                click_pose_samples.clear()
                click_session_locked = False
                click_absent_since = None
                live_alttab_desc = "OFF"
                live_tilt_desc = "-"

            active_face_box = last_face_box if (last_face_box is not None and (mono_now - last_face_box_time) <= 0.6) else None

            if hand_has_landmarks:
                hand_mode = state["hand_mode"]

                if state["rezero_finger"]:
                    state["rezero_finger"] = False
                    neutral_tilt_x = None
                    neutral_tilt_y = None
                    finger_zero_samples.clear()

                detected_hands = []
                for idx, hand_lm in enumerate(hand_results.hand_landmarks):
                    lm_3d = (
                        hand_results.hand_world_landmarks[idx]
                        if hand_results.hand_world_landmarks
                        and idx < len(hand_results.hand_world_landmarks)
                        else hand_lm
                    )
                    handed = (
                        hand_results.handedness[idx][0].category_name
                        if hand_results.handedness
                        and idx < len(hand_results.handedness)
                        and hand_results.handedness[idx]
                        else f"H{idx}"
                    )
                    open_palm_flag = is_open_palm(lm_3d)
                    near_face = is_hand_near_face_or_head(hand_lm, active_face_box, open_palm=open_palm_flag)
                    ext_list = get_extended_fingers(lm_3d)
                    if near_face:
                        pose, tags = 0, []
                        open_palm_flag = False
                        gesture_name = "FACE_IGNORE"
                    else:
                        pose, tags = get_cursor_pose(lm_3d)
                        gesture_name = (
                            "PALM" if open_palm_flag
                            else "RIGHT_CLICK" if pose == 3
                            else "LEFT_CLICK" if pose == 2
                            else "CURSOR" if pose == 1
                            else "IDLE"
                        )
                    detected_hands.append({
                        "idx": idx,
                        "lm": hand_lm,
                        "lm_3d": lm_3d,
                        "handed": handed,
                        "pose": pose,
                        "tags": tags,
                        "ext": ext_list,
                        "open_palm": open_palm_flag,
                        "near_face": near_face,
                        "gesture_name": gesture_name,
                    })
                if any(not h["near_face"] for h in detected_hands):
                    last_intent_hand_seen = now
                live_hands_desc = " ; ".join(
                    f"{h['handed']}:{h['gesture_name']}({','.join(h['ext']) or '-'})"
                    for h in detected_hands
                ) or "None"

                # Open-palm Alt+Tab dial: show Alt+Tab on open palm, rotate to pick, close/drop to switch
                palm_hand = None
                if alttab_active:
                    for hnd in detected_hands:
                        if hnd["handed"] == alttab_hand_label and (hnd["open_palm"] or len(hnd["ext"]) >= 3):
                            palm_hand = hnd
                            break
                    if palm_hand is None:
                        for hnd in detected_hands:
                            if hnd["open_palm"] and not hnd["near_face"]:
                                palm_hand = hnd
                                alttab_hand_label = hnd["handed"]
                                break
                elif looking_at_screen and not click_pose_samples:
                    for hnd in detected_hands:
                        if hnd["open_palm"] and not hnd["near_face"]:
                            palm_hand = hnd
                            break

                if alttab_active:
                    freeze_cursor = True
                    click_pose_samples.clear()
                    click_session_locked = False
                    click_absent_since = None
                    if palm_hand is not None and looking_at_screen:
                        alttab_last_open_time = mono_now
                        raw_yaw = palm_rotation_deg(palm_hand["lm_3d"])
                        yaw_diff = (raw_yaw - alttab_prev_yaw + 180.0) % 360.0 - 180.0
                        unwrapped_yaw = alttab_prev_yaw + yaw_diff
                        alttab_prev_yaw = unwrapped_yaw

                        delta_yaw = unwrapped_yaw - alttab_neutral_yaw
                        # Apply angular hysteresis so slight jitter near step boundaries doesn't flip tabs
                        while True:
                            if alttab_step >= 0:
                                next_r = ALTTAB_DEAD_DEG + alttab_step * ALTTAB_STEP_DEG
                                prev_l = (
                                    (ALTTAB_DEAD_DEG + (alttab_step - 1) * ALTTAB_STEP_DEG - ALTTAB_HYST_DEG)
                                    if alttab_step > 0 else -ALTTAB_DEAD_DEG
                                )
                                if delta_yaw >= next_r:
                                    tap_key("right")
                                    alttab_step += 1
                                    print(f"[ALT+TAB] Step {alttab_step:+d} (RIGHT, yaw={delta_yaw:+.0f}d)")
                                elif delta_yaw < prev_l:
                                    tap_key("left")
                                    alttab_step -= 1
                                    print(f"[ALT+TAB] Step {alttab_step:+d} (LEFT, yaw={delta_yaw:+.0f}d)")
                                else:
                                    break
                            else:
                                next_l = -(ALTTAB_DEAD_DEG + (-alttab_step) * ALTTAB_STEP_DEG)
                                prev_r = -(ALTTAB_DEAD_DEG + (-alttab_step - 1) * ALTTAB_STEP_DEG - ALTTAB_HYST_DEG)
                                if delta_yaw <= next_l:
                                    tap_key("left")
                                    alttab_step -= 1
                                    print(f"[ALT+TAB] Step {alttab_step:+d} (LEFT, yaw={delta_yaw:+.0f}d)")
                                elif delta_yaw > prev_r:
                                    tap_key("right")
                                    alttab_step += 1
                                    print(f"[ALT+TAB] Step {alttab_step:+d} (RIGHT, yaw={delta_yaw:+.0f}d)")
                                else:
                                    break

                        live_alttab_desc = f"OPEN step={alttab_step:+d} yaw={delta_yaw:+.0f}d"
                        live_tilt_desc = f"Palm Yaw:{delta_yaw:+.0f}d"

                        if show_preview:
                            for pt in palm_hand["lm"]:
                                cv2.circle(frame, (int(pt.x * w), int(pt.y * h)), 2, (0, 255, 255), -1)
                            cv2.putText(
                                frame, f"[ALT+TAB] Yaw:{delta_yaw:+.0f}d Step:{alttab_step:+d} (close/drop to select)",
                                (20, 65), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (0, 255, 0), 2,
                            )
                    elif (mono_now - alttab_last_open_time) >= ALTTAB_RELEASE_SEC:
                        key_up("alt")
                        alttab_active = False
                        alttab_hand_label = None
                        alttab_open_start = None
                        alttab_cooldown_until = mono_now + ALTTAB_COOLDOWN_SEC
                        live_alttab_desc = "OFF"
                        last_gesture_text = f"Alt+Tab selected ({alttab_step:+d})"
                        last_gesture_until = now + 1.2
                        print(last_gesture_text)
                elif palm_hand is not None and looking_at_screen:
                    freeze_cursor = True
                    click_pose_samples.clear()
                    click_session_locked = False
                    click_absent_since = None
                    if alttab_open_start is None:
                        alttab_open_start = mono_now
                    elif (mono_now - alttab_open_start) >= ALTTAB_OPEN_HOLD_SEC:
                        alttab_active = True
                        alttab_hand_label = palm_hand["handed"]
                        alttab_neutral_yaw = palm_rotation_deg(palm_hand["lm_3d"])
                        alttab_prev_yaw = alttab_neutral_yaw
                        alttab_step = 0
                        alttab_last_open_time = mono_now
                        live_alttab_desc = "OPEN step=+0 yaw=+0d"
                        key_down("alt")
                        time.sleep(0.02)
                        tap_key("tab")
                        last_gesture_text = f"Alt+Tab menu opened ({alttab_hand_label} palm)"
                        last_gesture_until = now + 1.2
                        print("Alt+Tab menu opened - rotate hand left/right, close hand to switch")
                    else:
                        live_alttab_desc = f"HOLDING PALM ({mono_now - alttab_open_start:.2f}s)"
                    if show_preview:
                        for pt in palm_hand["lm"]:
                            cv2.circle(frame, (int(pt.x * w), int(pt.y * h)), 2, (0, 255, 255), -1)
                        cv2.putText(
                            frame, "[OPEN PALM] Opening Alt+Tab...", (20, 65),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.60, (0, 255, 255), 2,
                        )
                elif hand_mode == "cursor":
                    alttab_open_start = None
                    live_alttab_desc = "OFF"
                    intent_hands = [hnd for hnd in detected_hands if not hnd["near_face"]]

                    # Pick cursor hand strictly: hold 1 finger for CURSOR_LOCK_HOLD_SEC before locking role
                    cursor_hand = None
                    if cursor_hand_label is not None:
                        cursor_candidate_label = None
                        for hnd in intent_hands:
                            if hnd["handed"] == cursor_hand_label and hnd["pose"] == 1:
                                cursor_hand = hnd
                                break
                    else:
                        cand = next((hnd for hnd in intent_hands if hnd["pose"] == 1), None)
                        if cand is not None:
                            if cursor_candidate_label != cand["handed"]:
                                cursor_candidate_label = cand["handed"]
                                cursor_candidate_start = mono_now
                            elif (mono_now - cursor_candidate_start) >= CURSOR_LOCK_HOLD_SEC:
                                cursor_hand = cand
                                cursor_hand_label = cand["handed"]
                                cursor_candidate_label = None
                                print(f"Cursor hand locked: {cursor_hand_label}")
                        else:
                            cursor_candidate_label = None

                    if cursor_hand is not None:
                        last_cursor_hand_seen = mono_now

                    # Clicks come from the OTHER hand when cursor hand is active, or any steady 2/3-finger hand
                    click_hand = None
                    for hnd in intent_hands:
                        if hnd is cursor_hand:
                            continue
                        if cursor_hand is not None and hnd["handed"] == cursor_hand_label:
                            continue
                        if cursor_hand is not None or hnd["pose"] in (2, 3) or (cursor_hand_label is not None and hnd["handed"] != cursor_hand_label):
                            click_hand = hnd
                            break

                    if (
                        cursor_hand is None
                        and cursor_hand_label is not None
                        and click_hand is None
                        and (mono_now - last_cursor_hand_seen) >= CURSOR_UNLOCK_SEC
                    ):
                        print(f"Cursor hand unlocked ({cursor_hand_label} idle)")
                        cursor_hand_label = None
                        cursor_candidate_label = None
                        neutral_tilt_x = None
                        neutral_tilt_y = None
                        finger_zero_samples.clear()

                    tilt_label = ""
                    if looking_at_screen and mono_now >= alttab_cooldown_until:
                        if cursor_hand is not None:
                            raw_tx, raw_ty = finger_tilt_angles(cursor_hand["lm_3d"])
                            smooth_tx = cursor_filter_x.filter(raw_tx, dt)
                            smooth_ty = cursor_filter_y.filter(raw_ty, dt)

                            if neutral_tilt_x is None or neutral_tilt_y is None:
                                if abs(smooth_tx) <= 28.0 and abs(smooth_ty) <= 20.0:
                                    finger_zero_samples.append((smooth_tx, smooth_ty))
                                    if len(finger_zero_samples) >= FINGER_ZERO_SAMPLES:
                                        xs = sorted(s[0] for s in finger_zero_samples)
                                        ys = sorted(s[1] for s in finger_zero_samples)
                                        if (
                                            (xs[-1] - xs[0]) <= FINGER_ZERO_MAX_SPREAD
                                            and (ys[-1] - ys[0]) <= FINGER_ZERO_MAX_SPREAD
                                        ):
                                            mid = len(xs) // 2
                                            neutral_tilt_x = xs[mid]
                                            neutral_tilt_y = ys[mid]
                                else:
                                    finger_zero_samples.clear()
                                tilt_label = f"Hold 180d ({len(finger_zero_samples)}/{FINGER_ZERO_SAMPLES})"
                            else:
                                dx_deg = smooth_tx - neutral_tilt_x
                                dy_deg = smooth_ty - neutral_tilt_y
                                target_cursor_vx = joystick_axis_velocity(dx_deg, JOYSTICK_DEAD_X_DEG, JOYSTICK_SPAN_X_DEG)
                                target_cursor_vy = joystick_axis_velocity(dy_deg, JOYSTICK_DEAD_Y_DEG, JOYSTICK_SPAN_Y_DEG)
                                state_tag = "STILL 180d" if (target_cursor_vx == 0.0 and target_cursor_vy == 0.0) else "Move"
                                tilt_label = f"{state_tag} X:{dx_deg:+.0f} Y:{dy_deg:+.0f}"

                        # Settled-majority click state machine: one click per gesture raise, no release misfires
                        if click_hand is not None and click_hand["pose"] in (2, 3):
                            cf = click_hand["pose"]
                            click_absent_since = None
                            if not click_session_locked:
                                click_pose_samples.append((mono_now, cf))
                                hold_elapsed = mono_now - click_pose_samples[0][0]
                                if (
                                    hold_elapsed >= CLICK_HOLD_SEC
                                    and (mono_now - last_click_time) >= CLICK_COOLDOWN_SEC
                                ):
                                    recent = [p for t, p in click_pose_samples if t >= (mono_now - 0.14)]
                                    if len(recent) >= 2:
                                        c2 = sum(1 for p in recent if p == 2)
                                        c3 = sum(1 for p in recent if p == 3)
                                        winner = 3 if (c3 >= c2 and c3 >= 0.70 * len(recent)) else (
                                            2 if (c2 > c3 and c2 >= 0.70 * len(recent)) else (
                                                (3 if c3 >= c2 else 2) if hold_elapsed >= 0.38 else None
                                            )
                                        )
                                        if winner is not None:
                                            button = "left" if winner == 2 else "right"
                                            send_mouse_click(button)
                                            click_session_locked = True
                                            last_click_time = mono_now
                                            last_gesture_text = f"Click hand {winner}-finger -> {button.upper()} CLICK"
                                            last_gesture_until = now + 1.0
                                            print(last_gesture_text)
                        else:
                            if click_hand is not None and click_hand["pose"] == 0:
                                click_pose_samples.clear()
                                click_session_locked = False
                                click_absent_since = None
                            else:
                                if click_absent_since is None:
                                    click_absent_since = mono_now
                                if (mono_now - click_absent_since) >= CLICK_RELEASE_SEC:
                                    click_pose_samples.clear()
                                    click_session_locked = False
                    else:
                        freeze_cursor = True
                        click_pose_samples.clear()
                        click_session_locked = False
                        click_absent_since = None
                    live_tilt_desc = tilt_label or "-"

                    if show_preview:
                        for hnd in detected_hands:
                            pt_color = (128, 128, 128) if hnd["near_face"] else (255, 165, 0)
                            for pt in hnd["lm"]:
                                cv2.circle(frame, (int(pt.x * w), int(pt.y * h)), 2, pt_color, -1)
                            if hnd is cursor_hand:
                                base, tip = hnd["lm"][5], hnd["lm"][8]
                                cv2.line(frame, (int(base.x * w), int(base.y * h)), (int(tip.x * w), int(tip.y * h)), (255, 0, 255), 2)
                                cv2.circle(frame, (int(tip.x * w), int(tip.y * h)), 6, (255, 0, 255), -1)
                        cursor_info = f"Cursor[{cursor_hand['handed']}]: {tilt_label}" if cursor_hand else "Cursor: none"
                        click_info = ""
                        if click_hand is not None:
                            ch = "Left Click" if click_hand["pose"] == 2 else "Right Click" if click_hand["pose"] == 3 else ""
                            click_info = f" | Other[{click_hand['handed']}]: {click_hand['pose']} {ch}"
                        cv2.putText(
                            frame, f"[CURSOR] {cursor_info}{click_info}", (20, 65),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.56, (0, 255, 255), 2,
                        )
                else:
                    swipe_hand = next((hnd for hnd in detected_hands if not hnd["near_face"]), None)
                    if swipe_hand is not None and looking_at_screen:
                        hand_lm = swipe_hand["lm"]
                        raised_fingers = swipe_hand["ext"]
                        fingers = len(raised_fingers)
                        palm_x = (hand_lm[0].x + hand_lm[9].x) * 0.5
                        palm_y = (hand_lm[0].y + hand_lm[9].y) * 0.5
                        hand_history.append((now, palm_x, palm_y, fingers))
                        while hand_history and (now - hand_history[0][0]) > SWIPE_WINDOW_SEC:
                            hand_history.popleft()

                        if (now - last_swipe_time) > SWIPE_COOLDOWN_SEC:
                            swipe = detect_swipe(hand_history)
                            action = SWIPE_ACTIONS.get(swipe) if swipe is not None else None
                            if action is not None:
                                gesture_fingers, swipe_dir = swipe
                                label, keys = action
                                send_hotkey(*keys)
                                last_swipe_time = now
                                hand_history.clear()
                                last_gesture_text = f"{gesture_fingers}-finger {swipe_dir.upper()} -> {label}"
                                last_gesture_until = now + 1.5
                                print(last_gesture_text)
                    else:
                        hand_history.clear()

                    if show_preview and swipe_hand is not None:
                        hand_lm = swipe_hand["lm"]
                        raised_fingers = swipe_hand["ext"]
                        fingers = len(raised_fingers)
                        for pt in hand_lm:
                            cv2.circle(frame, (int(pt.x * w), int(pt.y * h)), 2, (255, 165, 0), -1)
                        mode_hint = " (Alt+Tab)" if fingers == 2 else " (Desktop)" if fingers == 3 else ""
                        finger_tags = " ".join(raised_fingers)
                        cv2.putText(
                            frame, f"[SWIPE] Fingers: {fingers} [{finger_tags}]{mode_hint}", (20, 65),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.62, (0, 255, 255), 2,
                        )
            elif (now - last_hand_seen) > HAND_LOSS_GRACE_SEC:
                freeze_cursor = True
                alttab_open_start = None
                live_hands_desc = "None"
                live_tilt_desc = "-"
                if alttab_active and (mono_now - alttab_last_open_time) >= ALTTAB_RELEASE_SEC:
                    key_up("alt")
                    alttab_active = False
                    alttab_hand_label = None
                    alttab_cooldown_until = mono_now + ALTTAB_COOLDOWN_SEC
                    live_alttab_desc = "OFF"
                    last_gesture_text = f"Alt+Tab selected ({alttab_step:+d})"
                    last_gesture_until = now + 1.2
                    print(last_gesture_text)
                hand_history.clear()
                click_pose_samples.clear()
                click_session_locked = False
                click_absent_since = None
                cursor_candidate_label = None
                cursor_filter_x.reset()
                cursor_filter_y.reset()
                if (now - last_hand_seen) > FINGER_RESET_AWAY_SEC:
                    neutral_tilt_x = None
                    neutral_tilt_y = None
                    cursor_hand_label = None
                    finger_zero_samples.clear()

            if freeze_cursor:
                cursor_vx = 0.0
                cursor_vy = 0.0
                cursor_px_x = None
                cursor_px_y = None
            else:
                c_rate = 10.0 if (abs(target_cursor_vx) + abs(target_cursor_vy)) > (abs(cursor_vx) + abs(cursor_vy)) else 14.0
                c_blend = 1.0 - math.exp(-dt * c_rate)
                cursor_vx += (target_cursor_vx - cursor_vx) * c_blend
                cursor_vy += (target_cursor_vy - cursor_vy) * c_blend

                if abs(cursor_vx) < 3.0 and target_cursor_vx == 0.0:
                    cursor_vx = 0.0
                if abs(cursor_vy) < 3.0 and target_cursor_vy == 0.0:
                    cursor_vy = 0.0

                if cursor_vx == 0.0 and cursor_vy == 0.0:
                    cursor_px_x = None
                    cursor_px_y = None
                else:
                    if cursor_px_x is None or cursor_px_y is None:
                        pos = get_cursor_pos()
                        if pos is not None:
                            cursor_px_x, cursor_px_y = pos
                    if cursor_px_x is not None and cursor_px_y is not None:
                        cursor_px_x += cursor_vx * dt
                        cursor_px_y += cursor_vy * dt
                        cursor_px_x, cursor_px_y = set_cursor_pos(cursor_px_x, cursor_px_y)

            if looking_at_screen or hand_active:
                last_presence_time = mono_now

            if state["show_preview"]:
                if now < last_gesture_until:
                    cv2.putText(
                        frame, last_gesture_text, (20, 95),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2,
                    )
                cv2.imshow(WINDOW_NAME, frame)
                local_key = cv2.waitKey(1) & 0xFF
                local_cmd = LOCAL_KEY_COMMANDS.get(local_key)
                if local_cmd is not None:
                    cmd_queue.put(local_cmd)

            while not cmd_queue.empty():
                cmd = cmd_queue.get()
                if not handle_command(cmd, state):
                    running = False
                    break

            current_state = (
                "PAUSED" if state["scroll_paused"]
                else "CALIBRATING" if state["neutral_ratio"] is None
                else "AWAY" if not looking_at_screen
                else "ACTIVE"
            )
            if current_state != last_emitted_state:
                last_emitted_state = current_state
                emit_status("STATE", current_state)

            inst_fps = 1.0 / max(dt, 1e-3)
            fps_ema = inst_fps if fps_ema == 0.0 else (0.15 * inst_fps + 0.85 * fps_ema)
            if args.control_stdin and (mono_now - last_telemetry_time) >= 0.12:
                last_telemetry_time = mono_now
                active_gesture = last_gesture_text if (now < last_gesture_until and last_gesture_text) else "-"
                tele_fields = (
                    f"state={current_state}",
                    f"eye={live_eye_label.replace('|', '/')}",
                    f"delta={live_gaze_delta:+.4f}",
                    f"up_dz={state['up_dead_zone']:.4f}",
                    f"down_dz={state['down_dead_zone']:.4f}",
                    f"pitch={live_pitch_deg:+.1f}",
                    f"yaw={live_yaw_deg:+.1f}",
                    f"scroll_v={state['scroll_velocity']:+.0f}",
                    f"fps={fps_ema:.1f}",
                    f"hand_mode={state['hand_mode'].upper()}",
                    f"cursor_hand={cursor_hand_label or '-'}",
                    f"tilt={live_tilt_desc.replace('|', '/')}",
                    f"hands={live_hands_desc.replace('|', '/')}",
                    f"alttab={live_alttab_desc.replace('|', '/')}",
                    f"gesture={active_gesture.replace('|', '/')}",
                    f"invert={'ON' if state['invert_scroll'] else 'OFF'}",
                    f"preview={'ON' if state['show_preview'] else 'OFF'}",
                    f"paused={'ON' if state['scroll_paused'] else 'OFF'}",
                )
                emit_status("TELEMETRY", "|".join(tele_fields))

            # Adaptive frame pacing: 30 FPS while moving finger cursor, 24 FPS eye reading, 6 FPS idle
            if finger_cursor_active:
                target_fps = CURSOR_FPS
            elif (mono_now - last_presence_time) < IDLE_TIMEOUT_SEC:
                target_fps = ACTIVE_FPS
            else:
                target_fps = IDLE_FPS
            remaining = (1.0 / target_fps) - (time.monotonic() - loop_start)
            if remaining > 0.002:
                time.sleep(remaining)
    finally:
        if alttab_active:
            key_up("alt")
        hotkey_listener.stop()
        hand_executor.shutdown(wait=False)
        face_landmarker.close()
        hand_landmarker.close()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
