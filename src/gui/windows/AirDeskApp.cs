using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace AirDeskApp
{
    internal static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        private static void Main()
        {
            SetProcessDPIAware();

            bool createdNew;
            using (var mutex = new Mutex(true, "Local\\AirDeskTrayAppMutex", out createdNew))
            {
                if (!createdNew)
                {
                    MessageBox.Show(
                        "AirDesk is already running (check your taskbar or system tray).",
                        "AirDesk",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information
                    );
                    return;
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Application.Run(new MainForm());
            }
        }
    }

    internal sealed class GazeGaugeBar : Control
    {
        private double _delta;
        private double _upDead = 0.0085;
        private double _downDead = 0.014;
        private bool _inactive = true;

        public GazeGaugeBar()
        {
            SetStyle(
                ControlStyles.AllPaintingInWmPaint
                | ControlStyles.OptimizedDoubleBuffer
                | ControlStyles.ResizeRedraw
                | ControlStyles.UserPaint,
                true
            );
            Height = 20;
        }

        public void UpdateValues(double delta, double upDead, double downDead, bool inactive)
        {
            _delta = delta;
            _upDead = Math.Max(upDead, 0.001);
            _downDead = Math.Max(downDead, 0.001);
            _inactive = inactive;
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;

            Rectangle rect = new Rectangle(1, 2, Width - 3, Height - 5);
            if (rect.Width <= 10 || rect.Height <= 4)
                return;

            using (var bg = new SolidBrush(Color.FromArgb(15, 20, 30)))
                g.FillRectangle(bg, rect);

            double maxRange = Math.Max(_upDead, _downDead) * 2.8;
            int centerX = rect.X + rect.Width / 2;

            int leftDeadX = centerX - (int)Math.Round((_upDead / maxRange) * (rect.Width / 2.0));
            int rightDeadX = centerX + (int)Math.Round((_downDead / maxRange) * (rect.Width / 2.0));
            leftDeadX = Math.Max(rect.X, leftDeadX);
            rightDeadX = Math.Min(rect.Right, rightDeadX);

            using (var deadBrush = new SolidBrush(Color.FromArgb(38, 48, 64)))
                g.FillRectangle(deadBrush, leftDeadX, rect.Y + 1, Math.Max(2, rightDeadX - leftDeadX), rect.Height - 2);

            using (var centerPen = new Pen(Color.FromArgb(100, 116, 139), 1))
                g.DrawLine(centerPen, centerX, rect.Y, centerX, rect.Bottom);

            double clamped = Math.Max(-maxRange, Math.Min(maxRange, _delta));
            int markerX = centerX + (int)Math.Round((clamped / maxRange) * (rect.Width / 2.0));
            markerX = Math.Max(rect.X + 4, Math.Min(rect.Right - 4, markerX));

            Color dotColor = _inactive
                ? Color.FromArgb(148, 163, 184)
                : (_delta < -_upDead || _delta > _downDead)
                    ? Color.FromArgb(46, 204, 113)
                    : Color.FromArgb(56, 189, 248);

            using (var dotBrush = new SolidBrush(dotColor))
                g.FillEllipse(dotBrush, markerX - 5, rect.Y + (rect.Height / 2) - 5, 10, 10);

            using (var borderPen = new Pen(Color.FromArgb(51, 65, 85), 1))
                g.DrawRectangle(borderPen, rect);
        }
    }

    internal sealed class MetricBarControl : Control
    {
        private double _fraction;

        public MetricBarControl()
        {
            SetStyle(
                ControlStyles.AllPaintingInWmPaint
                | ControlStyles.OptimizedDoubleBuffer
                | ControlStyles.ResizeRedraw
                | ControlStyles.UserPaint,
                true
            );
            Height = 8;
        }

        public void SetFraction(double fraction)
        {
            if (double.IsNaN(fraction) || double.IsInfinity(fraction))
                fraction = 0.0;
            _fraction = Math.Max(0.0, Math.Min(1.0, fraction));
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;

            int h = Math.Max(4, Height - 2);
            int w = Math.Max(8, Width - 2);
            Rectangle track = new Rectangle(0, 1, w, h);

            using (var trackBrush = new SolidBrush(Color.FromArgb(28, 28, 32)))
                g.FillRectangle(trackBrush, track);

            int fillW = (int)Math.Round(w * _fraction);
            if (fillW > 0)
            {
                Color fillColor = _fraction >= 0.85
                    ? Color.FromArgb(248, 113, 113)
                    : Color.White;
                using (var fillBrush = new SolidBrush(fillColor))
                    g.FillRectangle(fillBrush, 0, 1, fillW, h);
            }
        }
    }

    internal enum GestureAnimKind
    {
        GazeScroll,
        CursorClutch,
        PinchClick,
        SideZonesAltTab
    }

    internal sealed class GestureAnimPanel : Control
    {
        private readonly GestureAnimKind _kind;
        private double _phase;

        public GestureAnimPanel(GestureAnimKind kind)
        {
            _kind = kind;
            SetStyle(
                ControlStyles.AllPaintingInWmPaint
                | ControlStyles.OptimizedDoubleBuffer
                | ControlStyles.ResizeRedraw
                | ControlStyles.UserPaint,
                true
            );
            Height = 96;
            BackColor = Color.FromArgb(14, 14, 17);
        }

        public void Advance(double deltaSec)
        {
            _phase = (_phase + deltaSec) % 6.0;
            Invalidate();
        }

        private static float Lerp(float a, float b, float t)
        {
            return a + (b - a) * Math.Max(0f, Math.Min(1f, t));
        }

        private static PointF Rotate(PointF p, float angleRad)
        {
            float c = (float)Math.Cos(angleRad);
            float s = (float)Math.Sin(angleRad);
            return new PointF(p.X * c - p.Y * s, p.X * s + p.Y * c);
        }

        /// <summary>
        /// Draws a minimalist articulated 2D hand centered near its palm at (cx, cy).
        /// Curl values: 0 = fully extended straight finger, 1 = curled into palm (fist).
        /// </summary>
        private static PointF DrawHand(
            Graphics g,
            float cx,
            float cy,
            float scale,
            float rotationRad,
            float thumbCurl,
            float indexCurl,
            float middleCurl,
            float ringCurl,
            float pinkyCurl,
            Color boneColor,
            Color accentTipColor,
            int highlightFingerMask)
        {
            // Local coords: +Y is down toward wrist, -Y is up toward fingertips
            // Palm base polygon (wrist-to-knuckles)
            PointF[] localPalm =
            {
                new PointF(-12f * scale,  16f * scale),
                new PointF( 12f * scale,  16f * scale),
                new PointF( 16f * scale,  -4f * scale),
                new PointF(  6f * scale, -11f * scale),
                new PointF( -7f * scale, -11f * scale),
                new PointF(-16f * scale,  -4f * scale)
            };
            PointF[] worldPalm = new PointF[localPalm.Length];
            for (int i = 0; i < localPalm.Length; i++)
            {
                PointF r = Rotate(localPalm[i], rotationRad);
                worldPalm[i] = new PointF(cx + r.X, cy + r.Y);
            }

            using (var palmFill = new SolidBrush(Color.FromArgb(30, 30, 36)))
                g.FillPolygon(palmFill, worldPalm);
            using (var palmPen = new Pen(boneColor, Math.Max(1.3f, 1.5f * scale)))
                g.DrawPolygon(palmPen, worldPalm);

            // Wrist stub
            PointF wl = Rotate(new PointF(-9f * scale, 16f * scale), rotationRad);
            PointF wr = Rotate(new PointF( 9f * scale, 16f * scale), rotationRad);
            PointF wlb = Rotate(new PointF(-8f * scale, 26f * scale), rotationRad);
            PointF wrb = Rotate(new PointF( 8f * scale, 26f * scale), rotationRad);
            using (var wristPen = new Pen(Color.FromArgb(72, 72, 82), Math.Max(1.1f, 1.3f * scale)))
            {
                g.DrawLine(wristPen, cx + wl.X, cy + wl.Y, cx + wlb.X, cy + wlb.Y);
                g.DrawLine(wristPen, cx + wr.X, cy + wr.Y, cx + wrb.X, cy + wrb.Y);
            }

            // Finger definitions: base, baseAngle (radians from straight up), lengths, curl, bit
            float[] curls = { thumbCurl, indexCurl, middleCurl, ringCurl, pinkyCurl };
            PointF[] bases =
            {
                new PointF(-14f * scale,   6f * scale), // Thumb
                new PointF(-10f * scale, -10f * scale), // Index
                new PointF( -2f * scale, -11f * scale), // Middle
                new PointF(  6f * scale, -10f * scale), // Ring
                new PointF( 13f * scale,  -7f * scale)  // Pinky
            };
            float[] baseAngles = { -0.78f, -0.14f, 0.0f, 0.14f, 0.30f };
            float[] seg1 = { 10f * scale, 11f * scale, 12.5f * scale, 11f * scale,  8.5f * scale };
            float[] seg2 = {  9f * scale, 10f * scale, 11.0f * scale,  9.5f * scale, 7.0f * scale };

            PointF indexTip = new PointF(cx, cy);
            for (int f = 0; f < 5; f++)
            {
                float curl = Math.Max(0f, Math.Min(1f, curls[f]));
                // When curling, fingers bend inward toward palm center (shorten vertically)
                float dir = baseAngles[f];
                float len1 = seg1[f] * (1f - 0.58f * curl);
                float len2 = seg2[f] * (1f - 0.80f * curl);

                float bend = (f == 0) ? curl * 0.85f : -curl * 0.08f;
                PointF p0 = bases[f];
                PointF p1 = new PointF(
                    p0.X + (float)Math.Sin(dir + bend) * len1,
                    p0.Y - (float)Math.Cos(dir + bend) * len1
                );
                PointF p2 = new PointF(
                    p1.X + (float)Math.Sin(dir + bend * 1.4f) * len2,
                    p1.Y - (float)Math.Cos(dir + bend * 1.4f) * len2
                );
                if (curl > 0.55f && f > 0)
                    p2.Y += (curl - 0.55f) * 14f * scale;

                PointF wp0 = Rotate(p0, rotationRad);
                PointF wp1 = Rotate(p1, rotationRad);
                PointF wp2 = Rotate(p2, rotationRad);

                PointF s0 = new PointF(cx + wp0.X, cy + wp0.Y);
                PointF s1 = new PointF(cx + wp1.X, cy + wp1.Y);
                PointF s2 = new PointF(cx + wp2.X, cy + wp2.Y);

                bool hi = (highlightFingerMask & (1 << f)) != 0;
                Color fColor = hi ? accentTipColor : boneColor;
                float strokeW = hi ? Math.Max(2.2f, 2.8f * scale) : Math.Max(1.8f, 2.4f * scale);
                using (var fp = new Pen(fColor, strokeW) { StartCap = LineCap.Round, EndCap = LineCap.Round })
                {
                    g.DrawLine(fp, s0, s1);
                    g.DrawLine(fp, s1, s2);
                }

                // Joint & fingertip dots
                float jr = Math.Max(1.6f, 1.9f * scale);
                using (var jb = new SolidBrush(Color.FromArgb(14, 14, 17)))
                {
                    g.FillEllipse(jb, s1.X - jr * 0.6f, s1.Y - jr * 0.6f, jr * 1.2f, jr * 1.2f);
                }
                float tr = hi ? Math.Max(2.6f, 3.2f * scale) : Math.Max(2.0f, 2.3f * scale);
                using (var tb = new SolidBrush(fColor))
                    g.FillEllipse(tb, s2.X - tr, s2.Y - tr, tr * 2f, tr * 2f);

                if (f == 1)
                    indexTip = s2;
            }
            return indexTip;
        }

        private static void DrawPinchSideHand(
            Graphics g,
            float cx,
            float cy,
            float scale,
            float indexPinch,
            float middlePinch,
            Color activeColor)
        {
            // Wrist + palm silhouette pointing right-up
            PointF[] palm =
            {
                new PointF(cx - 28f * scale, cy + 16f * scale),
                new PointF(cx -  6f * scale, cy + 18f * scale),
                new PointF(cx +  2f * scale, cy +  2f * scale),
                new PointF(cx -  6f * scale, cy - 12f * scale),
                new PointF(cx - 26f * scale, cy -  4f * scale)
            };
            using (var pf = new SolidBrush(Color.FromArgb(30, 30, 36)))
                g.FillPolygon(pf, palm);
            using (var pp = new Pen(Color.FromArgb(190, 190, 198), 1.4f))
                g.DrawPolygon(pp, palm);

            Color bone = Color.FromArgb(180, 180, 188);

            // Thumb curving up toward pinch meeting point
            float meetX = cx + 22f * scale;
            float meetY = cy - 4f * scale;
            float pAmt = Math.Max(indexPinch, middlePinch);
            PointF thumbBase = new PointF(cx - 8f * scale, cy + 14f * scale);
            PointF thumbMid = new PointF(cx + 8f * scale, cy + Lerp(16f, 6f, pAmt) * scale);
            PointF thumbTip = new PointF(meetX, cy + Lerp(14f, 0f, pAmt) * scale);

            // Index finger
            PointF idxBase = new PointF(cx - 4f * scale, cy - 9f * scale);
            PointF idxMid = new PointF(cx + 12f * scale, cy + Lerp(-18f, -12f, indexPinch) * scale);
            PointF idxTip = new PointF(meetX, cy + Lerp(-22f, -3f, indexPinch) * scale);

            // Middle finger (extends slightly behind/above unless middle-pinching)
            PointF midBase = new PointF(cx - 1f * scale, cy - 4f * scale);
            PointF midMid = new PointF(cx + 14f * scale, cy + Lerp(-12f, -9f, middlePinch) * scale);
            PointF midTip = new PointF(meetX + 2f * scale, cy + Lerp(-14f, -3f, middlePinch) * scale);

            Color idxCol = indexPinch > 0.25f ? activeColor : bone;
            Color midCol = middlePinch > 0.25f ? activeColor : Color.FromArgb(120, 120, 130);
            Color thmCol = pAmt > 0.25f ? activeColor : bone;

            using (var mp = new Pen(midCol, 2.2f) { StartCap = LineCap.Round, EndCap = LineCap.Round })
            {
                g.DrawLine(mp, midBase, midMid);
                g.DrawLine(mp, midMid, midTip);
            }
            using (var ip = new Pen(idxCol, 2.4f) { StartCap = LineCap.Round, EndCap = LineCap.Round })
            {
                g.DrawLine(ip, idxBase, idxMid);
                g.DrawLine(ip, idxMid, idxTip);
            }
            using (var tp = new Pen(thmCol, 2.6f) { StartCap = LineCap.Round, EndCap = LineCap.Round })
            {
                g.DrawLine(tp, thumbBase, thumbMid);
                g.DrawLine(tp, thumbMid, thumbTip);
            }

            using (var tb = new SolidBrush(thmCol))
                g.FillEllipse(tb, thumbTip.X - 3f, thumbTip.Y - 3f, 6f, 6f);
            using (var ib = new SolidBrush(idxCol))
                g.FillEllipse(ib, idxTip.X - 3f, idxTip.Y - 3f, 6f, 6f);
            using (var mb = new SolidBrush(midCol))
                g.FillEllipse(mb, midTip.X - 2.6f, midTip.Y - 2.6f, 5.2f, 5.2f);

            if (pAmt > 0.78f)
            {
                float r = 7f + (pAmt - 0.78f) * 34f;
                using (var rp = new Pen(activeColor, 1.5f))
                    g.DrawEllipse(rp, meetX - r, meetY - r, r * 2f, r * 2f);
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;

            var bgRect = new Rectangle(0, 0, Width - 1, Height - 1);
            using (var bg = new SolidBrush(Color.FromArgb(14, 14, 17)))
                g.FillRectangle(bg, bgRect);
            using (var border = new Pen(Color.FromArgb(34, 34, 39), 1))
                g.DrawRectangle(border, bgRect);

            if (Width < 120 || Height < 60)
                return;

            float cx = Width * 0.5f;
            float cy = Height * 0.5f;
            double t = _phase; // 0..6s loop

            if (_kind == GestureAnimKind.GazeScroll)
            {
                float ex = cx - 56f;
                float ey = cy - 4f;
                double look = Math.Sin(t * Math.PI * 0.5); // -1 up .. +1 down
                float irisY = ey + (float)(look * 7.0);
                // Subtle quick blink around t = 4.5s
                float lidScale = (t > 4.35 && t < 4.65)
                    ? (float)Math.Abs(Math.Cos(((t - 4.35) / 0.30) * Math.PI))
                    : 1.0f;
                float eyeH = Math.Max(3f, 26f * lidScale);

                using (var eyePen = new Pen(Color.FromArgb(205, 205, 212), 1.6f))
                    g.DrawEllipse(eyePen, ex - 28f, ey - eyeH * 0.5f, 56f, eyeH);
                if (lidScale > 0.35f)
                {
                    using (var iris = new SolidBrush(Color.White))
                        g.FillEllipse(iris, ex - 6f, irisY - 6f, 12f, 12f);
                    using (var pupil = new SolidBrush(Color.FromArgb(14, 14, 17)))
                        g.FillEllipse(pupil, ex - 2.5f, irisY - 2.5f, 5f, 5f);
                }

                using (var arrowPen = new Pen(Color.FromArgb(90, 90, 98), 1.2f))
                    g.DrawLine(arrowPen, ex + 38f, ey, ex + 64f, ey);

                float px = cx + 22f;
                float py = cy - 30f;
                using (var pagePen = new Pen(Color.FromArgb(52, 52, 60), 1f))
                    g.DrawRectangle(pagePen, px, py, 64f, 52f);
                g.SetClip(new RectangleF(px + 2f, py + 2f, 60f, 48f));
                float offset = (float)(-look * 12.0);
                using (var lineBrush = new SolidBrush(Color.FromArgb(190, 190, 198)))
                {
                    for (int i = -2; i <= 6; i++)
                    {
                        float ly = py + 8f + i * 11f + offset;
                        float lw = (i % 3 == 0) ? 34f : 48f;
                        g.FillRectangle(lineBrush, px + 8f, ly, lw, 3f);
                    }
                }
                g.ResetClip();

                string cap = lidScale <= 0.35f
                    ? "BLINK  ->  SCROLL ROLLBACK"
                    : (look < -0.35 ? "LOOK UP  ->  SCROLL UP" : (look > 0.35 ? "LOOK DOWN  ->  SCROLL DOWN" : "CENTER  ->  DEADZONE"));
                DrawCaption(g, cap, 10f, Height - 18f);
            }
            else if (_kind == GestureAnimKind.CursorClutch)
            {
                // Active tracking box + articulated hand pointing index -> curling into fist clutch
                float bx = cx - 96f;
                float by = cy - 34f;
                float bw = 192f;
                float bh = 58f;
                using (var boxPen = new Pen(Color.FromArgb(58, 58, 66), 1f) { DashStyle = DashStyle.Dash })
                    g.DrawRectangle(boxPen, bx, by, bw, bh);

                bool clutch = t >= 3.4;
                float curl = clutch ? Math.Min(1f, (float)((t - 3.4) / 0.35)) : 0f;
                float sampleT = clutch ? 3.4f : (float)t;
                float curX = bx + 38f + (float)(0.5 + 0.5 * Math.Sin(sampleT * 1.85)) * (bw - 76f);
                float curY = by + 16f + (float)(0.5 + 0.5 * Math.Cos(sampleT * 1.35)) * 22f;

                float handShiftX = clutch ? (float)((t - 3.4) * 18.0) : 0f;
                float handX = curX + handShiftX;
                float handY = curY + 20f;

                PointF tip = DrawHand(
                    g,
                    handX,
                    handY,
                    0.82f,
                    clutch ? 0.14f : (float)(Math.Sin(sampleT * 1.85) * 0.12),
                    0.75f,
                    curl,
                    0.95f,
                    0.95f,
                    0.95f,
                    Color.FromArgb(182, 182, 190),
                    clutch ? Color.FromArgb(245, 158, 11) : Color.White,
                    clutch ? 0 : 2
                );

                float dotX = clutch ? curX : tip.X;
                float dotY = clutch ? curY : tip.Y;
                if (clutch)
                {
                    float pulse = 9f + (float)((Math.Sin(t * 9.0) * 0.5 + 0.5) * 4.0);
                    using (var lockPen = new Pen(Color.FromArgb(245, 158, 11), 1.5f))
                        g.DrawEllipse(lockPen, dotX - pulse, dotY - pulse, pulse * 2f, pulse * 2f);
                }
                using (var dot = new SolidBrush(clutch ? Color.FromArgb(245, 158, 11) : Color.White))
                    g.FillEllipse(dot, dotX - 3.5f, dotY - 3.5f, 7f, 7f);

                DrawCaption(g, clutch ? "CLOSED FIST  ->  CURSOR FROZEN (REPOSITION)" : "POINT INDEX FINGER  ->  MOVE CURSOR", 10f, Height - 18f);
            }
            else if (_kind == GestureAnimKind.PinchClick)
            {
                // 0..1.8: Left click pinch tap; 1.8..4.0: Pinch hold & drag card; 4.0..6.0: Middle pinch right click
                bool isDrag = t >= 1.8 && t < 4.0;
                bool isRight = t >= 4.0;

                float idxPinch = 0f;
                float midPinch = 0f;
                float shiftX = 0f;
                if (!isDrag && !isRight)
                    idxPinch = (float)Math.Pow(Math.Max(0.0, Math.Sin(t * Math.PI * 1.1)), 1.6);
                else if (isDrag)
                {
                    idxPinch = 1.0f;
                    shiftX = (float)(((t - 1.8) / 2.2) * 56.0 - 28.0);
                }
                else
                    midPinch = (float)Math.Pow(Math.Max(0.0, Math.Sin((t - 4.0) * Math.PI * 1.0)), 1.6);

                if (isDrag)
                {
                    // Draggable mini item sliding with hand
                    using (var dragBrush = new SolidBrush(Color.FromArgb(40, 40, 48)))
                        g.FillRectangle(dragBrush, cx + shiftX + 18f, cy - 16f, 22f, 22f);
                    using (var dragPen = new Pen(Color.White, 1.2f))
                        g.DrawRectangle(dragPen, cx + shiftX + 18f, cy - 16f, 22f, 22f);
                }

                DrawPinchSideHand(
                    g,
                    cx + shiftX - 6f,
                    cy - 2f,
                    1.02f,
                    idxPinch,
                    midPinch,
                    isRight ? Color.FromArgb(56, 189, 248) : Color.White
                );

                string cap = isRight
                    ? "THUMB + MIDDLE PINCH  ->  RIGHT CLICK"
                    : (isDrag ? "PINCH HOLD + MOVE HAND  ->  1:1 DRAG" : "THUMB + INDEX PINCH  ->  LEFT CLICK");
                DrawCaption(g, cap, 10f, Height - 18f);
            }
            else
            {
                // 0..2: Hand on left edge adjusts Volume; 2..4: Hand on right edge adjusts Brightness; 4..6: 5-finger palm rotates Alt+Tab
                bool doVol = t < 2.0;
                bool doBri = t >= 2.0 && t < 4.0;
                float volFrac = doVol ? (float)(0.25 + 0.65 * (0.5 + 0.5 * Math.Sin(t * Math.PI))) : 0.55f;
                float briFrac = doBri ? (float)(0.25 + 0.65 * (0.5 + 0.5 * Math.Sin((t - 2.0) * Math.PI))) : 0.55f;

                DrawMiniBar(g, 18f, cy - 28f, 9f, 44f, volFrac, doVol ? Color.White : Color.FromArgb(95, 95, 104));
                DrawMiniBar(g, Width - 27f, cy - 28f, 9f, 44f, briFrac, doBri ? Color.White : Color.FromArgb(95, 95, 104));

                if (doVol)
                {
                    float hy = cy + 10f - volFrac * 24f;
                    DrawHand(g, 60f, hy, 0.72f, 0.0f, 0.05f, 0.0f, 0.0f, 0.0f, 0.0f, Color.FromArgb(215, 215, 222), Color.White, 31);
                }
                else if (doBri)
                {
                    float hy = cy + 10f - briFrac * 24f;
                    DrawHand(g, Width - 60f, hy, 0.72f, 0.0f, 0.05f, 0.0f, 0.0f, 0.0f, 0.0f, Color.FromArgb(215, 215, 222), Color.White, 31);
                }
                else
                {
                    float rot = (float)(Math.Sin((t - 4.0) * Math.PI) * 0.78);
                    using (var arcPen = new Pen(Color.FromArgb(62, 62, 72), 1.3f) { DashStyle = DashStyle.Dot })
                        g.DrawArc(arcPen, cx - 34f, cy - 34f, 68f, 68f, 200f, 140f);
                    DrawHand(g, cx, cy + 4f, 0.80f, rot, 0.05f, 0.0f, 0.0f, 0.0f, 0.0f, Color.FromArgb(215, 215, 222), Color.White, 31);
                }

                string cap = doVol
                    ? "LEFT EDGE HAND UP/DOWN  ->  VOLUME"
                    : (doBri ? "RIGHT EDGE HAND UP/DOWN  ->  BRIGHTNESS" : "OPEN 5-FINGER PALM ROTATE  ->  ALT+TAB");
                DrawCaption(g, cap, 10f, Height - 18f);
            }
        }

        private static void DrawMiniBar(Graphics g, float x, float y, float w, float h, float frac, Color fill)
        {
            using (var tb = new SolidBrush(Color.FromArgb(28, 28, 32)))
                g.FillRectangle(tb, x, y, w, h);
            float fh = h * Math.Max(0f, Math.Min(1f, frac));
            using (var fb = new SolidBrush(fill))
                g.FillRectangle(fb, x, y + (h - fh), w, fh);
        }

        private static void DrawCaption(Graphics g, string text, float x, float y)
        {
            using (var font = new Font("Segoe UI", 7.3f, FontStyle.Bold))
            using (var brush = new SolidBrush(Color.FromArgb(132, 132, 140)))
                g.DrawString(text, font, brush, x, y);
        }
    }

    internal sealed class RoundedCardPanel : Panel
    {
        private readonly int _radius;
        private readonly Color _borderColor;

        public RoundedCardPanel(Color backColor, int radius, Color borderColor)
        {
            _radius = radius;
            _borderColor = borderColor;
            BackColor = backColor;
            SetStyle(
                ControlStyles.AllPaintingInWmPaint
                | ControlStyles.OptimizedDoubleBuffer
                | ControlStyles.ResizeRedraw
                | ControlStyles.UserPaint,
                true
            );
            DoubleBuffered = true;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            if (Width < _radius * 2 + 2 || Height < _radius * 2 + 2)
                return;

            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(Parent != null ? Parent.BackColor : BackColor);

            var rect = new Rectangle(0, 0, Width - 1, Height - 1);
            using (var path = BuildRoundRect(rect, _radius))
            using (var fill = new SolidBrush(BackColor))
            using (var pen = new Pen(_borderColor, 1))
            {
                g.FillPath(fill, path);
                g.DrawPath(pen, path);
            }
        }

        private static GraphicsPath BuildRoundRect(Rectangle r, int radius)
        {
            int d = radius * 2;
            var path = new GraphicsPath();
            path.AddArc(r.X, r.Y, d, d, 180, 90);
            path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }
    }

    internal sealed class MainForm : Form
    {
        private const int MaxConsoleLines = 1500;

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool DestroyIcon(IntPtr hIcon);

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Auto)]
        private struct MemoryStatusEx
        {
            public uint dwLength;
            public uint dwMemoryLoad;
            public ulong ullTotalPhys;
            public ulong ullAvailPhys;
            public ulong ullTotalPageFile;
            public ulong ullAvailPageFile;
            public ulong ullTotalVirtual;
            public ulong ullAvailVirtual;
            public ulong ullAvailExtendedVirtual;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Auto, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GlobalMemoryStatusEx(ref MemoryStatusEx lpBuffer);

        private static readonly Color BgRoot = Color.FromArgb(11, 11, 13);       // #0B0B0D
        private static readonly Color BgSidebar = Color.FromArgb(17, 17, 20);    // #111114
        private static readonly Color BgCard = Color.FromArgb(20, 20, 23);       // #141417
        private static readonly Color BgControl = Color.FromArgb(28, 28, 32);    // #1C1C20
        private static readonly Color BorderHairline = Color.FromArgb(38, 38, 43); // #26262B
        private static readonly Color DividerLine = Color.FromArgb(31, 31, 36);  // #1F1F24
        private static readonly Color TextPrimary = Color.White;
        private static readonly Color TextMuted = Color.FromArgb(142, 142, 147); // #8E8E93
        private static readonly Color PillActiveBg = Color.White;
        private static readonly Color PillActiveFg = Color.FromArgb(11, 11, 13);

        private readonly NotifyIcon _trayIcon;
        private readonly ToolStripMenuItem _trayStatusItem;
        private readonly ToolStripMenuItem _trayPauseItem;
        private readonly ToolStripMenuItem _trayAirGesturesItem;
        private readonly ToolStripMenuItem _trayPreviewItem;
        private readonly ToolStripMenuItem _trayInvertItem;
        private readonly ToolStripMenuItem _trayCameraItem;
        private readonly ToolStripMenuItem _trayRecordItem;
        private readonly ToolStripMenuItem _trayStartupItem;

        private readonly Icon _activeIcon;
        private readonly Icon _pausedIcon;
        private readonly Icon _stoppedIcon;

        // Header controls
        private Label _lblStateBadge;
        private Label _lblFpsBadge;
        private Label _lblRecBadge;
        private Button _btnTopPause;
        private Button _btnTopAirGestures;
        private Button _btnTopPreview;

        // Navigation tabs (left sidebar only)
        private const int UsageTabIndex = 1;
        private const int ResourcesTabIndex = 4;
        private readonly Button[] _sideButtons = new Button[5];
        private readonly Panel[] _tabPanels = new Panel[5];
        private int _activeTabIndex;
        private readonly List<GestureAnimPanel> _gestureAnims = new List<GestureAnimPanel>();
        private System.Windows.Forms.Timer _usageAnimTimer;

        // Telemetry labels
        private Label _lblEyeStatus;
        private Label _lblGazeDelta;
        private Label _lblHeadPose;
        private Label _lblScrollVel;
        private GazeGaugeBar _gazeGauge;

        private Label _lblHandMode;
        private Label _lblCursorLock;
        private Label _lblFingerTilt;
        private Label _lblAltTabState;
        private Label _lblHandsDetail;
        private Label _lblLastGesture;

        // Resource usage controls & sampling state
        private System.Windows.Forms.Timer _resourceTimer;
        private Label _lblResCpuValue;
        private Label _lblResCpuSub;
        private MetricBarControl _barResCpu;
        private Label _lblResRamValue;
        private Label _lblResRamSub;
        private MetricBarControl _barResRam;
        private Label _lblResMeta;
        private Label _lblResPeak;
        private Label _lblResMonitorState;
        private TimeSpan _prevGuiCpu = TimeSpan.Zero;
        private TimeSpan _prevEngineCpu = TimeSpan.Zero;
        private int _prevEnginePid = -1;
        private DateTime _prevSampleUtc = DateTime.MinValue;
        private double _peakTotalRamMb;
        private ulong _totalSysRamBytes;
        private readonly DateTime _appStartUtc = DateTime.UtcNow;

        // Action buttons
        private Button _btnInvert;
        private Button _btnPreview;
        private Button _btnCamera;
        private Button _btnRecord;
        private Button _btnStartup;
        private bool _airGesturesOn = true;
        private bool _cameraReleased;
        private bool _recordOn = true;

        // Console controls
        private RichTextBox _consoleBox;
        private TextBox _cmdInput;
        private CheckBox _chkAutoScroll;
        private CheckBox _chkRawTelemetry;
        private Label _lblConsoleCount;
        private int _consoleLineCount;
        private bool _minimizedTipShown;

        private Process _engineProcess;
        private StreamWriter _engineInput;
        private bool _exiting;
        private bool _isPaused;
        private bool _previewOn;
        private bool _invertOn;
        private string _handMode = "CURSOR";
        private string _currentState = "STARTING";

        private Image _logoImage;

        public MainForm()
        {
            _logoImage = LoadEmbeddedLogo();
            _activeIcon = CreateLogoIcon(_logoImage, Color.FromArgb(46, 204, 113));
            _pausedIcon = CreateLogoIcon(_logoImage, Color.FromArgb(241, 196, 15));
            _stoppedIcon = CreateLogoIcon(_logoImage, Color.FromArgb(149, 165, 166));

            Text = "AirDesk Control Center";
            Icon appIcon = null;
            try
            {
                appIcon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
            }
            catch { }
            Icon = appIcon ?? _activeIcon;
            Size = new Size(1120, 780);
            MinimumSize = new Size(1060, 680);
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(15, 20, 30);
            ForeColor = Color.FromArgb(229, 231, 235);
            Font = new Font("Segoe UI", 9.5f);

            // System tray setup
            _trayStatusItem = new ToolStripMenuItem("AirDesk: Starting...") { Enabled = false };
            _trayPauseItem = new ToolStripMenuItem("Reading Mode (Eye Scroll) (Ctrl+Alt+P)", null, (s, e) => SendCommand("toggle_pause")) { Checked = true };
            _trayAirGesturesItem = new ToolStripMenuItem("Air Gestures (Hand Control)", null, (s, e) => SendCommand("toggle_air_gestures")) { Checked = true };
            _trayPreviewItem = new ToolStripMenuItem("Show Camera Preview (Ctrl+Alt+V)", null, (s, e) => SendCommand("toggle_preview"));
            _trayInvertItem = new ToolStripMenuItem("Invert Scroll Direction", null, (s, e) => SendCommand("toggle_invert"));
            _trayCameraItem = new ToolStripMenuItem("Release Camera for Other Apps", null, (s, e) => SendCommand("toggle_camera"));
            _trayRecordItem = new ToolStripMenuItem("Enable Log Recording (Local)", null, (s, e) => SendCommand("toggle_record")) { Checked = true };
            _trayStartupItem = new ToolStripMenuItem("Start with Windows", null, OnToggleStartup)
            {
                Checked = File.Exists(GetStartupShortcutPath())
            };

            var menu = new ContextMenuStrip();
            menu.Items.Add("Open Control Center", null, (s, e) => RestoreWindow());
            menu.Items.Add(_trayStatusItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(_trayPauseItem);
            menu.Items.Add(_trayAirGesturesItem);
            menu.Items.Add(_trayPreviewItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Re-Auto-Calibrate (Ctrl+Alt+A)", null, (s, e) => SendCommand("auto_calibrate"));
            menu.Items.Add("Calibrate Center (Ctrl+Alt+C)", null, (s, e) => SendCommand("calibrate_center"));
            menu.Items.Add("Calibrate Top (Ctrl+Alt+T)", null, (s, e) => SendCommand("calibrate_top"));
            menu.Items.Add("Calibrate Bottom (Ctrl+Alt+B)", null, (s, e) => SendCommand("calibrate_bottom"));
            menu.Items.Add(_trayInvertItem);
            menu.Items.Add(_trayCameraItem);
            menu.Items.Add(_trayRecordItem);
            menu.Items.Add("Enable Multi-App Camera (Windows Settings)", null, OnOpenMultiAppCamera);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(_trayStartupItem);
            menu.Items.Add("Restart Engine", null, (s, e) => RestartEngine());
            menu.Items.Add("Exit", null, (s, e) => ExitApp());

            _trayIcon = new NotifyIcon
            {
                Icon = _pausedIcon,
                Text = "AirDesk (Starting...)",
                ContextMenuStrip = menu,
                Visible = true
            };
            _trayIcon.DoubleClick += (s, e) => RestoreWindow();

            BuildUi();
            InitResourceMonitor();
            FormClosing += OnFormClosing;
            Resize += (s, e) => UpdateResourceMonitoringState();
            Shown += (s, e) => StartEngine();
        }

        private void BuildUi()
        {
            BackColor = BgRoot;

            var shell = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 2,
                Margin = Padding.Empty,
                Padding = Padding.Empty,
                BackColor = BgRoot
            };
            shell.RowStyles.Add(new RowStyle(SizeType.Absolute, 50));
            shell.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            Controls.Add(shell);

            // 1. Minimalist Top Navbar (#0B0B0D, 1px bottom hairline)
            var topBar = new Panel { Dock = DockStyle.Fill, BackColor = BgRoot, Margin = Padding.Empty };
            topBar.Paint += (s, e) =>
            {
                using (var pen = new Pen(DividerLine, 1))
                    e.Graphics.DrawLine(pen, 0, topBar.Height - 1, topBar.Width, topBar.Height - 1);
            };
            shell.Controls.Add(topBar, 0, 0);

            // Brand logo + title
            if (_logoImage != null)
            {
                var brandLogo = new PictureBox
                {
                    Image = _logoImage,
                    SizeMode = PictureBoxSizeMode.Zoom,
                    Size = new Size(36, 36),
                    Location = new Point(14, 7),
                    BackColor = Color.Transparent
                };
                topBar.Controls.Add(brandLogo);
            }
            else
            {
                var brandDot = new Panel { Size = new Size(10, 10), Location = new Point(20, 20), BackColor = Color.Transparent };
                brandDot.Paint += (s, e) =>
                {
                    e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                    using (var b = new SolidBrush(Color.White))
                        e.Graphics.FillEllipse(b, 0, 0, 9, 9);
                };
                topBar.Controls.Add(brandDot);
            }

            var lblTitle = new Label
            {
                Text = "AirDesk",
                Font = new Font("Segoe UI", 11.5f, FontStyle.Bold),
                ForeColor = TextPrimary,
                AutoSize = true,
                Location = new Point(_logoImage != null ? 56 : 36, 13)
            };
            topBar.Controls.Add(lblTitle);

            var topRight = new FlowLayoutPanel
            {
                Dock = DockStyle.Right,
                AutoSize = true,
                WrapContents = false,
                Padding = new Padding(0, 10, 14, 0),
                BackColor = Color.Transparent
            };
            topBar.Controls.Add(topRight);

            _lblStateBadge = CreateBadgePill("STARTING", Color.FromArgb(245, 158, 11), 96);
            _lblFpsBadge = CreateBadgePill("0.0 FPS", TextMuted, 72);
            _lblRecBadge = CreateBadgePill("REC ON", Color.FromArgb(239, 68, 68), 72);
            topRight.Controls.Add(_lblStateBadge);
            topRight.Controls.Add(_lblFpsBadge);
            topRight.Controls.Add(_lblRecBadge);

            _btnTopPause = CreateActionButton("Reading: ON", PillActiveBg, 102);
            _btnTopPause.ForeColor = PillActiveFg;
            _btnTopPause.Height = 28;
            _btnTopPause.Click += (s, e) => SendCommand("toggle_pause");
            topRight.Controls.Add(_btnTopPause);

            _btnTopAirGestures = CreateActionButton("Gestures: ON", PillActiveBg, 104);
            _btnTopAirGestures.ForeColor = PillActiveFg;
            _btnTopAirGestures.Height = 28;
            _btnTopAirGestures.Click += (s, e) => SendCommand("toggle_air_gestures");
            topRight.Controls.Add(_btnTopAirGestures);

            _btnTopPreview = CreateActionButton("Preview", BgControl, 74);
            _btnTopPreview.Height = 28;
            _btnTopPreview.Click += (s, e) => SendCommand("toggle_preview");
            topRight.Controls.Add(_btnTopPreview);

            var btnTray = CreateActionButton("Tray", BgControl, 56);
            btnTray.Height = 28;
            btnTray.Click += (s, e) => MinimizeToTray();
            topRight.Controls.Add(btnTray);

            var btnExit = CreateActionButton("Exit", Color.FromArgb(38, 20, 20), 54);
            btnExit.Height = 28;
            btnExit.ForeColor = Color.FromArgb(252, 165, 165);
            btnExit.FlatAppearance.BorderColor = Color.FromArgb(80, 32, 32);
            btnExit.Click += (s, e) => ExitApp();
            topRight.Controls.Add(btnExit);

            // 2. Body = Left Sidebar (Files-style #111114) + Main Canvas (#0B0B0D)
            var body = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 2,
                RowCount = 1,
                Margin = Padding.Empty,
                Padding = Padding.Empty,
                BackColor = BgRoot
            };
            body.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 178));
            body.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            shell.Controls.Add(body, 0, 1);

            var sidebar = new Panel { Dock = DockStyle.Fill, BackColor = BgSidebar, Margin = Padding.Empty };
            sidebar.Paint += (s, e) =>
            {
                using (var pen = new Pen(DividerLine, 1))
                    e.Graphics.DrawLine(pen, sidebar.Width - 1, 0, sidebar.Width - 1, sidebar.Height);
            };
            body.Controls.Add(sidebar, 0, 0);

            var lblSideGroup = new Label
            {
                Text = "WORKSPACE",
                Location = new Point(16, 18),
                AutoSize = true,
                Font = new Font("Segoe UI", 7.8f, FontStyle.Bold),
                ForeColor = Color.FromArgb(100, 100, 108)
            };
            sidebar.Controls.Add(lblSideGroup);

            string[] sideLabels = { "  Overview", "  Usage Guide", "  Settings", "  Console", "  Resources" };
            for (int i = 0; i < sideLabels.Length; i++)
            {
                int tabIndex = i;
                var sb = new Button
                {
                    Text = sideLabels[i],
                    Location = new Point(10, 40 + i * 38),
                    Size = new Size(156, 32),
                    FlatStyle = FlatStyle.Flat,
                    TextAlign = ContentAlignment.MiddleLeft,
                    BackColor = BgSidebar,
                    ForeColor = TextMuted,
                    Font = new Font("Segoe UI", 9.2f, FontStyle.Regular),
                    Cursor = Cursors.Hand
                };
                sb.FlatAppearance.BorderSize = 0;
                sb.FlatAppearance.MouseOverBackColor = Color.FromArgb(26, 26, 31);
                sb.Click += (s, e) => SelectTab(tabIndex);
                _sideButtons[i] = sb;
                sidebar.Controls.Add(sb);
            }

            var lblLocalNote = new Label
            {
                Text = "●  100% Local\n    No cloud uploads",
                Location = new Point(16, 520),
                Anchor = AnchorStyles.Left | AnchorStyles.Bottom,
                AutoSize = true,
                Font = new Font("Segoe UI", 8.2f),
                ForeColor = Color.FromArgb(113, 113, 122)
            };
            sidebar.Resize += (s, e) => lblLocalNote.Top = Math.Max(220, sidebar.ClientSize.Height - 48);
            sidebar.Controls.Add(lblLocalNote);

            var contentHost = new Panel { Dock = DockStyle.Fill, BackColor = BgRoot, Padding = new Padding(26, 20, 26, 20) };
            body.Controls.Add(contentHost, 1, 0);

            for (int i = 0; i < _tabPanels.Length; i++)
            {
                _tabPanels[i] = new Panel { Dock = DockStyle.Fill, BackColor = BgRoot, Visible = (i == 0) };
                contentHost.Controls.Add(_tabPanels[i]);
            }

            // --- TAB 0: OVERVIEW ---
            var overviewStack = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 4,
                BackColor = BgRoot
            };
            overviewStack.RowStyles.Add(new RowStyle(SizeType.Absolute, 78));
            overviewStack.RowStyles.Add(new RowStyle(SizeType.Absolute, 214));
            overviewStack.RowStyles.Add(new RowStyle(SizeType.Absolute, 140));
            overviewStack.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            _tabPanels[0].Controls.Add(overviewStack);

            var ovHead = new Panel { Dock = DockStyle.Fill, BackColor = BgRoot };
            ovHead.Controls.Add(new Label
            {
                Text = "Overview",
                Location = new Point(0, 0),
                AutoSize = true,
                Font = new Font("Segoe UI", 18f, FontStyle.Bold),
                ForeColor = TextPrimary
            });
            ovHead.Controls.Add(new Label
            {
                Text = "Monitor live gaze scrolling, direct cursor tracking, and hand gestures.",
                Location = new Point(2, 38),
                AutoSize = true,
                UseMnemonic = false,
                Font = new Font("Segoe UI", 9.5f),
                ForeColor = TextMuted
            });
            overviewStack.Controls.Add(ovHead, 0, 0);

            var topCards = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 2,
                RowCount = 1,
                Margin = new Padding(0, 0, 0, 12),
                BackColor = BgRoot
            };
            topCards.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 48f));
            topCards.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 52f));
            overviewStack.Controls.Add(topCards, 0, 1);

            var eyeCard = CreateRoundedCard(BgCard, 10);
            eyeCard.Dock = DockStyle.Fill;
            eyeCard.Margin = new Padding(0, 0, 7, 0);
            topCards.Controls.Add(eyeCard, 0, 0);
            eyeCard.Controls.Add(CreateSectionHeader("Eye Gaze Scrolling", 18, 14));
            eyeCard.Controls.Add(CreateDivider(18, 38, 420));
            _lblEyeStatus = CreateInfoLabel("Status: Starting...", 18, 50, TextPrimary, true);
            _lblGazeDelta = CreateInfoLabel("Delta: +0.0000  (DZ -0.0045 / +0.0140)", 18, 76, TextMuted, false);
            _gazeGauge = new GazeGaugeBar { Location = new Point(18, 104), Width = 360, Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right };
            _lblHeadPose = CreateInfoLabel("Head Pose: Pitch +0.0° | Yaw +0.0°", 18, 134, TextMuted, false);
            _lblScrollVel = CreateInfoLabel("Scroll Velocity: 0 u/s | Invert: OFF", 18, 160, TextMuted, false);
            eyeCard.Controls.Add(_lblEyeStatus);
            eyeCard.Controls.Add(_lblGazeDelta);
            eyeCard.Controls.Add(_gazeGauge);
            eyeCard.Controls.Add(_lblHeadPose);
            eyeCard.Controls.Add(_lblScrollVel);
            eyeCard.Resize += (s, e) => _gazeGauge.Width = Math.Max(140, eyeCard.ClientSize.Width - 36);

            var handCard = CreateRoundedCard(BgCard, 10);
            handCard.Dock = DockStyle.Fill;
            handCard.Margin = new Padding(7, 0, 0, 0);
            topCards.Controls.Add(handCard, 1, 0);
            handCard.Controls.Add(CreateSectionHeader("Hand Gestures & Cursor", 18, 14));
            handCard.Controls.Add(CreateDivider(18, 38, 450));
            _lblHandMode = CreateInfoLabel("Hand Mode: CURSOR", 18, 50, TextPrimary, true);
            _lblCursorLock = CreateInfoLabel("Cursor Hand Lock: Unlocked (-)", 18, 76, TextMuted, false);
            _lblFingerTilt = CreateInfoLabel("Cursor Tracking: -", 18, 102, TextMuted, false);
            _lblAltTabState = CreateInfoLabel("Alt+Tab Dial: OFF", 18, 128, TextMuted, false);
            _lblHandsDetail = CreateInfoLabel("Detected Hands: None", 18, 154, TextMuted, false);
            _lblHandsDetail.MaximumSize = new Size(420, 24);
            _lblLastGesture = CreateInfoLabel("Last Action: -", 18, 178, Color.FromArgb(74, 222, 128), true);
            handCard.Controls.Add(_lblHandMode);
            handCard.Controls.Add(_lblCursorLock);
            handCard.Controls.Add(_lblFingerTilt);
            handCard.Controls.Add(_lblAltTabState);
            handCard.Controls.Add(_lblHandsDetail);
            handCard.Controls.Add(_lblLastGesture);
            handCard.Resize += (s, e) => _lblHandsDetail.MaximumSize = new Size(Math.Max(200, handCard.ClientSize.Width - 36), 24);

            var quickCard = CreateRoundedCard(BgCard, 10);
            quickCard.Dock = DockStyle.Fill;
            quickCard.Margin = new Padding(0, 0, 0, 12);
            overviewStack.Controls.Add(quickCard, 0, 2);
            quickCard.Controls.Add(CreateSectionHeader("Calibration", 18, 12));
            quickCard.Controls.Add(CreateDivider(18, 36, 860));
            var qFlow = new FlowLayoutPanel
            {
                Location = new Point(18, 48),
                Size = new Size(880, 76),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right,
                WrapContents = true,
                BackColor = Color.Transparent
            };
            quickCard.Controls.Add(qFlow);
            var tip = new ToolTip { InitialDelay = 250, AutoPopDelay = 8000, ReshowDelay = 120 };

            var btnAutoCal = AddControlButton(qFlow, "Auto-Calibrate Gaze", "auto_calibrate", PillActiveBg, 148, PillActiveFg);
            btnAutoCal.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(btnAutoCal, "Automatically calibrate eye scrolling while looking naturally at the screen (Ctrl+Alt+A).");

            var btnCenter = AddControlButton(qFlow, "Set Center Gaze", "calibrate_center", BgControl, 124);
            btnCenter.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(btnCenter, "Look at the center of your screen and click to set neutral gaze (Ctrl+Alt+C).");

            var btnTop = AddControlButton(qFlow, "Set Top Edge", "calibrate_top", BgControl, 108);
            btnTop.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(btnTop, "Look at the top edge of your screen and click to set upward scroll limit (Ctrl+Alt+T).");

            var btnBottom = AddControlButton(qFlow, "Set Bottom Edge", "calibrate_bottom", BgControl, 128);
            btnBottom.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(btnBottom, "Look at the bottom edge of your screen and click to set downward scroll limit (Ctrl+Alt+B).");

            var btnDzMinus = AddControlButton(qFlow, "More Sensitive (DZ -)", "narrow_dead_zone", BgControl, 146);
            btnDzMinus.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(btnDzMinus, "Shrink the neutral deadzone so smaller eye movements start scrolling.");

            var btnDzPlus = AddControlButton(qFlow, "Less Sensitive (DZ +)", "widen_dead_zone", BgControl, 146);
            btnDzPlus.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(btnDzPlus, "Widen the neutral deadzone to prevent accidental scrolling.");

            _btnPreview = AddControlButton(qFlow, "Camera Preview: OFF", "toggle_preview", BgControl, 148);
            _btnPreview.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(_btnPreview, "Show or hide the live camera feed window with tracking markers (Ctrl+Alt+V).");

            var btnResetHands = AddControlButton(qFlow, "Reset Hand Tracking", "reset_hands", BgControl, 148);
            btnResetHands.Margin = new Padding(0, 0, 8, 6);
            tip.SetToolTip(btnResetHands, "Unlock hand role tracking and reset any stuck click or Alt+Tab state.");

            // --- TAB 4: RESOURCES (sampled only while this section is open) ---
            var resStack = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 2,
                BackColor = BgRoot
            };
            resStack.RowStyles.Add(new RowStyle(SizeType.Absolute, 70));
            resStack.RowStyles.Add(new RowStyle(SizeType.Absolute, 210));
            _tabPanels[ResourcesTabIndex].Controls.Add(resStack);

            var rHead = new Panel { Dock = DockStyle.Fill, BackColor = BgRoot };
            rHead.Controls.Add(new Label { Text = "Resource Usage", Location = new Point(0, 0), AutoSize = true, Font = new Font("Segoe UI", 18f, FontStyle.Bold), ForeColor = TextPrimary });
            _lblResMonitorState = new Label { Text = "On-demand monitoring — active only while viewing this section.", Location = new Point(2, 36), AutoSize = true, Font = new Font("Segoe UI", 9.5f), ForeColor = TextMuted };
            rHead.Controls.Add(_lblResMonitorState);
            resStack.Controls.Add(rHead, 0, 0);

            var resCard = CreateRoundedCard(BgCard, 12);
            resCard.Dock = DockStyle.Fill;
            resCard.Margin = Padding.Empty;
            resStack.Controls.Add(resCard, 0, 1);
            resCard.Controls.Add(CreateSectionHeader("Live Process Metrics", 18, 16));
            _lblResMeta = new Label
            {
                Text = "Engine PID: -  ·  Threads: -  ·  Uptime: 00:00:00",
                Location = new Point(260, 18),
                Size = new Size(460, 18),
                Anchor = AnchorStyles.Top | AnchorStyles.Right,
                TextAlign = ContentAlignment.MiddleRight,
                Font = new Font("Segoe UI", 8.4f),
                ForeColor = TextMuted
            };
            resCard.Controls.Add(_lblResMeta);
            resCard.Controls.Add(CreateDivider(18, 42, 860));

            var resGrid = new TableLayoutPanel
            {
                Location = new Point(18, 58),
                Size = new Size(860, 88),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right,
                ColumnCount = 2,
                RowCount = 1,
                BackColor = Color.Transparent
            };
            resGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));
            resGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));
            resCard.Controls.Add(resGrid);

            var cpuBox = new Panel { Dock = DockStyle.Fill, Margin = new Padding(0, 0, 16, 0), BackColor = Color.Transparent };
            cpuBox.Controls.Add(new Label { Text = "CPU Usage", Location = new Point(0, 0), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold), ForeColor = TextMuted });
            _lblResCpuValue = new Label { Text = "0.0%", Location = new Point(0, 22), AutoSize = true, Font = new Font("Segoe UI", 17f, FontStyle.Bold), ForeColor = TextPrimary };
            _lblResCpuSub = new Label { Text = "Engine 0.0%  ·  GUI 0.0%", Location = new Point(112, 31), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = TextMuted };
            _barResCpu = new MetricBarControl { Location = new Point(0, 62), Width = 380, Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right };
            cpuBox.Controls.Add(_lblResCpuValue);
            cpuBox.Controls.Add(_lblResCpuSub);
            cpuBox.Controls.Add(_barResCpu);
            cpuBox.Resize += (s, e) => _barResCpu.Width = Math.Max(120, cpuBox.ClientSize.Width);
            resGrid.Controls.Add(cpuBox, 0, 0);

            var ramBox = new Panel { Dock = DockStyle.Fill, Margin = new Padding(16, 0, 0, 0), BackColor = Color.Transparent };
            ramBox.Controls.Add(new Label { Text = "Memory (RAM)", Location = new Point(0, 0), AutoSize = true, Font = new Font("Segoe UI", 9f, FontStyle.Bold), ForeColor = TextMuted });
            _lblResRamValue = new Label { Text = "0 MB", Location = new Point(0, 22), AutoSize = true, Font = new Font("Segoe UI", 17f, FontStyle.Bold), ForeColor = TextPrimary };
            _lblResRamSub = new Label { Text = "Engine 0 MB  ·  GUI 0 MB", Location = new Point(120, 31), AutoSize = true, Font = new Font("Segoe UI", 8.5f), ForeColor = TextMuted };
            _barResRam = new MetricBarControl { Location = new Point(0, 62), Width = 380, Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right };
            ramBox.Controls.Add(_lblResRamValue);
            ramBox.Controls.Add(_lblResRamSub);
            ramBox.Controls.Add(_barResRam);
            ramBox.Resize += (s, e) => _barResRam.Width = Math.Max(120, ramBox.ClientSize.Width);
            resGrid.Controls.Add(ramBox, 1, 0);

            _lblResPeak = new Label
            {
                Text = "Peak RAM: -  ·  Monitoring paused when away from this section",
                Location = new Point(18, 162),
                AutoSize = true,
                Font = new Font("Segoe UI", 8.3f),
                ForeColor = Color.FromArgb(113, 113, 122)
            };
            resCard.Controls.Add(_lblResPeak);
            resCard.Resize += (s, e) =>
            {
                resGrid.Width = Math.Max(300, resCard.ClientSize.Width - 36);
                _lblResMeta.Left = Math.Max(160, resCard.ClientSize.Width - _lblResMeta.Width - 18);
            };

            // --- TAB 1: USAGE ---
            var usageScroll = new Panel { Dock = DockStyle.Fill, AutoScroll = true, BackColor = BgRoot };
            _tabPanels[1].Controls.Add(usageScroll);
            var usageGrid = new TableLayoutPanel
            {
                Dock = DockStyle.Top,
                AutoSize = true,
                ColumnCount = 2,
                RowCount = 4,
                BackColor = BgRoot
            };
            usageGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));
            usageGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));
            usageScroll.Controls.Add(usageGrid);

            var uHead = new Panel { Height = 64, Dock = DockStyle.Fill, BackColor = BgRoot };
            uHead.Controls.Add(new Label { Text = "Usage Guide", Location = new Point(0, 0), AutoSize = true, Font = new Font("Segoe UI", 18f, FontStyle.Bold), ForeColor = TextPrimary });
            uHead.Controls.Add(new Label { Text = "Gestures, clicking, camera controls, and global hotkeys.", Location = new Point(2, 36), AutoSize = true, Font = new Font("Segoe UI", 9.5f), ForeColor = TextMuted });
            usageGrid.Controls.Add(uHead, 0, 0);
            usageGrid.SetColumnSpan(uHead, 2);

            usageGrid.Controls.Add(CreateGuideCard("Eye Gaze Scrolling",
                "• Look toward top or bottom of your monitor to scroll smoothly.\n• Blink rollback stops eyelid drops from causing scroll jumps.\n• Toggle Reading Mode anytime to enable or stop eye scrolling.",
                GestureAnimKind.GazeScroll,
                new Padding(0, 0, 7, 12)), 0, 1);
            usageGrid.Controls.Add(CreateGuideCard("Direct Cursor & Fist Clutch",
                "• Point 1 index finger inside the active area to move the cursor.\n• Tracks cleanly across hand angles, including tilted pointing.\n• Close hand into a fist (FIST_CLUTCH) to freeze and reposition.",
                GestureAnimKind.CursorClutch,
                new Padding(7, 0, 0, 12)), 1, 1);
            usageGrid.Controls.Add(CreateGuideCard("Pinch Clicking & Drag",
                "• Index Pinch Tap (Thumb + Index): Left Click (< 0.42s).\n• Index Pinch Hold / Move: Hold Left Click & drag 1:1.\n• Middle Pinch (Thumb + Middle): Steady Right Click.",
                GestureAnimKind.PinchClick,
                new Padding(0, 0, 7, 12)), 0, 2);
            usageGrid.Controls.Add(CreateGuideCard("Side Zones, Alt+Tab & Hotkeys",
                "• Left edge: Volume   |   Right edge: Brightness\n• 5-Finger Open Palm + Rotate: Alt+Tab dial\n• Ctrl+Alt+P Reading Mode  |  Ctrl+Alt+V Preview  |  Ctrl+Alt+R Record",
                GestureAnimKind.SideZonesAltTab,
                new Padding(7, 0, 0, 12)), 1, 2);

            // --- TAB 2: SETTINGS (FreeLLMAPI-style clean rows inside one rounded card!) ---
            var settingsStack = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 2,
                BackColor = BgRoot
            };
            settingsStack.RowStyles.Add(new RowStyle(SizeType.Absolute, 70));
            settingsStack.RowStyles.Add(new RowStyle(SizeType.Absolute, 360));
            _tabPanels[2].Controls.Add(settingsStack);

            var sHead = new Panel { Dock = DockStyle.Fill, BackColor = BgRoot };
            sHead.Controls.Add(new Label { Text = "Settings", Location = new Point(0, 0), AutoSize = true, Font = new Font("Segoe UI", 18f, FontStyle.Bold), ForeColor = TextPrimary });
            sHead.Controls.Add(new Label { Text = "Manage local recording, camera sharing, scroll direction, and startup.", Location = new Point(2, 36), AutoSize = true, Font = new Font("Segoe UI", 9.5f), ForeColor = TextMuted });
            settingsStack.Controls.Add(sHead, 0, 0);

            var sCard = CreateRoundedCard(BgCard, 12);
            sCard.Dock = DockStyle.Fill;
            settingsStack.Controls.Add(sCard, 0, 1);

            // Row 1: Log Recording
            sCard.Controls.Add(CreateSettingsRowTitle("Local Log Recording", "Saves events.jsonl and session.avi strictly locally in recordings/. Never uploaded to the cloud.", 22, 20));
            _btnRecord = AddControlButton(sCard, "Recording: ON", "toggle_record", PillActiveBg, 136, PillActiveFg, 24, 590);
            var btnOpenRec = CreateActionButton("Open Folder", BgControl, 114);
            btnOpenRec.Location = new Point(734, 24);
            btnOpenRec.Anchor = AnchorStyles.Top | AnchorStyles.Right;
            btnOpenRec.Click += OnOpenRecordingsFolder;
            sCard.Controls.Add(btnOpenRec);
            sCard.Controls.Add(CreateDivider(22, 82, 820));

            // Row 2: Camera Sharing
            sCard.Controls.Add(CreateSettingsRowTitle("Camera & Multi-App Access", "Release the webcam for video calls or open Windows 11 Multi-App Camera settings.", 22, 102));
            _btnCamera = AddControlButton(sCard, "Camera: ON", "toggle_camera", BgControl, 126, Color.White, 106, 590);
            var btnMultiCam = CreateActionButton("Multi-App", BgControl, 114);
            btnMultiCam.Location = new Point(734, 106);
            btnMultiCam.Anchor = AnchorStyles.Top | AnchorStyles.Right;
            btnMultiCam.Click += OnOpenMultiAppCamera;
            sCard.Controls.Add(btnMultiCam);
            sCard.Controls.Add(CreateDivider(22, 164, 820));

            // Row 3: Scroll Direction & Deadzone
            sCard.Controls.Add(CreateSettingsRowTitle("Scroll Direction & Sensitivity", "Invert eye-gaze scroll direction or adjust deadzone thresholds.", 22, 184));
            _btnInvert = AddControlButton(sCard, "Invert: OFF", "toggle_invert", BgControl, 112, Color.White, 188, 590);
            AddControlButton(sCard, "DZ -", "narrow_dead_zone", BgControl, 64, Color.White, 188, 712);
            AddControlButton(sCard, "DZ +", "widen_dead_zone", BgControl, 64, Color.White, 188, 784);
            sCard.Controls.Add(CreateDivider(22, 246, 820));

            // Row 4: Startup & Engine
            sCard.Controls.Add(CreateSettingsRowTitle("Startup & Engine", "Launch AirDesk automatically at Windows logon or restart the Python engine.", 22, 266));
            _btnStartup = CreateActionButton(File.Exists(GetStartupShortcutPath()) ? "Startup: ON" : "Startup: OFF", BgControl, 120);
            _btnStartup.Location = new Point(590, 270);
            _btnStartup.Anchor = AnchorStyles.Top | AnchorStyles.Right;
            _btnStartup.Click += OnToggleStartup;
            sCard.Controls.Add(_btnStartup);
            var btnRestartS = CreateActionButton("Restart", BgControl, 114);
            btnRestartS.Location = new Point(734, 270);
            btnRestartS.Anchor = AnchorStyles.Top | AnchorStyles.Right;
            btnRestartS.Click += (s, e) => RestartEngine();
            sCard.Controls.Add(btnRestartS);

            sCard.Resize += (s, e) =>
            {
                int right = sCard.ClientSize.Width - 22;
                btnOpenRec.Left = right - btnOpenRec.Width;
                _btnRecord.Left = btnOpenRec.Left - 10 - _btnRecord.Width;
                btnMultiCam.Left = right - btnMultiCam.Width;
                _btnCamera.Left = btnMultiCam.Left - 10 - _btnCamera.Width;
                btnRestartS.Left = right - btnRestartS.Width;
                _btnStartup.Left = btnRestartS.Left - 10 - _btnStartup.Width;
                int dzPlusL = right - 64;
                int dzMinusL = dzPlusL - 72;
                _btnInvert.Left = dzMinusL - 12 - _btnInvert.Width;
                foreach (Control c in sCard.Controls)
                {
                    if (c.Text == "DZ +") c.Left = dzPlusL;
                    else if (c.Text == "DZ -") c.Left = dzMinusL;
                }
            };

            // --- TAB 3: CONSOLE ---
            var consoleCard = CreateRoundedCard(BgCard, 10);
            consoleCard.Dock = DockStyle.Fill;
            consoleCard.Padding = new Padding(14);
            _tabPanels[3].Controls.Add(consoleCard);

            var consoleLayout = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 3,
                BackColor = Color.Transparent
            };
            consoleLayout.RowStyles.Add(new RowStyle(SizeType.Absolute, 34));
            consoleLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            consoleLayout.RowStyles.Add(new RowStyle(SizeType.Absolute, 36));
            consoleCard.Controls.Add(consoleLayout);

            var consoleBar = new Panel { Dock = DockStyle.Fill, BackColor = Color.Transparent };
            consoleLayout.Controls.Add(consoleBar, 0, 0);
            consoleBar.Controls.Add(CreateSectionHeader("Engine Console", 2, 6));
            _lblConsoleCount = new Label { Text = "0 lines", ForeColor = TextMuted, AutoSize = true, Location = new Point(120, 7), Font = new Font("Segoe UI", 8.5f) };
            consoleBar.Controls.Add(_lblConsoleCount);

            var cTools = new FlowLayoutPanel { Dock = DockStyle.Right, AutoSize = true, WrapContents = false, BackColor = Color.Transparent };
            consoleBar.Controls.Add(cTools);
            _chkAutoScroll = new CheckBox { Text = "Auto-scroll", Checked = true, AutoSize = true, ForeColor = TextMuted, Margin = new Padding(6, 5, 10, 0) };
            _chkRawTelemetry = new CheckBox { Text = "Raw telemetry", Checked = false, AutoSize = true, ForeColor = TextMuted, Margin = new Padding(0, 5, 10, 0) };
            cTools.Controls.Add(_chkAutoScroll);
            cTools.Controls.Add(_chkRawTelemetry);
            var btnCopyLog = CreateActionButton("Copy", BgControl, 68);
            btnCopyLog.Height = 26;
            btnCopyLog.Click += (s, e) => { if (!string.IsNullOrEmpty(_consoleBox.Text)) Clipboard.SetText(_consoleBox.Text); };
            var btnClearLog = CreateActionButton("Clear", BgControl, 64);
            btnClearLog.Height = 26;
            btnClearLog.Click += (s, e) => ClearConsole();
            cTools.Controls.Add(btnCopyLog);
            cTools.Controls.Add(btnClearLog);

            _consoleBox = new RichTextBox
            {
                Dock = DockStyle.Fill,
                ReadOnly = true,
                WordWrap = false,
                BorderStyle = BorderStyle.FixedSingle,
                BackColor = Color.FromArgb(10, 10, 12),
                ForeColor = Color.FromArgb(212, 212, 216),
                Font = new Font("Consolas", 9.2f),
                ScrollBars = RichTextBoxScrollBars.Both,
                DetectUrls = false
            };
            consoleLayout.Controls.Add(_consoleBox, 0, 1);

            var cmdPanel = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 1, Padding = new Padding(0, 8, 0, 0), BackColor = Color.Transparent };
            cmdPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            cmdPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 104));
            consoleLayout.Controls.Add(cmdPanel, 0, 2);

            _cmdInput = new TextBox { Dock = DockStyle.Fill, BackColor = BgRoot, ForeColor = TextPrimary, BorderStyle = BorderStyle.FixedSingle, Font = new Font("Consolas", 9.5f) };
            _cmdInput.KeyDown += (s, e) => { if (e.KeyCode == Keys.Enter) { e.SuppressKeyPress = true; SubmitConsoleCommand(); } };
            cmdPanel.Controls.Add(_cmdInput, 0, 0);

            var btnSendCmd = CreateActionButton("Send", PillActiveBg, 96);
            btnSendCmd.ForeColor = PillActiveFg;
            btnSendCmd.Dock = DockStyle.Fill;
            btnSendCmd.Margin = new Padding(8, 0, 0, 0);
            btnSendCmd.Click += (s, e) => SubmitConsoleCommand();
            cmdPanel.Controls.Add(btnSendCmd, 1, 0);

            SelectTab(0);
        }

        private void SelectTab(int index)
        {
            _activeTabIndex = index;
            for (int i = 0; i < _tabPanels.Length; i++)
            {
                bool active = (i == index);
                if (_tabPanels[i] != null) _tabPanels[i].Visible = active;
                if (_sideButtons[i] != null)
                {
                    _sideButtons[i].BackColor = active ? Color.FromArgb(30, 30, 36) : BgSidebar;
                    _sideButtons[i].ForeColor = active ? TextPrimary : TextMuted;
                    _sideButtons[i].Font = new Font("Segoe UI", 9.2f, active ? FontStyle.Bold : FontStyle.Regular);
                }
            }
            UpdateResourceMonitoringState();
        }

        private static Panel CreateRoundedCard(Color backColor, int radius)
        {
            return new RoundedCardPanel(backColor, radius, BorderHairline);
        }

        private static Label CreateBadgePill(string text, Color fg, int width)
        {
            return new Label
            {
                Text = text,
                Font = new Font("Segoe UI", 8f, FontStyle.Bold),
                ForeColor = fg,
                BackColor = Color.FromArgb(20, 20, 24),
                TextAlign = ContentAlignment.MiddleCenter,
                AutoSize = true,
                UseMnemonic = false,
                MinimumSize = new Size(width, 28),
                Padding = new Padding(10, 0, 10, 0),
                Margin = new Padding(0, 0, 6, 0)
            };
        }

        private static Panel CreateSettingsRowTitle(string title, string desc, int x, int y)
        {
            var p = new Panel { Location = new Point(x, y), Size = new Size(520, 52), BackColor = Color.Transparent };
            p.Controls.Add(new Label { Text = title, Location = new Point(0, 0), AutoSize = true, UseMnemonic = false, Font = new Font("Segoe UI", 10f, FontStyle.Bold), ForeColor = TextPrimary });
            p.Controls.Add(new Label { Text = desc, Location = new Point(0, 24), Size = new Size(510, 26), UseMnemonic = false, Font = new Font("Segoe UI", 8.6f), ForeColor = TextMuted });
            return p;
        }

        private Button AddControlButton(Control parent, string text, string command, Color backColor, int width, Color foreColor, int y, int x)
        {
            var btn = CreateActionButton(text, backColor, width);
            btn.ForeColor = foreColor;
            btn.Location = new Point(x, y);
            btn.Anchor = AnchorStyles.Top | AnchorStyles.Right;
            btn.Click += (s, e) => SendCommand(command);
            parent.Controls.Add(btn);
            return btn;
        }

        private Button AddControlButton(FlowLayoutPanel panel, string text, string command, Color backColor, int width, Color foreColor)
        {
            var btn = CreateActionButton(text, backColor, width);
            btn.ForeColor = foreColor;
            btn.Click += (s, e) => SendCommand(command);
            panel.Controls.Add(btn);
            return btn;
        }

        private static Panel CreateDivider(int x, int y, int width)
        {
            return new Panel
            {
                Location = new Point(x, y),
                Size = new Size(width, 1),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right,
                BackColor = DividerLine
            };
        }

        private Panel CreateGuideCard(string title, string body, GestureAnimKind animKind, Padding margin)
        {
            var card = CreateRoundedCard(BgCard, 10);
            card.Dock = DockStyle.Fill;
            card.Height = 236;
            card.Margin = margin;
            card.Controls.Add(CreateSectionHeader(title, 18, 12));
            card.Controls.Add(CreateDivider(18, 36, 420));

            var anim = new GestureAnimPanel(animKind)
            {
                Location = new Point(18, 46),
                Size = new Size(420, 96),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
            };
            _gestureAnims.Add(anim);
            card.Controls.Add(anim);

            var lblBody = new Label
            {
                Location = new Point(18, 152),
                Size = new Size(420, 74),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom,
                UseMnemonic = false,
                ForeColor = TextMuted,
                Font = new Font("Segoe UI", 8.8f),
                Text = body
            };
            card.Controls.Add(lblBody);
            card.Resize += (s, e) =>
            {
                int w = Math.Max(180, card.ClientSize.Width - 36);
                anim.Width = w;
                lblBody.Width = w;
            };
            return card;
        }

        private static Panel CreateCardPanel(Color backColor)
        {
            return new Panel
            {
                BackColor = backColor,
                BorderStyle = BorderStyle.FixedSingle
            };
        }

        private static Label CreateSectionHeader(string text, int x, int y)
        {
            return new Label
            {
                Text = text,
                Location = new Point(x, y),
                AutoSize = true,
                UseMnemonic = false,
                Font = new Font("Segoe UI", 8.8f, FontStyle.Bold),
                ForeColor = Color.FromArgb(161, 161, 170)
            };
        }

        private static Label CreateInfoLabel(string text, int x, int y, Color color, bool bold)
        {
            return new Label
            {
                Text = text,
                Location = new Point(x, y),
                AutoSize = true,
                UseMnemonic = false,
                Font = new Font("Segoe UI", 9.2f, bold ? FontStyle.Bold : FontStyle.Regular),
                ForeColor = color
            };
        }

        private static Button CreateActionButton(string text, Color backColor, int width)
        {
            var font = new Font("Segoe UI", 8.8f, FontStyle.Bold);
            int measured = TextRenderer.MeasureText(text, font).Width + 24;
            var btn = new Button
            {
                Text = text,
                AutoSize = true,
                AutoSizeMode = AutoSizeMode.GrowAndShrink,
                MinimumSize = new Size(Math.Max(width, measured), 30),
                Padding = new Padding(8, 0, 8, 0),
                UseMnemonic = false,
                FlatStyle = FlatStyle.Flat,
                BackColor = backColor,
                ForeColor = Color.White,
                Font = font,
                Margin = new Padding(0, 0, 6, 0),
                Cursor = Cursors.Hand
            };
            btn.FlatAppearance.BorderColor = Color.FromArgb(56, 56, 64);
            btn.FlatAppearance.BorderSize = 1;
            return btn;
        }

        private Button AddControlButton(FlowLayoutPanel panel, string text, string command, Color backColor, int width)
        {
            var btn = CreateActionButton(text, backColor, width);
            btn.Click += (s, e) => SendCommand(command);
            panel.Controls.Add(btn);
            return btn;
        }

        private void SubmitConsoleCommand()
        {
            string cmd = (_cmdInput.Text ?? string.Empty).Trim();
            if (cmd.Length == 0)
                return;
            _cmdInput.Clear();
            SendCommand(cmd);
        }

        private void ClearConsole()
        {
            _consoleBox.Clear();
            _consoleLineCount = 0;
            _lblConsoleCount.Text = "0 lines";
        }

        private void AppendConsole(string text, Color color)
        {
            if (IsDisposed)
                return;

            string stamp = DateTime.Now.ToString("HH:mm:ss", CultureInfo.InvariantCulture);
            string line = string.Format("[{0}] {1}{2}", stamp, text, Environment.NewLine);

            if (_consoleLineCount >= MaxConsoleLines)
            {
                int firstCut = _consoleBox.GetFirstCharIndexFromLine(250);
                if (firstCut > 0)
                {
                    _consoleBox.ReadOnly = false;
                    _consoleBox.Select(0, firstCut);
                    _consoleBox.SelectedText = string.Empty;
                    _consoleBox.ReadOnly = true;
                    _consoleLineCount = Math.Max(0, _consoleLineCount - 250);
                }
            }

            _consoleBox.SelectionStart = _consoleBox.TextLength;
            _consoleBox.SelectionLength = 0;
            _consoleBox.SelectionColor = color;
            _consoleBox.AppendText(line);
            _consoleBox.SelectionColor = _consoleBox.ForeColor;
            _consoleLineCount++;
            _lblConsoleCount.Text = string.Format("{0} lines", _consoleLineCount);

            if (_chkAutoScroll.Checked)
            {
                _consoleBox.SelectionStart = _consoleBox.TextLength;
                _consoleBox.ScrollToCaret();
            }
        }

        private static Color PickLogColor(string line, bool isError)
        {
            if (isError)
                return Color.FromArgb(248, 113, 113);
            if (line.IndexOf("CLICK", StringComparison.OrdinalIgnoreCase) >= 0
                || line.IndexOf("Alt+Tab", StringComparison.OrdinalIgnoreCase) >= 0
                || line.IndexOf("Calibrated", StringComparison.OrdinalIgnoreCase) >= 0
                || line.IndexOf("Looking at screen", StringComparison.OrdinalIgnoreCase) >= 0)
                return Color.FromArgb(52, 211, 153);
            if (line.IndexOf("Not looking", StringComparison.OrdinalIgnoreCase) >= 0
                || line.IndexOf("PAUSED", StringComparison.OrdinalIgnoreCase) >= 0
                || line.IndexOf("unlocked", StringComparison.OrdinalIgnoreCase) >= 0)
                return Color.FromArgb(251, 191, 36);
            if (line.IndexOf("Cursor hand locked", StringComparison.OrdinalIgnoreCase) >= 0
                || line.IndexOf("Hand mode", StringComparison.OrdinalIgnoreCase) >= 0)
                return Color.FromArgb(56, 189, 248);
            return Color.FromArgb(209, 213, 219);
        }

        private static string ResolveScriptPath()
        {
            string[] roots = new string[]
            {
                AppDomain.CurrentDomain.BaseDirectory,
                Directory.GetCurrentDirectory()
            };
            for (int i = 0; i < roots.Length; i++)
            {
                string dir = roots[i];
                for (int depth = 0; depth < 3 && !string.IsNullOrEmpty(dir); depth++)
                {
                    string structured = Path.Combine(dir, @"src\engine\airdesk.py");
                    if (File.Exists(structured))
                        return structured;
                    string flat = Path.Combine(dir, "airdesk.py");
                    if (File.Exists(flat))
                        return flat;
                    DirectoryInfo parent = Directory.GetParent(dir);
                    dir = parent != null ? parent.FullName : null;
                }
            }
            return null;
        }

        private static string ResolvePythonExe(string scriptDir)
        {
            string envPython = Environment.GetEnvironmentVariable("AIRDESK_PYTHON");
            if (!string.IsNullOrEmpty(envPython) && File.Exists(envPython))
                return envPython;

            if (!string.IsNullOrEmpty(scriptDir))
            {
                string searchDir = scriptDir;
                for (int depth = 0; depth < 3 && !string.IsNullOrEmpty(searchDir); depth++)
                {
                    string[] venvCandidates = new string[]
                    {
                        Path.Combine(searchDir, @".venv\Scripts\python.exe"),
                        Path.Combine(searchDir, @"venv\Scripts\python.exe")
                    };
                    for (int i = 0; i < venvCandidates.Length; i++)
                    {
                        if (File.Exists(venvCandidates[i]))
                            return venvCandidates[i];
                    }
                    DirectoryInfo parent = Directory.GetParent(searchDir);
                    searchDir = parent != null ? parent.FullName : null;
                }
            }

            string pathVar = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            string[] pathDirs = pathVar.Split(new char[] { Path.PathSeparator }, StringSplitOptions.RemoveEmptyEntries);
            string[] exeNames = new string[] { "python.exe", "python3.12.exe", "python3.exe" };
            for (int i = 0; i < pathDirs.Length; i++)
            {
                string dir = pathDirs[i].Trim().Trim('"');
                if (dir.Length == 0 || dir.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0)
                    continue;
                for (int j = 0; j < exeNames.Length; j++)
                {
                    string candidate = Path.Combine(dir, exeNames[j]);
                    if (File.Exists(candidate))
                        return candidate;
                }
            }

            string windowsApps = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                @"Microsoft\WindowsApps"
            );
            if (Directory.Exists(windowsApps))
            {
                try
                {
                    string[] dirs = Directory.GetDirectories(windowsApps, "PythonSoftwareFoundation.Python.3.*");
                    for (int i = 0; i < dirs.Length; i++)
                    {
                        string candidate = Path.Combine(dirs[i], "python.exe");
                        if (File.Exists(candidate))
                            return candidate;
                    }
                }
                catch
                {
                }
            }
            return "python.exe";
        }

        private void StartEngine()
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            string bundledEngine = Path.Combine(baseDir, "airdesk_engine.exe");
            ProcessStartInfo psi;

            if (File.Exists(bundledEngine))
            {
                AppendConsole(string.Format("[SYS] Launching bundled engine: \"{0}\" --background --control-stdin", bundledEngine), Color.FromArgb(56, 189, 248));
                psi = new ProcessStartInfo
                {
                    FileName = bundledEngine,
                    Arguments = "--background --control-stdin",
                    WorkingDirectory = baseDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardInput = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
            }
            else
            {
                string scriptPath = ResolveScriptPath();
                if (scriptPath == null)
                {
                    UpdateStatus("MISSING SCRIPT");
                    AppendConsole("ERROR: Could not find airdesk_engine.exe or airdesk.py next to AirDesk.exe.", Color.FromArgb(248, 113, 113));
                    MessageBox.Show(
                        "Could not find airdesk_engine.exe or airdesk.py next to AirDesk.exe or in the working directory.",
                        "AirDesk",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                    return;
                }

                string scriptDir = Path.GetDirectoryName(scriptPath);
                string pythonExe = ResolvePythonExe(scriptDir);
                AppendConsole(string.Format("[SYS] Launching: \"{0}\" -u \"{1}\" --background --control-stdin", pythonExe, scriptPath), Color.FromArgb(56, 189, 248));

                psi = new ProcessStartInfo
                {
                    FileName = pythonExe,
                    Arguments = string.Format("-u \"{0}\" --background --control-stdin", scriptPath),
                    WorkingDirectory = Directory.Exists(Path.Combine(baseDir, "src")) ? baseDir : scriptDir,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardInput = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
            }

            _engineProcess = new Process { StartInfo = psi, EnableRaisingEvents = true };
            _engineProcess.OutputDataReceived += (s, e) =>
            {
                if (!string.IsNullOrEmpty(e.Data))
                    HandleEngineLine(e.Data, false);
            };
            _engineProcess.ErrorDataReceived += (s, e) =>
            {
                if (!string.IsNullOrEmpty(e.Data))
                    HandleEngineLine(e.Data, true);
            };
            _engineProcess.Exited += (s, e) =>
            {
                if (!_exiting)
                {
                    RunOnUi(() =>
                    {
                        UpdateStatus("STOPPED");
                        AppendConsole("[SYS] Python engine exited.", Color.FromArgb(251, 191, 36));
                    });
                }
            };

            try
            {
                _engineProcess.Start();
                _engineInput = _engineProcess.StandardInput;
                _engineProcess.BeginOutputReadLine();
                _engineProcess.BeginErrorReadLine();
                UpdateStatus("CALIBRATING");
            }
            catch (Exception ex)
            {
                UpdateStatus("STOPPED");
                AppendConsole("[ERR] Failed to start engine: " + ex.Message, Color.FromArgb(248, 113, 113));
                MessageBox.Show(
                    "Failed to start AirDesk engine:\n" + ex.Message,
                    "AirDesk",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
            }
        }

        private void HandleEngineLine(string line, bool isError)
        {
            if (!isError && line.StartsWith("TELEMETRY:", StringComparison.Ordinal))
            {
                string payload = line.Substring(10);
                RunOnUi(() =>
                {
                    ApplyTelemetry(payload);
                    if (_chkRawTelemetry.Checked)
                        AppendConsole(line, Color.FromArgb(100, 116, 139));
                });
                return;
            }

            if (!isError && line.StartsWith("STATE:", StringComparison.Ordinal))
            {
                string state = line.Substring(6).Trim();
                RunOnUi(() =>
                {
                    UpdateStatus(state);
                    AppendConsole(line, Color.FromArgb(56, 189, 248));
                });
                return;
            }

            if (!isError && line.StartsWith("PREVIEW:", StringComparison.Ordinal))
            {
                bool on = line.Substring(8).Trim() == "ON";
                RunOnUi(() =>
                {
                    SetPreviewState(on);
                    AppendConsole(line, Color.FromArgb(56, 189, 248));
                });
                return;
            }

            if (!isError && line.StartsWith("INVERT:", StringComparison.Ordinal))
            {
                bool on = line.Substring(7).Trim() == "ON";
                RunOnUi(() =>
                {
                    SetInvertState(on);
                    AppendConsole(line, Color.FromArgb(56, 189, 248));
                });
                return;
            }

            if (!isError && line.StartsWith("HANDMODE:", StringComparison.Ordinal))
            {
                string mode = line.Substring(9).Trim();
                RunOnUi(() =>
                {
                    SetHandModeState(mode);
                    AppendConsole(line, Color.FromArgb(56, 189, 248));
                });
                return;
            }

            if (!isError && line.StartsWith("AIRGESTURES:", StringComparison.Ordinal))
            {
                bool on = line.Substring(12).Trim() == "ON";
                RunOnUi(() =>
                {
                    SetAirGesturesState(on);
                    AppendConsole(line, Color.FromArgb(56, 189, 248));
                });
                return;
            }

            if (!isError && line.StartsWith("CAMERA:", StringComparison.Ordinal))
            {
                bool released = line.Substring(7).Trim() == "RELEASED";
                RunOnUi(() =>
                {
                    SetCameraReleasedState(released);
                    AppendConsole(line, Color.FromArgb(56, 189, 248));
                });
                return;
            }

            if (!isError && line.StartsWith("RECORDING:", StringComparison.Ordinal))
            {
                bool on = line.Substring(10).Trim() == "ON";
                RunOnUi(() =>
                {
                    SetRecordingState(on);
                    AppendConsole(line, Color.FromArgb(56, 189, 248));
                });
                return;
            }

            RunOnUi(() => AppendConsole(isError ? "[STDERR] " + line : line, PickLogColor(line, isError)));
        }

        private void ApplyTelemetry(string payload)
        {
            var map = new Dictionary<string, string>(StringComparer.Ordinal);
            string[] parts = payload.Split('|');
            for (int i = 0; i < parts.Length; i++)
            {
                int eq = parts[i].IndexOf('=');
                if (eq > 0)
                    map[parts[i].Substring(0, eq)] = parts[i].Substring(eq + 1);
            }

            string state = GetVal(map, "state", _currentState);
            string eye = GetVal(map, "eye", "-");
            string deltaStr = GetVal(map, "delta", "+0.0000");
            string upDzStr = GetVal(map, "up_dz", "0.0085");
            string downDzStr = GetVal(map, "down_dz", "0.0140");
            string pitch = GetVal(map, "pitch", "+0.0");
            string yaw = GetVal(map, "yaw", "+0.0");
            string scrollV = GetVal(map, "scroll_v", "+0");
            string fps = GetVal(map, "fps", "0.0");
            string handMode = GetVal(map, "hand_mode", _handMode);
            string cursorHand = GetVal(map, "cursor_hand", "-");
            string tilt = GetVal(map, "tilt", "-");
            string hands = GetVal(map, "hands", "None");
            string alttab = GetVal(map, "alttab", "OFF");
            string gesture = GetVal(map, "gesture", "-");
            bool invert = GetVal(map, "invert", "OFF") == "ON";
            bool preview = GetVal(map, "preview", "OFF") == "ON";

            UpdateStatus(state);
            SetInvertState(invert);
            SetPreviewState(preview);
            SetHandModeState(handMode);

            _lblFpsBadge.Text = fps + " FPS";
            _lblEyeStatus.Text = "Status: " + eye;
            _lblEyeStatus.ForeColor = (eye == "UP" || eye == "DOWN")
                ? Color.FromArgb(46, 204, 113)
                : (eye.StartsWith("AWAY", StringComparison.Ordinal) || eye == "PAUSED")
                    ? Color.FromArgb(241, 196, 15)
                    : Color.FromArgb(56, 189, 248);

            _lblGazeDelta.Text = string.Format("Delta: {0}  (DZ -{1} / +{2})", deltaStr, upDzStr, downDzStr);
            _lblHeadPose.Text = string.Format("Head Pose: Pitch {0}° | Yaw {1}°", pitch, yaw);
            _lblScrollVel.Text = string.Format("Scroll Velocity: {0} u/s | Invert: {1}", scrollV, invert ? "ON" : "OFF");

            double deltaVal, upDzVal, downDzVal;
            if (double.TryParse(deltaStr, NumberStyles.Float, CultureInfo.InvariantCulture, out deltaVal)
                && double.TryParse(upDzStr, NumberStyles.Float, CultureInfo.InvariantCulture, out upDzVal)
                && double.TryParse(downDzStr, NumberStyles.Float, CultureInfo.InvariantCulture, out downDzVal))
            {
                bool inactive = state != "ACTIVE" || eye == "HAND CURSOR" || eye == "BLINK" || eye == "PAUSED";
                _gazeGauge.UpdateValues(deltaVal, upDzVal, downDzVal, inactive);
            }

            _lblHandMode.Text = "Hand Mode: " + handMode;
            _lblCursorLock.Text = cursorHand == "-"
                ? "Cursor Hand Lock: Unlocked (-)"
                : "Cursor Hand Lock: " + cursorHand + " hand";
            _lblFingerTilt.Text = "Finger 180° Tilt: " + tilt;
            _lblAltTabState.Text = "Alt+Tab Dial: " + alttab;
            _lblAltTabState.ForeColor = alttab == "OFF"
                ? Color.FromArgb(148, 163, 184)
                : Color.FromArgb(46, 204, 113);
            _lblHandsDetail.Text = "Detected Hands: " + hands;
            _lblLastGesture.Text = "Last Action: " + gesture;
        }

        private static string GetVal(Dictionary<string, string> map, string key, string fallback)
        {
            string val;
            return map.TryGetValue(key, out val) ? val : fallback;
        }

        private void SetPreviewState(bool on)
        {
            if (_previewOn == on && _btnPreview != null)
                return;
            _previewOn = on;
            _trayPreviewItem.Text = on ? "Hide Camera Preview (Ctrl+Alt+V)" : "Show Camera Preview (Ctrl+Alt+V)";
            _trayPreviewItem.Checked = on;
            if (_btnPreview != null)
            {
                _btnPreview.Text = on ? "Camera Preview: ON" : "Camera Preview: OFF";
                _btnPreview.BackColor = on ? PillActiveBg : BgControl;
                _btnPreview.ForeColor = on ? PillActiveFg : TextPrimary;
            }
            if (_btnTopPreview != null)
            {
                _btnTopPreview.Text = on ? "Preview ●" : "Preview";
                _btnTopPreview.BackColor = on ? PillActiveBg : BgControl;
                _btnTopPreview.ForeColor = on ? PillActiveFg : TextPrimary;
            }
        }

        private void SetInvertState(bool on)
        {
            if (_invertOn == on && _btnInvert != null)
                return;
            _invertOn = on;
            _trayInvertItem.Checked = on;
            if (_btnInvert != null)
            {
                _btnInvert.Text = on ? "Invert: ON" : "Invert: OFF";
                _btnInvert.BackColor = on ? PillActiveBg : BgControl;
                _btnInvert.ForeColor = on ? PillActiveFg : TextPrimary;
            }
        }

        private void SetHandModeState(string mode)
        {
            _handMode = "CURSOR";
        }

        private void SetCameraReleasedState(bool released)
        {
            if (_cameraReleased == released && _btnCamera != null)
                return;
            _cameraReleased = released;
            if (_trayCameraItem != null)
                _trayCameraItem.Checked = released;
            if (_btnCamera != null)
            {
                _btnCamera.Text = released ? "Camera: FREE" : "Camera: ON";
                _btnCamera.BackColor = released ? PillActiveBg : BgControl;
                _btnCamera.ForeColor = released ? PillActiveFg : TextPrimary;
            }
        }

        private void SetRecordingState(bool on)
        {
            _recordOn = on;
            if (_trayRecordItem != null)
                _trayRecordItem.Checked = on;
            if (_btnRecord != null)
            {
                _btnRecord.Text = on ? "Recording: ON" : "Recording: OFF";
                _btnRecord.BackColor = on ? PillActiveBg : BgControl;
                _btnRecord.ForeColor = on ? PillActiveFg : TextPrimary;
            }
            if (_lblRecBadge != null)
            {
                _lblRecBadge.Text = on ? "REC ON" : "REC OFF";
                _lblRecBadge.ForeColor = on ? Color.FromArgb(248, 113, 113) : TextMuted;
            }
        }

        private void OnOpenRecordingsFolder(object sender, EventArgs e)
        {
            try
            {
                string dir = Path.Combine(Path.GetDirectoryName(ResolveScriptPath()) ?? Environment.CurrentDirectory, "recordings");
                Directory.CreateDirectory(dir);
                Process.Start(new ProcessStartInfo("explorer.exe", "\"" + dir + "\"") { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                MessageBox.Show("Could not open recordings folder:\n" + ex.Message, "AirDesk");
            }
        }

        private void SetAirGesturesState(bool on)
        {
            _airGesturesOn = on;
            if (_trayAirGesturesItem != null)
            {
                _trayAirGesturesItem.Checked = on;
                _trayAirGesturesItem.Text = on ? "Air Gestures: ON" : "Air Gestures: OFF";
            }
            if (_btnTopAirGestures != null)
            {
                _btnTopAirGestures.Text = on ? "Gestures: ON" : "Gestures: OFF";
                _btnTopAirGestures.BackColor = on ? PillActiveBg : BgControl;
                _btnTopAirGestures.ForeColor = on ? PillActiveFg : TextPrimary;
            }
        }

        private void UpdateStatus(string state)
        {
            _currentState = state;
            _isPaused = state == "PAUSED";
            bool readingOn = !_isPaused;
            _trayStatusItem.Text = "AirDesk: " + state;
            _trayPauseItem.Checked = readingOn;
            _trayPauseItem.Text = readingOn ? "Reading Mode: ON (Ctrl+Alt+P)" : "Reading Mode: OFF (Ctrl+Alt+P)";

            if (state == "ACTIVE")
            {
                _trayIcon.Icon = _activeIcon;
                _lblStateBadge.BackColor = Color.FromArgb(46, 204, 113);
                _lblStateBadge.ForeColor = Color.FromArgb(15, 20, 30);
            }
            else if (state == "STOPPED" || state == "MISSING SCRIPT")
            {
                _trayIcon.Icon = _stoppedIcon;
                _lblStateBadge.BackColor = Color.FromArgb(239, 68, 68);
                _lblStateBadge.ForeColor = Color.White;
            }
            else
            {
                _trayIcon.Icon = _pausedIcon;
                _lblStateBadge.BackColor = Color.FromArgb(241, 196, 15);
                _lblStateBadge.ForeColor = Color.FromArgb(15, 20, 30);
            }

            _lblStateBadge.Text = state;
            if (_btnTopPause != null)
            {
                _btnTopPause.Text = readingOn ? "Reading: ON" : "Reading: OFF";
                _btnTopPause.BackColor = readingOn ? PillActiveBg : BgControl;
                _btnTopPause.ForeColor = readingOn ? PillActiveFg : TextPrimary;
            }

            string tip = "AirDesk - " + state;
            _trayIcon.Text = tip.Length > 63 ? tip.Substring(0, 63) : tip;
        }

        private void RunOnUi(Action action)
        {
            try
            {
                if (IsDisposed || !IsHandleCreated)
                    return;
                if (InvokeRequired)
                    BeginInvoke(action);
                else
                    action();
            }
            catch
            {
            }
        }

        private void SendCommand(string cmd)
        {
            try
            {
                if (_engineProcess != null && !_engineProcess.HasExited && _engineInput != null)
                {
                    _engineInput.WriteLine(cmd);
                    _engineInput.Flush();
                    RunOnUi(() => AppendConsole("[CMD] > " + cmd, Color.FromArgb(56, 189, 248)));
                }
                else
                {
                    RunOnUi(() => AppendConsole("[ERR] Engine is not running; command ignored: " + cmd, Color.FromArgb(248, 113, 113)));
                }
            }
            catch (Exception ex)
            {
                RunOnUi(() => AppendConsole("[ERR] Failed to send command: " + ex.Message, Color.FromArgb(248, 113, 113)));
            }
        }

        private void StopEngine()
        {
            if (_engineProcess == null)
                return;

            try
            {
                if (!_engineProcess.HasExited)
                {
                    if (_engineInput != null)
                    {
                        _engineInput.WriteLine("quit");
                        _engineInput.Flush();
                    }
                    if (!_engineProcess.WaitForExit(2000))
                        _engineProcess.Kill();
                }
            }
            catch
            {
            }
            finally
            {
                _engineInput = null;
                _engineProcess.Dispose();
                _engineProcess = null;
            }
        }

        private void RestartEngine()
        {
            AppendConsole("[SYS] Restarting Python engine...", Color.FromArgb(251, 191, 36));
            StopEngine();
            StartEngine();
        }

        private void MinimizeToTray()
        {
            Hide();
            UpdateResourceMonitoringState();
            if (!_minimizedTipShown)
            {
                _minimizedTipShown = true;
                _trayIcon.ShowBalloonTip(
                    2500,
                    "AirDesk Running",
                    "Double-click the tray icon anytime to reopen the Control Center & Console.",
                    ToolTipIcon.Info
                );
            }
        }

        private void RestoreWindow()
        {
            Show();
            WindowState = FormWindowState.Normal;
            Activate();
            UpdateResourceMonitoringState();
        }

        private void InitResourceMonitor()
        {
            try
            {
                var mem = new MemoryStatusEx();
                mem.dwLength = (uint)Marshal.SizeOf(typeof(MemoryStatusEx));
                if (GlobalMemoryStatusEx(ref mem))
                    _totalSysRamBytes = mem.ullTotalPhys;
            }
            catch { }

            _resourceTimer = new System.Windows.Forms.Timer { Interval = 1000 };
            _resourceTimer.Tick += (s, e) => SampleResourceUsage();

            _usageAnimTimer = new System.Windows.Forms.Timer { Interval = 33 };
            _usageAnimTimer.Tick += (s, e) =>
            {
                for (int i = 0; i < _gestureAnims.Count; i++)
                    _gestureAnims[i].Advance(0.033);
            };
        }

        private void UpdateResourceMonitoringState()
        {
            bool visibleNormal = !IsDisposed && Visible && WindowState != FormWindowState.Minimized;

            if (_resourceTimer != null)
            {
                bool shouldMonitor = visibleNormal && _activeTabIndex == ResourcesTabIndex;
                if (shouldMonitor)
                {
                    if (!_resourceTimer.Enabled)
                    {
                        _prevSampleUtc = DateTime.MinValue;
                        _prevGuiCpu = TimeSpan.Zero;
                        _prevEngineCpu = TimeSpan.Zero;
                        _prevEnginePid = -1;
                        SampleResourceUsage();
                        _resourceTimer.Start();
                    }
                }
                else if (_resourceTimer.Enabled)
                {
                    _resourceTimer.Stop();
                }
            }

            if (_usageAnimTimer != null)
            {
                bool shouldAnimate = visibleNormal && _activeTabIndex == UsageTabIndex;
                if (shouldAnimate && !_usageAnimTimer.Enabled)
                    _usageAnimTimer.Start();
                else if (!shouldAnimate && _usageAnimTimer.Enabled)
                    _usageAnimTimer.Stop();
            }
        }

        private void SampleResourceUsage()
        {
            if (IsDisposed || _lblResCpuValue == null)
                return;

            DateTime now = DateTime.UtcNow;
            double elapsedMs = (_prevSampleUtc == DateTime.MinValue) ? 0.0 : (now - _prevSampleUtc).TotalMilliseconds;
            int coreCount = Math.Max(1, Environment.ProcessorCount);

            double guiCpuPct = 0.0;
            double guiRamMb = 0.0;
            int guiThreads = 0;
            try
            {
                using (var self = Process.GetCurrentProcess())
                {
                    self.Refresh();
                    TimeSpan curGuiCpu = self.TotalProcessorTime;
                    if (elapsedMs > 50.0 && _prevGuiCpu > TimeSpan.Zero)
                        guiCpuPct = Math.Max(0.0, (curGuiCpu - _prevGuiCpu).TotalMilliseconds / (elapsedMs * coreCount) * 100.0);
                    _prevGuiCpu = curGuiCpu;
                    guiRamMb = self.WorkingSet64 / (1024.0 * 1024.0);
                    guiThreads = self.Threads.Count;
                }
            }
            catch { }

            double engCpuPct = 0.0;
            double engRamMb = 0.0;
            int engThreads = 0;
            int engPid = -1;
            Process eng = _engineProcess;
            if (eng != null)
            {
                try
                {
                    if (!eng.HasExited)
                    {
                        eng.Refresh();
                        engPid = eng.Id;
                        TimeSpan curEngCpu = eng.TotalProcessorTime;
                        if (engPid == _prevEnginePid && elapsedMs > 50.0)
                            engCpuPct = Math.Max(0.0, (curEngCpu - _prevEngineCpu).TotalMilliseconds / (elapsedMs * coreCount) * 100.0);
                        _prevEngineCpu = curEngCpu;
                        _prevEnginePid = engPid;
                        engRamMb = eng.WorkingSet64 / (1024.0 * 1024.0);
                        engThreads = eng.Threads.Count;
                    }
                    else
                    {
                        _prevEnginePid = -1;
                        _prevEngineCpu = TimeSpan.Zero;
                    }
                }
                catch
                {
                    _prevEnginePid = -1;
                    _prevEngineCpu = TimeSpan.Zero;
                }
            }
            else
            {
                _prevEnginePid = -1;
                _prevEngineCpu = TimeSpan.Zero;
            }

            _prevSampleUtc = now;

            double totalCpuPct = Math.Min(100.0, engCpuPct + guiCpuPct);
            double totalRamMb = engRamMb + guiRamMb;
            if (totalRamMb > _peakTotalRamMb)
                _peakTotalRamMb = totalRamMb;

            _lblResCpuValue.Text = totalCpuPct.ToString("0.0", CultureInfo.InvariantCulture) + "%";
            _lblResCpuSub.Text = string.Format(
                CultureInfo.InvariantCulture,
                "Engine {0:0.0}%  ·  GUI {1:0.0}%",
                engCpuPct,
                guiCpuPct
            );
            _barResCpu.SetFraction(totalCpuPct / 100.0);

            _lblResRamValue.Text = totalRamMb.ToString("0", CultureInfo.InvariantCulture) + " MB";
            _lblResRamSub.Text = string.Format(
                CultureInfo.InvariantCulture,
                "Engine {0:0} MB  ·  GUI {1:0} MB",
                engRamMb,
                guiRamMb
            );
            double sysRamMb = _totalSysRamBytes > 0 ? (_totalSysRamBytes / (1024.0 * 1024.0)) : 8192.0;
            _barResRam.SetFraction(totalRamMb / sysRamMb);

            TimeSpan up = now - _appStartUtc;
            string upText = string.Format("{0:00}:{1:00}:{2:00}", (int)up.TotalHours, up.Minutes, up.Seconds);
            _lblResMeta.Text = string.Format(
                "Engine PID: {0}  ·  Threads: {1}  ·  Uptime: {2}",
                engPid > 0 ? engPid.ToString(CultureInfo.InvariantCulture) : "-",
                engThreads + guiThreads,
                upText
            );
            double sysRamGb = sysRamMb / 1024.0;
            _lblResPeak.Text = string.Format(
                CultureInfo.InvariantCulture,
                "Peak RAM: {0:0} MB  ·  System RAM: {1:0.0} GB  ·  Sampled every 1s (local process counters)",
                _peakTotalRamMb,
                sysRamGb
            );
        }

        private void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            if (!_exiting && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                MinimizeToTray();
                return;
            }
            if (_resourceTimer != null)
            {
                _resourceTimer.Stop();
                _resourceTimer.Dispose();
                _resourceTimer = null;
            }
            if (_usageAnimTimer != null)
            {
                _usageAnimTimer.Stop();
                _usageAnimTimer.Dispose();
                _usageAnimTimer = null;
            }
            StopEngine();
        }

        private static string GetStartupShortcutPath()
        {
            string startupDir = Environment.GetFolderPath(Environment.SpecialFolder.Startup);
            return Path.Combine(startupDir, "AirDesk.lnk");
        }

        private void OnToggleStartup(object sender, EventArgs e)
        {
            string shortcutPath = GetStartupShortcutPath();
            try
            {
                bool enabled;
                if (File.Exists(shortcutPath))
                {
                    File.Delete(shortcutPath);
                    enabled = false;
                }
                else
                {
                    CreateShortcut(shortcutPath, Assembly.GetExecutingAssembly().Location);
                    enabled = true;
                }
                _trayStartupItem.Checked = enabled;
                if (_btnStartup != null)
                    _btnStartup.Text = enabled ? "Startup: ON" : "Startup: OFF";
                AppendConsole("[SYS] Start with Windows: " + (enabled ? "ENABLED" : "DISABLED"), Color.FromArgb(56, 189, 248));
            }
            catch (Exception ex)
            {
                MessageBox.Show("Could not update Startup shortcut:\n" + ex.Message, "AirDesk");
            }
        }

        private void OnOpenMultiAppCamera(object sender, EventArgs e)
        {
            try
            {
                Process.Start(new ProcessStartInfo("ms-settings:camera") { UseShellExecute = true });
                AppendConsole(
                    "[SYS] Opened Windows Camera Settings -> Select your webcam -> Advanced camera options -> Enable 'Allow multiple apps to use camera at the same time'.",
                    Color.FromArgb(56, 189, 248)
                );
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "Open Windows Settings -> Bluetooth & devices -> Cameras -> Advanced camera options -> Allow multiple apps to use camera at the same time.\n\n" + ex.Message,
                    "AirDesk"
                );
            }
        }

        private static void CreateShortcut(string shortcutPath, string targetPath)
        {
            Type shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null)
                throw new InvalidOperationException("WScript.Shell COM object is unavailable.");

            object shell = Activator.CreateInstance(shellType);
            object shortcut = shellType.InvokeMember(
                "CreateShortcut",
                BindingFlags.InvokeMethod,
                null,
                shell,
                new object[] { shortcutPath }
            );
            Type shortcutType = shortcut.GetType();
            shortcutType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { targetPath });
            shortcutType.InvokeMember(
                "WorkingDirectory",
                BindingFlags.SetProperty,
                null,
                shortcut,
                new object[] { Path.GetDirectoryName(targetPath) }
            );
            shortcutType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { "AirDesk Control Center" });
            shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
        }

        private static Image LoadEmbeddedLogo()
        {
            try
            {
                using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("airdesk_icon.png"))
                {
                    if (s != null)
                        return Image.FromStream(s);
                }
            }
            catch { }

            try
            {
                string localPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "airdesk_icon.png");
                if (File.Exists(localPath))
                    return Image.FromFile(localPath);
            }
            catch { }

            return null;
        }

        private static Icon CreateLogoIcon(Image logo, Color statusColor)
        {
            if (logo == null)
                return CreateEyeIcon(statusColor);

            using (var bmp = new Bitmap(32, 32))
            using (var g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.Clear(Color.Transparent);
                g.DrawImage(logo, 0, 0, 32, 32);

                // Small status indicator dot in bottom-right corner for tray state
                using (var ring = new SolidBrush(Color.FromArgb(14, 14, 17)))
                    g.FillEllipse(ring, 19, 19, 13, 13);
                using (var dot = new SolidBrush(statusColor))
                    g.FillEllipse(dot, 21, 21, 9, 9);

                IntPtr hIcon = bmp.GetHicon();
                try
                {
                    using (var temp = Icon.FromHandle(hIcon))
                        return (Icon)temp.Clone();
                }
                finally
                {
                    DestroyIcon(hIcon);
                }
            }
        }

        private static Icon CreateEyeIcon(Color irisColor)
        {
            using (var bmp = new Bitmap(32, 32))
            using (var g = Graphics.FromImage(bmp))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.Clear(Color.Transparent);

                using (var bgBrush = new SolidBrush(Color.FromArgb(32, 36, 44)))
                    g.FillEllipse(bgBrush, 1, 1, 30, 30);

                using (var scleraBrush = new SolidBrush(Color.White))
                    g.FillEllipse(scleraBrush, 4, 9, 24, 14);

                using (var irisBrush = new SolidBrush(irisColor))
                    g.FillEllipse(irisBrush, 10, 10, 12, 12);

                using (var pupilBrush = new SolidBrush(Color.FromArgb(20, 24, 28)))
                    g.FillEllipse(pupilBrush, 13, 13, 6, 6);

                IntPtr hIcon = bmp.GetHicon();
                try
                {
                    using (var temp = Icon.FromHandle(hIcon))
                        return (Icon)temp.Clone();
                }
                finally
                {
                    DestroyIcon(hIcon);
                }
            }
        }

        private void ExitApp()
        {
            _exiting = true;
            StopEngine();
            _trayIcon.Visible = false;
            _trayIcon.Dispose();
            _activeIcon.Dispose();
            _pausedIcon.Dispose();
            _stoppedIcon.Dispose();
            Application.Exit();
        }
    }
}
