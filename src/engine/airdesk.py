import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

if IS_WINDOWS:
    from ctypes import wintypes

if IS_MACOS:
    try:
        import Quartz
    except ImportError:
        Quartz = None
else:
    Quartz = None

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions, vision
import numpy as np

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
elif os.path.basename(_SCRIPT_DIR) == "engine" and os.path.basename(os.path.dirname(_SCRIPT_DIR)) == "src":
    BASE_DIR = os.path.abspath(os.path.join(_SCRIPT_DIR, "..", ".."))
else:
    BASE_DIR = _SCRIPT_DIR
MODELS_DIR = os.path.join(BASE_DIR, "models")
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
    "vol_down": 0xAE,
    "vol_up": 0xAF,
}
EXTENDED_VKS = {0x5B, 0x25, 0x27, 0xAE, 0xAF}  # LWIN, LEFT, RIGHT, VOLUME_DOWN, VOLUME_UP
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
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
    10: (0x52, "toggle_record"),    # R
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
    ord("r"): "toggle_record",
    ord("q"): "quit",
}

# Performance tuning
ACTIVE_FPS = 24.0
CURSOR_FPS = 60.0              # Uncapped up to webcam native rate while moving finger cursor
IDLE_FPS = 10.0                # Responsive polling rate when user is away from camera
IDLE_TIMEOUT_SEC = 3.0
HAND_IDLE_POLL_STRIDE = 1      # Check for hand every frame so hand gestures wake immediately
FACE_CURSOR_POLL_STRIDE = 12   # Check attention every Nth frame while finger cursor is active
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
DEFAULT_UP_DEAD_ZONE = 0.0045
DEFAULT_DOWN_DEAD_ZONE = 0.014
DEFAULT_UP_ACTIVE_SPAN = 0.010
DEFAULT_DOWN_ACTIVE_SPAN = 0.025
UP_DEAD_ZONE_FRACTION = 0.42   # Trigger UP smoothly in top ~58% above neutral
DOWN_DEAD_ZONE_FRACTION = 0.70 # Keep middle/down reading zone stable
MAX_SCROLL_PER_SEC = 2200.0    # Windows wheel units/sec at full gaze (120 = 1 standard notch)
MIN_WHEEL_STEP = 6             # Minimum wheel delta emitted per event for smooth scrolling

# Index-finger 180-deg joystick cursor & two-hand click tuning
JOYSTICK_DEAD_X_DEG = 11.0                # Stay still within +/- 11 deg of neutral horizontal angle
JOYSTICK_DEAD_Y_DEG = 11.0                # Stay still within +/- 11 deg of neutral vertical angle
JOYSTICK_SPAN_X_DEG = 40.0                # Horizontal tilt past deadzone for full cursor speed
JOYSTICK_SPAN_Y_DEG = 38.0                # Vertical tilt past deadzone for full cursor speed
FINGER_ZERO_SAMPLES = 5                   # ~0.15s steady hold when raising 1 finger to zero X/Y
FINGER_ZERO_MAX_SPREAD = 18.0             # Max angle spread allowed while auto-zeroing
FINGER_RESET_AWAY_SEC = 3.0               # Re-zero neutral finger angle if away longer
CURSOR_UNLOCK_SEC = 1.2                   # Unlock cursor hand role if pose=1 absent this long
CURSOR_LOCK_HOLD_SEC = 0.12               # Hold 1 finger briefly before locking cursor role
MAX_CURSOR_PX_PER_SEC = 360.0             # Controlled linear px/sec (bypassing Windows mouse acceleration)
# Trackpad-style hand cursor (set CURSOR_ABSOLUTE_POS = True to map finger position directly to screen)
CURSOR_MOVE_BY_HAND_POS = True
CURSOR_ABSOLUTE_POS = True                # Direct mapping: camera finger position -> screen cursor position
CURSOR_ABS_X_MIN = 0.22                   # Left edge of active camera box -> left of screen (x=0)
CURSOR_ABS_X_MAX = 0.78                   # Right edge of active camera box -> right of screen (x=sw)
CURSOR_ABS_Y_MIN = 0.18                   # Top of active camera box -> top of screen (y=0)
CURSOR_ABS_Y_MAX = 0.66                   # Bottom of active camera box (well above desk) -> taskbar (y=sh)
HAND_TRACKPAD_MIN_GAIN = 1.85             # Slow hand movement gain (used when CURSOR_ABSOLUTE_POS=False)
HAND_TRACKPAD_MAX_GAIN = 5.20             # Fast hand sweep gain (reaches full screen with plenty of room)
HAND_TRACKPAD_SPEED_REF = 0.95            # Normalized hand speed (screen-widths/sec) for max gain
CLICK_HOLD_SEC = 0.24                     # Settling hold before firing 2/3-finger click
CLICK_COOLDOWN_SEC = 0.45
CLICK_RELEASE_SEC = 0.16                  # Reset click latch only after hand lowers/closes
ENABLE_TWO_HAND_FINGER_CLICKS = False     # Use pinch gestures for clicks; disable legacy 2/3-finger auto-clicks

# Pinch-and-tap / Pinch-and-drag
PINCH_ENTER_RATIO = 0.25                  # 2D thumb-index tip distance / palm_2d to start index pinch
PINCH_EXIT_RATIO = 0.32                   # Clean hysteresis so releasing pinch unlocks immediately
PINCH_MID_ENTER_RATIO = 0.20              # 2D thumb-middle tip distance / palm_2d to start middle pinch
PINCH_MID_EXIT_RATIO = 0.30               # Hysteresis ratio for middle-finger pinch release
PINCH_HOLD_SEC = 0.04                     # Confirm index pinch (2+ frames) to catch crisp taps
MID_PINCH_HOLD_SEC = 0.08                 # Require deliberate hold for middle-pinch Right Click
PINCH_DRAG_HOLD_SEC = 0.42                # Holding index pinch this long (or moving) enters Left-Down drag
PINCH_DRAG_MOVE_DIST = 0.055              # Palm translation while pinched to enter drag early
PINCH_RELEASE_SEC = 0.05                  # Crisp Left Up / tap release as soon as pinch opens
PINCH_DRAG_GAIN = 2.4                     # Screen-relative hand translation multiplier while dragging

# Side-zone 1-finger controls (mirrored camera X: Left = Volume, Center = Cursor, Right = Brightness)
SIDE_ZONE_LEFT = 0.18                     # Palm center X < 0.18 enters Volume zone
SIDE_ZONE_RIGHT = 0.82                    # Palm center X > 0.82 enters Brightness zone
SIDE_ZONE_HYST = 0.03                     # Boundary hysteresis to prevent cursor/zone flicker
SIDE_ZONE_DWELL_SEC = 0.08                # Brief dwell inside side zone before stepping Vol/Bright
SIDE_TIP_DEAD_Y = 0.035                   # Physical vertical finger motion deadzone in side zones
SIDE_TIP_SPAN_Y = 0.12                    # Vertical motion span for max Volume/Brightness rate
SIDE_MIN_INTERVAL_SEC = 0.05              # Fastest step rate (~20 steps/s) at full tilt
SIDE_MAX_INTERVAL_SEC = 0.18              # Gentle step rate (~5.5 steps/s) near deadzone
BRIGHTNESS_STEP = 2                       # Brightness percentage step per tick (0..100)

# Open-palm Alt+Tab dial tuning
ALTTAB_OPEN_HOLD_SEC = 0.38               # Deliberate open-palm hold before showing Alt+Tab menu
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
RESTING_HAND_MIN_PALM_Y = 0.78            # Ignore hands resting low on the table/desk (bottom 22% of frame)
AUTO_RECORD_SESSION = True                # Automatically record timestamped logs + video for diagnostics


def set_background_process_priority():
    """Lower process priority so foreground apps stay responsive while this runs in background."""
    if IS_MACOS:
        try:
            os.nice(5)
        except OSError:
            pass
        return
    if not IS_WINDOWS:
        return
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
    """Return local path to a MediaPipe .task model, checking models/ then root, downloading if missing."""
    models_path = os.path.join(MODELS_DIR, filename)
    root_path = os.path.join(BASE_DIR, filename)
    if os.path.exists(models_path):
        return models_path
    if os.path.exists(root_path):
        return root_path
    os.makedirs(MODELS_DIR, exist_ok=True)
    print(f"Downloading {filename} model...")
    urllib.request.urlretrieve(url, models_path)
    return models_path


def open_camera(camera_index=0):
    """Open webcam using native OS backend (MSMF/DSHOW on Windows, AVFoundation on macOS)."""
    if IS_MACOS:
        cap = cv2.VideoCapture(camera_index, cv2.CAP_AVFOUNDATION)
        if not cap.isOpened():
            if cap is not None:
                cap.release()
            cap = cv2.VideoCapture(camera_index)
    elif IS_WINDOWS:
        cap = cv2.VideoCapture(camera_index, cv2.CAP_MSMF)
        if not cap.isOpened():
            if "cap" in locals() and cap is not None:
                cap.release()
            cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            if "cap" in locals() and cap is not None:
                cap.release()
            cap = cv2.VideoCapture(camera_index)
    else:
        cap = cv2.VideoCapture(camera_index)
    if IS_WINDOWS:
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    if int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0) != 640:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    if int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0) != 480:
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    if int(cap.get(cv2.CAP_PROP_FPS) or 0) < 25:
        cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


_GAMMA_LUT_CACHE = {}
_LUMA_EMA = None
_STD_EMA = None
_CLAHE_Y = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))


def enhance_low_light_bgr(frame):
    """Smoothly normalize exposure and local contrast across changing/backlit/dim surroundings."""
    global _LUMA_EMA, _STD_EMA
    sample = frame[::8, ::8]
    mean_luma = float(sample.mean())
    std_luma = float(sample.std())
    if _LUMA_EMA is None:
        _LUMA_EMA = mean_luma
        _STD_EMA = std_luma
    else:
        _LUMA_EMA = 0.85 * _LUMA_EMA + 0.15 * mean_luma
        _STD_EMA = 0.85 * _STD_EMA + 0.15 * std_luma

    out = frame
    # Smooth continuous auto-gamma toward mid-gray (~128) without step-jump flicker
    if _LUMA_EMA < 118.0 or _LUMA_EMA > 152.0:
        ratio = max(16.0, min(235.0, _LUMA_EMA)) / 255.0
        raw_gamma = math.log(128.0 / 255.0) / math.log(ratio)
        gamma = round(max(0.58, min(1.32, raw_gamma)) / 0.02) * 0.02
        lut = _GAMMA_LUT_CACHE.get(gamma)
        if lut is None:
            lut = np.array([min(255, int(((i / 255.0) ** gamma) * 255.0)) for i in range(256)], dtype=np.uint8)
            _GAMMA_LUT_CACHE[gamma] = lut
        out = cv2.LUT(out, lut)

    # Local Y-channel CLAHE (~2.3 ms) only in genuinely dim or overexposed scenes (not well-lit cluttered backgrounds)
    if _LUMA_EMA < 95.0 or _LUMA_EMA > 180.0:
        ycrcb = cv2.cvtColor(out, cv2.COLOR_BGR2YCrCb)
        ycrcb[:, :, 0] = _CLAHE_Y.apply(ycrcb[:, :, 0])
        out = cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)
    return out


