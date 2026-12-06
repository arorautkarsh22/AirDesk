# AirDesk — Hands-Free Eye Gaze & Gesture Controller

A lightweight, low-latency Windows desktop utility for **eye-gaze vertical scrolling**, **trackpad-style index-finger cursor control**, **pinch left/right clicking & drag**, a **closed-fist clutch** for hand repositioning, **side-zone Volume/Brightness control**, and an **open-palm `Alt+Tab` dial** — bundled with a native dark-mode **WinForms Control Center GUI + live Console & System Tray wrapper** (`AirDesk.exe`).

All computer-vision inference runs **100% locally** on your CPU using MediaPipe Tasks (`FaceLandmarker` & `HandLandmarker`) and OpenCV, with direct Win32 `ctypes` mouse/keyboard injection and global hotkeys.

---

## Table of Contents

1. [Features](#features)
2. [Gesture & Control Reference](#gesture--control-reference)
3. [Project Architecture](#project-architecture)
4. [Local Action & Video Logging](#local-action--video-logging)
5. [Hardware Requirements](#hardware-requirements)
6. [Software Requirements](#software-requirements)
7. [Installation Process](#installation-process)
8. [Usage](#usage)
9. [Hardware Performance](#hardware-performance)
10. [Software Performance](#software-performance)
11. [Calibration & Troubleshooting](#calibration--troubleshooting)
12. [Privacy & Security](#privacy--security)

---

## Features

- **Eye-Corner-Anchored Vertical Gaze Scrolling**
  - Measures vertical iris displacement anchored to eye corners (resistant to minor head movement and posture changes).
  - Automatic startup calibration (`AUTO_CALIB_SAMPLES = 20`) with gentle posture-drift adaptation while reading inside the neutral band.
  - **Blink rollback & suppression:** Fast eyelid drops roll back smoothed gaze to pre-blink samples (`BLINK_SUPPRESS_SEC = 0.25s`) so blinking never causes accidental scroll jumps.
  - **Away detection:** Automatically pauses scrolling and cursor control when head yaw (`> ±22°`), head pitch (`> ±20°` from baseline), horizontal iris ratio, closed eyes (`> 0.40s`), or missing face indicate you are away from the screen.
- **Trackpad-Style Index-Finger Cursor (Angle-Tolerant, `OneEuroFilter` Smoothed)**
  - Point 1 index finger to move the cursor like a trackpad (`0.25 * palm + 0.75 * index tip`) with **speed-adaptive gain** (`1.85×` slow precision to `5.20×` fast sweeps) so you can reach the entire screen inside a compact camera frame.
  - Works across hand-to-camera angles (including angled or foreshortened pointing toward the camera) with brief velocity coasting and automatic anchor reset if gaze/face drops.
  - *(Optional fallback: set `CURSOR_MOVE_BY_HAND_POS = False` in `airdesk.py` for 180° finger-tilt joystick mode.)*
- **Closed-Fist Clutch (`FIST_CLUTCH`)**
  - Close your hand into a fist (`I`, `M`, `R`, `P` curled) to freeze the cursor and safely reposition your hand inside the camera frame without moving the cursor or triggering clicks/pinches.
- **Pinch Clicking & Pinch-and-Drag**
  - **Index Pinch (`Thumb + Index`) → Left Click / Drag:** Quick pinch-and-release (`< 0.42s`) performs a **Left Click**; holding (`>= 0.42s`) or translating your palm (`>= 0.055` normalized units) enters **Pinch-and-Drag** (`LEFT DOWN` until release).
  - **Middle Pinch (`Thumb + Middle`) → Right Click:** Deliberate middle-finger pinch (`0.08s–0.65s` with a steady palm) triggers a **Right Click**, with palm-motion/hold cancellation so resting cursor poses don't false-trigger.
- **Side-Zone Volume & Brightness Controls**
  - Move your 1-finger cursor hand into the left edge (`palm_x < 0.18`) to step **System Volume** up/down, or the right edge (`palm_x > 0.82`) to step **Screen Brightness** up/down.
- **5-Finger Open-Palm `Alt+Tab` Dial**
  - Hold a spread 5-finger open palm (`I + M + R + P + Thumb`) for `0.38s` to hold `Alt` and open Windows `Alt+Tab`.
  - Rotate palm clockwise/counter-clockwise (`±14°` deadzone, `15°` per window step, `4°` hysteresis) to pick a window; close your hand or lower it for `0.28s` to release `Alt` and switch.
- **Unintentional Posture Guards (`FACE_IGNORE`, `REST_IGNORE`, `CLASP_IGNORE`)**
  - Ignores hands resting low on the desk (`palm_y >= 0.78`), clasped hands, or hands touching the chin/cheek/head so natural posture habits do not trigger false clicks, cursor jumps, or `Alt+Tab`.
- **Local Action & Video Recording (`SessionRecorder`)**
  - Logs every detected frame, hand state, cursor delta, and triggered action to a local JSON Lines file (`events.jsonl`) alongside an annotated preview video (`session.avi`) inside `recordings/session_<timestamp>/`. **All recordings stay 100% local and are never uploaded to the cloud.**
- **Desktop Control Center GUI (`AirDeskApp.cs` → `AirDesk.exe`)**
  - Real-time Eye Scroll telemetry & signed gaze gauge, Hand Gesture lock status, `Alt+Tab` dial readout, FPS counter, calibration buttons, and Startup toggle.
  - Embedded color-coded **Engine Console (`stdout + stderr`)** with command input, log copy/clear, and raw telemetry toggle.
  - Minimizes cleanly to the **Windows System Tray** (`NotifyIcon`) when closed.

---

## Gesture & Control Reference

### Hand Gestures (Cursor Mode — Default)

| Gesture | Action | Notes |
| --- | --- | --- |
| **Eye Gaze Up / Down** | Smooth vertical scroll | Asymmetric deadzones (`-0.0045` up / `+0.014` down); paused when hand is active |
| **1 Finger (`Index`) in Center Zone** | Move mouse cursor | Locks cursor role (`0.12s` hold); tracks fingertip (`0.25*palm + 0.75*tip`) at any angle |
| **Closed Fist (`FIST_CLUTCH`)** | Freeze cursor (clutch) | Reposition your hand inside the frame without moving the cursor or clicking |
| **Index Pinch (`Thumb + Index`) Tap** | **Left Click** | Quick pinch & release (`< 0.42s`) |
| **Index Pinch Hold / Move** | **Left Click & Drag** | Hold `>= 0.42s` (or move palm `>= 0.055`) to hold `LEFT DOWN` until released |
| **Middle Pinch (`Thumb + Middle`)** | **Right Click** | Hold `0.08s–0.65s` with steady palm & extended index, then release |
| **1 Finger in Left / Right Zone** | **Volume / Brightness** | Left (`palm_x < 0.18`) = Volume; Right (`palm_x > 0.82`) = Brightness |
| **5-Finger Open Palm + Rotate** | **Alt+Tab Window Switcher** | Hold `0.38s` to open, rotate left/right to step, close/drop `0.28s` to switch |
| **Low Desk / Face / Clasped Hands** | Ignored (`REST` / `FACE` / `CLASP_IGNORE`) | Prevents resting posture from triggering clicks, cursor jumps, or `Alt+Tab` |

### Swipe Mode (`Ctrl+Alt+M` or GUI `Hand Mode` button)

| Gesture | Action |
| --- | --- |
| **2-Finger Swipe Right / Left** | `Alt+Tab` / `Alt+Shift+Tab` |
| **3-Finger Swipe Right / Left** | Switch Virtual Desktop (`Win+Ctrl+Right` / `Win+Ctrl+Left`) |

### Global Hotkeys (Work From Any App)

| Shortcut | Command | Shortcut | Command |
| --- | --- | --- | --- |
| `Ctrl+Alt+P` | Pause / Resume eye scrolling | `Ctrl+Alt+C` | Calibrate neutral center gaze |
| `Ctrl+Alt+V` | Show / Hide OpenCV camera preview | `Ctrl+Alt+T` | Calibrate top screen gaze |
| `Ctrl+Alt+M` | Toggle Hand Mode (`Cursor` / `Swipe`) | `Ctrl+Alt+B` | Calibrate bottom screen gaze |
| `Ctrl+Alt+A` | Restart auto-calibration | `Ctrl+Alt+Z` | Re-zero 180° finger resting angle |
| `Ctrl+Alt+Q` | Quit engine cleanly | `r` *(preview)* | Start / Stop session recording |

---

## Project Architecture

```text
Auto-Scroller/
├── airdesk.py         # Core CV engine (MediaPipe Tasks, OpenCV capture, filters, SessionRecorder, Win32 input)
├── AirDeskApp.cs      # .NET WinForms Control Center GUI, System Tray icon, & Live Console
├── build.ps1          # Compiles AirDeskApp.cs -> AirDesk.exe via .NET Framework csc.exe
├── requirements.txt   # Python dependencies (opencv-python, mediapipe, numpy)
├── ARCHITECTURE.md    # Detailed technical & mathematical walkthrough of every subsystem
├── recordings/        # Local-only session logs (events.jsonl + session.avi), git-ignored
└── .gitignore         # Excludes built binaries, venvs, local calibration.json, recordings/, and .task models
```

**Communication Bridge (`--background --control-stdin`):**
`AirDesk.exe` launches `python -u airdesk.py --background --control-stdin` with redirected `stdin/stdout/stderr`:
- `AirDeskApp.cs` sends line-delimited commands (`toggle_pause`, `toggle_preview`, `toggle_hand_mode`, `toggle_invert`, `toggle_record`, `auto_calibrate`, `calibrate_center`, `calibrate_top`, `calibrate_bottom`, `zero_finger`, `reset_hands`, `widen_dead_zone`, `narrow_dead_zone`, `quit`).
- `airdesk.py` emits throttled (`~8 Hz`) structured `TELEMETRY:` updates for the live dashboard alongside human-readable events rendered in the GUI console.

---

## Local Action & Video Logging

AirDesk includes a non-blocking background `SessionRecorder` (`AUTO_RECORD_SESSION = True`, toggleable in preview via `r` or `toggle_record`):
- Each session creates a timestamped local directory under `recordings/session_YYYYMMDD_HHMMSS/` containing:
  - **`events.jsonl`:** Per-frame JSON Lines log of timestamp (`ts`, `t`), frame index (`f`), `fps`, eye state (`eye`, `look`), detected hands (`handed`, `pose`, `gesture`, `idx2`, `mid2`, `palm_x`, `palm_y`, `pinch`, `mid_pinch`, `ignored`), `cursor_hand`, `zone`, cursor movement (`dx`, `dy`), `pinch_state`, and triggered `event` actions.
  - **`session.avi`:** Annotated MJPG video recording (`REC` timestamp + frame counter + live overlays) synchronized with `events.jsonl` for local debugging and verification.
- **100% Local Storage:** Both the JSONL action logs and AVI video recordings are written strictly to your local disk (`recordings/`) and are **never uploaded to any cloud service or external server**. You can disable automatic recording by setting `AUTO_RECORD_SESSION = False` in `airdesk.py`, or delete `recordings/` at any time.

---

## Hardware Requirements

| Component | Minimum | Recommended |
| --- | --- | --- |
| **OS** | Windows 10 (64-bit) | Windows 10 / 11 (64-bit) with `.NET Framework 4.x` (built into Windows) |
| **CPU** | 4-core x86-64 CPU with AVX2 (e.g., Intel 8th Gen / Ryzen 3000+) | 4C/8T+ modern CPU (e.g., Intel 11th Gen Core i5 / AMD Ryzen 5+) |
| **RAM** | 4 GB system RAM (~600 MB free for vision runtime + GUI) | 8 GB+ system RAM |
| **Webcam** | Integrated or USB webcam supporting `640x480` @ `15–30 FPS` | `720p+` webcam capable of `30 FPS` (`CAP_MSMF` low-latency capture) |
| **Lighting** | Even indoor front lighting avoiding strong backlight | Soft front illumination (automatic gamma LUT boosts low-light frames) |
| **Storage** | ~250 MB free (Python packages + ~11.5 MB MediaPipe `.task` models) | ~500 MB+ free (more if keeping local `recordings/` videos) |

> **GPU Note:** No dedicated GPU is required. MediaPipe LiteRT executes on CPU via the optimized **XNNPACK** delegate (`num_hands = 1`).

---

## Software Requirements

- **Python:** Python `3.10` – `3.12` (tested on **Python `3.12.10`** 64-bit on Windows)
- **Python Libraries** (listed in [`requirements.txt`](requirements.txt)):
  - `opencv-python >= 4.10.0` (tested with `4.12.0.88`)
  - `mediapipe >= 0.10.14` (tested with `1.2.3`)
  - `numpy >= 1.26.0` (tested with `2.5.5`)
- **.NET Framework 4.x (`csc.exe`):** Pre-installed on Windows (`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`) — no Visual Studio installation required to build `AirDesk.exe`.

---

## Installation Process

### 1. Clone the Repository

```powershell
git clone https://github.com/arorautkarsh22/AirDesk.git
cd AirDesk
```

### 2. Create a Python Virtual Environment & Install Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

*(Note: `AirDesk.exe` automatically checks `AIRDESK_PYTHON`, then `.venv\Scripts\python.exe` / `venv\Scripts\python.exe`, and finally your system `PATH`.)*

### 3. Build the Desktop GUI Application (`AirDesk.exe`)

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

This compiles `AirDeskApp.cs` into `AirDesk.exe` using the built-in Windows `.NET Framework 4.x` C# compiler (`csc.exe`).

### 4. First Launch (Automatic Model Download)

Run `.\AirDesk.exe` (or `python airdesk.py` directly).
On first startup, `ensure_model()` automatically downloads the official MediaPipe float16 task bundles (~`11.5 MB` total) into the project folder if missing:
- `face_landmarker.task` (~`3.76 MB`)
- `hand_landmarker.task` (~`7.82 MB`)

---

## Usage

### Option A: Desktop Control Center + System Tray (Recommended)

Launch `AirDesk.exe`:
- Opens the **AirDesk Control Center** showing live gaze telemetry, detected hand poses (`CURSOR`, `FIST_CLUTCH`, `PINCH_DRAG`, `MID_PINCH`, `PALM`, `FACE_IGNORE`, `REST_IGNORE`), calibration buttons, and the embedded **Engine Console**.
- Click **`Camera Preview`** (or press `Ctrl+Alt+V`) at any time to view live landmarks, eye gauge, side zones, and finger skeleton overlays.
- Clicking the window **`X`** minimizes to the system tray; double-click the tray icon to bring the dashboard back, or click **`Exit App`** to stop cleanly.

### Option B: Direct Python CLI

```powershell
# Interactive mode with OpenCV camera preview window
python airdesk.py

# Headless background mode controlled via global hotkeys
python airdesk.py --background
```

---

## Hardware Performance

Measured directly on the reference test machine:
- **Test System:** `11th Gen Intel(R) Core(TM) i5-1155G7 @ 2.50GHz` (`4 Cores / 8 Threads`), `15.7 GB RAM`, Windows 11 Pro (`10.0.26300`), USB webcam (`640x480` `CAP_MSMF`).

| Metric | Measured Result | Notes |
| --- | --- | --- |
| **Python Engine RAM (`python.exe`)** | **~471.9 MB** Working Set | Includes OpenCV, LiteRT/XNNPACK CPU runtime (`num_hands = 1`), `SessionRecorder`, and both loaded models |
| **GUI Wrapper RAM (`AirDesk.exe`)** | **~55.8 MB** Working Set | Lightweight WinForms process with live `RichTextBox` console (capped at 1,500 lines) |
| **CPU Utilization (`python.exe`)** | **~11.2%** total system CPU | Measured across 8 logical CPUs during active/idle polling (`HAND_IDLE_POLL_STRIDE = 1`, `IDLE_FPS = 10.0`) with `SessionRecorder` enabled |
| **OS Scheduling Priority** | `BELOW_NORMAL_PRIORITY_CLASS` | Applied via Win32 `OpenProcess` / `SetPriorityClass` so foreground apps never stutter |

---

## Software Performance

### Vision Pipeline & Adaptive Runtime Design

- **Non-Blocking Latest-Frame Capture (`LatestFrameCamera`):** Continuously drains camera frames on a daemon thread using `cv2.CAP_MSMF` (`640x480 @ 30 FPS`, `CAP_PROP_BUFFERSIZE = 1`) so inference always processes the newest frame with zero queue lag.
- **CPU-Optimized Inference:** Runs `HandLandmarker` with `num_hands = 1` concurrently via a 1-worker `ThreadPoolExecutor` alongside `FaceLandmarker` (throttled to `FACE_CURSOR_POLL_STRIDE = 12` during active cursor control), with `cv2.setNumThreads(1)` to avoid thread oversubscription.
- **Three-Tier Frame Pacing:**
  - **Cursor / Gesture Active:** up to `60 FPS` (`CURSOR_FPS = 60.0`) for responsive trackpad cursor & pinch response.
  - **Active Eye Reading:** `24 FPS` (`ACTIVE_FPS = 24.0`).
  - **Away / Idle:** drops to `10 FPS` (`IDLE_FPS = 10.0`) after `3.0s` without face or hand presence.
- **Signal Smoothing & Input Overhead:** Uses dual `OneEuroFilter` instances on trackpad hand/tip coordinates and pinch drag motion, plus zero-overhead Win32 `ctypes.windll.user32.mouse_event` / `SetCursorPos` / `keybd_event` calls.

---

## Calibration & Troubleshooting

- **Eye scrolling feels too sensitive or triggers too slowly:**
  Click **`Auto-Calibrate`** (`Ctrl+Alt+A`) while looking naturally at the center of your monitor for ~`1s`, or manually set **`Calibrate Top`** (`Ctrl+Alt+T`) / **`Calibrate Bottom`** (`Ctrl+Alt+B`) and fine-tune with **`Deadzone +` / `Deadzone -`**. Settings persist locally to `calibration.json`.
- **Running out of camera room while moving the cursor:**
  Close your hand into a **fist (`FIST_CLUTCH`)** to freeze the cursor, move your hand back to the center of the camera frame, and open your index finger again to continue moving.
- **Want to verify why a gesture did or didn't fire:**
  Inspect the latest session folder in `recordings/session_<timestamp>/` (`events.jsonl` + `session.avi`), or toggle **`Camera Preview`** (`Ctrl+Alt+V`) to see live landmarks and states (`CURSOR`, `FIST_CLUTCH`, `PINCH_DRAG`, `MID_PINCH`, `PALM`, `IDLE`, `FACE_IGNORE`, `REST_IGNORE`).

---

## Privacy & Security

- All webcam frames and computer-vision models run **100% locally** on your machine.
- Session logs (`events.jsonl` in JSON Lines format) and annotated preview recordings (`session.avi`) are stored **exclusively on your local disk** inside `recordings/` — **no video, images, telemetry, or biometric landmarks are ever uploaded to the cloud or sent over the network**.
- The only network access occurs once on first launch if `face_landmarker.task` or `hand_landmarker.task` need to be downloaded from Google's MediaPipe model storage.
