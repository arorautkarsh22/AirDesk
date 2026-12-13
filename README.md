# AirDesk — Hands-Free Eye Gaze & Gesture Controller

A lightweight, low-latency **Windows & macOS** desktop utility for **eye-gaze vertical scrolling**, **direct index-finger cursor control**, **pinch left/right clicking & 1:1 drag**, a **closed-fist clutch** for hand repositioning, **side-zone Volume/Brightness control**, and an **open-palm `Alt+Tab` / `Cmd+Tab` dial** — bundled with a monochrome obsidian **Control Center GUI** (`AirDesk.exe` on Windows, `AirDesk.app` on macOS).

All computer-vision inference runs **100% locally** using MediaPipe Tasks (`FaceLandmarker` & `HandLandmarker`) and OpenCV, with native OS input injection (`ctypes` Win32 on Windows, `Quartz` CGEvent on macOS).

---

## Downloads (Packaged Executables)

| Platform | Package | Download Link | Build Artifact Fallback |
| --- | --- | --- | --- |
| **Windows 10/11 (64-bit)** | `AirDesk-Windows.zip` (`AirDesk.exe` + bundled engine, no Python required) | [Download Latest Windows Package](https://github.com/arorautkarsh22/AirDesk/releases/latest/download/AirDesk-Windows.zip) | [GitHub Actions Builds](https://github.com/arorautkarsh22/AirDesk/actions/workflows/build-releases.yml) |
| **macOS 12+** | `AirDesk-macOS.zip` (`AirDesk.app` standalone bundle) | [Download Latest macOS Package](https://github.com/arorautkarsh22/AirDesk/releases/latest/download/AirDesk-macOS.zip) | [GitHub Actions Builds](https://github.com/arorautkarsh22/AirDesk/actions/workflows/build-releases.yml) |

> **All Releases:** [github.com/arorautkarsh22/AirDesk/releases](https://github.com/arorautkarsh22/AirDesk/releases)
> *(If no tagged release exists yet, run **Actions → Build AirDesk Packages → Run workflow** to generate both zips automatically.)*

---

## Table of Contents

1. [Features](#features)
2. [Gesture & Control Reference](#gesture--control-reference)
3. [Project Structure](#project-structure)
4. [Local Action & Video Logging](#local-action--video-logging)
5. [Hardware Requirements](#hardware-requirements)
6. [Installation & Setup (Windows)](#installation--setup-windows)
7. [Installation & Setup (macOS)](#installation--setup-macos)
8. [Building Standalone Packages](#building-standalone-packages)
9. [Usage](#usage)
10. [Hardware Performance](#hardware-performance)
11. [Calibration & Troubleshooting](#calibration--troubleshooting)
12. [Privacy & Security](#privacy--security)

---

## Features

- **Eye-Corner-Anchored Vertical Gaze Scrolling (`Reading Mode`)**
  - Measures vertical iris displacement anchored to eye corners (resistant to minor head movement and posture changes).
  - Automatic startup calibration with blink rollback/suppression and away detection.
  - **Strict pipeline gating:** Turning **Reading Mode OFF** skips preprocessing and `FaceLandmarker` inference completely to save CPU/RAM.
- **Direct Index-Finger Cursor (`Air Gestures`)**
  - Point 1 index finger to map cursor position directly inside a comfortable active box (`OneEuroFilter` smoothed across hand angles).
  - Turning **Air Gestures OFF** skips preprocessing and `HandLandmarker` inference completely and resets any active drag or switcher state.
- **Closed-Fist Clutch (`FIST_CLUTCH`)** — Close your fist to freeze the cursor and reposition your hand safely.
- **Pinch Clicking & 1:1 Drag** — Thumb+Index tap (`Left Click`), hold & move (`1:1 Drag`), Thumb+Middle pinch (`Right Click`).
- **Side-Zone Volume & Brightness** — Left edge = Volume; Right edge = Brightness *(WMI on Windows; optional `brightness` CLI on macOS)*.
- **5-Finger Open-Palm Switcher** — Rotate open palm to cycle `Alt+Tab` (Windows) / `Cmd+Tab` (macOS).
- **Monochrome Obsidian Control Center UI**
  - **Overview:** Live eye gaze gauge, hand gesture status, top-bar **`Reading: ON/OFF`** & **`Gestures: ON/OFF`** toggles, and a plain-English **Calibration** box with hover tooltips.
  - **Usage Guide:** Articulated animated 2D hands showing how each gesture works (animates **only** while viewing the tab).
  - **Settings:** Local log recording toggle + `Open Folder`, Camera Release / Multi-App Camera shortcut, Invert Scroll, Deadzone controls, Startup toggle, and Restart Engine.
  - **Console:** Color-coded live engine log (`stdout + stderr`) with command input.
  - **Resources (On-Demand):** CPU %, RAM usage, Engine PID, thread count, and uptime — sampled **only** while the **Resources** section is open.
- **Local Action & Video Recording (`SessionRecorder`)** — Saves `events.jsonl` and `session.avi` strictly locally in `recordings/`. Never uploaded to the cloud.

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
| `Ctrl+Alt+P` | Toggle **Reading Mode** | `Ctrl+Alt+C` | Set Center Gaze |
| `Ctrl+Alt+V` | Show / Hide Camera Preview | `Ctrl+Alt+T` | Set Top Edge |
| `Ctrl+Alt+A` | Auto-Calibrate Gaze | `Ctrl+Alt+B` | Set Bottom Edge |
| `Ctrl+Alt+R` / `r` | Toggle Local Log Recording | `Ctrl+Alt+Q` | Quit engine cleanly |

---

## Project Structure

```text
Auto-Scroller/
├── README.md                              # Project guide & packaged download links
├── .gitignore
├── .github/
│   └── workflows/
│       └── build-releases.yml             # Automated Windows & macOS release builds
├── src/
│   ├── engine/
│   │   ├── airdesk.py                     # Core cross-platform CV engine
│   │   └── openvino_vision.py             # Optional OpenVINO iGPU vision backend
│   └── gui/
│       ├── windows/
│       │   └── AirDeskApp.cs              # .NET WinForms Control Center GUI & tray app
│       └── macos/
│           └── airdesk_mac.py             # Tkinter macOS Control Center GUI
├── assets/
│   ├── airdesk.ico                        # Multi-size Windows emblem icon
│   └── airdesk_icon.png                   # Embedded 128×128 PNG emblem
├── scripts/
│   ├── windows/
│   │   ├── build.ps1                      # Compiles AirDesk.exe -> repo root
│   │   └── build_package.ps1              # Bundles dist/AirDesk-Windows.zip
│   └── macos/
│       ├── build_mac.sh                   # Creates .venv-mac, AirDesk.icns & AirDesk.command
│       └── build_package.sh               # Bundles dist/AirDesk.app & AirDesk-macOS.zip
├── requirements/
│   ├── windows.txt                        # Windows Python dependencies
│   └── macos.txt                          # macOS Python dependencies (adds Quartz & pynput)
├── docs/
│   └── ARCHITECTURE.md                    # Detailed technical architecture walkthrough
├── models/                                # Local-only .task models (auto-downloaded, git-ignored)
├── recordings/                            # Local-only JSONL + AVI recordings (git-ignored)
└── dist/                                  # Built packages (git-ignored)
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
pip install -r requirements\windows.txt

# Build AirDesk.exe (embeds logo icon)
powershell -ExecutionPolicy Bypass -File .\scripts\windows\build.ps1

# Launch Control Center
.\AirDesk.exe
```

On first launch, `face_landmarker.task` and `hand_landmarker.task` download automatically into `models/` if missing.

---

## Installation & Setup (macOS)

```bash
git clone https://github.com/arorautkarsh22/AirDesk.git
cd AirDesk

chmod +x scripts/macos/build_mac.sh
./scripts/macos/build_mac.sh

# Launch Control Center (or double-click AirDesk.command in Finder)
./AirDesk.command
```

**Required macOS Permissions** (`System Settings → Privacy & Security`):
1. **Camera** — Allow Terminal / Python (or `AirDesk.app`).
2. **Accessibility** — Allow Terminal / Python (or `AirDesk.app`) for cursor control, clicks, scrolling, and `Cmd+Tab`.

*Optional screen brightness control on macOS:* `brew install brightness`

---

## Building Standalone Packages

- **Windows (`dist/AirDesk-Windows.zip`):**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\windows\build_package.ps1
  ```
  Bundles `AirDesk.exe` + PyInstaller `airdesk_engine.exe` + icons + `models/` so users don't need Python installed.

- **macOS (`dist/AirDesk.app` & `dist/AirDesk-macOS.zip`):** *(must run on macOS)*
  ```bash
  chmod +x scripts/macos/build_package.sh
  ./scripts/macos/build_package.sh
  ```

- **Automated CI Releases:** Pushing a version tag (e.g., `git tag v1.0.0 && git push --tags`) triggers [`.github/workflows/build-releases.yml`](.github/workflows/build-releases.yml) to build both Windows and macOS zips automatically.

---

## Usage

- **`Reading: ON/OFF`** (top bar): Enables/disables eye gaze scrolling (stops face tracking completely when OFF).
- **`Gestures: ON/OFF`** (top bar): Enables/disables hand gestures (stops hand tracking completely when OFF).
- **`Calibration`** card (Overview): `Auto-Calibrate Gaze`, `Set Center Gaze`, `Set Top Edge`, `Set Bottom Edge`, `More Sensitive (DZ -)`, `Less Sensitive (DZ +)`, `Camera Preview`, and `Reset Hand Tracking` (hover any button for a quick tip).
- **`Usage Guide`**: Articulated hand animations explaining every gesture.
- **`Settings`**: Local recording toggle + `Open Folder`, camera release for video calls, scroll invert, startup toggle, restart engine.
- **`Resources`**: On-demand CPU, RAM, PID, threads, and uptime (sampled only while open).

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

- **Eye scrolling feels too sensitive or sluggish:** Click **`Auto-Calibrate Gaze`** while looking at the center of your screen, or set **`Set Top Edge`** / **`Set Bottom Edge`** and adjust **`More Sensitive (DZ -)`** / **`Less Sensitive (DZ +)`**.
- **Running out of camera room:** Close your hand into a **fist (`FIST_CLUTCH`)** to freeze the cursor, recenter your hand, then reopen your index finger.
- **Debugging a gesture:** Toggle **`Camera Preview`** or inspect the latest local session under `recordings/session_<timestamp>/`.

---

## Privacy & Security

- All webcam frames and MediaPipe models run **100% locally** on your machine.
- Session logs (`events.jsonl`) and recordings (`session.avi`) are stored **only on local disk** inside `recordings/` — never uploaded anywhere.
- The only network call happens once on first launch if `face_landmarker.task` or `hand_landmarker.task` needs to be downloaded from Google's MediaPipe model storage.