class LatestFrameCamera:
    """Continuously drain webcam frames on a background thread so inference always gets the newest frame."""

    def __init__(self, camera_index=0):
        self._cap = open_camera(camera_index)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._running = self._cap.isOpened()
        self._frame = None
        self._seq = 0
        self._last_read_seq = 0
        self._thread = None
        if self._running:
            self._thread = threading.Thread(target=self._reader_loop, daemon=True)
            self._thread.start()

    def _reader_loop(self):
        while self._running:
            ret, frame = self._cap.read()
            if not ret:
                with self._cond:
                    self._running = False
                    self._cond.notify_all()
                break
            with self._cond:
                self._frame = frame
                self._seq += 1
                self._cond.notify_all()

    def isOpened(self):
        return self._running and self._cap.isOpened()

    def read(self):
        with self._cond:
            if self._seq == self._last_read_seq and self._running:
                self._cond.wait(timeout=1.0)
            if self._frame is None:
                return False, None
            self._last_read_seq = self._seq
            return True, self._frame

    def release(self):
        with self._cond:
            self._running = False
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._cap.release()


class SessionRecorder:
    """Non-blocking background recorder for timestamped JSONL telemetry/events and annotated preview video."""

    def __init__(self, base_dir):
        self._base_dir = base_dir
        self._queue = queue.SimpleQueue()
        self._thread = None
        self._active = False
        self._dir = None
        self._log_fh = None
        self._writer = None
        self._t0 = time.monotonic()

    @property
    def active(self):
        return self._active

    @property
    def session_dir(self):
        return self._dir

    def start(self, width, height, fps=20.0):
        if self._active:
            return
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self._dir = os.path.join(self._base_dir, "recordings", f"session_{stamp}")
        os.makedirs(self._dir, exist_ok=True)
        self._log_fh = open(os.path.join(self._dir, "events.jsonl"), "w", encoding="utf-8")
        self._fps = fps
        self._writer = None
        self._t0 = time.monotonic()
        self._active = True
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        print(f"Recording started -> {self._dir}")

    def _worker(self):
        while True:
            item = self._queue.get()
            if item is None:
                break
            kind, payload = item
            if kind == "log" and self._log_fh is not None:
                self._log_fh.write(json.dumps(payload) + "\n")
            elif kind == "frame":
                if self._writer is None and self._dir is not None:
                    fh, fw = payload.shape[:2]
                    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
                    self._writer = cv2.VideoWriter(os.path.join(self._dir, "session.avi"), fourcc, self._fps, (fw, fh))
                    if not self._writer.isOpened():
                        self._writer = None
                if self._writer is not None:
                    self._writer.write(payload)

    def record(self, frame, ts_wall, mono_now, entry, draw_overlay=True):
        if not self._active:
            return
        entry["ts"] = ts_wall
        entry["t"] = round(mono_now - self._t0, 3)
        self._queue.put(("log", entry))
        out = frame.copy()
        if draw_overlay:
            cv2.putText(
                out, f"REC {ts_wall} f={entry.get('f', 0)}", (out.shape[1] - 285, 22),
                cv2.FONT_HERSHEY_SIMPLEX, 0.50, (0, 80, 255), 1,
            )
        self._queue.put(("frame", out))

    def stop(self):
        if not self._active:
            return
        self._active = False
        self._queue.put(None)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        if self._log_fh is not None:
            self._log_fh.flush()
            self._log_fh.close()
            self._log_fh = None
        print(f"Recording saved -> {self._dir}")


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
    """Global hotkey listener (Win32 RegisterHotKey on Windows, pynput optional on macOS)."""

    def __init__(self, command_queue):
        self.command_queue = command_queue
        self._ready = threading.Event()
        self._thread_id = None
        self._mac_listener = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        self._ready.wait(timeout=1.0)

    def stop(self):
        if IS_WINDOWS and self._thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(timeout=1.0)
        elif self._mac_listener is not None:
            try:
                self._mac_listener.stop()
            except Exception:
                pass

    def _run(self):
        if IS_WINDOWS:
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
            return

        if IS_MACOS:
            try:
                from pynput import keyboard as pynput_kb
                mapping = {
                    "<ctrl>+<alt>+a": lambda: self.command_queue.put("auto_calibrate"),
                    "<ctrl>+<alt>+c": lambda: self.command_queue.put("calibrate_center"),
                    "<ctrl>+<alt>+t": lambda: self.command_queue.put("calibrate_top"),
                    "<ctrl>+<alt>+b": lambda: self.command_queue.put("calibrate_bottom"),
                    "<ctrl>+<alt>+p": lambda: self.command_queue.put("toggle_pause"),
                    "<ctrl>+<alt>+v": lambda: self.command_queue.put("toggle_preview"),
                    "<ctrl>+<alt>+r": lambda: self.command_queue.put("toggle_record"),
                    "<ctrl>+<alt>+q": lambda: self.command_queue.put("quit"),
                }
                self._mac_listener = pynput_kb.GlobalHotKeys(mapping)
                self._mac_listener.start()
            except Exception as exc:
                print(f"macOS global hotkeys unavailable (install pynput & grant Accessibility): {exc}")
        self._ready.set()


MAC_KEYCODE_MAP = {
    "alt": 55,    # Left Command (for Cmd+Tab switcher on macOS)
    "ctrl": 59,   # Left Control
    "shift": 56,  # Left Shift
    "tab": 48,
    "win": 55,    # Command
    "left": 123,
    "right": 124,
}


def get_screen_size():
    """Return primary screen (width, height) in logical/physical OS coordinates."""
    if IS_WINDOWS:
        user32 = ctypes.windll.user32
        return max(user32.GetSystemMetrics(0), 1), max(user32.GetSystemMetrics(1), 1)
    if IS_MACOS and Quartz is not None:
        bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        return max(int(bounds.size.width), 1), max(int(bounds.size.height), 1)
    return 1440, 900


def _mac_adjust_volume(delta_pct):
    def _worker():
        try:
            script = (
                f"set v to output volume of (get volume settings)\n"
                f"set v to v + ({delta_pct})\n"
                f"if v > 100 then set v to 100\n"
                f"if v < 0 then set v to 0\n"
                f"set volume output volume v"
            )
            subprocess.run(["osascript", "-e", script], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    threading.Thread(target=_worker, daemon=True).start()


def send_scroll(wheel_delta):
    """Send a non-blocking vertical scroll event (Win32 mouse_event or macOS CGEvent)."""
    if IS_WINDOWS:
        ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, ctypes.c_long(wheel_delta), 0)
    elif IS_MACOS and Quartz is not None:
        px_delta = int(round(wheel_delta / 12.0))
        if px_delta != 0:
            ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, px_delta)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def get_cursor_pos():
    """Return current cursor position (x, y), or None if unavailable."""
    if IS_WINDOWS:
        pt = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return float(pt.x), float(pt.y)
        return None
    if IS_MACOS and Quartz is not None:
        loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return float(loc.x), float(loc.y)
    return None


def set_cursor_pos(x, y):
    """Move mouse cursor to (x, y) using native OS event APIs."""
    if IS_WINDOWS:
        user32 = ctypes.windll.user32
        vx = user32.GetSystemMetrics(76)        # SM_XVIRTUALSCREEN
        vy = user32.GetSystemMetrics(77)        # SM_YVIRTUALSCREEN
        vw = max(user32.GetSystemMetrics(78), 1)  # SM_CXVIRTUALSCREEN
        vh = max(user32.GetSystemMetrics(79), 1)  # SM_CYVIRTUALSCREEN
        fx = max(float(vx), min(float(vx + vw - 1), float(x)))
        fy = max(float(vy), min(float(vy + vh - 1), float(y)))
        norm_x = int(round((fx - vx) * 65535.0 / max(vw - 1, 1)))
        norm_y = int(round((fy - vy) * 65535.0 / max(vh - 1, 1)))
        user32.mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, norm_x, norm_y, 0, 0)
        return fx, fy
    if IS_MACOS and Quartz is not None:
        sw, sh = get_screen_size()
        fx = max(0.0, min(float(sw - 1), float(x)))
        fy = max(0.0, min(float(sh - 1), float(y)))
        ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (fx, fy), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return fx, fy
    return float(x), float(y)


def send_mouse_click(button):
    """Send a left or right mouse click at the current cursor position."""
    if IS_WINDOWS:
        user32 = ctypes.windll.user32
        down_flag, up_flag = (
            (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
            if button == "left"
            else (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
        )
        user32.mouse_event(down_flag, 0, 0, 0, 0)
        time.sleep(0.015)
        user32.mouse_event(up_flag, 0, 0, 0, 0)
    elif IS_MACOS and Quartz is not None:
        pos = get_cursor_pos() or (0.0, 0.0)
        if button == "left":
            down_t, up_t, btn = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft
        else:
            down_t, up_t, btn = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, down_t, pos, btn))
        time.sleep(0.015)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, up_t, pos, btn))


def mouse_left_down():
    """Press and hold the left mouse button."""
    if IS_WINDOWS:
        ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    elif IS_MACOS and Quartz is not None:
        pos = get_cursor_pos() or (0.0, 0.0)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, pos, Quartz.kCGMouseButtonLeft))


def mouse_left_up():
    """Release the left mouse button."""
    if IS_WINDOWS:
        ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    elif IS_MACOS and Quartz is not None:
        pos = get_cursor_pos() or (0.0, 0.0)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, pos, Quartz.kCGMouseButtonLeft))


def key_down(key):
    """Press and hold a single virtual key."""
    if IS_WINDOWS:
        user32 = ctypes.windll.user32
        vk = VK_MAP[key]
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        user32.keybd_event(vk, scan, flags, 0)
    elif IS_MACOS:
        if key == "vol_up":
            _mac_adjust_volume(6)
            return
        if key == "vol_down":
            _mac_adjust_volume(-6)
            return
        if Quartz is not None and key in MAC_KEYCODE_MAP:
            ev = Quartz.CGEventCreateKeyboardEvent(None, MAC_KEYCODE_MAP[key], True)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def key_up(key):
    """Release a single virtual key."""
    if IS_WINDOWS:
        user32 = ctypes.windll.user32
        vk = VK_MAP[key]
        scan = user32.MapVirtualKeyW(vk, 0)
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        user32.keybd_event(vk, scan, flags, 0)
    elif IS_MACOS:
        if key in ("vol_up", "vol_down"):
            return
        if Quartz is not None and key in MAC_KEYCODE_MAP:
            ev = Quartz.CGEventCreateKeyboardEvent(None, MAC_KEYCODE_MAP[key], False)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def tap_key(key, hold_sec=0.015):
    """Press and release a single Windows virtual key."""
    key_down(key)
    if hold_sec > 0.0:
        time.sleep(hold_sec)
    key_up(key)


