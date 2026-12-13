# AirDesk — Hands-Free Eye Gaze & Gesture Controller

A lightweight, low-latency **Windows & macOS** desktop utility for **eye-gaze vertical scrolling**, **direct index-finger cursor control**, **pinch left/right clicking & 1:1 drag**, a **closed-fist clutch** for hand repositioning, **side-zone Volume/Brightness control**, and an **open-palm `Alt+Tab` / `Cmd+Tab` dial** — bundled with a monochrome obsidian **Control Center GUI** (`AirDesk.exe` on Windows, `airdesk_mac.py` / `AirDesk.app` on macOS).

All computer-vision inference runs **100% locally** using MediaPipe Tasks (`FaceLandmarker` & `HandLandmarker`) and OpenCV, with native OS input injection (`ctypes` Win32 on Windows, `Quartz` CGEvent on macOS).

---

## Table of Contents

1. [Features](#features)
2. [Gesture & Control Reference](#gesture--control-reference)
3. [Project Architecture](#project-architecture)
4. [Local Action & Video Logging](#local-action--video-logging)
5. [Hardware Requirements](#hardware-requirements)
6. [Installation & Setup (Windows)](#installation--setup-windows)
7. [Installation & Setup (macOS)](#installation--setup-macos)
8. [Building Standalone Executable Packages](#building-standalone-executable-packages)
9. [Usage](#usage)
10. [Hardware Performance](#hardware-performance)
11. [Calibration & Troubleshooting](#calibration--troubleshooting)
12. [Privacy & Security](#privacy--security)

---

## Features

- **Eye-Corner-Anchored Vertical Gaze Scrolling (`Reading Mode`)**
  - Measures vertical iris displacement anchored to eye corners (resistant to minor head movement and posture changes).
  - Automatic startup calibration (`AUTO_CALIB_SAMPLES = 20`) with gentle posture-drift adaptation.
  - **Blink rollback & suppression:** Fast eyelid drops roll back smoothed gaze so blinking never causes accidental scroll jumps.
  - **Away detection:** Automatically pauses scrolling when you turn away, close your eyes, or no face is detected.
  - **Strict pipeline gating:** Turning **Reading Mode OFF** skips face preprocessing and `FaceLandmarker` inference completely to save CPU/RAM.
- **Direct Index-Finger Cursor (`Air Gestures`)**
  - Point 1 index finger to map cursor position directly inside a comfortable active box (`OneEuroFilter` smoothed across hand angles).
  - Turning **Air Gestures OFF** skips hand preprocessing and `HandLandmarker` inference completely and automatically resets any active drag or switcher state.
- **Closed-Fist Clutch (`FIST_CLUTCH`)**
  - Close your hand into a fist to freeze the cursor and reposition your hand without moving the cursor or clicking.
- **Pinch Clicking & 1:1 Drag**
  - **Index Pinch (`Thumb + Index`) Tap:** **Left Click** (`< 0.42s`).
  - **Index Pinch Hold / Move:** **Hold Left Click & Drag 1:1**.
  - **Middle Pinch (`Thumb + Middle`):** **Right Click** with a steady palm.
- **Side-Zone Volume & Brightness Controls**
  - Left edge (`x < 0.18`): **System Volume** up/down.
  - Right edge (`x > 0.82`): **Screen Brightness** up/down *(WMI on Windows; optional `brightness` CLI on macOS)*.
- **5-Finger Open-Palm Window Switcher (`Alt+Tab` / `Cmd+Tab`)**
  - Hold an open 5-finger palm and rotate left/right to step through open apps; close or lower your hand to switch.
- **Monochrome Obsidian Control Center UI**
  - **Overview:** Live eye gaze gauge, hand gesture status, top-bar **`Reading: ON/OFF`** & **`Gestures: ON/OFF`** toggles, and a plain-English **Calibration** box with hover tooltips.
  - **Usage Guide:** Articulated animated 2D hands showing how each gesture works (animates **only** while viewing the tab).
  - **Settings:** Local log recording toggle + `Open Folder`, Camera Release / Multi-App Camera shortcut, Invert Scroll, Deadzone controls, Startup toggle, and Restart Engine.
  - **Console:** Color-coded live engine log (`stdout + stderr`) with command input.
  - **Resources (On-Demand):** CPU %, RAM usage, Engine PID, thread count, and uptime — sampled **only** while the **Resources** section is open.
- **Local Action & Video Recording (`SessionRecorder`)**
  - Logs actions to `events.jsonl` and annotated video to `session.avi` inside `recordings/session_<timestamp>/`. **100% local — never uploaded to the cloud.**

---

## Gesture & Control Reference

| Gesture | Action | Notes |
| --- | --- | --- |
| **Eye Gaze Up / Down** | Smooth vertical scroll | Requires **Reading Mode: ON** |
| **1 Finger (`Index`) in Center Zone** | Move mouse cursor | Direct absolute mapping; works across hand angles |
| **Closed Fist (`FIST_CLUTCH`)** | Freeze cursor (clutch) | Reposition your hand safely without moving the cursor |
| **Index Pinch (`Thumb + Index`) Tap** | **Left Click** | Quick pinch & release (`< 0.42s`) |
| **Index Pinch Hold / Move** | **Left Click & Drag** | 1:1 dragging while pinched |
| **Middle Pinch (`Thumb + Middle`)** | **Right Click** | Hold briefly with steady palm & index raised |
| **1 Finger in Left / Right Edge** | **Volume / Brightness** | Left = Volume; Right = Brightness |
| **5-Finger Open Palm + Rotate** | **`Alt+Tab` / `Cmd+Tab`** | Rotate palm to step through apps; close/lower to switch |

### Global Hotkeys

| Shortcut | Command | Shortcut | Command |
| --- | --- | --- | --- |
| `Ctrl+Alt+P` | Toggle **Reading Mode** (Eye Scroll) | `Ctrl+Alt+C` | Set Center Gaze |
| `Ctrl+Alt+V` | Show / Hide Camera Preview | `Ctrl+Alt+T` | Set Top Edge |
| `Ctrl+Alt+A` | Auto-Calibrate Gaze | `Ctrl+Alt+B` | Set Bottom Edge |
| `Ctrl+Alt+R` / `r` | Toggle Local Log Recording | `Ctrl+Alt+Q` | Quit engine cleanly |

---

## Project Architecture

```text
Auto-Scroller/
├── airdesk.py                 # Cross-platform CV engine (MediaPipe, OpenCV, SessionRecorder, Win32/Quartz input)
├── AirDeskApp.cs              # Windows .NET WinForms Control Center GUI & System Tray app
├── build.ps1                  # Compiles AirDeskApp.cs -> AirDesk.exe (embeds airdesk.ico & airdesk_icon.png)
├── build_package_win.ps1      # Builds standalone Windows package (dist/AirDesk-Windows.zip)
├── airdesk_mac.py             # macOS (and cross-platform) Tkinter Control Center GUI
├── build_mac.sh               # Creates .venv-mac, AirDesk.icns, & AirDesk.command launcher
├── build_package_mac.sh       # Bundles standalone macOS app (dist/AirDesk.app & AirDesk-macOS.zip)
├── requirements.txt           # Windows Python dependencies
├── requirements-mac.txt       # macOS Python dependencies (adds pyobjc-framework-Quartz & pynput)
├── airdesk.ico / airdesk_icon.png  # App emblem icons
├── .github/workflows/build-releases.yml  # GitHub Actions build matrix for Windows & macOS packages
├── ARCHITECTURE.md            # Detailed technical walkthrough
└── recordings/                # Local-only session logs (events.jsonl + session.avi), git-ignored
```

---

## Local Action & Video Logging

When enabled (**Settings → Local Log Recording** or `r` in preview), each session saves locally under `recordings/session_YYYYMMDD_HHMMSS/`:
- **`events.jsonl`:** Per-frame JSON Lines telemetry (timestamp, gaze, hand pose, cursor delta, pinch state, triggered events).
- **`session.avi`:** Annotated MJPG preview recording synchronized with `events.jsonl`.

**100% Local Storage:** Nothing is uploaded to any cloud service or external server. Delete `recordings/` anytime.

---

## Hardware Requirements

| Component | Minimum | Recommended |
| --- | --- | --- |
| **OS** | Windows 10 (64-bit) or macOS 12+ | Windows 11 / macOS 13+ |
| **CPU** | 4-core CPU | Modern 4C/8T+ or Apple Silicon (M1+) |
| **RAM** | 4 GB (~600 MB free) | 8 GB+ |
| **Webcam** | `640×480` @ `15–30 FPS` | `720p+` @ `30 FPS` |
| **Storage** | ~250 MB free (+ ~11.5 MB models) | ~500 MB+ free |

---

## Installation & Setup (Windows)

```powershell
git clone https://github.com/arorautkarsh22/AirDesk.git
cd AirDesk

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt

# Build AirDesk.exe (embeds logo icon)
powershell -ExecutionPolicy Bypass -File .\build.ps1

# Launch Control Center
.\AirDesk.exe
```

On first launch, `face_landmarker.task` (~3.8 MB) and `hand_landmarker.task` (~7.8 MB) download automatically if missing.

---

## Installation & Setup (macOS)

```bash
git clone https://github.com/arorautkarsh22/AirDesk.git
cd AirDesk

chmod +x build_mac.sh
./build_mac.sh

# Launch Control Center (or double-click AirDesk.command in Finder)
./AirDesk.command
```

**Required macOS Permissions** (`System Settings → Privacy & Security`):
1. **Camera** — Allow Terminal / Python (or `AirDesk.app`).
2. **Accessibility** — Allow Terminal / Python (or `AirDesk.app`) for cursor control, clicks, scrolling, and `Cmd+Tab`.

*Optional screen brightness control on macOS:* `brew install brightness`

---

## Building Standalone Executable Packages

Each OS must compile its own native binary, so AirDesk includes packaging scripts for both platforms plus a GitHub Actions workflow:

- **Windows package (`dist/AirDesk-Windows.zip`):**
  Bundles `AirDesk.exe` + PyInstaller-compiled `airdesk_engine.exe` + icons + `.task` models so end users do **not** need Python installed (`AirDesk.exe` auto-detects `airdesk_engine.exe`).
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\build_package_win.ps1
  ```

- **macOS package (`dist/AirDesk.app` & `dist/AirDesk-macOS.zip`):**
  Must be run on a Mac (uses `PyInstaller`, `sips`, and `iconutil` to link macOS `Quartz` frameworks and `AirDesk.icns`).
  ```bash
  chmod +x build_package_mac.sh
  ./build_package_mac.sh
  ```

- **Automated Both-OS Builds (GitHub Actions):**
  [`.github/workflows/build-releases.yml`](.github/workflows/build-releases.yml) automatically builds **both** `AirDesk-Windows.zip` (`windows-latest`) and `AirDesk-macOS.zip` (`macos-latest`) on version tags (`v*`) or manual **Actions → Run workflow**.

---

## Usage

### Control Center GUI (Recommended)
- Launch `AirDesk.exe` (Windows) or `./AirDesk.command` / `AirDesk.app` (macOS).
- Use **`Reading: ON/OFF`** in the top bar to enable/disable eye scrolling (completely stops face tracking when OFF).
- Use **`Gestures: ON/OFF`** in the top bar to enable/disable hand gestures (completely stops hand tracking when OFF).
- Use the **`Calibration`** card on **Overview** for plain-English calibration (`Auto-Calibrate Gaze`, `Set Center Gaze`, `Set Top Edge`, `Set Bottom Edge`, `More/Less Sensitive (DZ - / +)`, `Camera Preview`, `Reset Hand Tracking`). Hover any button for a quick tip.
- Open **`Usage Guide`** to watch articulated hand animations, **`Settings`** to toggle local recording or release the camera for video calls, and **`Resources`** to check live CPU/RAM usage on demand.

### Direct CLI
```powershell
python airdesk.py                 # With camera preview window
python airdesk.py --background    # Headless background mode
```

---

## Hardware Performance

Measured on Windows 11 (`Intel Core i5-1155G7`, `15.7 GB RAM`, USB webcam `640×480` `CAP_MSMF`):

| Metric | Measured Result |
| --- | --- |
| **Python Engine RAM** | **~584.2 MB** Working Set (both models active, live camera) |
| **GUI Wrapper RAM (`AirDesk.exe`)** | **~55.2 MB** Working Set |
| **Idle-Polling CPU** | **~2.9%** total system CPU (`IDLE_FPS = 10.0`) |
| **Near-Zero Mode** | Both **Reading Mode** & **Air Gestures** OFF skips all preprocessing & MediaPipe inference |

---

## Calibration & Troubleshooting

- **Eye scrolling feels too sensitive or sluggish:** Click **`Auto-Calibrate Gaze`** while looking naturally at the center of your screen, or set **`Set Top Edge`** / **`Set Bottom Edge`** and adjust **`More Sensitive (DZ -)`** / **`Less Sensitive (DZ +)`**. Settings persist to `calibration.json`.
- **Running out of camera room:** Close your hand into a **fist (`FIST_CLUTCH`)** to freeze the cursor, recenter your hand, then open your index finger again.
- **Debugging a gesture:** Toggle **`Camera Preview`** or check the latest local session under `recordings/session_<timestamp>/`.

---

## Privacy & Security

- All webcam frames and MediaPipe models run **100% locally** on your machine.
- Session logs (`events.jsonl`) and recordings (`session.avi`) are stored **only on local disk** inside `recordings/` — never uploaded anywhere.
- The only network call happens once on first launch if `face_landmarker.task` or `hand_landmarker.task` needs to be downloaded from Google's MediaPipe model storage.
