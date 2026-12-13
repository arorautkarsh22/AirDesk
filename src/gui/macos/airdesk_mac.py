"""AirDesk Control Center for macOS (and cross-platform Tkinter fallback).

Matches the monochrome obsidian dark UI of AirDesk.exe and communicates with
airdesk.py over stdin/stdout using the exact same command & telemetry protocol.
"""

import math
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import scrolledtext

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
elif os.path.basename(_SCRIPT_DIR) == "macos" and os.path.basename(os.path.dirname(_SCRIPT_DIR)) == "gui":
    BASE_DIR = os.path.abspath(os.path.join(_SCRIPT_DIR, "..", "..", ".."))
else:
    BASE_DIR = _SCRIPT_DIR

BG_ROOT = "#0B0B0D"
BG_SIDEBAR = "#111114"
BG_CARD = "#141417"
BG_CONTROL = "#1C1C20"
BORDER = "#26262B"
TEXT_PRIMARY = "#FFFFFF"
TEXT_MUTED = "#8E8E93"
PILL_ACTIVE_BG = "#FFFFFF"
PILL_ACTIVE_FG = "#0B0B0D"
COLOR_WARN = "#F59E0B"
COLOR_OK = "#4ADE80"
COLOR_ERR = "#F87171"


def _lerp(a, b, t):
    t = max(0.0, min(1.0, t))
    return a + (b - a) * t


def _rot(px, py, angle):
    c = math.cos(angle)
    s = math.sin(angle)
    return px * c - py * s, px * s + py * c


