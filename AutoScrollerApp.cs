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

namespace AutoScrollerApp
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
            using (var mutex = new Mutex(true, "Local\\AutoScrollerTrayAppMutex", out createdNew))
            {
                if (!createdNew)
                {
                    MessageBox.Show(
                        "AutoScroller is already running (check your taskbar or system tray).",
                        "AutoScroller",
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

    internal sealed class MainForm : Form
    {
        private const int MaxConsoleLines = 1500;

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool DestroyIcon(IntPtr hIcon);

        private readonly NotifyIcon _trayIcon;
        private readonly ToolStripMenuItem _trayStatusItem;
        private readonly ToolStripMenuItem _trayPauseItem;
        private readonly ToolStripMenuItem _trayPreviewItem;
        private readonly ToolStripMenuItem _trayHandModeItem;
        private readonly ToolStripMenuItem _trayInvertItem;
        private readonly ToolStripMenuItem _trayStartupItem;

        private readonly Icon _activeIcon;
        private readonly Icon _pausedIcon;
        private readonly Icon _stoppedIcon;

        // Header controls
        private Label _lblStateBadge;
        private Label _lblFpsBadge;
        private Button _btnTopPause;
        private Button _btnTopPreview;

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

        // Action buttons
        private Button _btnInvert;
        private Button _btnHandMode;
        private Button _btnPreview;
        private Button _btnStartup;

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

        public MainForm()
        {
            _activeIcon = CreateEyeIcon(Color.FromArgb(46, 204, 113));
            _pausedIcon = CreateEyeIcon(Color.FromArgb(241, 196, 15));
            _stoppedIcon = CreateEyeIcon(Color.FromArgb(149, 165, 166));

            Text = "AutoScroller Control Center";
            Icon = _activeIcon;
            Size = new Size(1120, 780);
            MinimumSize = new Size(1060, 680);
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(15, 20, 30);
            ForeColor = Color.FromArgb(229, 231, 235);
            Font = new Font("Segoe UI", 9.5f);

            // System tray setup
            _trayStatusItem = new ToolStripMenuItem("AutoScroller: Starting...") { Enabled = false };
            _trayPauseItem = new ToolStripMenuItem("Pause Eye Scroll (Ctrl+Alt+P)", null, (s, e) => SendCommand("toggle_pause"));
            _trayPreviewItem = new ToolStripMenuItem("Show Camera Preview (Ctrl+Alt+V)", null, (s, e) => SendCommand("toggle_preview"));
            _trayHandModeItem = new ToolStripMenuItem("Hand Mode: Cursor (Ctrl+Alt+M)", null, (s, e) => SendCommand("toggle_hand_mode"));
            _trayInvertItem = new ToolStripMenuItem("Invert Scroll Direction", null, (s, e) => SendCommand("toggle_invert"));
            _trayStartupItem = new ToolStripMenuItem("Start with Windows", null, OnToggleStartup)
            {
                Checked = File.Exists(GetStartupShortcutPath())
            };

            var menu = new ContextMenuStrip();
            menu.Items.Add("Open Control Center", null, (s, e) => RestoreWindow());
            menu.Items.Add(_trayStatusItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(_trayPauseItem);
            menu.Items.Add(_trayPreviewItem);
            menu.Items.Add(_trayHandModeItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Re-Auto-Calibrate (Ctrl+Alt+A)", null, (s, e) => SendCommand("auto_calibrate"));
            menu.Items.Add("Calibrate Center (Ctrl+Alt+C)", null, (s, e) => SendCommand("calibrate_center"));
            menu.Items.Add("Calibrate Top (Ctrl+Alt+T)", null, (s, e) => SendCommand("calibrate_top"));
            menu.Items.Add("Calibrate Bottom (Ctrl+Alt+B)", null, (s, e) => SendCommand("calibrate_bottom"));
            menu.Items.Add(_trayInvertItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(_trayStartupItem);
            menu.Items.Add("Restart Engine", null, (s, e) => RestartEngine());
            menu.Items.Add("Exit", null, (s, e) => ExitApp());

            _trayIcon = new NotifyIcon
            {
                Icon = _pausedIcon,
                Text = "AutoScroller (Starting...)",
                ContextMenuStrip = menu,
                Visible = true
            };
            _trayIcon.DoubleClick += (s, e) => RestoreWindow();

            BuildUi();
            FormClosing += OnFormClosing;
            Shown += (s, e) => StartEngine();
        }

        private void BuildUi()
        {
            var root = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 4,
                Padding = new Padding(12),
                BackColor = Color.FromArgb(15, 20, 30)
            };
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 54));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 232));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 92));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            Controls.Add(root);

            // 1. Header bar
            var header = CreateCardPanel(Color.FromArgb(24, 31, 46));
            header.Dock = DockStyle.Fill;
            header.Margin = new Padding(0, 0, 0, 8);
            root.Controls.Add(header, 0, 0);

            var lblTitle = new Label
            {
                Text = "AutoScroller Control Center",
                Font = new Font("Segoe UI", 13f, FontStyle.Bold),
                ForeColor = Color.White,
                AutoSize = true,
                Location = new Point(14, 11)
            };
            header.Controls.Add(lblTitle);

            _lblStateBadge = new Label
            {
                Text = "STARTING",
                Font = new Font("Segoe UI", 9.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(15, 20, 30),
                BackColor = Color.FromArgb(241, 196, 15),
                TextAlign = ContentAlignment.MiddleCenter,
                Size = new Size(122, 26),
                Location = new Point(268, 10)
            };
            header.Controls.Add(_lblStateBadge);

            _lblFpsBadge = new Label
            {
                Text = "0.0 FPS",
                Font = new Font("Consolas", 9.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(148, 163, 184),
                BackColor = Color.FromArgb(15, 20, 30),
                TextAlign = ContentAlignment.MiddleCenter,
                Size = new Size(86, 26),
                Location = new Point(398, 10)
            };
            header.Controls.Add(_lblFpsBadge);

            var headerButtons = new FlowLayoutPanel
            {
                Dock = DockStyle.Right,
                AutoSize = true,
                FlowDirection = FlowDirection.LeftToRight,
                WrapContents = false,
                Padding = new Padding(0, 7, 10, 0),
                BackColor = Color.Transparent
            };
            header.Controls.Add(headerButtons);

            _btnTopPause = CreateActionButton("Pause Eye Scroll", Color.FromArgb(51, 65, 85), 140);
            _btnTopPause.Click += (s, e) => SendCommand("toggle_pause");
            headerButtons.Controls.Add(_btnTopPause);

            _btnTopPreview = CreateActionButton("Camera Preview: OFF", Color.FromArgb(51, 65, 85), 158);
            _btnTopPreview.Click += (s, e) => SendCommand("toggle_preview");
            headerButtons.Controls.Add(_btnTopPreview);

            var btnTray = CreateActionButton("Minimize to Tray", Color.FromArgb(37, 51, 74), 130);
            btnTray.Click += (s, e) => MinimizeToTray();
            headerButtons.Controls.Add(btnTray);

            var btnExit = CreateActionButton("Exit App", Color.FromArgb(153, 27, 27), 86);
            btnExit.Click += (s, e) => ExitApp();
            headerButtons.Controls.Add(btnExit);

            // 2. Telemetry & Guide 3-Column Strip
            var cardsGrid = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 3,
                RowCount = 1,
                Margin = new Padding(0, 0, 0, 8),
                BackColor = Color.Transparent
            };
            cardsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 34f));
            cardsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 36f));
            cardsGrid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 30f));
            root.Controls.Add(cardsGrid, 0, 1);

            // Card A: Eye Scroll
            var eyeCard = CreateCardPanel(Color.FromArgb(24, 31, 46));
            eyeCard.Dock = DockStyle.Fill;
            eyeCard.Margin = new Padding(0, 0, 6, 0);
            eyeCard.Padding = new Padding(12, 10, 12, 10);
            cardsGrid.Controls.Add(eyeCard, 0, 0);

            eyeCard.Controls.Add(CreateSectionHeader("EYE SCROLL TELEMETRY", 12, 10));
            _lblEyeStatus = CreateInfoLabel("Status: Starting...", 12, 36, Color.FromArgb(56, 189, 248), true);
            _lblGazeDelta = CreateInfoLabel("Delta: +0.0000  (DZ -0.0085 / +0.0140)", 12, 62, Color.FromArgb(203, 213, 225), false);
            _gazeGauge = new GazeGaugeBar { Location = new Point(12, 86), Width = 320, Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right };
            _lblHeadPose = CreateInfoLabel("Head Pose: Pitch +0.0° | Yaw +0.0°", 12, 114, Color.FromArgb(148, 163, 184), false);
            _lblScrollVel = CreateInfoLabel("Scroll Velocity: 0 u/s | Invert: OFF", 12, 138, Color.FromArgb(148, 163, 184), false);
            var lblEyeNote = CreateInfoLabel("Look Up/Down to scroll. Blink rollback stops false scroll.", 12, 168, Color.FromArgb(100, 116, 139), false);

            eyeCard.Controls.Add(_lblEyeStatus);
            eyeCard.Controls.Add(_lblGazeDelta);
            eyeCard.Controls.Add(_gazeGauge);
            eyeCard.Controls.Add(_lblHeadPose);
            eyeCard.Controls.Add(_lblScrollVel);
            eyeCard.Controls.Add(lblEyeNote);
            eyeCard.Resize += (s, e) => _gazeGauge.Width = Math.Max(120, eyeCard.ClientSize.Width - 24);

            // Card B: Hand Gestures & Cursor
            var handCard = CreateCardPanel(Color.FromArgb(24, 31, 46));
            handCard.Dock = DockStyle.Fill;
            handCard.Margin = new Padding(3, 0, 3, 0);
            handCard.Padding = new Padding(12, 10, 12, 10);
            cardsGrid.Controls.Add(handCard, 1, 0);

            handCard.Controls.Add(CreateSectionHeader("HAND GESTURES & CURSOR", 12, 10));
            _lblHandMode = CreateInfoLabel("Hand Mode: CURSOR", 12, 36, Color.FromArgb(46, 204, 113), true);
            _lblCursorLock = CreateInfoLabel("Cursor Hand Lock: Unlocked (-)", 12, 60, Color.FromArgb(203, 213, 225), false);
            _lblFingerTilt = CreateInfoLabel("Finger 180° Tilt: -", 12, 84, Color.FromArgb(203, 213, 225), false);
            _lblAltTabState = CreateInfoLabel("Alt+Tab Dial: OFF", 12, 108, Color.FromArgb(241, 196, 15), false);
            _lblHandsDetail = CreateInfoLabel("Detected Hands: None", 12, 132, Color.FromArgb(148, 163, 184), false);
            _lblHandsDetail.MaximumSize = new Size(370, 36);
            _lblLastGesture = CreateInfoLabel("Last Action: -", 12, 174, Color.FromArgb(52, 211, 153), true);

            handCard.Controls.Add(_lblHandMode);
            handCard.Controls.Add(_lblCursorLock);
            handCard.Controls.Add(_lblFingerTilt);
            handCard.Controls.Add(_lblAltTabState);
            handCard.Controls.Add(_lblHandsDetail);
            handCard.Controls.Add(_lblLastGesture);
            handCard.Resize += (s, e) => _lblHandsDetail.MaximumSize = new Size(Math.Max(200, handCard.ClientSize.Width - 24), 38);

            // Card C: Gesture & Hotkey Guide
            var guideCard = CreateCardPanel(Color.FromArgb(24, 31, 46));
            guideCard.Dock = DockStyle.Fill;
            guideCard.Margin = new Padding(6, 0, 0, 0);
            guideCard.Padding = new Padding(12, 10, 12, 10);
            cardsGrid.Controls.Add(guideCard, 2, 0);

            guideCard.Controls.Add(CreateSectionHeader("GESTURE & HOTKEY GUIDE", 12, 10));
            var guideText = new Label
            {
                Location = new Point(12, 36),
                Size = new Size(300, 178),
                Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom,
                ForeColor = Color.FromArgb(203, 213, 225),
                Font = new Font("Segoe UI", 8.8f),
                Text =
                    "• 1 Finger (Index only): 180° joystick cursor\n" +
                    "• Other Hand 2 / 3 (front or back): Left / Right Click\n" +
                    "• 5-Finger Open Palm + Rotate: Alt+Tab dial\n" +
                    "   Close/drop palm to switch window\n" +
                    "• Hand on face/head: Auto-ignored (FACE_IGNORE)\n\n" +
                    "Global Hotkeys:\n" +
                    "• Ctrl+Alt+P Pause  |  Ctrl+Alt+V Preview\n" +
                    "• Ctrl+Alt+A Re-calib  |  Ctrl+Alt+Z Re-zero\n" +
                    "• Ctrl+Alt+M Mode  |  Ctrl+Alt+Q Quit"
            };
            guideCard.Controls.Add(guideText);

            // 3. Controls & Calibration Bar
            var controlsCard = CreateCardPanel(Color.FromArgb(24, 31, 46));
            controlsCard.Dock = DockStyle.Fill;
            controlsCard.Margin = new Padding(0, 0, 0, 8);
            controlsCard.Padding = new Padding(10, 8, 10, 6);
            root.Controls.Add(controlsCard, 0, 2);

            var controlsFlow = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                RowCount = 2,
                ColumnCount = 1,
                BackColor = Color.Transparent
            };
            controlsFlow.RowStyles.Add(new RowStyle(SizeType.Percent, 50));
            controlsFlow.RowStyles.Add(new RowStyle(SizeType.Percent, 50));
            controlsCard.Controls.Add(controlsFlow);

            var row1 = new FlowLayoutPanel { Dock = DockStyle.Fill, WrapContents = false, BackColor = Color.Transparent };
            var row2 = new FlowLayoutPanel { Dock = DockStyle.Fill, WrapContents = false, BackColor = Color.Transparent };
            controlsFlow.Controls.Add(row1, 0, 0);
            controlsFlow.Controls.Add(row2, 0, 1);

            AddControlButton(row1, "Auto-Calibrate", "auto_calibrate", Color.FromArgb(30, 64, 175), 118);
            AddControlButton(row1, "Calibrate Center", "calibrate_center", Color.FromArgb(51, 65, 85), 124);
            AddControlButton(row1, "Calibrate Top", "calibrate_top", Color.FromArgb(51, 65, 85), 114);
            AddControlButton(row1, "Calibrate Bottom", "calibrate_bottom", Color.FromArgb(51, 65, 85), 128);
            _btnInvert = AddControlButton(row1, "Invert Scroll: OFF", "toggle_invert", Color.FromArgb(51, 65, 85), 132);
            AddControlButton(row1, "Deadzone -", "narrow_dead_zone", Color.FromArgb(51, 65, 85), 98);
            AddControlButton(row1, "Deadzone +", "widen_dead_zone", Color.FromArgb(51, 65, 85), 98);

            _btnHandMode = AddControlButton(row2, "Hand Mode: CURSOR", "toggle_hand_mode", Color.FromArgb(15, 118, 110), 152);
            _btnPreview = AddControlButton(row2, "Show Camera Preview", "toggle_preview", Color.FromArgb(51, 65, 85), 154);
            AddControlButton(row2, "Re-Zero 180° Finger", "zero_finger", Color.FromArgb(51, 65, 85), 150);
            AddControlButton(row2, "Reset Hand Lock", "reset_hands", Color.FromArgb(51, 65, 85), 128);

            _btnStartup = CreateActionButton(
                File.Exists(GetStartupShortcutPath()) ? "Startup: ON" : "Startup: OFF",
                Color.FromArgb(51, 65, 85),
                110
            );
            _btnStartup.Click += OnToggleStartup;
            row2.Controls.Add(_btnStartup);

            var btnRestart = CreateActionButton("Restart Engine", Color.FromArgb(146, 64, 14), 122);
            btnRestart.Click += (s, e) => RestartEngine();
            row2.Controls.Add(btnRestart);

            // 4. Embedded Live Console Panel
            var consoleCard = CreateCardPanel(Color.FromArgb(24, 31, 46));
            consoleCard.Dock = DockStyle.Fill;
            consoleCard.Padding = new Padding(10);
            root.Controls.Add(consoleCard, 0, 3);

            var consoleLayout = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 1,
                RowCount = 3,
                BackColor = Color.Transparent
            };
            consoleLayout.RowStyles.Add(new RowStyle(SizeType.Absolute, 32));
            consoleLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            consoleLayout.RowStyles.Add(new RowStyle(SizeType.Absolute, 34));
            consoleCard.Controls.Add(consoleLayout);

            var consoleBar = new Panel { Dock = DockStyle.Fill, BackColor = Color.Transparent };
            consoleLayout.Controls.Add(consoleBar, 0, 0);

            var lblConsoleTitle = CreateSectionHeader("ENGINE CONSOLE (STDOUT + STDERR)", 2, 6);
            consoleBar.Controls.Add(lblConsoleTitle);

            _lblConsoleCount = new Label
            {
                Text = "0 lines",
                ForeColor = Color.FromArgb(148, 163, 184),
                AutoSize = true,
                Location = new Point(255, 6),
                Font = new Font("Segoe UI", 8.5f)
            };
            consoleBar.Controls.Add(_lblConsoleCount);

            var consoleRightTools = new FlowLayoutPanel
            {
                Dock = DockStyle.Right,
                AutoSize = true,
                FlowDirection = FlowDirection.LeftToRight,
                WrapContents = false,
                BackColor = Color.Transparent
            };
            consoleBar.Controls.Add(consoleRightTools);

            _chkAutoScroll = new CheckBox
            {
                Text = "Auto-scroll",
                Checked = true,
                AutoSize = true,
                ForeColor = Color.FromArgb(203, 213, 225),
                Margin = new Padding(6, 5, 10, 0)
            };
            consoleRightTools.Controls.Add(_chkAutoScroll);

            _chkRawTelemetry = new CheckBox
            {
                Text = "Show raw telemetry",
                Checked = false,
                AutoSize = true,
                ForeColor = Color.FromArgb(203, 213, 225),
                Margin = new Padding(0, 5, 10, 0)
            };
            consoleRightTools.Controls.Add(_chkRawTelemetry);

            var btnCopyLog = CreateActionButton("Copy Log", Color.FromArgb(51, 65, 85), 86);
            btnCopyLog.Height = 26;
            btnCopyLog.Click += (s, e) =>
            {
                if (!string.IsNullOrEmpty(_consoleBox.Text))
                    Clipboard.SetText(_consoleBox.Text);
            };
            consoleRightTools.Controls.Add(btnCopyLog);

            var btnClearLog = CreateActionButton("Clear", Color.FromArgb(51, 65, 85), 68);
            btnClearLog.Height = 26;
            btnClearLog.Click += (s, e) => ClearConsole();
            consoleRightTools.Controls.Add(btnClearLog);

            _consoleBox = new RichTextBox
            {
                Dock = DockStyle.Fill,
                ReadOnly = true,
                WordWrap = false,
                BorderStyle = BorderStyle.FixedSingle,
                BackColor = Color.FromArgb(10, 14, 22),
                ForeColor = Color.FromArgb(209, 213, 219),
                Font = new Font("Consolas", 9.5f),
                ScrollBars = RichTextBoxScrollBars.Both,
                DetectUrls = false
            };
            consoleLayout.Controls.Add(_consoleBox, 0, 1);

            var cmdPanel = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                ColumnCount = 2,
                RowCount = 1,
                Padding = new Padding(0, 6, 0, 0),
                BackColor = Color.Transparent
            };
            cmdPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            cmdPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 110));
            consoleLayout.Controls.Add(cmdPanel, 0, 2);

            _cmdInput = new TextBox
            {
                Dock = DockStyle.Fill,
                BackColor = Color.FromArgb(15, 20, 30),
                ForeColor = Color.White,
                BorderStyle = BorderStyle.FixedSingle,
                Font = new Font("Consolas", 9.5f)
            };
            _cmdInput.KeyDown += (s, e) =>
            {
                if (e.KeyCode == Keys.Enter)
                {
                    e.SuppressKeyPress = true;
                    SubmitConsoleCommand();
                }
            };
            cmdPanel.Controls.Add(_cmdInput, 0, 0);

            var btnSendCmd = CreateActionButton("Send Cmd", Color.FromArgb(30, 64, 175), 102);
            btnSendCmd.Dock = DockStyle.Fill;
            btnSendCmd.Margin = new Padding(8, 0, 0, 0);
            btnSendCmd.Click += (s, e) => SubmitConsoleCommand();
            cmdPanel.Controls.Add(btnSendCmd, 1, 0);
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
                Font = new Font("Segoe UI", 8.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(148, 163, 184)
            };
        }

        private static Label CreateInfoLabel(string text, int x, int y, Color color, bool bold)
        {
            return new Label
            {
                Text = text,
                Location = new Point(x, y),
                AutoSize = true,
                Font = new Font("Segoe UI", 9.2f, bold ? FontStyle.Bold : FontStyle.Regular),
                ForeColor = color
            };
        }

        private static Button CreateActionButton(string text, Color backColor, int width)
        {
            var btn = new Button
            {
                Text = text,
                Width = width,
                Height = 30,
                FlatStyle = FlatStyle.Flat,
                BackColor = backColor,
                ForeColor = Color.White,
                Font = new Font("Segoe UI", 8.8f, FontStyle.Bold),
                Margin = new Padding(0, 0, 6, 0),
                Cursor = Cursors.Hand
            };
            btn.FlatAppearance.BorderColor = Color.FromArgb(71, 85, 105);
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
                    string candidate = Path.Combine(dir, "autoscroll.py");
                    if (File.Exists(candidate))
                        return candidate;
                    DirectoryInfo parent = Directory.GetParent(dir);
                    dir = parent != null ? parent.FullName : null;
                }
            }
            return null;
        }

        private static string ResolvePythonExe(string scriptDir)
        {
            string envPython = Environment.GetEnvironmentVariable("AUTOSCROLLER_PYTHON");
            if (!string.IsNullOrEmpty(envPython) && File.Exists(envPython))
                return envPython;

            if (!string.IsNullOrEmpty(scriptDir))
            {
                string[] venvCandidates = new string[]
                {
                    Path.Combine(scriptDir, @".venv\Scripts\python.exe"),
                    Path.Combine(scriptDir, @"venv\Scripts\python.exe")
                };
                for (int i = 0; i < venvCandidates.Length; i++)
                {
                    if (File.Exists(venvCandidates[i]))
                        return venvCandidates[i];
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
            string scriptPath = ResolveScriptPath();
            if (scriptPath == null)
            {
                UpdateStatus("MISSING SCRIPT");
                AppendConsole("ERROR: Could not find autoscroll.py next to AutoScroller.exe or in current directory.", Color.FromArgb(248, 113, 113));
                MessageBox.Show(
                    "Could not find autoscroll.py next to AutoScroller.exe or in the working directory.",
                    "AutoScroller",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return;
            }

            string scriptDir = Path.GetDirectoryName(scriptPath);
            string pythonExe = ResolvePythonExe(scriptDir);
            AppendConsole(string.Format("[SYS] Launching: \"{0}\" -u \"{1}\" --background --control-stdin", pythonExe, scriptPath), Color.FromArgb(56, 189, 248));

            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = string.Format("-u \"{0}\" --background --control-stdin", scriptPath),
                WorkingDirectory = Path.GetDirectoryName(scriptPath),
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };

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
                    "Failed to start AutoScroller engine:\n" + ex.Message,
                    "AutoScroller",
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
                _btnPreview.Text = on ? "Hide Camera Preview" : "Show Camera Preview";
                _btnPreview.BackColor = on ? Color.FromArgb(30, 64, 175) : Color.FromArgb(51, 65, 85);
            }
            if (_btnTopPreview != null)
            {
                _btnTopPreview.Text = on ? "Camera Preview: ON" : "Camera Preview: OFF";
                _btnTopPreview.BackColor = on ? Color.FromArgb(30, 64, 175) : Color.FromArgb(51, 65, 85);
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
                _btnInvert.Text = on ? "Invert Scroll: ON" : "Invert Scroll: OFF";
                _btnInvert.BackColor = on ? Color.FromArgb(30, 64, 175) : Color.FromArgb(51, 65, 85);
            }
        }

        private void SetHandModeState(string mode)
        {
            if (_handMode == mode && _btnHandMode != null)
                return;
            _handMode = mode;
            _trayHandModeItem.Text = mode == "SWIPE"
                ? "Hand Mode: Swipe (Ctrl+Alt+M)"
                : "Hand Mode: Cursor (Ctrl+Alt+M)";
            if (_btnHandMode != null)
            {
                _btnHandMode.Text = "Hand Mode: " + mode;
                _btnHandMode.BackColor = mode == "CURSOR" ? Color.FromArgb(15, 118, 110) : Color.FromArgb(109, 40, 217);
            }
        }

        private void UpdateStatus(string state)
        {
            _currentState = state;
            _isPaused = state == "PAUSED";
            _trayStatusItem.Text = "AutoScroller: " + state;
            _trayPauseItem.Text = _isPaused ? "Resume Eye Scroll (Ctrl+Alt+P)" : "Pause Eye Scroll (Ctrl+Alt+P)";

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
                _btnTopPause.Text = _isPaused ? "Resume Eye Scroll" : "Pause Eye Scroll";
                _btnTopPause.BackColor = _isPaused ? Color.FromArgb(180, 83, 9) : Color.FromArgb(51, 65, 85);
            }

            string tip = "AutoScroller - " + state;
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
            if (!_minimizedTipShown)
            {
                _minimizedTipShown = true;
                _trayIcon.ShowBalloonTip(
                    2500,
                    "AutoScroller Running",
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
        }

        private void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            if (!_exiting && e.CloseReason == CloseReason.UserClosing)
            {
                e.Cancel = true;
                MinimizeToTray();
                return;
            }
            StopEngine();
        }

        private static string GetStartupShortcutPath()
        {
            string startupDir = Environment.GetFolderPath(Environment.SpecialFolder.Startup);
            return Path.Combine(startupDir, "AutoScroller.lnk");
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
                MessageBox.Show("Could not update Startup shortcut:\n" + ex.Message, "AutoScroller");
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
            shortcutType.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { "AutoScroller Control Center" });
            shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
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
