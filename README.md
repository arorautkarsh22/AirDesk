# AutoScroller — Hands-Free Eye Gaze & Gesture Controller

A lightweight, low-latency Windows desktop utility for **eye-gaze vertical scrolling**, **180-degree index-finger joystick cursor control**, **two-hand left/right clicking**, and an **open-palm `Alt+Tab` dial** — bundled with a native dark-mode **WinForms Control Center GUI + live Console & System Tray wrapper** (`AutoScroller.exe`).

All computer-vision inference runs **100% locally** on your webcam feed using MediaPipe Tasks (`FaceLandmarker` & `HandLandmarker`) and OpenCV, with direct Win32 `ctypes` mouse/keyboard injection and global hotkeys.

---

## Table of Contents

1. [Features](#features)
2. [Gesture & Control Reference](#gesture--control-reference)
3. [Project Architecture](#project-architecture)
4. [Hardware Requirements](#hardware-requirements)
5. [Software Requirements](#software-requirements)
6. [Installation Process](#installation-process)
7. [Usage](#usage)
8. [Hardware Performance](#hardware-performance)
9. [Software Performance](#software-performance)
10. [Calibration & Troubleshooting](#calibration--troubleshooting)
11. [Privacy & Security](#privacy--security)

---

## Features

- **Eye-Corner-Anchored Vertical Gaze Scrolling**
  - Measures vertical iris displacement anchored to eye corners (resistant to minor head movement and posture changes).
  - Automatic startup calibration (`AUTO_CALIB_SAMPLES = 20`) with gentle posture-drift adaptation while reading inside the neutral band.
  - **Blink rollback & suppression:** Fast eyelid drops roll back smoothed gaze to pre-blink samples (`BLINK_SUPPRESS_SEC = 0.25s`) so blinking never causes accidental scroll jumps.
  - **Away detection:** Automatically pauses scrolling and cursor control when head yaw (`> ±22°`), head pitch (`> ±20°` from baseline), horizontal iris ratio, closed eyes (`> 0.40s`), or missing face indicate you are away from the screen.
- **180° Index-Finger Joystick Cursor (`OneEuroFilter` Smoothed)**
  - Point 1 index finger forward to control cursor velocity via relative angular tilt (instead of dragging your hand across the frame).
  - Auto-zeroes around your resting 180° angle (`±12°` center deadzone keeps the cursor completely still).
  - Scales linearly up to `450 px/s` while bypassing Windows pointer acceleration via direct Win32 `SetCursorPos`.
- **Two-Hand Front & Back Clicking (`Left Click` & `Right Click`)**
  - Uses explicit 3D finger extension and Ring-vs-Middle geometry so **both palm-facing (front) and dorsal-facing (back)** hand orientations classify accurately.
  - Settled-majority state machine (`CLICK_HOLD_SEC = 0.24s`) with release latch prevents `3 -> 2 -> 0` lowering transitions from firing trailing false clicks.
- **5-Finger Open-Palm `Alt+Tab` Dial**
  - Hold a spread 5-finger open palm (`I + M + R + P + Thumb`) for `0.24s` to hold `Alt` and open Windows `Alt+Tab`.
  - Rotate palm clockwise/counter-clockwise (`±14°` deadzone, `15°` per window step, `4°` hysteresis) to pick a window; close your hand or lower it out of frame for `0.28s` to release `Alt` and switch.
- **Unintentional Face & Head Touch Guard (`FACE_IGNORE`)**
  - Ignores hands resting on the chin/cheek or scratching the face/head/scalp so natural posture habits do not trigger false clicks, cursor jumps, or `Alt+Tab`.
- **Desktop Control Center GUI (`AutoScrollerApp.cs` → `AutoScroller.exe`)**
  - Real-time Eye Scroll telemetry & signed gaze gauge, Hand Gesture lock status, `Alt+Tab` dial readout, FPS counter, calibration buttons, and Startup toggle.
  - Embedded color-coded **Engine Console (`stdout + stderr`)** with command input, log copy/clear, and raw telemetry toggle.
  - Minimizes cleanly to the **Windows System Tray** (`NotifyIcon`) when closed.

---

## Gesture & Control Reference

### Hand Gestures (Cursor Mode — Default)

| Gesture | Action | Notes |
| --- | --- | --- |
| **Eye Gaze Up / Down** | Smooth vertical scroll | Asymmetric deadzones (`-0.0085` up / `+0.014` down); paused when hand is active |
| **1 Finger (`Index` only)** | Move mouse cursor | Locks cursor role (`0.15s` hold); `±12°` neutral deadzone holds cursor still |
| **Other Hand 2 Fingers (`I + M`)** | **Left Click** | Works front-facing (palm) or back-facing (dorsal); also works single-handed when idle |
| **Other Hand 3 Fingers (`I + M + R`)** | **Right Click** | Requires extended Ring relative to Middle (`ring_reach / mid_reach >= 0.64`) |
| **5-Finger Open Palm + Rotate** | **Alt+Tab Window Switcher** | Hold `0.24s` to open, rotate left/right to step, close/drop `0.28s` to switch |
| **Hand on Face / Scratching Head** | Ignored (`FACE_IGNORE`) | Detected via live face bounding box + hand-to-face depth ratio |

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
| `Ctrl+Alt+Q` | Quit engine cleanly | | |

---

## Project Architecture

```text
Auto-Scroller/
├── autoscroll.py         # Core CV engine (MediaPipe Tasks, OpenCV capture, filters, Win32 input)
├── AutoScrollerApp.cs    # .NET WinForms Control Center GUI, System Tray icon, & Live Console
├── build.ps1             # Compiles AutoScrollerApp.cs -> AutoScroller.exe via .NET Framework csc.exe
├── requirements.txt      # Python dependencies (opencv-python, mediapipe, numpy)
└── .gitignore            # Excludes built binaries, venvs, local calibration.json, and .task models
```

**Communication Bridge (`--background --control-stdin`):**
`AutoScroller.exe` launches `python -u autoscroll.py --background --control-stdin` with redirected `stdin/stdout/stderr`:
- `AutoScrollerApp.cs` sends line-delimited commands (`toggle_pause`, `toggle_preview`, `toggle_hand_mode`, `toggle_invert`, `auto_calibrate`, `calibrate_center`, `calibrate_top`, `calibrate_bottom`, `zero_finger`, `reset_hands`, `widen_dead_zone`, `narrow_dead_zone`, `quit`).
- `autoscroll.py` emits throttled (`~8 Hz`) structured `TELEMETRY:` updates for the live dashboard alongside human-readable events rendered in the GUI console.

---

## Hardware Requirements

| Component | Minimum | Recommended |
| --- | --- | --- |
| **OS** | Windows 10 (64-bit) | Windows 10 / 11 (64-bit) with `.NET Framework 4.x` (built into Windows) |
| **CPU** | 4-core x86-64 CPU with AVX2 (e.g., Intel 8th Gen / Ryzen 3000+) | 4C/8T+ modern CPU (e.g., Intel 11th Gen Core i5 / AMD Ryzen 5+) |
| **RAM** | 4 GB system RAM (~600 MB free for vision runtime + GUI) | 8 GB+ system RAM |
| **Webcam** | Integrated or USB webcam supporting `640x360` @ `15–30 FPS` | `720p+` webcam capable of `30 FPS` (`CAP_DSHOW` low-latency capture) |
| **Lighting** | Even indoor front lighting avoiding strong backlight | Soft front illumination for crisp iris & dorsal/palmar landmarks |
| **Storage** | ~250 MB free (Python packages + ~11.5 MB MediaPipe `.task` models) | ~500 MB free |

> **GPU Note:** No dedicated GPU is required. MediaPipe LiteRT executes on CPU via the optimized **XNNPACK** delegate.

---

## Software Requirements

- **Python:** Python `3.10` – `3.12` (tested on **Python `3.12.10`** 64-bit on Windows)
- **Python Libraries** (listed in [`requirements.txt`](requirements.txt)):
  - `opencv-python >= 4.10.0` (tested with `4.12.0.88`)
  - `mediapipe >= 0.10.14` (tested with `1.2.3`)
  - `numpy >= 1.26.0` (tested with `2.5.5`)
- **.NET Framework 4.x (`csc.exe`):** Pre-installed on Windows (`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`) — no Visual Studio installation required to build `AutoScroller.exe`.

---

## Installation Process

### 1. Clone the Repository

```powershell
git clone https://github.com/arorautkarsh22/Auto-Scroller.git
cd Auto-Scroller
```

### 2. Create a Python Virtual Environment & Install Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

*(Note: `AutoScroller.exe` automatically checks `AUTOSCROLLER_PYTHON`, then `.venv\Scripts\python.exe` / `venv\Scripts\python.exe`, and finally your system `PATH`.)*

### 3. Build the Desktop GUI Application (`AutoScroller.exe`)

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

This compiles `AutoScrollerApp.cs` into `AutoScroller.exe` using the built-in Windows `.NET Framework 4.x` C# compiler (`csc.exe`).

### 4. First Launch (Automatic Model Download)

Run `.\AutoScroller.exe` (or `python autoscroll.py` directly).
On first startup, `ensure_model()` automatically downloads the official MediaPipe float16 task bundles (~`11.5 MB` total) into the project folder if missing:
- `face_landmarker.task` (~`3.76 MB`)
- `hand_landmarker.task` (~`7.82 MB`)

---

## Usage

### Option A: Desktop Control Center + System Tray (Recommended)

Launch `AutoScroller.exe`:
- Opens the **AutoScroller Control Center** showing live gaze telemetry, detected hand poses (`CURSOR`, `LEFT_CLICK`, `RIGHT_CLICK`, `PALM`, `FACE_IGNORE`), calibration buttons, and the embedded **Engine Console**.
- Click **`Camera Preview`** (or press `Ctrl+Alt+V`) at any time to view live landmarks, eye gauge, and finger skeleton overlays.
- Clicking the window **`X`** minimizes to the system tray; double-click the tray icon to bring the dashboard back, or click **`Exit App`** to stop cleanly.

### Option B: Direct Python CLI

```powershell
# Interactive mode with OpenCV camera preview window
python autoscroll.py

# Headless background mode controlled via global hotkeys
python autoscroll.py --background
```

---

## Hardware Performance

Measured directly on the reference test machine:
- **Test System:** `11th Gen Intel(R) Core(TM) i5-1155G7 @ 2.50GHz` (`4 Cores / 8 Threads`), `15.7 GB RAM`, Windows 11 Pro (`10.0.26300`), USB webcam (`640x360` MJPG/DSHOW).

| Metric | Measured Result | Notes |
| --- | --- | --- |
| **Python Engine RAM (`python.exe`)** | **~524.2 MB** Working Set | Includes OpenCV, LiteRT/XNNPACK CPU runtime, and both loaded models |
| **GUI Wrapper RAM (`AutoScroller.exe`)** | **~44.8 MB** Working Set | Lightweight WinForms process with live `RichTextBox` console (capped at 1,500 lines) |
| **Idle-Polling CPU Utilization** | **~5.4%** total system CPU | Lowered automatically via `6.0 FPS` idle sleep + strided hand polling |
| **OS Scheduling Priority** | `BELOW_NORMAL_PRIORITY_CLASS` | Applied via Win32 `OpenProcess` / `SetPriorityClass` so foreground apps never stutter |

---

## Software Performance

### Vision Pipeline Latency (`640x360`, XNNPACK CPU Delegate)

Measured across `90` video frames (`warmup = 5`, `num_faces = 1`, `num_hands = 2`):

| Stage | Median | Mean | Optimization Strategy |
| --- | --- | --- | --- |
| **Model Initialization** (`Face` + `Hand`) | `0.36 s` | — | Loaded once on startup |
| **`FaceLandmarker` Inference** | **`3.3 ms`** | `3.5 ms` | Throttled to every 4th frame (`FACE_CURSOR_POLL_STRIDE = 4`) during cursor control |
| **`HandLandmarker` Inference** (`2` hands) | **`19.3 ms`** | `20.1 ms` | Skipped to every 3rd frame (`HAND_IDLE_POLL_STRIDE = 3`) when no hand is active |
| **Parallel / Combined Budget** | `22.9 ms` (seq) | `23.6 ms` | Executed concurrently via a 1-worker `ThreadPoolExecutor` when both run |

### Adaptive Runtime Design

- **Three-tier Frame Pacing:**
  - **Cursor / Gesture Active:** up to `60 FPS` (`CURSOR_FPS = 60.0`) capped naturally by webcam capture cadence (`15–30+ FPS`) for responsive cursor tracking.
  - **Active Eye Reading:** `24 FPS` (`ACTIVE_FPS = 24.0`).
  - **Away / Idle:** drops to `6 FPS` (`IDLE_FPS = 6.0`) after `3.0s` without face or hand presence.
- **Minimal Capture Latency:** Sets `cv2.CAP_PROP_BUFFERSIZE = 1` at `640x360` with `cv2.setNumThreads(1)` to avoid OpenCV/MediaPipe thread oversubscription and frame-queue lag.
- **Signal Smoothing & Input Overhead:** Uses dual `OneEuroFilter` instances on horizontal/vertical finger tilt plus exponential velocity blending (`10–14 Hz`) and zero-overhead `ctypes.windll.user32.SendInput` / `SetCursorPos` calls (eliminating blocking `PAUSE` delays).

---

## Calibration & Troubleshooting

- **Eye scrolling feels too sensitive or triggers too slowly:**
  Click **`Auto-Calibrate`** (`Ctrl+Alt+A`) while looking naturally at the center of your monitor for ~`1s`, or manually set **`Calibrate Top`** (`Ctrl+Alt+T`) / **`Calibrate Bottom`** (`Ctrl+Alt+B`) and fine-tune with **`Deadzone +` / `Deadzone -`**. Settings persist locally to `calibration.json`.
- **Wrong hand locked as Cursor Hand:**
  Lower both hands for `1.2s` or click **`Reset Hand Lock`** in the GUI to unlock `cursor_hand_label` immediately.
- **Cursor drifts when holding index finger still:**
  Hold your index finger steady at a comfortable 180° angle and press `Ctrl+Alt+Z` (or click **`Re-Zero 180° Finger`**) to re-capture your neutral angle.
- **Want to verify why a gesture did or didn't fire:**
  Watch **`Detected Hands`** and the **`Engine Console`** in `AutoScroller.exe` (states shown live: `CURSOR`, `LEFT_CLICK`, `RIGHT_CLICK`, `PALM`, `IDLE`, `FACE_IGNORE`), or toggle **`Camera Preview`** (`Ctrl+Alt+V`).

---

## Privacy & Security

- All webcam frames are processed **in memory locally** on your machine.
- No video, images, telemetry, or biometric landmarks are recorded to disk or transmitted over the network (network is only used once on first run if `face_landmarker.task` or `hand_landmarker.task` need to be downloaded from Google's MediaPipe model storage).
