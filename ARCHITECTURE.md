# AirDesk — Complete Technical & Logic Walkthrough

This document explains every subsystem, mathematical formula, state machine, thread, Win32 API call, local recorder, and UI component in **AirDesk** ([airdesk.py](airdesk.py), [AirDeskApp.cs](AirDeskApp.cs), and [build.ps1](build.ps1)).

---

## 1. High-Level Architecture

AirDesk splits into two cooperating Windows processes:

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ AirDesk.exe (.NET WinForms GUI + System Tray Wrapper — AirDeskApp.cs)   │
│  ├─ Dark Control Center UI (Telemetry Cards, GazeGaugeBar, Buttons)     │
│  ├─ Color-coded Live Console (stdout + stderr + command input)          │
│  └─ System Tray NotifyIcon (minimize-to-tray, Startup .lnk toggle)      │
└──────────────▲──────────────────────────────────────────┬───────────────┘
               │ stdout / stderr                          │ stdin
               │ (TELEMETRY:, STATE:, logs)               │ (commands)
┌──────────────┴──────────────────────────────────────────▼───────────────┐
│ python -u airdesk.py --background --control-stdin                       │
│  ├─ LatestFrameCamera (CAP_MSMF 640x480 @ 30 FPS + low-light gamma LUT) │
│  ├─ MediaPipe Tasks: FaceLandmarker + HandLandmarker (num_hands=1, CPU) │
│  ├─ Gaze Scroll Engine (blink rollback, away gate, drift adaptation)    │
│  ├─ Hand Pose & Gesture Engine (trackpad tip cursor, fist clutch,       │
│  │  index/middle pinch clicks & drag, side zones, Alt+Tab dial, swipe)  │
│  ├─ SessionRecorder (local-only events.jsonl + session.avi in recordings)│
│  ├─ GlobalHotkeyListener (Win32 RegisterHotKey thread)                  │
│  └─ Win32 Input Injection (ctypes mouse_event, SetCursorPos, keybd_event│
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Process Setup, Capture, & Performance Scheduling (`airdesk.py`)

### 2.1 Process Priority & Threading (`main()`, `set_background_process_priority`)
- `cv2.setNumThreads(1)` prevents OpenCV from spawning extra worker threads that compete with MediaPipe's XNNPACK CPU thread pool.
- `ctypes.windll.user32.SetProcessDPIAware()` ensures `GetCursorPos` / `SetCursorPos` / `GetSystemMetrics` use true physical pixels on high-DPI Windows displays.
- `set_background_process_priority()` opens the current process via Win32 `OpenProcess` with `PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION` (configuring explicit `argtypes`/`restype` with `wintypes.HANDLE` for 64-bit safety) and calls `SetPriorityClass(..., BELOW_NORMAL_PRIORITY_CLASS)` so foreground apps remain responsive.

### 2.2 Model Auto-Download, Capture, & Low-Light Enhancement (`ensure_model`, `open_camera`, `LatestFrameCamera`)
- `ensure_model(filename, url)` checks `BASE_DIR` for `face_landmarker.task` and `hand_landmarker.task`; if missing, it downloads them via `urllib.request.urlretrieve`.
- `open_camera(0)` opens the camera with `cv2.CAP_MSMF` (falling back to `CAP_DSHOW` / default backend if needed), requests `640x480` at `30 FPS`, and sets `CAP_PROP_BUFFERSIZE = 1`.
- `LatestFrameCamera` continuously reads frames on a background daemon thread and overwrites `_latest`, so the vision loop always processes the freshest frame without capture-queue backlog.
- `enhance_low_light_bgr` builds a cached gamma LUT when frame brightness drops so MediaPipe landmarks remain stable in dim indoor lighting.

### 2.3 Concurrent Inference & Strided Polling
Running both MediaPipe models at full rate when one modality is busy wastes CPU. `main()` schedules them conditionally:
- **`run_hand`:** Runs every frame (`HAND_IDLE_POLL_STRIDE = 1`) for instant gesture wake-up, using `num_hands = 1` for CPU efficiency.
- **`run_face`:** Runs every frame unless `cursor_hold_active` (`hand_mode == "cursor"` and recent hand seen within `CURSOR_PAUSE_EYE_HOLD_SEC = 0.7s`), in which case face attention/pose is polled every `FACE_CURSOR_POLL_STRIDE = 12` frames.
- When both `run_hand` and `run_face` are `True`, `HandLandmarker.detect_for_video` is submitted to a 1-worker `ThreadPoolExecutor` (`hand_executor`) while `FaceLandmarker.detect_for_video` runs concurrently on the main thread.

### 2.4 Adaptive Frame Pacing
At the bottom of each loop iteration, `main()` sleeps only for the remaining frame budget according to activity state:
- `CURSOR_FPS = 60.0` while `finger_cursor_active` (uncapped up to webcam native frame rate for responsive cursor & pinch response).
- `ACTIVE_FPS = 24.0` while user is present (`mono_now - last_presence_time < IDLE_TIMEOUT_SEC = 3.0s`).
- `IDLE_FPS = 10.0` when the user is away from the camera.

---

## 3. Global Hotkeys, Command Queue, & IPC Telemetry

### 3.1 `GlobalHotkeyListener`
- Spawns a daemon thread that stores its Win32 thread ID (`GetCurrentThreadId()`), registers all `Ctrl+Alt+<Key>` bindings in `GLOBAL_HOTKEYS` using `RegisterHotKey(None, hk_id, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, vk)`, and blocks in `GetMessageW` (zero CPU polling).
- When a `WM_HOTKEY` message arrives, it pushes the command string into `cmd_queue` (`queue.SimpleQueue`).
- On shutdown, `stop()` posts `WM_QUIT` via `PostThreadMessageW`, causing `GetMessageW` to exit and `UnregisterHotKey` to clean up every binding.

### 3.2 `StdinCommandListener` & `handle_command(cmd, state)`
- When `--control-stdin` is passed (used by `AirDesk.exe`), `StdinCommandListener` reads lines from `sys.stdin` on a daemon thread and enqueues them into `cmd_queue`.
- `handle_command()` handles: `quit`, `toggle_preview`, `toggle_pause`, `toggle_invert`, `toggle_hand_mode`, `toggle_record`, `zero_finger`, `reset_hands`, `widen_dead_zone`, `narrow_dead_zone`, `auto_calibrate`, `calibrate_center`, `calibrate_top`, and `calibrate_bottom`.
- Preview-window key presses (`LOCAL_KEY_COMMANDS`, e.g., `Space`, `v`, `m`, `z`, `+`/`-`, `i`, `r`, `q`) enqueue the exact same command names.

### 3.3 Telemetry Protocol (`emit_status`)
- Emits immediate state-change lines (`STATE:`, `PREVIEW:`, `INVERT:`, `HANDMODE:`) and throttled (~`8 Hz`, every `0.12s`) `TELEMETRY:` lines containing pipe-delimited `key=value` fields:
  `state`, `eye`, `delta`, `up_dz`, `down_dz`, `pitch`, `yaw`, `scroll_v`, `fps`, `hand_mode`, `cursor_hand`, `tilt`, `hands`, `alttab`, `gesture`, `invert`, `preview`, `paused`.

---

## 4. Eye Gaze Vertical Scrolling Subsystem

### 4.1 Eye-Corner-Anchored Gaze Projection (`eye_gaze_metrics`)
For both eyes (`EYE_LANDMARKS`: right `(33, 133, 159, 145, 468)` and left `(263, 362, 386, 374, 473)`):
1. Outer and inner eye corners define an anchor vector $(\Delta x, \Delta y) = (b_x - a_x, b_y - a_y)$ ordered left-to-right, with eye width $W = \sqrt{\Delta x^2 + \Delta y^2}$.
2. Projecting iris center $(i_x, i_y)$ onto the eye's local coordinate frame normalizes out camera distance and head roll:
   - **Vertical offset:** `v_offset = ((ix - ax) * (-dy) + (iy - ay) * dx) / eye_width_sq` (positive downward, negative upward).
   - **Horizontal ratio:** `h_ratio = ((ix - ax) * dx + (iy - ay) * dy) / eye_width_sq` (`0.0` at left corner, `1.0` at right corner).
   - **Openness:** `openness = abs(lower_lid.y - upper_lid.y) * height / eye_width`.

### 4.2 Blink Detection, Rollback, & Suppression
Eyelids pull the detected iris landmark downward right before closing, which would otherwise trigger false downward scrolls on every blink:
1. A running baseline `open_eye_baseline` is updated via slow EMA (`0.05 * min_open + 0.95 * baseline`) while eyes are steadily open.
2. `blink_thresh = max(0.11, open_eye_baseline * 0.62)`.
3. A sudden drop `prev_openness - min_open > BLINK_DROP_DELTA (0.030)` or `min_open < blink_thresh` marks `eyes_open = False`.
4. At blink onset (`not was_blinking`), `state["smoothed_ratio"]` is **rolled back** to `pre_blink_ratios[0]` (saved up to 4 frames earlier), `scroll_velocity` and `scroll_accum` are zeroed, and `blink_suppress_until` blocks gaze updates for `BLINK_SUPPRESS_SEC = 0.25s` after eyes reopen.

### 4.3 Head Pose & Attention Gating (`head_pose_angles`, `is_looking_at_screen`)
- `head_pose_angles(matrix)` extracts `yaw_deg = atan2(r02, r22)` and `pitch_deg = atan2(-r12, hypot(r02, r22))` from MediaPipe's 4×4 `facial_transformation_matrixes[0]`.
- `is_looking_at_screen()` returns `(False, reason)` when:
  - `eyes_closed_dur > EYES_CLOSED_AWAY_SEC (0.40s)` → `"eyes closed"`
  - `abs(yaw_deg) > MAX_HEAD_YAW_DEG (22°)` → `"head turned"`
  - `abs(pitch_deg - neutral_pitch) > MAX_REL_PITCH_DEG (20°)` (or outside `[-28°, +30°]` uncalibrated) → `"head tilted"`
  - `avg_h_ratio` outside `[0.25, 0.75]` → `"gaze off-side"`

### 4.4 Smoothing, Calibration, Drift Adaptation, & Scroll Mapping
- **Adaptive EMA smoothing:** `adaptive_alpha = min(0.45, 0.12 + abs(v_ratio - prev_smoothed) * 6.0)` keeps stationary gaze steady while reacting rapidly to deliberate top/bottom glances.
- **Startup Auto-Calibration:** Collects `AUTO_CALIB_SAMPLES = 20` steady frontal samples (`|yaw| <= 15°`, `0.33 <= h_ratio <= 0.67`, spread `<= 0.015`), picks the median as `neutral_ratio` / `neutral_pitch`, and saves `calibration.json`.
- **Asymmetric Deadzones & Non-Linear Velocity:**
  - `DEFAULT_UP_DEAD_ZONE = 0.0045`, `DEFAULT_DOWN_DEAD_ZONE = 0.014` (`UP_DEAD_ZONE_FRACTION = 0.42`, `DOWN_DEAD_ZONE_FRACTION = 0.70`).
  - Outside the deadzone, `progress = min((|delta| - dz) / span, 1.0)` maps to `target_velocity = direction * MAX_SCROLL_PER_SEC (2200.0) * (progress ** 1.5)`.
  - Inside the inner band in `auto_mode`, `neutral_ratio` and `neutral_pitch` slowly adapt (`DRIFT_ADAPT_RATE = 0.05`) to gradual posture shifts.
- **Velocity Blending & Wheel Accumulator:** `scroll_velocity` blends toward `target_velocity` (attack rate `8.0`, release rate `14.0`). Fractional `scroll_velocity * dt` accumulates in `scroll_accum` and emits Win32 wheel events via `send_scroll(step)` whenever `abs(step) >= MIN_WHEEL_STEP (6)`.

---

## 5. Hand Gesture & Cursor Subsystem

### 5.1 3D vs 2D Landmarks & Posture Guards
- Each detected hand uses `hand_world_landmarks` (`lm_3d`, metric 3D coords in meters) for pose angles and extension ratios, and normalized 2D `hand_landmarks` (`lm`) for screen-space face overlap, pinch ratios, and preview drawing.
- **Face/Head Exclusion (`is_hand_near_face_or_head`):** Ignores hands near the scalp/forehead or resting on the chin/cheek/face at face depth (`FACE_IGNORE`).
- **Low Desk Guard (`RESTING_HAND_MIN_PALM_Y = 0.78`):** Ignores hands resting in the bottom 22% of the frame (`REST_IGNORE`) unless actively dragging.
- **Clasped Hands Guard (`CLASP_IGNORE`):** When `len(detected_hands) >= 2` and palm centers are within `1.65 * max(palm_2d)`, both hands are suppressed.

### 5.2 Disjoint Hand Pose Classification & Closed-Fist Clutch
All extension checks use 3D joint cosines (`vector_cos(mcp, pip, dip)` and `vector_cos(pip, dip, tip)`) and knuckle-to-tip reach normalized by `palm_len = landmark_dist(0, 9)`:
- **`is_open_palm(hand_lm, lm_2d)` (5-finger Alt+Tab entry):** Requires thumb spread, 2D fingertip-to-wrist/palm-center spread (`lm_2d`), and all four fingers `I, M, R, P` straight (`min_mid=0.62, min_out=0.65, min_reach=0.60`).
- **`get_cursor_pose(hand_lm)` (1/2/3-finger mutual exclusion, front & back):**
  - `i_up`: Index (`5..8`) with angle-tolerant `min_mid=0.0, min_out=0.25, min_reach=0.32` so pointing at oblique or foreshortened angles toward the camera stays recognized.
  - `m_up`: Middle (`9..12`, `min_mid=0.22, min_out=0.46, min_reach=0.44`).
  - `p_up`: Pinky (`17..20`, `min_mid=0.65, min_out=0.68, min_reach=0.52`). If `i_up and m_up and p_up and is_open_palm(hand_lm)`, returns `(0, [])`.
  - `r_up`: Ring (`13..16`, `min_mid=0.20, min_out=0.42, min_reach=0.46`, `ring_reach / mid_reach >= 0.64`, `ring_wrist / mid_wrist >= 0.70`, `segment_dir_cos >= 0.72`).
- **`is_closed_fist(hand_lm, was_fist)` (`FIST_CLUTCH`):**
  - Enter (`was_fist=False`): all four fingers curled with `tip_wrist <= 1.32` and `tip_mcp <= 0.65`.
  - Hold (`was_fist=True`): hysteresis `tip_wrist <= 1.45` and `tip_mcp <= 0.76`, sticky until the index finger clearly extends (`i_reach_3d > 0.65` with `i_up_flag`) or `open_palm` triggers.
  - While `fist_clutch` is active: freezes cursor (`freeze_cursor = True`), clears velocity coasting and `hand_cursor_prev_x/y`, disables pinches, and keeps `cursor_hand_label` locked (`last_cursor_hand_seen = mono_now`) so repositioning the hand inside the camera frame is seamless.

### 5.3 Trackpad-Style Index-Tip Cursor (`CURSOR_MOVE_BY_HAND_POS = True`)
- **Cursor Role Locking:** Requires holding `pose == 1` for `CURSOR_LOCK_HOLD_SEC = 0.12s` before locking `cursor_hand_label`. Unlocks after `CURSOR_UNLOCK_SEC = 1.2s` idle (kept alive during `FIST_CLUTCH`).
- **Tip-First Tracking (`raw_hx, raw_hy`):** Tracks `0.25 * palm_center + 0.75 * index_tip (8)` filtered through dual `OneEuroFilter` instances (`hand_cursor_filter_x/y`).
- **Speed-Adaptive Gain:** Maps normalized hand speed (`speed_n / HAND_TRACKPAD_SPEED_REF (0.95)`) to gain between `HAND_TRACKPAD_MIN_GAIN = 1.85` (precision aiming) and `HAND_TRACKPAD_MAX_GAIN = 5.20` (full-screen sweeps).
- **3D `closing_pinch` & Anchor Resets:** Freezes cursor motion right before an index pinch only when both `idx_close <= 0.28` and 3D `idx_3d_close <= 0.65` (preventing foreshortened pointing from freezing the cursor). Resets `hand_cursor_prev_x/y` whenever `not looking_at_screen`, `fist_clutch`, or any pinch state is active to prevent single-frame cursor jumps.
- *(Legacy 180° finger-tilt joystick mode remains available when `CURSOR_MOVE_BY_HAND_POS = False`.)*

### 5.4 Pinch Clicking & Pinch-and-Drag (`is_hand_pinching`, `is_middle_pinching`)
- **Index Pinch (`Thumb 4 + Index 8`):**
  - `PINCH_ENTER_RATIO = 0.24` (adaptive up to `0.25`), `PINCH_EXIT_RATIO = 0.32`, `PINCH_HOLD_SEC = 0.05s`, rotation-invariant 3D checks (`pinch_3d <= 0.72`, `i_reach >= 0.58`, `i_mid >= 0.50`, middle/ring/pinky not extended).
  - Releasing before `PINCH_DRAG_HOLD_SEC = 0.42s` (and palm translation `< PINCH_DRAG_MOVE_DIST = 0.055`) fires **`Index Pinch -> LEFT CLICK`**.
  - Holding `>= 0.42s` (or `>= 0.18s` with palm translation `>= 0.055`) enters **`DRAG`** (`mouse_left_down()`), moving the cursor via `OneEuroFilter` + `PINCH_DRAG_GAIN = 2.4` until released (`LEFT UP`).
- **Middle Pinch (`Thumb 4 + Middle 12`):**
  - `PINCH_MID_ENTER_RATIO = 0.20` (adaptive up to `0.22`), `PINCH_MID_EXIT_RATIO = 0.30`, `MID_PINCH_HOLD_SEC = 0.08s`.
  - Requires extended index (`idx_2d >= 0.63`, `is_finger_extended` on index) and `mid_3d <= 0.65`, `m_reach >= 0.28`, `m_mid >= 0.05`.
  - **Cursor-Pose Cancellation (`mid_pinch_suppressed`):** If the palm moves `>= 0.045` while starting/armed or `MID_ARMED` is held `> 0.65s`, it cancels without clicking and suppresses `mid_pinch` until `mid_2d_ratio >= 0.36`, preventing 1-finger cursor poses where thumb rests on middle finger from freezing the cursor or firing phantom right clicks.

### 5.5 Side-Zone Volume/Brightness, `Alt+Tab` Dial, & Swipe Mode
- **Side Zones:** Locking `pose == 1` with `palm_cx < SIDE_ZONE_LEFT (0.18)` enters `LEFT_VOLUME`; `palm_cx > SIDE_ZONE_RIGHT (0.82)` enters `RIGHT_BRIGHTNESS`. Vertical fingertip/tilt displacement steps system Volume (`vol_up`/`vol_down`) or WMI/Monitor `BRIGHTNESS_STEP (2%)`.
- **5-Finger Open-Palm `Alt+Tab` Dial:** Holding `is_open_palm` for `ALTTAB_OPEN_HOLD_SEC = 0.38s` holds `Alt`, taps `Tab`, steps `Left`/`Right` every `ALTTAB_STEP_DEG = 15°` beyond `ALTTAB_DEAD_DEG = 14°` (`4°` hysteresis), and releases `Alt` after `ALTTAB_RELEASE_SEC = 0.28s` (`0.45s` cooldown).
- **Swipe Mode (`hand_mode == "swipe"`):** `detect_swipe(history)` tracks `(now, palm_x, palm_y, fingers)` over `SWIPE_WINDOW_SEC = 0.55s` and fires `Alt+Tab`, `Alt+Shift+Tab`, or `Win+Ctrl+Right/Left`.

---

## 6. Local Action & Video Logging (`SessionRecorder`)

- `SessionRecorder` (`AUTO_RECORD_SESSION = True`, toggled by `toggle_record` / `r`) runs a dedicated daemon thread reading from a non-blocking `queue.SimpleQueue` so disk encoding never stalls the vision loop.
- Every session writes strictly to local disk under `recordings/session_YYYYMMDD_HHMMSS/`:
  1. **`events.jsonl`:** One JSON object per frame containing `f`, `fps`, `eye`, `look`, `hands` (`handed`, `pose`, `gesture`, `idx2`, `mid2`, `palm_x`, `palm_y`, `pinch`, `mid_pinch`, `ignored`), `cursor_hand`, `zone`, `dx`, `dy`, `pinch_state`, `event` (keyed by `last_gesture_until != last_logged_until` so consecutive identical events are never dropped), `ts`, and `t`.
  2. **`session.avi`:** MJPG video (`cv2.VideoWriter`) with `REC <ts> f=<frame>` and live HUD overlays.
- **Local-Only Privacy:** No logs, telemetry, landmarks, or videos are ever uploaded to the cloud or transmitted over any network.

---

## 7. Win32 Input Injection (`ctypes.windll.user32`)

- `send_scroll(delta)` → `mouse_event(MOUSEEVENTF_WHEEL, 0, 0, c_long(delta), 0)`
- `get_cursor_pos()` / `set_cursor_pos(x, y)` / `move_cursor_relative(dx, dy)` → `GetCursorPos` / `SetCursorPos` / `mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)` across multi-monitor virtual screen (`SM_XVIRTUALSCREEN`..`SM_CYVIRTUALSCREEN`)
- `send_mouse_click(button)` / `mouse_left_down()` / `mouse_left_up()` → `MOUSEEVENTF_LEFTDOWN/UP` or `MOUSEEVENTF_RIGHTDOWN/UP`
- `key_down(key)` / `key_up(key)` / `tap_key(key)` / `send_hotkey(*keys)` → `MapVirtualKeyW` + `keybd_event`, setting `KEYEVENTF_EXTENDEDKEY (0x0001)` for `VK_LWIN (0x5B)`, `VK_LEFT (0x25)`, and `VK_RIGHT (0x27)`.

---

## 8. Desktop Control Center GUI & Tray App (`AirDeskApp.cs`, `build.ps1`)

- **Build (`build.ps1`):** Finds `.NET Framework 4.x` `csc.exe` and compiles `AirDeskApp.cs` with `/target:winexe /optimize+` referencing `System.Windows.Forms.dll` and `System.Drawing.dll` into `AirDesk.exe`.
- **Single Instance & DPI (`Program.Main`):** Calls `SetProcessDPIAware()` and acquires `Mutex("Local\\AirDeskTrayAppMutex")`.
- **Custom Control (`GazeGaugeBar`):** Double-buffered WinForms `Control` painting the signed gaze delta marker relative to the asymmetric `[up_dead, down_dead]` neutral band.
- **Portable Discovery (`ResolveScriptPath`, `ResolvePythonExe`):** Walks up to 3 directory levels from `BaseDirectory` and `CurrentDirectory` for `airdesk.py`, then resolves Python via `AIRDESK_PYTHON`, `.venv\Scripts\python.exe`, `venv\Scripts\python.exe`, `PATH` (skipping empty store stubs), or `WindowsApps\PythonSoftwareFoundation.Python.3.*`.
- **Dashboard & Console (`MainForm`):**
  - 4-row `TableLayoutPanel`: Header bar (State badge, FPS badge, quick buttons) → 3-column live telemetry & gesture guide cards → 2-row control/calibration button strip → color-coded `RichTextBox` console (capped at `1500` lines by trimming the oldest `250` lines) + command input bar.
  - `HandleEngineLine()` routes `TELEMETRY:` into `ApplyTelemetry()` (without spamming the console unless `Show raw telemetry` is checked), updates `STATE:` / `PREVIEW:` / `INVERT:` / `HANDMODE:` UI states, and colorizes `stdout`/`stderr` lines.
- **System Tray & Windows Startup:**
  - `OnFormClosing` intercepts user close (`X`) to hide into the system tray (`NotifyIcon` with dynamically drawn green/amber/gray eye `Icon`s); `Exit App` cleanly sends `quit` to `airdesk.py`, waits up to `2s`, and exits.
  - `OnToggleStartup` creates or deletes `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AirDesk.lnk` via `WScript.Shell` COM reflection.