class BrightnessController:
    """Non-blocking background WMI screen brightness controller (laptop/internal displays)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = False
        self._target = None
        self._current = None
        self._supported = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._started = False

    def start(self):
        if not self._started:
            self._started = True
            self._thread.start()

    def stop(self):
        self._stop = True
        self._event.set()
        if self._started:
            self._thread.join(timeout=1.0)

    def adjust(self, delta):
        """Queue a relative brightness change and return the new target %, or None if unsupported."""
        if not self._supported:
            return None
        if not self._started:
            self.start()
        with self._lock:
            if self._current is None:
                self._current = self._read_initial_sync()
                if self._current is None:
                    self._supported = False
                    return None
            new_val = max(0, min(100, int(self._current + delta)))
            self._current = new_val
            self._target = new_val
        self._event.set()
        return new_val

    def _read_initial_sync(self):
        if IS_MACOS:
            try:
                out = subprocess.check_output(["brightness", "-l"], text=True, stderr=subprocess.DEVNULL)
                for line in out.splitlines():
                    if "brightness " in line:
                        return int(round(float(line.split("brightness ")[-1].strip()) * 100))
            except Exception:
                return None
            return None
        if not IS_WINDOWS:
            return None
        try:
            import pythoncom
            import win32com.client
        except ImportError:
            return None
        pythoncom.CoInitialize()
        try:
            svc = win32com.client.GetObject(r"winmgmts:\\.\root\WMI")
            instances = list(svc.InstancesOf("WmiMonitorBrightness"))
            if not instances:
                return None
            return int(instances[0].CurrentBrightness)
        except Exception:
            return None
        finally:
            pythoncom.CoUninitialize()

    def _run(self):
        if IS_MACOS:
            while not self._stop:
                self._event.wait(timeout=0.5)
                self._event.clear()
                if self._stop:
                    break
                with self._lock:
                    val = self._target
                    self._target = None
                if val is not None:
                    try:
                        subprocess.run(
                            ["brightness", f"{max(0.0, min(1.0, val / 100.0)):.2f}"],
                            check=False,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    except FileNotFoundError:
                        self._supported = False
                        return
                    except Exception:
                        pass
            return
        if not IS_WINDOWS:
            self._supported = False
            return
        try:
            import pythoncom
            import win32com.client
        except ImportError:
            self._supported = False
            return
        pythoncom.CoInitialize()
        meth = None
        in_proto = None
        try:
            svc = win32com.client.GetObject(r"winmgmts:\\.\root\WMI")
            methods = list(svc.InstancesOf("WmiMonitorBrightnessMethods"))
            if not methods:
                self._supported = False
                return
            meth = methods[0]
            in_proto = meth.Methods_("WmiSetBrightness").InParameters
        except Exception:
            self._supported = False
            pythoncom.CoUninitialize()
            return

        try:
            while not self._stop:
                self._event.wait(timeout=0.5)
                self._event.clear()
                while not self._stop:
                    with self._lock:
                        val = self._target
                        self._target = None
                    if val is None:
                        break
                    try:
                        p = in_proto.SpawnInstance_()
                        p.Timeout = 1
                        p.Brightness = int(val)
                        meth.ExecMethod_("WmiSetBrightness", p)
                    except Exception:
                        pass
        finally:
            pythoncom.CoUninitialize()


def classify_hand_zone(hand_x, prev_zone):
    """Classify mirrored camera X (0..1) into LEFT_VOLUME, CENTER_CURSOR, or RIGHT_BRIGHTNESS."""
    if prev_zone == "LEFT_VOLUME":
        if hand_x <= SIDE_ZONE_LEFT + SIDE_ZONE_HYST:
            return "LEFT_VOLUME"
    elif prev_zone == "RIGHT_BRIGHTNESS":
        if hand_x >= SIDE_ZONE_RIGHT - SIDE_ZONE_HYST:
            return "RIGHT_BRIGHTNESS"

    if hand_x < SIDE_ZONE_LEFT:
        return "LEFT_VOLUME"
    if hand_x > SIDE_ZONE_RIGHT:
        return "RIGHT_BRIGHTNESS"
    return "CENTER_CURSOR"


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
    speed = 10.0 + (MAX_CURSOR_PX_PER_SEC - 10.0) * (progress ** 2.0)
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


def is_hand_pinching(hand_lm, lm_3d, was_pinching=False, enter_ratio=None):
    """Return True when Thumb tip (4) and Index tip (8) are pinched together at any hand angle."""
    palm_h = math.hypot(hand_lm[9].x - hand_lm[0].x, hand_lm[9].y - hand_lm[0].y)
    palm_w = math.hypot(hand_lm[17].x - hand_lm[5].x, hand_lm[17].y - hand_lm[5].y)
    palm_2d = max(palm_h, palm_w * 1.15, 1e-6)
    pinch_2d = math.hypot(hand_lm[4].x - hand_lm[8].x, hand_lm[4].y - hand_lm[8].y) / palm_2d
    thresh = PINCH_EXIT_RATIO if was_pinching else (enter_ratio if enter_ratio is not None else PINCH_ENTER_RATIO)
    if lm_3d is not None:
        palm_len = max(landmark_dist(lm_3d[0], lm_3d[9]), 1e-6)
        pinch_3d = landmark_dist(lm_3d[4], lm_3d[8]) / palm_len
        # Rotation-invariant 3D contact check paired with generous 2D bound so distant fingers never fire
        max_2d_angle = 0.40 if was_pinching else 0.34
        if pinch_2d <= max_2d_angle and pinch_3d <= (0.42 if was_pinching else 0.30):
            return True
    if pinch_2d > thresh:
        return False
    if lm_3d is not None:
        palm_len = max(landmark_dist(lm_3d[0], lm_3d[9]), 1e-6)
        pinch_3d = landmark_dist(lm_3d[4], lm_3d[8]) / palm_len
        if was_pinching:
            return pinch_3d <= 0.90
        foreshortened = palm_h < (palm_w * 0.55)
        max_pinch_3d = 0.70 if foreshortened else 0.92
        if pinch_3d > max_pinch_3d:
            return False
        i_reach = landmark_dist(lm_3d[5], lm_3d[8]) / palm_len
        i_mid = vector_cos(lm_3d[5], lm_3d[6], lm_3d[7])
        # Tight 3D contact (pinch_3d <= 0.35) naturally drops i_reach/i_mid; only gate looser pinches
        if pinch_3d > 0.35 and (i_reach < 0.58 or i_mid < 0.58):
            return False
        if pinch_3d > 0.65:
            m_up = is_finger_extended(lm_3d, 9, 10, 11, 12, palm_len)
            if m_up:
                return False
    return True


def is_middle_pinching(hand_lm, lm_3d, was_pinching=False, enter_ratio=None):
    """Return True when Thumb tip (4) and Middle tip (12) are pinched together at any hand angle."""
    palm_2d = max(
        math.hypot(hand_lm[9].x - hand_lm[0].x, hand_lm[9].y - hand_lm[0].y),
        math.hypot(hand_lm[17].x - hand_lm[5].x, hand_lm[17].y - hand_lm[5].y) * 1.15,
        1e-6,
    )
    mid_2d = math.hypot(hand_lm[4].x - hand_lm[12].x, hand_lm[4].y - hand_lm[12].y) / palm_2d
    thresh = PINCH_MID_EXIT_RATIO if was_pinching else (enter_ratio if enter_ratio is not None else PINCH_MID_ENTER_RATIO)
    if lm_3d is not None:
        palm_len = max(landmark_dist(lm_3d[0], lm_3d[9]), 1e-6)
        mid_3d = landmark_dist(lm_3d[4], lm_3d[12]) / palm_len
        idx_3d = landmark_dist(lm_3d[4], lm_3d[8]) / palm_len
        i_ext_any = is_finger_extended(lm_3d, 5, 6, 7, 8, palm_len, min_mid=-0.15, min_out=0.10, min_reach=0.25)
        max_mid_2d_angle = 0.36 if was_pinching else 0.30
        if i_ext_any and idx_3d >= 0.65 and mid_2d <= max_mid_2d_angle and mid_3d <= (0.38 if was_pinching else 0.28):
            return True
    if mid_2d > thresh:
        return False
    idx_2d = math.hypot(hand_lm[4].x - hand_lm[8].x, hand_lm[4].y - hand_lm[8].y) / palm_2d
    if idx_2d < 0.63:
        return False
    if not was_pinching and lm_3d is not None:
        palm_len = max(landmark_dist(lm_3d[0], lm_3d[9]), 1e-6)
        mid_3d = landmark_dist(lm_3d[4], lm_3d[12]) / palm_len
        if mid_3d > 0.65:
            return False
        if not is_finger_extended(lm_3d, 5, 6, 7, 8, palm_len, min_mid=-0.15, min_out=0.10, min_reach=0.25):
            return False
        m_reach = landmark_dist(lm_3d[9], lm_3d[12]) / palm_len
        m_mid = vector_cos(lm_3d[9], lm_3d[10], lm_3d[11])
        if m_reach < 0.28 or m_mid < 0.05:
            return False
    return True


def is_open_palm(hand_lm, lm_2d=None):
    """Return True only for a genuine 5-finger spread open palm (I, M, R, P + Thumb)."""
    palm_len = max(landmark_dist(hand_lm[0], hand_lm[9]), 1e-6)
    palm_width = max(landmark_dist(hand_lm[5], hand_lm[17]), 1e-6)
    thumb_out = (
        vector_cos(hand_lm[2], hand_lm[3], hand_lm[4]) > 0.65
        and landmark_dist(hand_lm[4], hand_lm[17]) > palm_width * 1.22
    )
    if not thumb_out:
        return False
    if lm_2d is not None:
        palm_2d = max(
            math.hypot(lm_2d[9].x - lm_2d[0].x, lm_2d[9].y - lm_2d[0].y),
            math.hypot(lm_2d[17].x - lm_2d[5].x, lm_2d[17].y - lm_2d[5].y) * 1.15,
            1e-6,
        )
        pcx = (lm_2d[0].x + lm_2d[9].x) * 0.5
        pcy = (lm_2d[0].y + lm_2d[9].y) * 0.5
        for tip_idx in (8, 12, 16, 20):
            if math.hypot(lm_2d[tip_idx].x - lm_2d[0].x, lm_2d[tip_idx].y - lm_2d[0].y) < palm_2d * 1.25:
                return False
            if math.hypot(lm_2d[tip_idx].x - pcx, lm_2d[tip_idx].y - pcy) < palm_2d * 0.80:
                return False
        if math.hypot(lm_2d[8].x - lm_2d[20].x, lm_2d[8].y - lm_2d[20].y) < palm_2d * 1.05:
            return False
    return all(
        is_finger_extended(hand_lm, mcp, pip, dip, tip, palm_len, min_mid=0.62, min_out=0.65, min_reach=0.60)
        for _, tip, dip, pip, mcp in FINGER_LANDMARKS
    )


def is_closed_fist(hand_lm, was_fist=False):
    """Return True when all four fingers (I, M, R, P) are curled into a closed fist."""
    palm_len = max(landmark_dist(hand_lm[0], hand_lm[9]), 1e-6)
    max_wrist = 1.45 if was_fist else 1.32
    max_mcp = 0.76 if was_fist else 0.65
    for _, tip_idx, _, _, mcp_idx in FINGER_LANDMARKS:
        tip_wrist = landmark_dist(hand_lm[0], hand_lm[tip_idx]) / palm_len
        tip_mcp = landmark_dist(hand_lm[mcp_idx], hand_lm[tip_idx]) / palm_len
        if tip_wrist > max_wrist or tip_mcp > max_mcp:
            return False
    return True


def palm_rotation_deg(hand_lm):
    """Return signed 2D rotation angle (deg) of the palm from upright (wrist 0 -> middle MCP 9)."""
    dx = hand_lm[9].x - hand_lm[0].x
    dy = hand_lm[9].y - hand_lm[0].y
    return math.degrees(math.atan2(dx, -dy))


def is_hand_near_face_or_head(hand_lm, face_box, open_palm=False, is_pointing=False):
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
    if not open_palm and not is_pointing:
        if head_x0 <= palm_cx <= head_x1 and palm_cy <= fy_min and depth_ratio <= 0.82:
            return True
        if knuckle_head_hits >= 2 and depth_ratio <= 0.80:
            return True
        tip_pts = (hand_lm[4], hand_lm[8], hand_lm[12], hand_lm[16], hand_lm[20])
        tip_hits = sum(1 for pt in tip_pts if head_x0 <= pt.x <= head_x1 and head_y0 <= pt.y <= head_y1)
        if tip_hits >= 2 and depth_ratio <= 0.78:
            return True

    # Zone 2: Hand resting on chin/cheek/jaw or scratching face at face depth (not held forward)
    face_x0 = fx_min - 0.28 * fw
    face_x1 = fx_max + 0.28 * fw
    face_y0 = fy_min - 0.08 * fh
    face_y1 = fy_max + 0.22 * fh
    face_pts = (hand_lm[0], hand_lm[5], hand_lm[9], hand_lm[13], hand_lm[17], hand_lm[8], hand_lm[12], hand_lm[16])
    face_hits = sum(1 for pt in face_pts if face_x0 <= pt.x <= face_x1 and face_y0 <= pt.y <= face_y1)
    return face_hits >= 2 and depth_ratio <= 0.80 and not open_palm and not is_pointing


def segment_dir_cos(hand_lm, a1, a2, b1, b2):
    """Return 3D direction cosine between vectors a1->a2 and b1->b2."""
    v1x = hand_lm[a2].x - hand_lm[a1].x
    v1y = hand_lm[a2].y - hand_lm[a1].y
    v1z = getattr(hand_lm[a2], "z", 0.0) - getattr(hand_lm[a1], "z", 0.0)
    v2x = hand_lm[b2].x - hand_lm[b1].x
    v2y = hand_lm[b2].y - hand_lm[b1].y
    v2z = getattr(hand_lm[b2], "z", 0.0) - getattr(hand_lm[b1], "z", 0.0)
    denom = math.sqrt(v1x * v1x + v1y * v1y + v1z * v1z) * math.sqrt(v2x * v2x + v2y * v2y + v2z * v2z)
    if denom < 1e-6:
        return 0.0
    return (v1x * v2x + v1y * v2y + v1z * v2z) / denom


def get_cursor_pose(hand_lm):
    """Return (pose_count, active_labels) for cursor mode using explicit I / M / R / P checks.

    Works consistently for both palm-facing (front) and dorsal-facing (back) hands, keeping
    1-finger cursor, 2-finger left click, 3-finger right click, and 5-finger open palm disjoint.
    """
    palm_len = max(landmark_dist(hand_lm[0], hand_lm[9]), 1e-6)
    i_up = is_finger_extended(hand_lm, 5, 6, 7, 8, palm_len, min_mid=-0.15, min_out=0.10, min_reach=0.25)
    m_up = is_finger_extended(hand_lm, 9, 10, 11, 12, palm_len, min_mid=0.22, min_out=0.46, min_reach=0.44)
    p_up = is_finger_extended(hand_lm, 17, 18, 19, 20, palm_len, min_mid=0.65, min_out=0.68, min_reach=0.52)

    mid_reach = max(landmark_dist(hand_lm[9], hand_lm[12]), 1e-6)
    if i_up and m_up:
        if p_up and is_open_palm(hand_lm):
            return 0, []
        mid_wrist = max(landmark_dist(hand_lm[0], hand_lm[12]), 1e-6)
        ring_reach = landmark_dist(hand_lm[13], hand_lm[16])
        ring_wrist = landmark_dist(hand_lm[0], hand_lm[16])
        r_up = (
            is_finger_extended(hand_lm, 13, 14, 15, 16, palm_len, min_mid=0.20, min_out=0.42, min_reach=0.46)
            and (ring_reach / mid_reach) >= 0.64
            and (ring_wrist / mid_wrist) >= 0.70
            and segment_dir_cos(hand_lm, 9, 12, 13, 16) >= 0.72
        )
        if r_up:
            return 3, ["I", "M", "R"]
        return 2, ["I", "M"]
    if i_up and not p_up:
        # Reject transitional/angled 2-finger poses where Middle is still partially aligned with Index
        if (mid_reach / palm_len) >= 0.44 and segment_dir_cos(hand_lm, 5, 8, 9, 12) >= 0.72:
            return 0, []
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

    if cmd == "toggle_air_gestures":
        state["air_gestures_enabled"] = not state["air_gestures_enabled"]
        if not state["air_gestures_enabled"]:
            state["reset_hands"] = True
        emit_status("AIRGESTURES", "ON" if state["air_gestures_enabled"] else "OFF")
        print(f"Air Gestures {'ENABLED' if state['air_gestures_enabled'] else 'DISABLED'}")
        return True

    if cmd == "zero_finger":
        state["rezero_finger"] = True
        print("Re-zeroing finger 180-deg resting angle...")
        return True

    if cmd == "reset_hands":
        state["reset_hands"] = True
        print("Resetting hand role locks and Alt+Tab state...")
        return True

    if cmd == "toggle_record":
        state["toggle_record"] = True
        return True

    if cmd == "toggle_camera":
        state["camera_released"] = not state["camera_released"]
        emit_status("CAMERA", "RELEASED" if state["camera_released"] else "ON")
        print("Camera released (free for other apps)" if state["camera_released"] else "Camera re-acquiring...")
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
        help="Read line-delimited commands from stdin (used by the desktop Control Center app).",
    )
    parser.add_argument(
        "--status-stdout", action="store_true",
        help="Emit structured status lines on stdout (enabled automatically with --control-stdin).",
    )
    parser.add_argument(
        "--engine", action="store_true",
        help="Internal flag used when frozen app binaries self-invoke the CV engine.",
    )
    parser.add_argument(
        "--gpu", action="store_true",
        help="Experimental: offload vision inference to Intel Iris Xe iGPU via OpenVINO.",
    )
    args = parser.parse_args()

    # Keep OpenCV single-threaded, DPI-aware cursor coords, and below-normal OS priority
    cv2.setNumThreads(1)
    if IS_WINDOWS:
        ctypes.windll.user32.SetProcessDPIAware()
    set_background_process_priority()

    face_model_path = ensure_model("face_landmarker.task", FACE_MODEL_URL)
    hand_model_path = ensure_model("hand_landmarker.task", HAND_MODEL_URL)

    face_options = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=face_model_path),
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=0.55,
        min_face_presence_confidence=0.55,
        min_tracking_confidence=0.55,
        output_face_blendshapes=True,
        output_facial_transformation_matrixes=True,
    )
    hand_options = vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=hand_model_path),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.25,
        min_hand_presence_confidence=0.18,
        min_tracking_confidence=0.15,
    )

    saved = load_calibration()
    saved_up_dz = float(saved.get("up_dead_zone", DEFAULT_UP_DEAD_ZONE))
    saved_up_span = float(saved.get("up_active_span", DEFAULT_UP_ACTIVE_SPAN))
    if saved.get("top_ratio") is None:
        saved_up_dz = min(saved_up_dz, DEFAULT_UP_DEAD_ZONE)
        saved_up_span = min(saved_up_span, DEFAULT_UP_ACTIVE_SPAN)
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
        "up_dead_zone": saved_up_dz,
        "down_dead_zone": float(saved.get("down_dead_zone", DEFAULT_DOWN_DEAD_ZONE)),
        "up_active_span": saved_up_span,
        "down_active_span": float(saved.get("down_active_span", DEFAULT_DOWN_ACTIVE_SPAN)),
        "invert_scroll": bool(saved.get("invert_scroll", False)),
        "scroll_paused": False,
        "scroll_velocity": 0.0,
        "scroll_accum": 0.0,
        "hand_mode": "cursor",
        "air_gestures_enabled": True,
        "rezero_finger": False,
        "reset_hands": False,
        "toggle_record": False,
        "camera_released": False,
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
    emit_status("AIRGESTURES", "ON" if state["air_gestures_enabled"] else "OFF")
    emit_status("CAMERA", "ON")
    last_emitted_state = None

    cap = LatestFrameCamera(0)
    recorder = SessionRecorder(BASE_DIR)
    if AUTO_RECORD_SESSION:
        recorder.start(640, 360, fps=20.0)
    emit_status("RECORDING", "ON" if recorder.active else "OFF")
    last_logged_event = ""
    last_logged_until = 0.0
    if args.gpu:
        from openvino_vision import OpenVINOFaceLandmarker, OpenVINOHandLandmarker
        ov_cache = os.path.join(BASE_DIR, ".ov_cache")
        print("Vision backend: OpenVINO GPU (Intel Iris Xe)")
        face_landmarker = OpenVINOFaceLandmarker(face_model_path, ov_cache, device="GPU", min_det_conf=0.55, min_track_conf=0.55)
        hand_landmarker = OpenVINOHandLandmarker(hand_model_path, ov_cache, device="GPU", min_det_conf=0.28, min_track_conf=0.20)
    else:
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
    cursor_filter_x = OneEuroFilter(min_cutoff=2.2, beta=0.80, d_cutoff=1.0)
    cursor_filter_y = OneEuroFilter(min_cutoff=2.2, beta=0.80, d_cutoff=1.0)
    hand_cursor_filter_x = OneEuroFilter(min_cutoff=1.8, beta=14.0, d_cutoff=1.0)
    hand_cursor_filter_y = OneEuroFilter(min_cutoff=1.8, beta=14.0, d_cutoff=1.0)
    hand_cursor_prev_x = None
    hand_cursor_prev_y = None
    hand_cursor_px_x = None
    hand_cursor_px_y = None
    coast_vx_px = 0.0
    coast_vy_px = 0.0
    hand_pose_hist = {}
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
    finger_zone = None
    side_zone_enter_time = 0.0
    side_neutral_tip_y = None
    last_side_step_time = 0.0
    brightness_ctrl = BrightnessController()
    click_pose_samples = deque()
    click_session_locked = False
    click_absent_since = None
    last_click_time = 0.0
    pinch_dragging = False
    pinch_tap_armed = False
    pinch_hand_label = None
    pinch_start = None
    pinch_release_since = None
    pinch_anchor_x = None
    pinch_anchor_y = None
    pinch_prev_x = None
    pinch_prev_y = None
    pinch_cursor_x = None
    pinch_cursor_y = None
    pinch_filter_x = OneEuroFilter(min_cutoff=2.4, beta=0.90, d_cutoff=1.0)
    pinch_filter_y = OneEuroFilter(min_cutoff=2.4, beta=0.90, d_cutoff=1.0)
    mid_pinch_armed = False
    mid_pinch_hand_label = None
    mid_pinch_start = None
    mid_pinch_release_since = None
    mid_pinch_anchor_x = None
    mid_pinch_anchor_y = None
    mid_pinch_suppressed = {}
    mid_pinch_last_open = {}
    fist_clutch_active = {}
    last_index_pinch_time = -999.0
    pinch_miss_since = None
    mid_pinch_miss_since = None
    open_idx_baseline = 0.95
    open_mid_baseline = 0.95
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
        while running and (state["camera_released"] or (cap is not None and cap.isOpened())):
            if state["camera_released"]:
                if cap is not None:
                    cap.release()
                    cap = None
                    if recorder.active:
                        recorder.stop()
                    if pinch_dragging:
                        mouse_left_up()
                        pinch_dragging = False
                    if alttab_active:
                        key_up("alt")
                        alttab_active = False
                    if state["show_preview"]:
                        cv2.destroyAllWindows()
                    emit_status("STATE", "PAUSED")
                    if args.control_stdin:
                        tele_fields = (
                            "state=PAUSED",
                            "eye=CAM_FREE",
                            "delta=+0.0000",
                            f"up_dz={state['up_dead_zone']:.4f}",
                            f"down_dz={state['down_dead_zone']:.4f}",
                            f"pitch={state.get('latest_pitch', 0.0):+.1f}",
                            f"yaw={live_yaw_deg:+.1f}",
                            "scroll_v=+0",
                            "fps=0.0",
                            f"hand_mode={state['hand_mode'].upper()}",
                            "cursor_hand=-",
                            "tilt=-",
                            "hands=None",
                            "alttab=OFF",
                            "gesture=CAMERA_RELEASED",
                            f"invert={'ON' if state['invert_scroll'] else 'OFF'}",
                            f"preview={'ON' if state['show_preview'] else 'OFF'}",
                            "paused=ON",
                        )
                        emit_status("TELEMETRY", "|".join(tele_fields))
                while not cmd_queue.empty():
                    cmd = cmd_queue.get()
                    if not handle_command(cmd, state):
                        running = False
                        break
                time.sleep(0.15)
                continue

            if cap is None:
                cap = LatestFrameCamera(0)
                if not cap.isOpened():
                    print("Could not re-open camera; retrying...")
                    time.sleep(0.5)
                    continue
                if AUTO_RECORD_SESSION and not recorder.active:
                    recorder.start(640, 360, fps=20.0)
                prev_frame_time = time.monotonic()

            loop_start = time.monotonic()
            ret, frame = cap.read()
            if not ret:
                break

            frame_index += 1
            frame = cv2.flip(frame, 1)
            h, w, _ = frame.shape

            mono_now = time.monotonic()
            dt = min(max(mono_now - prev_frame_time, 1e-3), 0.25)
            prev_frame_time = mono_now
            now = time.time()

            # Strictly gate each ML pipeline on its feature toggle to save CPU/RAM
            reading_enabled = not state["scroll_paused"]
            gestures_enabled = bool(state["air_gestures_enabled"])

            hand_active = gestures_enabled and ((now - last_hand_seen) <= HAND_ACTIVE_HOLD_SEC)
            cursor_hold_active = (
                gestures_enabled
                and state["hand_mode"] == "cursor"
                and (now - last_hand_seen) <= CURSOR_PAUSE_EYE_HOLD_SEC
            )
            run_hand = gestures_enabled and (hand_active or (frame_index % HAND_IDLE_POLL_STRIDE == 0))
            run_face = reading_enabled and (not pinch_dragging) and (
                (not cursor_hold_active) or (frame_index % FACE_CURSOR_POLL_STRIDE == 0)
            )

            if run_hand or run_face:
                infer_bgr = enhance_low_light_bgr(frame)
                rgb = cv2.cvtColor(infer_bgr, cv2.COLOR_BGR2RGB)
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                timestamp_ms = max(last_timestamp_ms + 1, int(mono_now * 1000))
                last_timestamp_ms = timestamp_ms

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
            else:
                results = None
                hand_results = None
                if not reading_enabled and not gestures_enabled:
                    time.sleep(0.03)

            if not reading_enabled:
                last_face_box = None
            if not gestures_enabled:
                live_tilt_desc = "-"
                live_alttab_desc = "OFF"
                live_hands_desc = "Disabled"

            hand_has_landmarks = gestures_enabled and hand_results is not None and bool(hand_results.hand_landmarks)
            if hand_has_landmarks:
                last_hand_seen = now
            finger_cursor_active = gestures_enabled and (
                alttab_active or (time.monotonic() < alttab_cooldown_until) or (
                    state["hand_mode"] == "cursor"
                    and (now - last_intent_hand_seen) <= CURSOR_PAUSE_EYE_HOLD_SEC
                )
            )

            show_preview = state["show_preview"]
            target_velocity = 0.0
            blink_suppressed = False
            looking_at_screen = last_looking_at_screen if results is None else False
            away_reason = last_away_reason if results is None else "no face"
            if results is None:
                if not reading_enabled:
                    live_eye_label = "READING OFF"
                else:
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
                blink_blend = 0.0
                if results.face_blendshapes:
                    blink_blend = max(
                        (
                            b.score for b in results.face_blendshapes[0]
                            if b.category_name in ("eyeBlinkLeft", "eyeBlinkRight")
                        ),
                        default=0.0,
                    )
                eyes_open = (min_open >= blink_thresh) and (not closing_fast) and (blink_blend < 0.45)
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
                        elif state["auto_mode"] and (-up_dz * 0.40 <= delta <= down_dz * 0.60):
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
            hand_dx_px = 0.0
            hand_dy_px = 0.0
            abs_cursor_target = None
            freeze_cursor = False
            fist_clutch = False

            if state["reset_hands"]:
                state["reset_hands"] = False
                if alttab_active:
                    key_up("alt")
                    alttab_active = False
                    alttab_hand_label = None
                    alttab_cooldown_until = mono_now + ALTTAB_COOLDOWN_SEC
                if pinch_dragging:
                    mouse_left_up()
                    pinch_dragging = False
                pinch_tap_armed = False
                pinch_hand_label = None
                pinch_start = None
                pinch_release_since = None
                pinch_anchor_x = None
                pinch_anchor_y = None
                pinch_prev_x = None
                pinch_prev_y = None
                pinch_cursor_x = None
                pinch_cursor_y = None
                pinch_filter_x.reset()
                pinch_filter_y.reset()
                mid_pinch_armed = False
                mid_pinch_hand_label = None
                mid_pinch_start = None
                mid_pinch_release_since = None
                mid_pinch_anchor_x = None
                mid_pinch_anchor_y = None
                mid_pinch_suppressed.clear()
                mid_pinch_last_open.clear()
                fist_clutch_active.clear()
                alttab_open_start = None
                cursor_hand_label = None
                cursor_candidate_label = None
                coast_vx_px = 0.0
                coast_vy_px = 0.0
                hand_cursor_prev_x = None
                hand_cursor_prev_y = None
                hand_cursor_px_x = None
                hand_cursor_px_y = None
                hand_cursor_filter_x.reset()
                hand_cursor_filter_y.reset()
                hand_pose_hist.clear()
                finger_zone = None
                side_neutral_tip_y = None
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
                    open_palm_flag = is_open_palm(lm_3d, hand_lm)
                    pose, tags = get_cursor_pose(lm_3d)
                    palm_2d = max(
                        math.hypot(hand_lm[9].x - hand_lm[0].x, hand_lm[9].y - hand_lm[0].y),
                        math.hypot(hand_lm[17].x - hand_lm[5].x, hand_lm[17].y - hand_lm[5].y) * 1.15,
                        1e-6,
                    )
                    idx_2d_ratio = math.hypot(hand_lm[4].x - hand_lm[8].x, hand_lm[4].y - hand_lm[8].y) / palm_2d
                    mid_2d_ratio = math.hypot(hand_lm[4].x - hand_lm[12].x, hand_lm[4].y - hand_lm[12].y) / palm_2d
                    if idx_2d_ratio >= 0.55:
                        open_idx_baseline = 0.92 * open_idx_baseline + 0.08 * min(idx_2d_ratio, 1.35)
                    if mid_2d_ratio >= 0.55:
                        open_mid_baseline = 0.92 * open_mid_baseline + 0.08 * min(mid_2d_ratio, 1.35)
                    dyn_idx_enter = min(0.26, max(PINCH_ENTER_RATIO, open_idx_baseline * 0.26))
                    dyn_mid_enter = min(0.22, max(PINCH_MID_ENTER_RATIO, open_mid_baseline * 0.22))
                    idx_was_pinching = (pinch_dragging or pinch_tap_armed) and pinch_hand_label == handed
                    pinching_flag = (not open_palm_flag) and (idx_was_pinching or (pose not in (2, 3))) and is_hand_pinching(
                        hand_lm, lm_3d,
                        was_pinching=idx_was_pinching,
                        enter_ratio=dyn_idx_enter,
                    )
                    if pinching_flag:
                        last_index_pinch_time = mono_now
                    if mid_2d_ratio >= 0.42:
                        mid_pinch_last_open[handed] = mono_now
                    if mid_2d_ratio >= 0.36:
                        mid_pinch_suppressed[handed] = False
                    mid_was_pinching = (mid_pinch_armed and mid_pinch_hand_label == handed)
                    mid_pinching_flag = (
                        (not open_palm_flag)
                        and (not pinching_flag)
                        and (not mid_pinch_suppressed.get(handed, False))
                        and ((mono_now - last_index_pinch_time) >= 0.35 or mid_was_pinching)
                        and is_middle_pinching(hand_lm, lm_3d, was_pinching=mid_was_pinching, enter_ratio=dyn_mid_enter)
                    )
                    palm_len_3d = max(landmark_dist(lm_3d[0], lm_3d[9]), 1e-6)
                    i_up_flag = is_finger_extended(lm_3d, 5, 6, 7, 8, palm_len_3d, min_mid=-0.15, min_out=0.10, min_reach=0.25)
                    palm_cy = (hand_lm[0].y + hand_lm[9].y) * 0.5
                    rest_thresh = 0.90 if (cursor_hand_label == handed) else RESTING_HAND_MIN_PALM_Y
                    resting_low = (not (pinch_dragging and pinch_hand_label == handed)) and (palm_cy >= rest_thresh)
                    was_fist = fist_clutch_active.get(handed, False)
                    near_face = is_hand_near_face_or_head(
                        hand_lm, active_face_box, open_palm=open_palm_flag,
                        is_pointing=(pose == 1 or cursor_hand_label == handed or pinching_flag or mid_pinching_flag or (i_up_flag and not open_palm_flag) or is_closed_fist(lm_3d, was_fist=was_fist))
                    )
                    ignore_hand = near_face or resting_low
                    ext_list = get_extended_fingers(lm_3d)
                    i_reach_3d = landmark_dist(lm_3d[5], lm_3d[8]) / palm_len_3d
                    closed_fist_flag = (
                        (not ignore_hand)
                        and (not open_palm_flag)
                        and is_closed_fist(lm_3d, was_fist=was_fist)
                        and (was_fist or (pose == 0 and not i_up_flag))
                        and (not (was_fist and i_reach_3d > 0.65 and i_up_flag))
                    )
                    fist_clutch_active[handed] = closed_fist_flag
                    if closed_fist_flag:
                        pose, tags = 0, []
                        i_up_flag = False
                        pinching_flag = False
                        mid_pinching_flag = False
                    if ignore_hand:
                        pose, tags = 0, []
                        open_palm_flag = False
                        i_up_flag = False
                        pinching_flag = False
                        mid_pinching_flag = False
                        closed_fist_flag = False
                        hand_pose_hist.pop(handed, None)
                        gesture_name = "FACE_IGNORE" if near_face else "REST_IGNORE"
                    else:
                        hist = hand_pose_hist.setdefault(handed, deque(maxlen=3))
                        hist.append(pose)
                        if len(hist) >= 2:
                            top_p, top_cnt = Counter(hist).most_common(1)[0]
                            if top_cnt >= 2:
                                pose = top_p
                                tags = {1: ["I"], 2: ["I", "M"], 3: ["I", "M", "R"]}.get(pose, [])
                        gesture_name = (
                            "FIST_CLUTCH" if closed_fist_flag
                            else "PINCH_DRAG" if pinching_flag
                            else "MID_PINCH" if mid_pinching_flag
                            else "PALM" if open_palm_flag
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
                        "closed_fist": closed_fist_flag,
                        "i_up": i_up_flag,
                        "pinching": pinching_flag,
                        "mid_pinching": mid_pinching_flag,
                        "near_face": ignore_hand,
                        "gesture_name": gesture_name,
                    })
                if len(detected_hands) >= 2:
                    for i in range(len(detected_hands)):
                        for j in range(i + 1, len(detected_hands)):
                            h1, h2 = detected_hands[i], detected_hands[j]
                            lm1, lm2 = h1["lm"], h2["lm"]
                            p1x, p1y = (lm1[0].x + lm1[9].x) * 0.5, (lm1[0].y + lm1[9].y) * 0.5
                            p2x, p2y = (lm2[0].x + lm2[9].x) * 0.5, (lm2[0].y + lm2[9].y) * 0.5
                            p1_2d = math.hypot(lm1[9].x - lm1[0].x, lm1[9].y - lm1[0].y)
                            p2_2d = math.hypot(lm2[9].x - lm2[0].x, lm2[9].y - lm2[0].y)
                            if math.hypot(p1x - p2x, p1y - p2y) <= 1.65 * max(p1_2d, p2_2d, 1e-6):
                                for hc in (h1, h2):
                                    hc["near_face"] = True
                                    hc["pose"] = 0
                                    hc["tags"] = []
                                    hc["open_palm"] = False
                                    hc["closed_fist"] = False
                                    hc["i_up"] = False
                                    hc["pinching"] = False
                                    hc["mid_pinching"] = False
                                    hc["gesture_name"] = "CLASP_IGNORE"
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
                elif (
                    looking_at_screen
                    and not pinch_dragging
                    and not pinch_tap_armed
                    and not mid_pinch_armed
                    and not click_pose_samples
                    and mono_now >= alttab_cooldown_until
                    and (mono_now - last_click_time) >= 0.25
                ):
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

                    # Check Index Pinch (quick tap -> Left Click; hold/move -> Left-Down Drag) & Middle Pinch (tap -> Right Click)
                    pinch_hand = None
                    mid_pinch_hand = None
                    if mono_now >= alttab_cooldown_until:
                        if pinch_dragging or pinch_tap_armed:
                            pinch_hand = next(
                                (hnd for hnd in intent_hands if hnd["handed"] == pinch_hand_label and hnd["pinching"]),
                                None,
                            )
                            if pinch_hand is None and len(intent_hands) == 1 and intent_hands[0]["pinching"]:
                                pinch_hand = intent_hands[0]
                                pinch_hand_label = pinch_hand["handed"]
                        elif looking_at_screen or cursor_hand_label is not None:
                            pinch_hand = next((hnd for hnd in intent_hands if hnd["pinching"]), None)

                        if not pinch_dragging and not pinch_tap_armed:
                            if mid_pinch_armed:
                                mid_pinch_hand = next(
                                    (hnd for hnd in intent_hands if hnd["handed"] == mid_pinch_hand_label and hnd["mid_pinching"]),
                                    None,
                                )
                                if mid_pinch_hand is None and len(intent_hands) == 1 and intent_hands[0]["mid_pinching"]:
                                    mid_pinch_hand = intent_hands[0]
                                    mid_pinch_hand_label = mid_pinch_hand["handed"]
                            elif looking_at_screen or cursor_hand_label is not None:
                                mid_pinch_hand = next((hnd for hnd in intent_hands if hnd["mid_pinching"]), None)

                    if pinch_dragging:
                        freeze_cursor = True
                        click_pose_samples.clear()
                        click_session_locked = False
                        click_absent_since = None
                        if pinch_hand is not None:
                            pinch_release_since = None
                            raw_px = (pinch_hand["lm"][4].x + pinch_hand["lm"][8].x) * 0.5
                            raw_py = (pinch_hand["lm"][4].y + pinch_hand["lm"][8].y) * 0.5
                            sm_px = pinch_filter_x.filter(raw_px, dt)
                            sm_py = pinch_filter_y.filter(raw_py, dt)
                            if CURSOR_ABSOLUTE_POS:
                                sw, sh = get_screen_size()
                                norm_x = max(0.0, min(1.0, (sm_px - CURSOR_ABS_X_MIN) / max(CURSOR_ABS_X_MAX - CURSOR_ABS_X_MIN, 1e-4)))
                                norm_y = max(0.0, min(1.0, (sm_py - CURSOR_ABS_Y_MIN) / max(CURSOR_ABS_Y_MAX - CURSOR_ABS_Y_MIN, 1e-4)))
                                pinch_cursor_x, pinch_cursor_y = set_cursor_pos(norm_x * (sw - 1), norm_y * (sh - 1))
                            elif pinch_prev_x is not None and pinch_prev_y is not None:
                                dx_n = sm_px - pinch_prev_x
                                dy_n = sm_py - pinch_prev_y
                                sw, sh = get_screen_size()
                                if pinch_cursor_x is None or pinch_cursor_y is None:
                                    pos = get_cursor_pos()
                                    if pos is not None:
                                        pinch_cursor_x, pinch_cursor_y = pos
                                if pinch_cursor_x is not None and pinch_cursor_y is not None:
                                    pinch_cursor_x += dx_n * sw * PINCH_DRAG_GAIN
                                    pinch_cursor_y += dy_n * sh * PINCH_DRAG_GAIN
                                    pinch_cursor_x, pinch_cursor_y = set_cursor_pos(pinch_cursor_x, pinch_cursor_y)
                            pinch_prev_x, pinch_prev_y = sm_px, sm_py
                            live_tilt_desc = f"PINCH DRAG [{pinch_hand['handed']}]"
                        else:
                            if pinch_release_since is None:
                                pinch_release_since = mono_now
                            if (mono_now - pinch_release_since) >= PINCH_RELEASE_SEC:
                                mouse_left_up()
                                pinch_dragging = False
                                pinch_tap_armed = False
                                pinch_hand_label = None
                                pinch_start = None
                                pinch_release_since = None
                                pinch_anchor_x = None
                                pinch_anchor_y = None
                                pinch_prev_x = None
                                pinch_prev_y = None
                                pinch_cursor_x = None
                                pinch_cursor_y = None
                                pinch_filter_x.reset()
                                pinch_filter_y.reset()
                                last_gesture_text = "Pinch released -> LEFT UP"
                                last_gesture_until = now + 0.9
                                print(last_gesture_text)
                        if show_preview and pinch_hand is not None:
                            p4, p8 = pinch_hand["lm"][4], pinch_hand["lm"][8]
                            mid_pt = (int((p4.x + p8.x) * 0.5 * w), int((p4.y + p8.y) * 0.5 * h))
                            cv2.circle(frame, mid_pt, 10, (0, 255, 0), 2)
                            cv2.putText(frame, "[PINCH DRAG] Holding LEFT CLICK", (20, 65), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
                    elif pinch_tap_armed:
                        freeze_cursor = True
                        click_pose_samples.clear()
                        if pinch_hand is not None:
                            pinch_release_since = None
                            raw_px = (pinch_hand["lm"][4].x + pinch_hand["lm"][8].x) * 0.5
                            raw_py = (pinch_hand["lm"][4].y + pinch_hand["lm"][8].y) * 0.5
                            palm_px = (pinch_hand["lm"][0].x + pinch_hand["lm"][9].x) * 0.5
                            palm_py = (pinch_hand["lm"][0].y + pinch_hand["lm"][9].y) * 0.5
                            held_dur = mono_now - (pinch_start or mono_now)
                            moved_dist = math.hypot(palm_px - (pinch_anchor_x or palm_px), palm_py - (pinch_anchor_y or palm_py))
                            ph_d = math.hypot(pinch_hand["lm"][9].x - pinch_hand["lm"][0].x, pinch_hand["lm"][9].y - pinch_hand["lm"][0].y)
                            pw_d = math.hypot(pinch_hand["lm"][17].x - pinch_hand["lm"][5].x, pinch_hand["lm"][17].y - pinch_hand["lm"][5].y)
                            p2_d = max(ph_d, pw_d * 1.15, 1e-6)
                            p_lm3 = pinch_hand.get("lm_3d")
                            pinch_tight_3d = (
                                p_lm3 is not None
                                and (landmark_dist(p_lm3[4], p_lm3[8]) / max(landmark_dist(p_lm3[0], p_lm3[9]), 1e-6)) <= 0.32
                            )
                            pinch_tight_now = pinch_tight_3d or (
                                (math.hypot(pinch_hand["lm"][4].x - pinch_hand["lm"][8].x, pinch_hand["lm"][4].y - pinch_hand["lm"][8].y) / p2_d) <= PINCH_ENTER_RATIO
                            )
                            if pinch_tight_now and (held_dur >= PINCH_DRAG_HOLD_SEC or (held_dur >= 0.18 and moved_dist >= PINCH_DRAG_MOVE_DIST)):
                                pinch_dragging = True
                                pinch_tap_armed = False
                                pinch_filter_x.reset()
                                pinch_filter_y.reset()
                                pinch_prev_x = pinch_filter_x.filter(raw_px, dt)
                                pinch_prev_y = pinch_filter_y.filter(raw_py, dt)
                                pos = get_cursor_pos()
                                pinch_cursor_x, pinch_cursor_y = pos if pos is not None else (None, None)
                                mouse_left_down()
                                last_gesture_text = "Pinch -> HOLD LEFT CLICK (Drag)"
                                last_gesture_until = now + 1.0
                                print(last_gesture_text)
                        else:
                            cancel_tap = any(hnd.get("closed_fist") for hnd in intent_hands) or any(
                                hnd.get("gesture_name") == "REST_IGNORE" for hnd in detected_hands
                            )
                            if cancel_tap:
                                pinch_tap_armed = False
                                pinch_hand_label = None
                                pinch_start = None
                                pinch_release_since = None
                                pinch_anchor_x = None
                                pinch_anchor_y = None
                            else:
                                if pinch_release_since is None:
                                    pinch_release_since = mono_now
                                if (mono_now - pinch_release_since) >= PINCH_RELEASE_SEC:
                                    if (mono_now - last_click_time) >= 0.20:
                                        send_mouse_click("left")
                                        last_click_time = mono_now
                                        last_gesture_text = "Index Pinch -> LEFT CLICK"
                                        last_gesture_until = now + 0.9
                                        print(last_gesture_text)
                                    pinch_tap_armed = False
                                    pinch_hand_label = None
                                    pinch_start = None
                                    pinch_release_since = None
                                    pinch_anchor_x = None
                                    pinch_anchor_y = None
                    else:
                        if pinch_hand is not None and (looking_at_screen or cursor_hand_label is not None) and mono_now >= alttab_cooldown_until:
                            # Don't arm a brand-new pinch click during a rapid hand sweep (motion blur)
                            if pinch_start is None and math.hypot(coast_vx_px, coast_vy_px) > 1400.0:
                                pinch_miss_since = None
                            else:
                                freeze_cursor = True
                                pinch_miss_since = None
                                if pinch_start is None:
                                    pinch_start = mono_now
                                    pinch_hand_label = pinch_hand["handed"]
                                elif (mono_now - pinch_start) >= PINCH_HOLD_SEC:
                                    pinch_tap_armed = True
                                    pinch_hand_label = pinch_hand["handed"]
                                    pinch_release_since = None
                                    pinch_anchor_x = (pinch_hand["lm"][0].x + pinch_hand["lm"][9].x) * 0.5
                                    pinch_anchor_y = (pinch_hand["lm"][0].y + pinch_hand["lm"][9].y) * 0.5
                        else:
                            if pinch_start is not None:
                                if pinch_miss_since is None:
                                    pinch_miss_since = mono_now
                                elif (mono_now - pinch_miss_since) >= 0.04:
                                    pinch_start = None
                                    pinch_miss_since = None
                            else:
                                pinch_miss_since = None
                            if mid_pinch_armed:
                                if mid_pinch_hand is not None:
                                    mp_px = (mid_pinch_hand["lm"][0].x + mid_pinch_hand["lm"][9].x) * 0.5
                                    mp_py = (mid_pinch_hand["lm"][0].y + mid_pinch_hand["lm"][9].y) * 0.5
                                    mp_held = mono_now - (mid_pinch_start or mono_now)
                                    mp_moved = math.hypot(mp_px - (mid_pinch_anchor_x or mp_px), mp_py - (mid_pinch_anchor_y or mp_py))
                                    if mp_held > 0.65 or mp_moved >= 0.025:
                                        mid_pinch_suppressed[mid_pinch_hand["handed"]] = True
                                        mid_pinch_armed = False
                                        mid_pinch_hand_label = None
                                        mid_pinch_start = None
                                        mid_pinch_release_since = None
                                        mid_pinch_anchor_x = None
                                        mid_pinch_anchor_y = None
                                    else:
                                        freeze_cursor = True
                                        mid_pinch_release_since = None
                                else:
                                    freeze_cursor = True
                                    if mid_pinch_release_since is None:
                                        mid_pinch_release_since = mono_now
                                    if (mono_now - mid_pinch_release_since) >= PINCH_RELEASE_SEC:
                                        if (mono_now - last_click_time) >= 0.25:
                                            send_mouse_click("right")
                                            last_click_time = mono_now
                                            last_gesture_text = "Middle Pinch -> RIGHT CLICK"
                                            last_gesture_until = now + 0.9
                                            print(last_gesture_text)
                                        mid_pinch_armed = False
                                        mid_pinch_hand_label = None
                                        mid_pinch_start = None
                                        mid_pinch_release_since = None
                                        mid_pinch_anchor_x = None
                                        mid_pinch_anchor_y = None
                            elif mid_pinch_hand is not None and (looking_at_screen or cursor_hand_label is not None) and mono_now >= alttab_cooldown_until:
                                mp_px = (mid_pinch_hand["lm"][0].x + mid_pinch_hand["lm"][9].x) * 0.5
                                mp_py = (mid_pinch_hand["lm"][0].y + mid_pinch_hand["lm"][9].y) * 0.5
                                mid_pinch_miss_since = None
                                if mid_pinch_start is None:
                                    freeze_cursor = True
                                    mid_pinch_start = mono_now
                                    mid_pinch_hand_label = mid_pinch_hand["handed"]
                                    mid_pinch_anchor_x = mp_px
                                    mid_pinch_anchor_y = mp_py
                                else:
                                    mp_moved = math.hypot(mp_px - (mid_pinch_anchor_x or mp_px), mp_py - (mid_pinch_anchor_y or mp_py))
                                    if mp_moved >= 0.025:
                                        mid_pinch_suppressed[mid_pinch_hand["handed"]] = True
                                        mid_pinch_start = None
                                        mid_pinch_hand_label = None
                                        mid_pinch_anchor_x = None
                                        mid_pinch_anchor_y = None
                                    elif (mono_now - mid_pinch_start) >= MID_PINCH_HOLD_SEC:
                                        freeze_cursor = True
                                        mid_pinch_armed = True
                                        mid_pinch_hand_label = mid_pinch_hand["handed"]
                                        mid_pinch_release_since = None
                                    else:
                                        freeze_cursor = True
                            else:
                                mid_pinch_start = None
                                mid_pinch_anchor_x = None
                                mid_pinch_anchor_y = None

                    fist_clutch = (not pinch_dragging) and any(hnd.get("closed_fist") for hnd in intent_hands)
                    cursor_hand = None
                    click_busy = bool(click_pose_samples) or ((mono_now - last_click_time) < 0.25)
                    if (not fist_clutch) and not pinch_dragging and not pinch_tap_armed and not mid_pinch_armed and pinch_start is None and mid_pinch_start is None and looking_at_screen and mono_now >= alttab_cooldown_until:
                        if cursor_hand_label is not None:
                            cursor_candidate_label = None
                            for hnd in intent_hands:
                                if hnd["handed"] == cursor_hand_label and (not hnd["open_palm"]) and (not hnd.get("closed_fist")):
                                    cursor_hand = hnd
                                    break
                            if cursor_hand is None and len(intent_hands) == 1 and (not intent_hands[0]["open_palm"]) and (not intent_hands[0].get("closed_fist")):
                                cursor_hand = intent_hands[0]
                                cursor_hand_label = cursor_hand["handed"]
                        elif not click_busy:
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

                    if cursor_hand is not None or (fist_clutch and cursor_hand_label is not None):
                        last_cursor_hand_seen = mono_now

                    # Clicks ONLY come from the OTHER hand while cursor hand is locked (never self-click or 1-hand casual click)
                    click_hand = None
                    if not pinch_dragging and pinch_start is None and looking_at_screen and mono_now >= alttab_cooldown_until and cursor_hand_label is not None:
                        for hnd in intent_hands:
                            if hnd is cursor_hand or hnd["handed"] == cursor_hand_label:
                                continue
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
                        finger_zone = None
                        side_neutral_tip_y = None
                        neutral_tilt_x = None
                        neutral_tilt_y = None
                        finger_zero_samples.clear()

                    tilt_label = "FIST CLUTCH" if fist_clutch else ""
                    if fist_clutch:
                        freeze_cursor = True
                    if (not looking_at_screen) or fist_clutch or pinch_dragging or pinch_tap_armed or mid_pinch_armed or pinch_start is not None or mid_pinch_start is not None:
                        coast_vx_px = 0.0
                        coast_vy_px = 0.0
                        hand_cursor_prev_x = None
                        hand_cursor_prev_y = None
                        hand_cursor_px_x = None
                        hand_cursor_px_y = None
                        hand_cursor_filter_x.reset()
                        hand_cursor_filter_y.reset()
                    elif cursor_hand is None:
                        hand_cursor_prev_x = None
                        hand_cursor_prev_y = None
                        hand_cursor_filter_x.reset()
                        hand_cursor_filter_y.reset()
                    if (not fist_clutch) and not pinch_dragging and not pinch_tap_armed and not mid_pinch_armed and pinch_start is None and mid_pinch_start is None and looking_at_screen and mono_now >= alttab_cooldown_until:
                        if cursor_hand is not None:
                            if finger_zone is None:
                                palm_cx = (cursor_hand["lm"][0].x + cursor_hand["lm"][9].x) * 0.5
                                finger_zone = classify_hand_zone(palm_cx, None)
                                side_zone_enter_time = mono_now
                                side_neutral_tip_y = cursor_hand["lm"][8].y if finger_zone != "CENTER_CURSOR" else None
                                print(f"Finger zone locked: {finger_zone} (palm_x={palm_cx:.2f})")
                            raw_tx, raw_ty = finger_tilt_angles(cursor_hand["lm_3d"])
                            smooth_tx = cursor_filter_x.filter(raw_tx, dt)
                            smooth_ty = cursor_filter_y.filter(raw_ty, dt)

                            if CURSOR_MOVE_BY_HAND_POS and finger_zone == "CENTER_CURSOR":
                                p2_cur = max(
                                    math.hypot(cursor_hand["lm"][9].x - cursor_hand["lm"][0].x, cursor_hand["lm"][9].y - cursor_hand["lm"][0].y),
                                    math.hypot(cursor_hand["lm"][17].x - cursor_hand["lm"][5].x, cursor_hand["lm"][17].y - cursor_hand["lm"][5].y) * 1.15,
                                    1e-6,
                                )
                                idx_close = math.hypot(cursor_hand["lm"][4].x - cursor_hand["lm"][8].x, cursor_hand["lm"][4].y - cursor_hand["lm"][8].y) / p2_cur
                                cur_lm3 = cursor_hand.get("lm_3d")
                                if cur_lm3 is not None:
                                    p3_cur = max(landmark_dist(cur_lm3[0], cur_lm3[9]), 1e-6)
                                    idx_3d_close = landmark_dist(cur_lm3[4], cur_lm3[8]) / p3_cur
                                    closing_pinch = (idx_close <= 0.28) and (idx_3d_close <= 0.65)
                                else:
                                    closing_pinch = (idx_close <= 0.28)
                                palm_hx = (cursor_hand["lm"][0].x + cursor_hand["lm"][9].x) * 0.5
                                palm_hy = (cursor_hand["lm"][0].y + cursor_hand["lm"][9].y) * 0.5
                                raw_hx = cursor_hand["lm"][8].x
                                raw_hy = cursor_hand["lm"][8].y
                                sm_hx = hand_cursor_filter_x.filter(raw_hx, dt)
                                sm_hy = hand_cursor_filter_y.filter(raw_hy, dt)
                                if CURSOR_ABSOLUTE_POS:
                                    if not closing_pinch:
                                        norm_x = max(0.0, min(1.0, (sm_hx - CURSOR_ABS_X_MIN) / max(CURSOR_ABS_X_MAX - CURSOR_ABS_X_MIN, 1e-4)))
                                        norm_y = max(0.0, min(1.0, (sm_hy - CURSOR_ABS_Y_MIN) / max(CURSOR_ABS_Y_MAX - CURSOR_ABS_Y_MIN, 1e-4)))
                                        sw, sh = get_screen_size()
                                        abs_cursor_target = (norm_x * (sw - 1), norm_y * (sh - 1))
                                        if hand_cursor_prev_x is not None and hand_cursor_prev_y is not None:
                                            dx_n = sm_hx - hand_cursor_prev_x
                                            dy_n = sm_hy - hand_cursor_prev_y
                                            if math.hypot(dx_n, dy_n) >= 0.004:
                                                mid_cur_2d = math.hypot(cursor_hand["lm"][4].x - cursor_hand["lm"][12].x, cursor_hand["lm"][4].y - cursor_hand["lm"][12].y) / p2_cur
                                                if mid_cur_2d < 0.35:
                                                    mid_pinch_suppressed[cursor_hand["handed"]] = True
                                            hand_dx_px = dx_n * sw
                                            hand_dy_px = dy_n * sh
                                            inst_vx = hand_dx_px / max(dt, 1e-3)
                                            inst_vy = hand_dy_px / max(dt, 1e-3)
                                            coast_vx_px = 0.5 * coast_vx_px + 0.5 * inst_vx
                                            coast_vy_px = 0.5 * coast_vy_px + 0.5 * inst_vy
                                    hand_cursor_prev_x, hand_cursor_prev_y = sm_hx, sm_hy
                                    tilt_label = "DIRECT POS"
                                else:
                                    if (not closing_pinch) and hand_cursor_prev_x is not None and hand_cursor_prev_y is not None:
                                        dx_n = sm_hx - hand_cursor_prev_x
                                        dy_n = sm_hy - hand_cursor_prev_y
                                        dist_n = math.hypot(dx_n, dy_n)
                                        if dist_n >= 0.004:
                                            mid_cur_2d = math.hypot(cursor_hand["lm"][4].x - cursor_hand["lm"][12].x, cursor_hand["lm"][4].y - cursor_hand["lm"][12].y) / p2_cur
                                            if mid_cur_2d < 0.35:
                                                mid_pinch_suppressed[cursor_hand["handed"]] = True
                                        speed_n = dist_n / max(dt, 1e-3)
                                        accel_t = min(speed_n / HAND_TRACKPAD_SPEED_REF, 1.0)
                                        gain = HAND_TRACKPAD_MIN_GAIN + (HAND_TRACKPAD_MAX_GAIN - HAND_TRACKPAD_MIN_GAIN) * (accel_t ** 1.15)
                                        sw, sh = get_screen_size()
                                        hand_dx_px = dx_n * sw * gain
                                        hand_dy_px = dy_n * sh * gain
                                        coast_vx_px = hand_dx_px / max(dt, 1e-3)
                                        coast_vy_px = hand_dy_px / max(dt, 1e-3)
                                    hand_cursor_prev_x, hand_cursor_prev_y = sm_hx, sm_hy
                                    tilt_label = "TRACKPAD"

                            if finger_zone != "CENTER_CURSOR":
                                freeze_cursor = True
                                zone_tag = "VOLUME" if finger_zone == "LEFT_VOLUME" else "BRIGHT"
                                if side_neutral_tip_y is None:
                                    side_neutral_tip_y = cursor_hand["lm"][8].y
                                tip_dy = cursor_hand["lm"][8].y - side_neutral_tip_y
                                tip_prog = (abs(tip_dy) - SIDE_TIP_DEAD_Y) / SIDE_TIP_SPAN_Y if abs(tip_dy) > SIDE_TIP_DEAD_Y else 0.0
                                tilt_prog = 0.0
                                dy_deg = 0.0
                                if neutral_tilt_y is not None:
                                    dy_deg = smooth_ty - neutral_tilt_y
                                    tilt_prog = (abs(dy_deg) - JOYSTICK_DEAD_Y_DEG) / JOYSTICK_SPAN_Y_DEG if abs(dy_deg) > JOYSTICK_DEAD_Y_DEG else 0.0
                                if (mono_now - side_zone_enter_time) < SIDE_ZONE_DWELL_SEC:
                                    tilt_label = f"{zone_tag} HOLD..."
                                elif tilt_prog <= 0.0 and tip_prog <= 0.0:
                                    tilt_label = f"{zone_tag} STILL"
                                else:
                                    if tip_prog >= tilt_prog:
                                        up_dir = tip_dy < 0.0
                                        progress = min(tip_prog, 1.0)
                                    else:
                                        up_dir = dy_deg < 0.0
                                        progress = min(tilt_prog, 1.0)
                                    interval = SIDE_MAX_INTERVAL_SEC - (SIDE_MAX_INTERVAL_SEC - SIDE_MIN_INTERVAL_SEC) * (progress ** 1.5)
                                    dir_word = "UP" if up_dir else "DOWN"
                                    tilt_label = f"{zone_tag} {dir_word}"
                                    if (mono_now - last_side_step_time) >= interval:
                                        last_side_step_time = mono_now
                                        if finger_zone == "LEFT_VOLUME":
                                            tap_key("vol_up" if up_dir else "vol_down", hold_sec=0.015)
                                            last_gesture_text = f"Left Zone -> VOLUME {dir_word}"
                                        else:
                                            new_b = brightness_ctrl.adjust(BRIGHTNESS_STEP if up_dir else -BRIGHTNESS_STEP)
                                            b_str = f"{new_b}%" if new_b is not None else dir_word
                                            last_gesture_text = f"Right Zone -> BRIGHTNESS {b_str}"
                                        last_gesture_until = now + 0.9
                                        print(last_gesture_text)
                            elif (not CURSOR_MOVE_BY_HAND_POS) and (neutral_tilt_x is None or neutral_tilt_y is None):
                                if abs(smooth_tx) > 35.0 or abs(smooth_ty) > 35.0:
                                    # User started already rotated -> anchor 180 deg = (0, 0) so cursor responds immediately
                                    neutral_tilt_x = 0.0
                                    neutral_tilt_y = 0.0
                                else:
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
                                    tilt_label = f"Hold 180d ({len(finger_zero_samples)}/{FINGER_ZERO_SAMPLES})"
                            if (not CURSOR_MOVE_BY_HAND_POS) and finger_zone == "CENTER_CURSOR" and neutral_tilt_x is not None and neutral_tilt_y is not None:
                                dx_deg = smooth_tx - neutral_tilt_x
                                dy_deg = smooth_ty - neutral_tilt_y
                                target_cursor_vx = joystick_axis_velocity(dx_deg, JOYSTICK_DEAD_X_DEG, JOYSTICK_SPAN_X_DEG)
                                target_cursor_vy = joystick_axis_velocity(dy_deg, JOYSTICK_DEAD_Y_DEG, JOYSTICK_SPAN_Y_DEG)
                                state_tag = "STILL 180d" if (target_cursor_vx == 0.0 and target_cursor_vy == 0.0) else "Move"
                                tilt_label = f"{state_tag} X:{dx_deg:+.0f} Y:{dy_deg:+.0f}"
                        elif (not fist_clutch) and CURSOR_MOVE_BY_HAND_POS and finger_zone == "CENTER_CURSOR" and (mono_now - last_cursor_hand_seen) < 0.12:
                            if math.hypot(coast_vx_px, coast_vy_px) >= 120.0:
                                coast_vx_px *= 0.72
                                coast_vy_px *= 0.72
                                hand_dx_px = coast_vx_px * dt
                                hand_dy_px = coast_vy_px * dt
                        elif (mono_now - last_cursor_hand_seen) >= 0.65:
                            coast_vx_px = 0.0
                            coast_vy_px = 0.0
                            hand_cursor_prev_x = None
                            hand_cursor_prev_y = None
                            hand_cursor_px_x = None
                            hand_cursor_px_y = None
                            hand_cursor_filter_x.reset()
                            hand_cursor_filter_y.reset()
                            if cursor_hand_label is None:
                                finger_zone = None
                                side_neutral_tip_y = None

                        # Settled-majority click state machine: one click per gesture raise, no release misfires
                        if ENABLE_TWO_HAND_FINGER_CLICKS and click_hand is not None and click_hand["pose"] in (2, 3):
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
                    if not pinch_dragging:
                        live_tilt_desc = tilt_label or "-"

                    if show_preview and not pinch_dragging:
                        lx = int(SIDE_ZONE_LEFT * w)
                        rx = int(SIDE_ZONE_RIGHT * w)
                        cv2.line(frame, (lx, 0), (lx, h), (70, 90, 120), 1)
                        cv2.line(frame, (rx, 0), (rx, h), (70, 90, 120), 1)
                        cv2.putText(frame, "VOL", (10, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (140, 200, 255), 1)
                        cv2.putText(frame, "CURSOR", (lx + 10, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (180, 180, 180), 1)
                        cv2.putText(frame, "BRIGHT", (rx + 10, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (140, 255, 200), 1)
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
            elif (not fist_clutch) and (not pinch_dragging) and (not alttab_active) and looking_at_screen and (now - last_hand_seen) <= 0.22 and CURSOR_MOVE_BY_HAND_POS and finger_zone == "CENTER_CURSOR":
                if math.hypot(coast_vx_px, coast_vy_px) >= 120.0:
                    coast_vx_px *= 0.82
                    coast_vy_px *= 0.82
                    hand_dx_px = coast_vx_px * dt
                    hand_dy_px = coast_vy_px * dt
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
                if pinch_dragging:
                    mouse_left_up()
                    pinch_dragging = False
                    last_gesture_text = "Pinch released -> LEFT UP"
                    last_gesture_until = now + 0.9
                    print(last_gesture_text)
                pinch_tap_armed = False
                pinch_hand_label = None
                pinch_start = None
                pinch_release_since = None
                pinch_anchor_x = None
                pinch_anchor_y = None
                pinch_prev_x = None
                pinch_prev_y = None
                pinch_cursor_x = None
                pinch_cursor_y = None
                pinch_filter_x.reset()
                pinch_filter_y.reset()
                mid_pinch_armed = False
                mid_pinch_hand_label = None
                mid_pinch_start = None
                mid_pinch_release_since = None
                mid_pinch_anchor_x = None
                mid_pinch_anchor_y = None
                mid_pinch_suppressed.clear()
                mid_pinch_last_open.clear()
                fist_clutch_active.clear()
                hand_history.clear()
                click_pose_samples.clear()
                click_session_locked = False
                click_absent_since = None
                cursor_candidate_label = None
                hand_pose_hist.clear()
                finger_zone = None
                side_neutral_tip_y = None
                if (now - last_hand_seen) > 0.90:
                    cursor_hand_label = None
                cursor_filter_x.reset()
                cursor_filter_y.reset()
                coast_vx_px = 0.0
                coast_vy_px = 0.0
                hand_cursor_prev_x = None
                hand_cursor_prev_y = None
                hand_cursor_filter_x.reset()
                hand_cursor_filter_y.reset()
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
            elif abs_cursor_target is not None:
                cursor_vx = 0.0
                cursor_vy = 0.0
                cursor_px_x, cursor_px_y = set_cursor_pos(abs_cursor_target[0], abs_cursor_target[1])
            else:
                c_blend = 1.0 - math.exp(-dt * 28.0)
                cursor_vx = 0.0 if target_cursor_vx == 0.0 else cursor_vx + (target_cursor_vx - cursor_vx) * c_blend
                cursor_vy = 0.0 if target_cursor_vy == 0.0 else cursor_vy + (target_cursor_vy - cursor_vy) * c_blend

                if cursor_vx == 0.0 and cursor_vy == 0.0 and hand_dx_px == 0.0 and hand_dy_px == 0.0:
                    cursor_px_x = None
                    cursor_px_y = None
                else:
                    if cursor_px_x is None or cursor_px_y is None:
                        pos = get_cursor_pos()
                        if pos is not None:
                            cursor_px_x, cursor_px_y = pos
                    if cursor_px_x is not None and cursor_px_y is not None:
                        cursor_px_x += cursor_vx * dt + hand_dx_px
                        cursor_px_y += cursor_vy * dt + hand_dy_px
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

            if state["toggle_record"]:
                state["toggle_record"] = False
                if recorder.active:
                    recorder.stop()
                else:
                    recorder.start(w, h, fps=20.0)
                emit_status("RECORDING", "ON" if recorder.active else "OFF")

            if recorder.active:
                ts_wall = f"{time.strftime('%H:%M:%S')}.{int((now % 1.0) * 1000):03d}"
                ev_text = last_gesture_text if (last_gesture_text and last_gesture_until != last_logged_until and now < last_gesture_until) else None
                if ev_text is not None:
                    last_logged_event = last_gesture_text
                    last_logged_until = last_gesture_until
                pinch_st = "DRAG" if pinch_dragging else "TAP_ARMED" if pinch_tap_armed else "MID_ARMED" if mid_pinch_armed else "IDLE"
                rec_hands = []
                if hand_has_landmarks and "detected_hands" in locals():
                    for hd in detected_hands:
                        lm_h = hd["lm"]
                        p2_h = max(math.hypot(lm_h[9].x - lm_h[0].x, lm_h[9].y - lm_h[0].y), 1e-6)
                        rec_hands.append({
                            "handed": hd["handed"],
                            "pose": hd["pose"],
                            "gesture": hd["gesture_name"],
                            "idx2": round(math.hypot(lm_h[4].x - lm_h[8].x, lm_h[4].y - lm_h[8].y) / p2_h, 2),
                            "mid2": round(math.hypot(lm_h[4].x - lm_h[12].x, lm_h[4].y - lm_h[12].y) / p2_h, 2),
                            "palm_x": round((lm_h[0].x + lm_h[9].x) * 0.5, 2),
                            "palm_y": round((lm_h[0].y + lm_h[9].y) * 0.5, 2),
                            "pinch": hd["pinching"],
                            "mid_pinch": hd["mid_pinching"],
                            "ignored": hd["near_face"],
                        })
                recorder.record(frame, ts_wall, mono_now, {
                    "f": frame_index,
                    "fps": round(fps_ema, 1),
                    "eye": live_eye_label,
                    "look": looking_at_screen,
                    "hands": rec_hands,
                    "cursor_hand": cursor_hand_label,
                    "zone": finger_zone,
                    "dx": round(hand_dx_px, 1),
                    "dy": round(hand_dy_px, 1),
                    "pinch_state": pinch_st,
                    "event": ev_text,
                })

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
        if pinch_dragging:
            mouse_left_up()
        recorder.stop()
        brightness_ctrl.stop()
        hotkey_listener.stop()
        hand_executor.shutdown(wait=False)
        face_landmarker.close()
        hand_landmarker.close()
        if "cap" in locals() and cap is not None:
            cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