class GestureAnimCanvas(tk.Canvas):
    """Monochrome articulated 2D gesture animations for the Usage Guide."""

    def __init__(self, parent, kind, height=104):
        super().__init__(
            parent,
            height=height,
            bg="#0E0E11",
            highlightbackground="#222227",
            highlightthickness=1,
            bd=0,
        )
        self._kind = kind
        self._phase = 0.0
        self.bind("<Configure>", lambda _e: self._draw())

    def advance(self, dt):
        self._phase = (self._phase + dt) % 6.0
        self._draw()

    def _draw_hand(self, cx, cy, scale, rot_rad, curls, bone="#B6B6BE", accent="#FFFFFF", hi_mask=0):
        palm_local = [
            (-12 * scale, 16 * scale),
            (12 * scale, 16 * scale),
            (16 * scale, -4 * scale),
            (6 * scale, -11 * scale),
            (-7 * scale, -11 * scale),
            (-16 * scale, -4 * scale),
        ]
        palm_pts = []
        for x, y in palm_local:
            rx, ry = _rot(x, y, rot_rad)
            palm_pts.extend([cx + rx, cy + ry])
        self.create_polygon(palm_pts, fill="#1E1E24", outline=bone, width=1.4)

        # Wrist stubs
        for x0, y0, x1, y1 in [(-9, 16, -8, 25), (9, 16, 8, 25)]:
            a0, b0 = _rot(x0 * scale, y0 * scale, rot_rad)
            a1, b1 = _rot(x1 * scale, y1 * scale, rot_rad)
            self.create_line(cx + a0, cy + b0, cx + a1, cy + b1, fill="#484852", width=1.2)

        bases = [(-14, 6), (-10, -10), (-2, -11), (6, -10), (13, -7)]
        angles = [-0.78, -0.14, 0.0, 0.14, 0.30]
        seg1 = [10.0, 11.0, 12.5, 11.0, 8.5]
        seg2 = [9.0, 10.0, 11.0, 9.5, 7.0]

        index_tip = (cx, cy)
        for f in range(5):
            curl = max(0.0, min(1.0, curls[f]))
            d = angles[f]
            l1 = seg1[f] * scale * (1.0 - 0.58 * curl)
            l2 = seg2[f] * scale * (1.0 - 0.80 * curl)
            bend = curl * 0.85 if f == 0 else -curl * 0.08
            p0x, p0y = bases[f][0] * scale, bases[f][1] * scale
            p1x = p0x + math.sin(d + bend) * l1
            p1y = p0y - math.cos(d + bend) * l1
            p2x = p1x + math.sin(d + bend * 1.4) * l2
            p2y = p1y - math.cos(d + bend * 1.4) * l2
            if curl > 0.55 and f > 0:
                p2y += (curl - 0.55) * 14.0 * scale

            w0 = _rot(p0x, p0y, rot_rad)
            w1 = _rot(p1x, p1y, rot_rad)
            w2 = _rot(p2x, p2y, rot_rad)
            s0 = (cx + w0[0], cy + w0[1])
            s1 = (cx + w1[0], cy + w1[1])
            s2 = (cx + w2[0], cy + w2[1])

            hi = bool(hi_mask & (1 << f))
            col = accent if hi else bone
            w = (2.8 if hi else 2.2) * max(0.85, scale)
            self.create_line(s0[0], s0[1], s1[0], s1[1], fill=col, width=w, capstyle=tk.ROUND)
            self.create_line(s1[0], s1[1], s2[0], s2[1], fill=col, width=w, capstyle=tk.ROUND)
            tr = (3.0 if hi else 2.2) * max(0.85, scale)
            self.create_oval(s2[0] - tr, s2[1] - tr, s2[0] + tr, s2[1] + tr, fill=col, outline="")
            if f == 1:
                index_tip = s2
        return index_tip

    def _draw_pinch_side_hand(self, cx, cy, scale, idx_pinch, mid_pinch, active_col):
        palm = [
            cx - 28 * scale, cy + 16 * scale,
            cx - 6 * scale, cy + 18 * scale,
            cx + 2 * scale, cy + 2 * scale,
            cx - 6 * scale, cy - 12 * scale,
            cx - 26 * scale, cy - 4 * scale,
        ]
        self.create_polygon(palm, fill="#1E1E24", outline="#BEBEC6", width=1.4)
        bone = "#B4B4BC"
        meet_x = cx + 22 * scale
        meet_y = cy - 4 * scale
        p_amt = max(idx_pinch, mid_pinch)

        t0 = (cx - 8 * scale, cy + 14 * scale)
        t1 = (cx + 8 * scale, cy + _lerp(16, 6, p_amt) * scale)
        t2 = (meet_x, cy + _lerp(14, 0, p_amt) * scale)

        i0 = (cx - 4 * scale, cy - 9 * scale)
        i1 = (cx + 12 * scale, cy + _lerp(-18, -12, idx_pinch) * scale)
        i2 = (meet_x, cy + _lerp(-22, -3, idx_pinch) * scale)

        m0 = (cx - 1 * scale, cy - 4 * scale)
        m1 = (cx + 14 * scale, cy + _lerp(-12, -9, mid_pinch) * scale)
        m2 = (meet_x + 2 * scale, cy + _lerp(-14, -3, mid_pinch) * scale)

        i_col = active_col if idx_pinch > 0.25 else bone
        m_col = active_col if mid_pinch > 0.25 else "#787882"
        t_col = active_col if p_amt > 0.25 else bone

        self.create_line(*m0, *m1, *m2, fill=m_col, width=2.2, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        self.create_line(*i0, *i1, *i2, fill=i_col, width=2.4, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        self.create_line(*t0, *t1, *t2, fill=t_col, width=2.6, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        for pt, col, r in [(t2, t_col, 3.0), (i2, i_col, 3.0), (m2, m_col, 2.6)]:
            self.create_oval(pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r, fill=col, outline="")
        if p_amt > 0.78:
            rr = 7.0 + (p_amt - 0.78) * 34.0
            self.create_oval(meet_x - rr, meet_y - rr, meet_x + rr, meet_y + rr, outline=active_col, width=1.5)

    def _draw_caption(self, text, h):
        self.create_text(10, h - 10, anchor=tk.W, text=text, fill="#84848C", font=("Helvetica", 8, "bold"))

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), 240)
        h = max(self.winfo_height(), 96)
        cx, cy = w * 0.5, h * 0.46
        t = self._phase

        if self._kind == "gaze":
            ex, ey = cx - 56, cy
            look = math.sin(t * math.pi * 0.5)
            iris_y = ey + look * 7.0
            lid = abs(math.cos(((t - 4.35) / 0.30) * math.pi)) if 4.35 < t < 4.65 else 1.0
            eye_h = max(3.0, 26.0 * lid)
            self.create_oval(ex - 28, ey - eye_h * 0.5, ex + 28, ey + eye_h * 0.5, outline="#CDCDD4", width=1.6)
            if lid > 0.35:
                self.create_oval(ex - 6, iris_y - 6, ex + 6, iris_y + 6, fill="#FFFFFF", outline="")
                self.create_oval(ex - 2.5, iris_y - 2.5, ex + 2.5, iris_y + 2.5, fill="#0E0E11", outline="")
            self.create_line(ex + 38, ey, ex + 64, ey, fill="#5A5A62", width=1.2)
            px, py = cx + 22, cy - 26
            self.create_rectangle(px, py, px + 64, py + 52, outline="#34343C", width=1)
            offset = -look * 10.0
            for i in range(-1, 6):
                ly = py + 8 + i * 10 + offset
                if py + 3 <= ly <= py + 47:
                    lw = 34 if i % 3 == 0 else 48
                    self.create_rectangle(px + 8, ly, px + 8 + lw, ly + 3, fill="#BEBEC6", outline="")
            cap = (
                "BLINK  ->  SCROLL ROLLBACK"
                if lid <= 0.35
                else ("LOOK UP  ->  SCROLL UP" if look < -0.35 else ("LOOK DOWN  ->  SCROLL DOWN" if look > 0.35 else "CENTER  ->  DEADZONE"))
            )
            self._draw_caption(cap, h)
        elif self._kind == "cursor":
            bx, by, bw, bh = cx - 96, cy - 30, 192, 58
            self.create_rectangle(bx, by, bx + bw, by + bh, outline="#3A3A42", dash=(4, 3), width=1)
            clutch = t >= 3.4
            curl = min(1.0, (t - 3.4) / 0.35) if clutch else 0.0
            st = 3.4 if clutch else t
            cur_x = bx + 38 + (0.5 + 0.5 * math.sin(st * 1.85)) * (bw - 76)
            cur_y = by + 16 + (0.5 + 0.5 * math.cos(st * 1.35)) * 22
            hx = cur_x + ((t - 3.4) * 18.0 if clutch else 0.0)
            hy = cur_y + 20
            tip = self._draw_hand(
                hx, hy, 0.80,
                0.14 if clutch else math.sin(st * 1.85) * 0.12,
                [0.75, curl, 0.95, 0.95, 0.95],
                accent="#F59E0B" if clutch else "#FFFFFF",
                hi_mask=0 if clutch else 2,
            )
            dx, dy = (cur_x, cur_y) if clutch else tip
            if clutch:
                pr = 9 + (math.sin(t * 9.0) * 0.5 + 0.5) * 4.0
                self.create_oval(dx - pr, dy - pr, dx + pr, dy + pr, outline="#F59E0B", width=1.5)
            self.create_oval(dx - 3.5, dy - 3.5, dx + 3.5, dy + 3.5, fill="#F59E0B" if clutch else "#FFFFFF", outline="")
            self._draw_caption("CLOSED FIST  ->  CURSOR FROZEN" if clutch else "POINT INDEX FINGER  ->  MOVE CURSOR", h)
        elif self._kind == "pinch":
            is_drag = 1.8 <= t < 4.0
            is_right = t >= 4.0
            idx_p = 0.0
            mid_p = 0.0
            sx = 0.0
            if not is_drag and not is_right:
                idx_p = max(0.0, math.sin(t * math.pi * 1.1)) ** 1.6
            elif is_drag:
                idx_p = 1.0
                sx = ((t - 1.8) / 2.2) * 56.0 - 28.0
            else:
                mid_p = max(0.0, math.sin((t - 4.0) * math.pi)) ** 1.6
            if is_drag:
                self.create_rectangle(cx + sx + 18, cy - 14, cx + sx + 40, cy + 8, fill="#282830", outline="#FFFFFF", width=1.2)
            self._draw_pinch_side_hand(cx + sx - 6, cy + 2, 1.0, idx_p, mid_p, "#38BDF8" if is_right else "#FFFFFF")
            cap = (
                "THUMB + MIDDLE PINCH  ->  RIGHT CLICK"
                if is_right
                else ("PINCH HOLD + MOVE  ->  1:1 DRAG" if is_drag else "THUMB + INDEX PINCH  ->  LEFT CLICK")
            )
            self._draw_caption(cap, h)
        else:
            do_vol = t < 2.0
            do_bri = 2.0 <= t < 4.0
            vf = (0.25 + 0.65 * (0.5 + 0.5 * math.sin(t * math.pi))) if do_vol else 0.55
            bf = (0.25 + 0.65 * (0.5 + 0.5 * math.sin((t - 2.0) * math.pi))) if do_bri else 0.55
            # Mini vertical bars
            for bx, frac, col in [(18, vf, "#FFFFFF" if do_vol else "#5F5F68"), (w - 27, bf, "#FFFFFF" if do_bri else "#5F5F68")]:
                self.create_rectangle(bx, cy - 26, bx + 9, cy + 18, fill="#1C1C20", outline="")
                fh = 44 * frac
                self.create_rectangle(bx, cy + 18 - fh, bx + 9, cy + 18, fill=col, outline="")
            if do_vol:
                self._draw_hand(60, cy + 12 - vf * 22, 0.70, 0.0, [0.05, 0, 0, 0, 0], bone="#D7D7DE", hi_mask=31)
            elif do_bri:
                self._draw_hand(w - 60, cy + 12 - bf * 22, 0.70, 0.0, [0.05, 0, 0, 0, 0], bone="#D7D7DE", hi_mask=31)
            else:
                rot = math.sin((t - 4.0) * math.pi) * 0.78
                self.create_arc(cx - 34, cy - 32, cx + 34, cy + 36, start=20, extent=140, style=tk.ARC, outline="#3E3E48", dash=(2, 3), width=1.3)
                self._draw_hand(cx, cy + 6, 0.78, rot, [0.05, 0, 0, 0, 0], bone="#D7D7DE", hi_mask=31)
            cap = (
                "LEFT EDGE HAND UP/DOWN  ->  VOLUME"
                if do_vol
                else ("RIGHT EDGE HAND UP/DOWN  ->  BRIGHTNESS" if do_bri else "OPEN 5-FINGER PALM ROTATE  ->  CMD+TAB")
            )
            self._draw_caption(cap, h)


class AirDeskMacApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AirDesk Control Center")
        self.geometry("1080x720")
        self.minsize(960, 620)
        self.configure(bg=BG_ROOT)

        self._proc = None
        self._msg_queue = queue.SimpleQueue()
        self._active_tab = "Overview"
        self._reading_on = True
        self._gestures_on = True
        self._preview_on = False
        self._invert_on = False
        self._camera_released = False
        self._record_on = True
        self._res_after_id = None
        self._anim_after_id = None
        self._gesture_canvases = []
        self._start_ts = time.time()

        self._load_icon()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(200, self._start_engine)
        self.after(100, self._poll_engine_output)

    def _load_icon(self):
        candidates = [
            os.path.join(BASE_DIR, "assets", "airdesk_icon.png"),
            os.path.join(BASE_DIR, "airdesk_icon.png"),
        ]
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            candidates.insert(0, os.path.join(sys._MEIPASS, "airdesk_icon.png"))
        for icon_path in candidates:
            if os.path.exists(icon_path):
                try:
                    self._icon_img = tk.PhotoImage(file=icon_path)
                    self.iconphoto(True, self._icon_img)
                    return
                except Exception:
                    pass
        self._icon_img = None

    def _build_ui(self):
        # Top bar
        top = tk.Frame(self, bg=BG_ROOT, height=54)
        top.pack(fill=tk.X, side=tk.TOP)
        top.pack_propagate(False)
        tk.Frame(self, bg=BORDER, height=1).pack(fill=tk.X, side=tk.TOP)

        brand = tk.Frame(top, bg=BG_ROOT)
        brand.pack(side=tk.LEFT, padx=16)
        if self._icon_img is not None:
            try:
                small = self._icon_img.subsample(max(1, self._icon_img.width() // 32))
                self._brand_img = small
                tk.Label(brand, image=small, bg=BG_ROOT).pack(side=tk.LEFT, padx=(0, 8))
            except Exception:
                pass
        tk.Label(brand, text="AirDesk", bg=BG_ROOT, fg=TEXT_PRIMARY, font=("Helvetica", 13, "bold")).pack(side=tk.LEFT)

        right = tk.Frame(top, bg=BG_ROOT)
        right.pack(side=tk.RIGHT, padx=14)

        self._lbl_state = self._make_badge(right, "STARTING", COLOR_WARN)
        self._lbl_fps = self._make_badge(right, "0.0 FPS", TEXT_MUTED)
        self._lbl_rec = self._make_badge(right, "REC ON", "#EF4444")
        self._btn_top_reading = self._make_btn(right, "Reading: ON", lambda: self._send("toggle_pause"), active=True)
        self._btn_top_gestures = self._make_btn(right, "Gestures: ON", lambda: self._send("toggle_air_gestures"), active=True)
        self._btn_top_preview = self._make_btn(right, "Preview", lambda: self._send("toggle_preview"))
        self._make_btn(right, "Exit", self._on_close, fg="#FCA5A5", bg="#261414")

        # Body = sidebar + main content
        body = tk.Frame(self, bg=BG_ROOT)
        body.pack(fill=tk.BOTH, expand=True)

        sidebar = tk.Frame(body, bg=BG_SIDEBAR, width=180)
        sidebar.pack(side=tk.LEFT, fill=tk.Y)
        sidebar.pack_propagate(False)
        tk.Frame(body, bg=BORDER, width=1).pack(side=tk.LEFT, fill=tk.Y)

        tk.Label(sidebar, text="WORKSPACE", bg=BG_SIDEBAR, fg="#64646C", font=("Helvetica", 9, "bold")).pack(
            anchor=tk.W, padx=16, pady=(18, 8)
        )

        self._side_btns = {}
        for name in ("Overview", "Usage Guide", "Settings", "Console", "Resources"):
            b = tk.Button(
                sidebar,
                text=f"  {name}",
                anchor=tk.W,
                relief=tk.FLAT,
                bd=0,
                padx=10,
                pady=6,
                bg=BG_SIDEBAR,
                fg=TEXT_MUTED,
                activebackground="#1E1E24",
                activeforeground=TEXT_PRIMARY,
                font=("Helvetica", 11),
                command=lambda n=name: self._select_tab(n),
            )
            b.pack(fill=tk.X, padx=8, pady=2)
            self._side_btns[name] = b

        tk.Label(
            sidebar,
            text="●  100% Local\n    No cloud uploads",
            justify=tk.LEFT,
            bg=BG_SIDEBAR,
            fg="#71717A",
            font=("Helvetica", 9),
        ).pack(side=tk.BOTTOM, anchor=tk.W, padx=16, pady=16)

        self._content = tk.Frame(body, bg=BG_ROOT)
        self._content.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=24, pady=20)

        self._pages = {}
        self._pages["Overview"] = self._build_overview(self._content)
        self._pages["Usage Guide"] = self._build_usage(self._content)
        self._pages["Settings"] = self._build_settings(self._content)
        self._pages["Console"] = self._build_console(self._content)
        self._pages["Resources"] = self._build_resources(self._content)
        self._select_tab("Overview")

    def _make_badge(self, parent, text, fg):
        lbl = tk.Label(parent, text=text, bg=BG_CARD, fg=fg, padx=10, pady=4, font=("Helvetica", 9, "bold"))
        lbl.pack(side=tk.LEFT, padx=(0, 6))
        return lbl

    def _make_btn(self, parent, text, cmd, active=False, bg=None, fg=None):
        b = tk.Button(
            parent,
            text=text,
            command=cmd,
            relief=tk.FLAT,
            bd=0,
            padx=12,
            pady=5,
            bg=bg or (PILL_ACTIVE_BG if active else BG_CONTROL),
            fg=fg or (PILL_ACTIVE_FG if active else TEXT_PRIMARY),
            activebackground=PILL_ACTIVE_BG if active else "#2A2A31",
            activeforeground=PILL_ACTIVE_FG if active else TEXT_PRIMARY,
            font=("Helvetica", 10, "bold"),
            cursor="hand2",
        )
        b.pack(side=tk.LEFT, padx=(0, 6))
        return b

    def _card(self, parent, title):
        outer = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        tk.Label(outer, text=title, bg=BG_CARD, fg="#A1A1AA", font=("Helvetica", 10, "bold")).pack(
            anchor=tk.W, padx=16, pady=(12, 6)
        )
        tk.Frame(outer, bg="#1F1F24", height=1).pack(fill=tk.X, padx=16)
        return outer

    def _build_overview(self, parent):
        p = tk.Frame(parent, bg=BG_ROOT)
        tk.Label(p, text="Overview", bg=BG_ROOT, fg=TEXT_PRIMARY, font=("Helvetica", 20, "bold")).pack(anchor=tk.W)
        tk.Label(
            p,
            text="Monitor live gaze scrolling, direct cursor tracking, and hand gestures.",
            bg=BG_ROOT,
            fg=TEXT_MUTED,
            font=("Helvetica", 11),
        ).pack(anchor=tk.W, pady=(2, 16))

        row = tk.Frame(p, bg=BG_ROOT)
        row.pack(fill=tk.X, pady=(0, 14))
        row.columnconfigure(0, weight=1)
        row.columnconfigure(1, weight=1)

        eye = self._card(row, "Eye Gaze Scrolling")
        eye.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self._lbl_eye_status = self._info_line(eye, "Status: Starting...", TEXT_PRIMARY, bold=True)
        self._lbl_gaze_delta = self._info_line(eye, "Delta: +0.0000", TEXT_MUTED)
        self._lbl_head_pose = self._info_line(eye, "Head Pose: Pitch +0.0° | Yaw +0.0°", TEXT_MUTED)
        self._lbl_scroll_vel = self._info_line(eye, "Scroll Velocity: 0 u/s | Invert: OFF", TEXT_MUTED, pad_b=14)

        hand = self._card(row, "Hand Gestures & Cursor")
        hand.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self._lbl_hand_mode = self._info_line(hand, "Hand Mode: CURSOR", TEXT_PRIMARY, bold=True)
        self._lbl_cursor_lock = self._info_line(hand, "Cursor Hand Lock: Unlocked (-)", TEXT_MUTED)
        self._lbl_hands_detail = self._info_line(hand, "Detected Hands: None", TEXT_MUTED)
        self._lbl_last_gesture = self._info_line(hand, "Last Action: -", COLOR_OK, bold=True, pad_b=14)

        cal = self._card(p, "Calibration")
        cal.pack(fill=tk.X)
        btn_row = tk.Frame(cal, bg=BG_CARD)
        btn_row.pack(fill=tk.X, padx=16, pady=14)
        self._make_btn(btn_row, "Auto-Calibrate Gaze", lambda: self._send("auto_calibrate"), active=True)
        self._make_btn(btn_row, "Set Center Gaze", lambda: self._send("calibrate_center"))
        self._make_btn(btn_row, "Set Top Edge", lambda: self._send("calibrate_top"))
        self._make_btn(btn_row, "Set Bottom Edge", lambda: self._send("calibrate_bottom"))
        btn_row2 = tk.Frame(cal, bg=BG_CARD)
        btn_row2.pack(fill=tk.X, padx=16, pady=(0, 14))
        self._make_btn(btn_row2, "More Sensitive (DZ -)", lambda: self._send("narrow_dead_zone"))
        self._make_btn(btn_row2, "Less Sensitive (DZ +)", lambda: self._send("widen_dead_zone"))
        self._btn_preview = self._make_btn(btn_row2, "Camera Preview: OFF", lambda: self._send("toggle_preview"))
        self._make_btn(btn_row2, "Reset Hand Tracking", lambda: self._send("reset_hands"))
        return p

    def _info_line(self, parent, text, fg, bold=False, pad_b=4):
        lbl = tk.Label(
            parent,
            text=text,
            bg=BG_CARD,
            fg=fg,
            anchor=tk.W,
            font=("Helvetica", 11, "bold" if bold else "normal"),
        )
        lbl.pack(fill=tk.X, padx=16, pady=(6, pad_b))
        return lbl

    def _build_usage(self, parent):
        p = tk.Frame(parent, bg=BG_ROOT)
        tk.Label(p, text="Usage Guide", bg=BG_ROOT, fg=TEXT_PRIMARY, font=("Helvetica", 20, "bold")).pack(anchor=tk.W)
        tk.Label(
            p,
            text="Gestures, clicking, camera controls, and macOS shortcuts (Cmd+Tab).",
            bg=BG_ROOT,
            fg=TEXT_MUTED,
            font=("Helvetica", 11),
        ).pack(anchor=tk.W, pady=(2, 16))

        items = [
            ("Eye Gaze Scrolling", "gaze", "Look toward top or bottom of your monitor to scroll smoothly.\nToggle Reading Mode anytime to enable or fully stop face tracking."),
            ("Direct Cursor & Fist Clutch", "cursor", "Point 1 index finger to move the cursor directly.\nClose your hand into a fist to freeze the cursor and reposition."),
            ("Pinch Clicking & Drag", "pinch", "Thumb + Index pinch tap: Left Click.\nThumb + Index hold & move: 1:1 Drag.\nThumb + Middle pinch: Right Click."),
            ("Side Zones & Cmd+Tab", "zones", "Left edge hand up/down: Volume.\nRight edge hand up/down: Brightness (requires 'brightness' CLI).\n5-Finger Open Palm + Rotate: Cmd+Tab app switcher."),
        ]
        grid = tk.Frame(p, bg=BG_ROOT)
        grid.pack(fill=tk.BOTH, expand=True)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        for idx, (title, kind, body) in enumerate(items):
            c = self._card(grid, title)
            c.grid(row=idx // 2, column=idx % 2, sticky="nsew", padx=(0 if idx % 2 == 0 else 7, 7 if idx % 2 == 0 else 0), pady=(0, 12))
            canvas = GestureAnimCanvas(c, kind, height=104)
            canvas.pack(fill=tk.X, padx=16, pady=(12, 8))
            self._gesture_canvases.append(canvas)
            tk.Label(c, text=body, justify=tk.LEFT, bg=BG_CARD, fg=TEXT_MUTED, font=("Helvetica", 10)).pack(
                anchor=tk.W, padx=16, pady=(0, 14)
            )
        return p

    def _build_settings(self, parent):
        p = tk.Frame(parent, bg=BG_ROOT)
        tk.Label(p, text="Settings", bg=BG_ROOT, fg=TEXT_PRIMARY, font=("Helvetica", 20, "bold")).pack(anchor=tk.W)
        tk.Label(
            p,
            text="Manage local recording, camera access, and scroll direction.",
            bg=BG_ROOT,
            fg=TEXT_MUTED,
            font=("Helvetica", 11),
        ).pack(anchor=tk.W, pady=(2, 16))

        card = self._card(p, "Preferences")
        card.pack(fill=tk.X)

        def add_row(title, desc, buttons):
            r = tk.Frame(card, bg=BG_CARD)
            r.pack(fill=tk.X, padx=16, pady=12)
            left = tk.Frame(r, bg=BG_CARD)
            left.pack(side=tk.LEFT, fill=tk.X, expand=True)
            tk.Label(left, text=title, bg=BG_CARD, fg=TEXT_PRIMARY, font=("Helvetica", 11, "bold")).pack(anchor=tk.W)
            tk.Label(left, text=desc, bg=BG_CARD, fg=TEXT_MUTED, font=("Helvetica", 10)).pack(anchor=tk.W)
            right = tk.Frame(r, bg=BG_CARD)
            right.pack(side=tk.RIGHT)
            for label, cmd, active in buttons:
                b = self._make_btn(right, label, cmd, active=active)
                yield b

        self._btn_record = next(add_row(
            "Local Log Recording",
            "Saves events.jsonl and session.avi locally in recordings/. Never uploaded to the cloud.",
            [("Recording: ON", lambda: self._send("toggle_record"), True), ("Open Folder", self._open_recordings, False)],
        ))
        self._btn_camera = next(add_row(
            "Camera Access",
            "Release the webcam temporarily for FaceTime, Zoom, or other video apps.",
            [("Camera: ON", lambda: self._send("toggle_camera"), False)],
        ))
        self._btn_invert = next(add_row(
            "Scroll Direction",
            "Invert eye-gaze vertical scrolling direction.",
            [("Invert: OFF", lambda: self._send("toggle_invert"), False), ("Restart Engine", self._restart_engine, False)],
        ))
        return p

    def _build_console(self, parent):
        p = tk.Frame(parent, bg=BG_ROOT)
        tk.Label(p, text="Console", bg=BG_ROOT, fg=TEXT_PRIMARY, font=("Helvetica", 20, "bold")).pack(anchor=tk.W)
        card = self._card(p, "Engine Console")
        card.pack(fill=tk.BOTH, expand=True, pady=(12, 0))
        self._console = scrolledtext.ScrolledText(
            card, bg="#0E0E11", fg="#D4D4D8", insertbackground=TEXT_PRIMARY, font=("Menlo", 10), relief=tk.FLAT, bd=0
        )
        self._console.pack(fill=tk.BOTH, expand=True, padx=14, pady=12)
        return p

    def _build_resources(self, parent):
        p = tk.Frame(parent, bg=BG_ROOT)
        tk.Label(p, text="Resource Usage", bg=BG_ROOT, fg=TEXT_PRIMARY, font=("Helvetica", 20, "bold")).pack(anchor=tk.W)
        tk.Label(
            p,
            text="On-demand monitoring — sampled only while viewing this section.",
            bg=BG_ROOT,
            fg=TEXT_MUTED,
            font=("Helvetica", 11),
        ).pack(anchor=tk.W, pady=(2, 16))
        card = self._card(p, "Live Process Metrics")
        card.pack(fill=tk.X)
        self._lbl_res_cpu = self._info_line(card, "CPU Usage: -", TEXT_PRIMARY, bold=True)
        self._lbl_res_ram = self._info_line(card, "Memory (RAM): -", TEXT_PRIMARY, bold=True)
        self._lbl_res_meta = self._info_line(card, "Engine PID: -  ·  Uptime: 00:00:00", TEXT_MUTED, pad_b=14)
        return p

    def _select_tab(self, name):
        self._active_tab = name
        for k, page in self._pages.items():
            if k == name:
                page.pack(fill=tk.BOTH, expand=True)
            else:
                page.pack_forget()
        for k, b in self._side_btns.items():
            active = k == name
            b.configure(
                bg="#1E1E24" if active else BG_SIDEBAR,
                fg=TEXT_PRIMARY if active else TEXT_MUTED,
                font=("Helvetica", 11, "bold" if active else "normal"),
            )
        if name == "Resources":
            self._sample_resources()
        elif self._res_after_id is not None:
            self.after_cancel(self._res_after_id)
            self._res_after_id = None

        if name == "Usage Guide":
            if self._anim_after_id is None:
                self._tick_animations()
        elif self._anim_after_id is not None:
            self.after_cancel(self._anim_after_id)
            self._anim_after_id = None

    def _tick_animations(self):
        if self._active_tab != "Usage Guide":
            self._anim_after_id = None
            return
        for c in self._gesture_canvases:
            c.advance(0.033)
        self._anim_after_id = self.after(33, self._tick_animations)

    def _sample_resources(self):
        if self._active_tab != "Resources":
            self._res_after_id = None
            return
        pids = [os.getpid()]
        if self._proc and self._proc.poll() is None:
            pids.append(self._proc.pid)
        cpu_total = 0.0
        ram_mb = 0.0
        if sys.platform != "win32":
            try:
                pid_str = ",".join(str(pid) for pid in pids)
                out = subprocess.check_output(["ps", "-o", "pid=,%cpu=,rss=", "-p", pid_str], text=True)
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 3:
                        cpu_total += float(parts[1])
                        ram_mb += float(parts[2]) / 1024.0
            except Exception:
                pass
        up = int(time.time() - self._start_ts)
        self._lbl_res_cpu.configure(text=f"CPU Usage: {cpu_total:.1f}%")
        self._lbl_res_ram.configure(text=f"Memory (RAM): {ram_mb:.0f} MB")
        eng_pid = self._proc.pid if (self._proc and self._proc.poll() is None) else "-"
        self._lbl_res_meta.configure(
            text=f"Engine PID: {eng_pid}  ·  Uptime: {up // 3600:02d}:{(up % 3600) // 60:02d}:{up % 60:02d}"
        )
        self._res_after_id = self.after(1000, self._sample_resources)

    def _open_recordings(self):
        rec_dir = os.path.join(BASE_DIR, "recordings")
        os.makedirs(rec_dir, exist_ok=True)
        if sys.platform == "darwin":
            subprocess.Popen(["open", rec_dir])
        elif sys.platform == "win32":
            os.startfile(rec_dir)

    def _start_engine(self):
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--engine", "--background", "--control-stdin"]
        else:
            script_candidates = [
                os.path.join(BASE_DIR, "src", "engine", "airdesk.py"),
                os.path.join(BASE_DIR, "airdesk.py"),
            ]
            script = next((p for p in script_candidates if os.path.exists(p)), None)
            if script is None:
                self._log("ERROR: airdesk.py not found.\n")
                return
            cmd = [sys.executable, "-u", script, "--background", "--control-stdin"]
        self._proc = subprocess.Popen(
            cmd,
            cwd=BASE_DIR,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        threading.Thread(target=self._reader, args=(self._proc.stdout, False), daemon=True).start()
        threading.Thread(target=self._reader, args=(self._proc.stderr, True), daemon=True).start()
        self._log("Engine started.\n")

    def _restart_engine(self):
        self._stop_engine()
        self._start_engine()

    def _stop_engine(self):
        if self._proc and self._proc.poll() is None:
            try:
                self._send("quit")
                self._proc.wait(timeout=2.0)
            except Exception:
                self._proc.kill()
        self._proc = None

    def _send(self, cmd):
        if self._proc and self._proc.poll() is None and self._proc.stdin:
            try:
                self._proc.stdin.write(cmd + "\n")
                self._proc.stdin.flush()
            except Exception:
                pass

    def _reader(self, stream, is_err):
        for line in stream:
            self._msg_queue.put((is_err, line.rstrip("\n")))

    def _poll_engine_output(self):
        while not self._msg_queue.empty():
            is_err, line = self._msg_queue.get()
            self._handle_line(line, is_err)
        self.after(80, self._poll_engine_output)

    def _handle_line(self, line, is_err):
        if not is_err and line.startswith("TELEMETRY:"):
            parts = {}
            for chunk in line[10:].split("|"):
                if "=" in chunk:
                    k, v = chunk.split("=", 1)
                    parts[k] = v
            self._lbl_fps.configure(text=f"{parts.get('fps', '0.0')} FPS")
            self._lbl_eye_status.configure(text=f"Status: {parts.get('eye', '-')}")
            self._lbl_gaze_delta.configure(text=f"Delta: {parts.get('delta', '+0.0000')}")
            self._lbl_head_pose.configure(text=f"Head Pose: Pitch {parts.get('pitch', '0')}° | Yaw {parts.get('yaw', '0')}°")
            self._lbl_scroll_vel.configure(text=f"Scroll Velocity: {parts.get('vel', '0')} u/s | Invert: {parts.get('invert', 'OFF')}")
            self._lbl_cursor_lock.configure(text=f"Cursor Hand Lock: {parts.get('lock', '-')}")
            self._lbl_hands_detail.configure(text=f"Detected Hands: {parts.get('hands', 'None')}")
            self._lbl_last_gesture.configure(text=f"Last Action: {parts.get('action', '-')}")
            return
        if not is_err and line.startswith("STATE:"):
            st = line[6:].strip()
            self._lbl_state.configure(text=st, fg=COLOR_OK if st == "ACTIVE" else COLOR_WARN)
            reading = st != "PAUSED"
            self._reading_on = reading
            self._style_toggle(self._btn_top_reading, "Reading: ON" if reading else "Reading: OFF", reading)
            return
        if not is_err and line.startswith("AIRGESTURES:"):
            on = line[12:].strip() == "ON"
            self._gestures_on = on
            self._style_toggle(self._btn_top_gestures, "Gestures: ON" if on else "Gestures: OFF", on)
            return
        if not is_err and line.startswith("PREVIEW:"):
            on = line[8:].strip() == "ON"
            self._preview_on = on
            self._style_toggle(self._btn_preview, "Camera Preview: ON" if on else "Camera Preview: OFF", on)
            return
        if not is_err and line.startswith("RECORDING:"):
            on = line[10:].strip() == "ON"
            self._record_on = on
            self._lbl_rec.configure(text="REC ON" if on else "REC OFF", fg="#EF4444" if on else TEXT_MUTED)
            self._style_toggle(self._btn_record, "Recording: ON" if on else "Recording: OFF", on)
            return
        if not is_err and line.startswith("INVERT:"):
            on = line[7:].strip() == "ON"
            self._style_toggle(self._btn_invert, "Invert: ON" if on else "Invert: OFF", on)
            return
        if not is_err and line.startswith("CAMERA:"):
            rel = line[7:].strip() == "RELEASED"
            self._style_toggle(self._btn_camera, "Camera: FREE" if rel else "Camera: ON", not rel)
            return
        self._log(("[ERR] " if is_err else "") + line + "\n")

    def _style_toggle(self, btn, text, active):
        btn.configure(
            text=text,
            bg=PILL_ACTIVE_BG if active else BG_CONTROL,
            fg=PILL_ACTIVE_FG if active else TEXT_PRIMARY,
        )

    def _log(self, msg):
        self._console.insert(tk.END, msg)
        self._console.see(tk.END)

    def _on_close(self):
        if self._res_after_id is not None:
            self.after_cancel(self._res_after_id)
        if self._anim_after_id is not None:
            self.after_cancel(self._anim_after_id)
        self._stop_engine()
        self.destroy()


def _acquire_gui_lock():
    """Prevent multiple simultaneous GUI instances on macOS/Linux."""
    if sys.platform == "win32":
        return True
    try:
        import fcntl
        lock_file = open("/tmp/airdesk_mac_gui.lock", "w")
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Keep reference alive for process lifetime
        globals()["_AIRDESK_GUI_LOCK_FH"] = lock_file
        return True
    except OSError:
        return False


def _run_bundled_engine():
    """Dispatch frozen --engine subprocess straight into airdesk.main()."""
    if hasattr(sys, "_MEIPASS") and sys._MEIPASS not in sys.path:
        sys.path.insert(0, sys._MEIPASS)
    engine_dir = os.path.join(BASE_DIR, "src", "engine")
    if os.path.isdir(engine_dir) and engine_dir not in sys.path:
        sys.path.insert(0, engine_dir)
    import airdesk
    airdesk.main()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    if "--engine" in sys.argv:
        _run_bundled_engine()
    elif _acquire_gui_lock():
        AirDeskMacApp().mainloop()
