using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using Microsoft.Win32;
using System.Collections.Generic;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.ServiceProcess;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal sealed class TrialForm : Form
{
    static bool darkTheme;
    static Color ThemeBg { get { return darkTheme ? Color.FromArgb(15, 23, 42) : Color.FromArgb(243, 246, 250); } }
    static Color ThemeCard { get { return darkTheme ? Color.FromArgb(30, 41, 59) : Color.White; } }
    static Color ThemeText { get { return darkTheme ? Color.FromArgb(241, 245, 249) : Color.FromArgb(15, 23, 42); } }
    static Color ThemeSecondary { get { return darkTheme ? Color.FromArgb(148, 163, 184) : Color.FromArgb(100, 116, 139); } }
    static Color ThemeMuted { get { return darkTheme ? Color.FromArgb(100, 116, 139) : Color.FromArgb(148, 163, 184); } }
    static Color ThemeBorder { get { return darkTheme ? Color.FromArgb(51, 65, 85) : Color.FromArgb(226, 232, 240); } }
    static Color ThemeLine { get { return darkTheme ? Color.FromArgb(51, 65, 85) : Color.FromArgb(238, 242, 247); } }
    static Color ThemeChip { get { return darkTheme ? Color.FromArgb(51, 65, 85) : Color.FromArgb(238, 242, 248); } }
    static Color ThemeChipBorder { get { return darkTheme ? Color.FromArgb(51, 65, 85) : Color.FromArgb(220, 227, 238); } }
    static Color ThemeChipHover { get { return darkTheme ? Color.FromArgb(71, 85, 105) : Color.FromArgb(226, 233, 244); } }
    static Color ThemeButtonText { get { return darkTheme ? Color.FromArgb(226, 232, 240) : Color.FromArgb(30, 41, 59); } }
    static Color ThemeSelected { get { return darkTheme ? Color.FromArgb(30, 58, 95) : Color.FromArgb(231, 239, 255); } }
    static Color ThemeStatusText { get { return darkTheme ? Color.FromArgb(203, 213, 225) : Color.FromArgb(51, 65, 85); } }
    static Color ThemeLink { get { return darkTheme ? Color.FromArgb(96, 165, 250) : Color.FromArgb(27, 86, 255); } }
    static Color ThemeAccent { get { return darkTheme ? Color.FromArgb(59, 130, 246) : Color.FromArgb(27, 86, 255); } }
    static Color ThemeAccentHover { get { return darkTheme ? Color.FromArgb(37, 99, 235) : Color.FromArgb(23, 72, 214); } }
    static Color ThemeDangerText { get { return darkTheme ? Color.FromArgb(248, 113, 113) : Color.FromArgb(220, 38, 38); } }
    static Color ThemeOfflineDot { get { return darkTheme ? Color.FromArgb(71, 85, 105) : Color.FromArgb(203, 213, 225); } }
    static Color ThemeRefreshHover { get { return darkTheme ? Color.FromArgb(30, 58, 95) : Color.FromArgb(232, 240, 254); } }
    static Color ThemeRefreshInk { get { return darkTheme ? Color.FromArgb(148, 163, 184) : Color.FromArgb(71, 85, 105); } }
    static Color ThemeRefreshHot { get { return darkTheme ? Color.FromArgb(96, 165, 250) : Color.FromArgb(29, 78, 216); } }
    static Color ThemeInput { get { return darkTheme ? Color.FromArgb(30, 41, 59) : Color.White; } }
    static Color Tw(Color c, Color a, Color b) { int v = c.ToArgb(); return v == a.ToArgb() ? b : (v == b.ToArgb() ? a : c); }
    static Color MapBackTheme(Color c)
    {
        c = Tw(c, Color.FromArgb(243, 246, 250), Color.FromArgb(15, 23, 42));
        c = Tw(c, Color.White, Color.FromArgb(30, 41, 59));
        c = Tw(c, Color.FromArgb(238, 242, 248), Color.FromArgb(51, 65, 85));
        c = Tw(c, Color.FromArgb(231, 239, 255), Color.FromArgb(30, 58, 95));
        c = Tw(c, Color.FromArgb(226, 233, 244), Color.FromArgb(71, 85, 105));
        return c;
    }
    static Color MapForeTheme(Color c)
    {
        c = Tw(c, Color.FromArgb(15, 23, 42), Color.FromArgb(241, 245, 249));
        c = Tw(c, Color.FromArgb(100, 116, 139), Color.FromArgb(148, 163, 184));
        c = Tw(c, Color.FromArgb(30, 41, 59), Color.FromArgb(226, 232, 240));
        c = Tw(c, Color.FromArgb(51, 65, 85), Color.FromArgb(203, 213, 225));
        c = Tw(c, Color.FromArgb(27, 86, 255), Color.FromArgb(96, 165, 250));
        c = Tw(c, Color.FromArgb(220, 38, 38), Color.FromArgb(248, 113, 113));
        return c;
    }
    void ApplyThemeColors(Control root)
    {
        root.BackColor = MapBackTheme(root.BackColor);
        root.ForeColor = MapForeTheme(root.ForeColor);
        var b = root as Button;
        if (b != null && b.FlatStyle == FlatStyle.Flat) {
            b.FlatAppearance.BorderColor = Tw(b.FlatAppearance.BorderColor, Color.FromArgb(220, 227, 238), Color.FromArgb(51, 65, 85));
            b.FlatAppearance.MouseOverBackColor = Tw(b.FlatAppearance.MouseOverBackColor, Color.FromArgb(226, 233, 244), Color.FromArgb(71, 85, 105));
            b.FlatAppearance.MouseDownBackColor = Tw(b.FlatAppearance.MouseDownBackColor, Color.FromArgb(226, 233, 244), Color.FromArgb(71, 85, 105));
        }
        foreach (Control child in root.Controls) ApplyThemeColors(child);
    }
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);
    static void ApplyThemeTitleBar(Form f)
    {
        if (f == null || !f.IsHandleCreated) return;
        try {
            int dark = darkTheme ? 1 : 0;
            DwmSetWindowAttribute(f.Handle, 20, ref dark, 4);
            int caption = darkTheme ? (15 | (23 << 8) | (42 << 16)) : unchecked((int)0xFFFFFFFF);
            int text = darkTheme ? (241 | (245 << 8) | (249 << 16)) : unchecked((int)0xFFFFFFFF);
            DwmSetWindowAttribute(f.Handle, 35, ref caption, 4);
            DwmSetWindowAttribute(f.Handle, 36, ref text, 4);
        } catch (Exception) { }
    }
    void ApplyThemeLive() { ApplyThemeColors(this); ApplyThemeTitleBar(this); Invalidate(true); }
    enum Phase { Starting, Idle, Connecting, Incoming, Verifying, Confirming, Answering, PreparingView, ViewReady, PreparingHost, Viewing, Hosting, Ending, Offline }
    Phase phase;
    bool passwordEnabled, accepted, stopped, filling, rememberCode, rememberPassword, direct;
    string pendingCode, pendingPassword, lastLocalPassword, closingStatus;
    string promptId, promptToken, localPin, pendingPin;
    string pendingPowerAction;
    int pendingPowerPort;
    int generation, lastOutgoing, lastIncoming, passwordRevision;
    string requestedPassword, preparedView;
    long deadline;
    readonly Stopwatch clock = Stopwatch.StartNew();
    static readonly Stopwatch diagWatch = new Stopwatch();
    readonly Timer poll = new Timer { Interval = 30 };
    readonly TrialProcess backend;
    TrialStore store;
    TrialHistory history;
    readonly string localCode;
    readonly bool offscreen, numeric;
    internal const string AppVersion = "2026.12.22.8";
    const string UpdateSignModulus = "st8WQx5EZxmCMlt/+62pU8CyUdVnjSNCv0JTmSQyYMw60UyhgLbRZaw2TB7/DrxAIu5sHWDxoFYbUkVnG4rbCGiObIO746azRn1Q9BelmB1xB/E0AlTClvTNWspUhrQ6TJ6BsYbc6RwPZenkbVGfZwYS9JF5y70DLoMds20n6Ku8g1vHTUOWifs6ZG455t5egi4iuKeVYFdE8l5xNtriQV6g0gUGEvr6ix90232biR8OsKNnYDrgRA2W64OpmejyKhyusyoqaSbnzxXjlL0EMiQMTGczPb8jc3R53q0SsxLbxx9rJHcoSooBBDvcmDoH0tH4KWLT5TDMaSJmsHA84w==";
    const string UpdateSignExponent = "AQAB";
    bool updating, serviceChecking;
    Form updateWindow;
    ProgressBar updateProgress;
    Label updateTitle, updateDetail;
    Button updateCancel;
    volatile bool updateCancelled, updateInstalling;
    internal Button UpdateButton;
    internal Button RollbackButton;
    NotifyIcon trayIcon;
    bool exiting;
    ToolStripMenuItem wakeItem;
    ToolStripMenuItem fileItem;
    ToolStripMenuItem updateItem;
    Timer themeTimer;
    bool pendingOpenFileManager, pendingRemoteUpdate, remoteUpdateChecked;
    int lastViewHttp;
    readonly HashSet<string> onlineSet = new HashSet<string>();
    readonly Dictionary<string, string> wakeMacs = new Dictionary<string, string>(StringComparer.Ordinal);
    Timer presenceTimer;
    bool probing;
    readonly Dictionary<Control, int> rounded = new Dictionary<Control, int>();
    float ui = 1f;   // monitor scale factor; every pixel offset below is written for 96 dpi
    int S(int v) { return (int)Math.Round(v * ui); }
    static float ScreenScale()
    {
        try { using (var g = Graphics.FromHwnd(IntPtr.Zero)) return Math.Max(1f, g.DpiY / 96f); }
        catch (Exception) { return 1f; }
    }
    internal readonly TextBox Target, Password, LocalPassword;
    internal readonly Button WithPassword, Request, Allow, Deny, Disconnect, SavePassword, RandomPassword, TogglePassword;
    internal readonly Button NoticeAllow, NoticeDeny;
    readonly Panel notice;
    readonly Label noticeText;
    internal readonly CheckBox RememberCode, RememberPassword;
    internal readonly Label Status;
    internal readonly ListBox Recent;
    readonly Label localStatus, recentNote;
    TrialAccount account;
    Button AccountButton;
    Label accountLabel;
    readonly Font titleFont = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Bold);
    readonly Font appFont = new Font("Microsoft YaHei UI", 15, FontStyle.Bold);
    readonly Font codeFont = new Font("Consolas", 21, FontStyle.Bold);
    readonly Font bodyFont = new Font("Microsoft YaHei UI", 10);

    internal TrialForm(TrialProcess backend, string localCode, TrialStore store, bool offscreen, bool localOnly = false, bool numeric = false)
    {
        if (numeric && !NumericDeviceCode(localCode)) throw new ArgumentException("Invalid numeric local code");
        this.backend = backend; this.store = store; this.localCode = localCode; this.offscreen = offscreen;
        this.numeric = numeric;
        ServerConfig.Load();
        WriteLog("panel start version=" + AppVersion + " " + ServerConfig.StatusText());
        account = new TrialAccount(store, localCode, numeric);
        Text = "远控桌面端";
        Font = bodyFont;
        darkTheme = !offscreen && ThemeDarkEnabled();
        BackColor = ThemeBg;
        // Scale by hand: letting WinForms autoscale also scales the fonts, and GDI+ then
        // renders those at the monitor DPI again, which clipped every button label.
        ui = ScreenScale();
        AutoScaleMode = AutoScaleMode.None;
        // Fixed three-column layout: history | this device | connect to a device.
        ClientSize = new Size(S(900), S(492)); FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false; MinimizeBox = true; ShowInTaskbar = !offscreen;
        StartPosition = offscreen ? FormStartPosition.Manual : FormStartPosition.CenterScreen;
        DoubleBuffered = true;
        try { var appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); if (appIcon != null) Icon = appIcon; } catch (Exception) { }
        var logo = new PictureBox { Bounds = new Rectangle(S(20), S(12), S(28), S(28)), SizeMode = PictureBoxSizeMode.Zoom, BackColor = Color.Transparent };
        try {
            Icon iconForLogo = new Icon(Application.ExecutablePath, S(64), S(64));   // pick the largest embedded size, not the 32px shell icon
            if (iconForLogo != null) logo.Image = iconForLogo.ToBitmap();
        } catch (Exception) {
            try { var fallback = Icon.ExtractAssociatedIcon(Application.ExecutablePath); if (fallback != null) logo.Image = fallback.ToBitmap(); } catch (Exception) { }
        }
        Controls.Add(logo);
        LabelAt(this, "远控", 58, 8, 74, 36).Font = appFont;
        var versionLabel = LabelAt(this, "v" + AppVersion, 140, 20, 150, 18);
        versionLabel.ForeColor = ThemeMuted;
        versionLabel.Font = new Font("Microsoft YaHei UI", 8.5f);
        UpdateButton = Btn(this, "检查更新", 790, 14, 84, 30);
        StyleSecondary(UpdateButton);
        UpdateButton.Click += delegate { CheckForUpdate(); };
        RollbackButton = Btn(this, "回滚更新", 700, 14, 84, 30);
        StyleSecondary(RollbackButton);
        RollbackButton.Click += delegate { RollbackUpdate(); };
        accountLabel = LabelAt(this, "未登录 · 登录后同步连接历史", 300, 19, 264, 20);
        accountLabel.ForeColor = ThemeSecondary;
        accountLabel.Font = new Font("Microsoft YaHei UI", 8.5f);
        accountLabel.AutoEllipsis = true;
        AccountButton = Btn(this, "账号", 570, 14, 80, 30);
        StylePrimary(AccountButton);
        AccountButton.Click += delegate { ShowAccountDialog(); };
        var settingsButton = Btn(this, "⚙", 656, 14, 34, 30);
        StyleSecondary(settingsButton);
        settingsButton.Font = new Font("Segoe UI Symbol", 12f);
        settingsButton.Click += delegate { ShowSettingsDialog(); };
        UpdateAccountLabel();
        InitTrayIcon();
        if (!offscreen) {
            themeTimer = new Timer { Interval = 5000 };
            themeTimer.Tick += delegate {
                if (ThemeMode() != "system") return;
                bool want = SystemPrefersDark();
                if (want != darkTheme) { darkTheme = want; ApplyThemeLive(); }
            };
            themeTimer.Start();
        }

        var recent = PanelAt(20, 56, 236, "连接历史");
        var refreshButton = new Panel { Bounds = new Rectangle(S(190), S(5), S(34), S(34)), BackColor = ThemeCard, Cursor = Cursors.Hand };
        bool refreshHot = false;
        float refreshAngle = 0f;
        int refreshSpinLeft = 0;
        var refreshSpin = new Timer { Interval = 16 };
        refreshButton.MouseEnter += delegate { refreshHot = true; refreshButton.Invalidate(); };
        refreshButton.MouseLeave += delegate { refreshHot = false; refreshButton.Invalidate(); };
        refreshSpin.Tick += delegate {
            if (refreshSpinLeft <= 0) { refreshSpin.Stop(); refreshAngle = 0f; refreshButton.Invalidate(); return; }
            refreshAngle = (refreshAngle + 24f) % 360f;
            refreshSpinLeft--;
            refreshButton.Invalidate();
        };
        refreshButton.Paint += delegate(object sender, PaintEventArgs e) {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            float s = ui;
            float cx = refreshButton.Width / 2f, cy = refreshButton.Height / 2f;
            if (refreshHot) {
                using (var fill = new SolidBrush(ThemeRefreshHover))
                    g.FillEllipse(fill, 1f * s, 1f * s, refreshButton.Width - 2f * s, refreshButton.Height - 2f * s);
            }
            var state = g.Save();
            if (refreshAngle != 0f) { g.TranslateTransform(cx, cy); g.RotateTransform(refreshAngle); g.TranslateTransform(-cx, -cy); }
            Color ink = refreshHot ? ThemeRefreshHot : ThemeRefreshInk;
            float side = 23f * s;
            float rr = side * 0.30f;
            var rc = new RectangleF(cx - rr, cy - rr, rr * 2f, rr * 2f);
            using (var pen = new Pen(ink, Math.Max(2f, side * 0.12f))) {
                pen.StartCap = LineCap.Flat; pen.EndCap = LineCap.Flat;
                g.DrawArc(pen, rc, 200f, 140f);
                g.DrawArc(pen, rc, 20f, 140f);
            }
            using (var fill = new SolidBrush(ink)) {
                foreach (float deg in new float[] { 340f, 160f }) {
                    double a = deg * Math.PI / 180.0;
                    float px = cx + (float)(rr * Math.Cos(a)), py = cy + (float)(rr * Math.Sin(a));
                    float tx = (float)-Math.Sin(a), ty = (float)Math.Cos(a), nx = -ty, ny = tx;
                    float L = side * 0.20f, half = side * 0.135f;
                    float bx = px - tx * L * 0.30f, by = py - ty * L * 0.30f;
                    float tipX = px + tx * L * 0.70f, tipY = py + ty * L * 0.70f;
                    g.FillPolygon(fill, new PointF[] {
                        new PointF(bx + nx * half, by + ny * half), new PointF(tipX, tipY), new PointF(bx - nx * half, by - ny * half) });
                }
            }
            g.Restore(state);
        };
        refreshButton.Click += delegate {
            refreshAngle = 0f; refreshSpinLeft = 22; refreshSpin.Stop(); refreshSpin.Start();
            RefreshHistory();
        };
        refreshButton.Disposed += delegate { refreshSpin.Stop(); refreshSpin.Dispose(); };
        recent.Controls.Add(refreshButton);
        refreshButton.BringToFront();
        recentNote = LabelAt(recent, "暂无连接记录", 16, 40, 204, 18);
        recentNote.ForeColor = ThemeMuted;
        recentNote.Font = new Font("Microsoft YaHei UI", 8.5f);
        Recent = new ListBox { AccessibleName = "连接历史", DisplayMember = "DisplayName", IntegralHeight = false, BorderStyle = BorderStyle.None,
                               DrawMode = DrawMode.OwnerDrawFixed, ItemHeight = S(46),
                               Bounds = new Rectangle(S(8), S(66), S(220), S(236)), BackColor = ThemeCard };
        recent.Controls.Add(Recent);
        try {
            var db = typeof(Control).GetProperty("DoubleBuffered", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
            if (db != null) db.SetValue(Recent, true, null);
        } catch (Exception) { }
        Recent.DrawItem += delegate(object sender, DrawItemEventArgs e) { DrawHistoryItem(e); };
        var hint = LabelAt(recent, "右击设备：远程唤醒 / 重命名 / 清除凭据", 8, 304, 222, 40);
        hint.ForeColor = ThemeMuted;
        hint.Font = new Font("Microsoft YaHei UI", 8f);
        hint.TextAlign = ContentAlignment.TopLeft;
        Recent.SelectedIndexChanged += delegate {
            var entry = Recent.SelectedItem as TrialHistoryEntry;
            if (phase != Phase.Idle) return;
            if (entry == null || !PeerCode(entry.DeviceCode) || entry.DeviceCode == localCode) {
                if (numeric) ResetPeerFields();
                return;
            }
            filling = true;
            try {
                Target.Text = entry.DeviceCode;
                ResetPeerFields();
                // Default behaviour: bring the saved password back, no extra click.
                // History written by another mode can carry a key this store rejects, so
                // validate first and never let a lookup kill the window.
                string key = numeric ? entry.Fingerprint : entry.DeviceCode;
                bool usable = numeric ? TrialHistory.IsFingerprint(key) : PeerCode(key);
                string saved = null;
                if (usable) { try { saved = this.store.Load(key); } catch (Exception) { saved = null; } }
                if (!SixDigits(saved) && key != entry.DeviceCode) {
                    // Older records were keyed by device code; try that before giving up.
                    try { saved = this.store.Load(entry.DeviceCode); } catch (Exception) { saved = null; }
                }
                if (SixDigits(saved)) { Password.Text = saved; RememberPassword.Checked = true; }
            }
            finally { filling = false; }
        };
        // Double-clicking a history device should feel like "just connect": reuse the
        // saved password when there is one, and fall back to the password box otherwise.
        Recent.DoubleClick += delegate {
            // The first click may only activate an inactive window; bind the double-click
            // to the row under the pointer instead of whatever was selected beforehand.
            Point pt = Recent.PointToClient(Cursor.Position);
            int hit = Recent.IndexFromPoint(pt);
            if (hit >= 0) Recent.SelectedIndex = hit;
            ConnectSelected();
        };
        // Right-click drives the per-device actions: wake a sleeping machine, rename it, or
        // forget its saved credentials. Same set as UU's device list.
        var historyMenu = new ContextMenuStrip();
        fileItem = new ToolStripMenuItem("文件管理", null, delegate { OpenFileManagerSelected(); });
        updateItem = new ToolStripMenuItem("更新被控端", null, delegate { UpdateSelected(); });
        wakeItem = new ToolStripMenuItem("远程唤醒", null, delegate { WakeSelected(); });
        var powerMenu = new ToolStripMenuItem("电源操作");
        powerMenu.DropDownItems.Add(wakeItem);
        powerMenu.DropDownItems.Add(new ToolStripMenuItem("锁定", null, delegate { PowerSelected("lock"); }));
        powerMenu.DropDownItems.Add(new ToolStripMenuItem("重启", null, delegate { PowerSelected("reboot"); }));
        powerMenu.DropDownItems.Add(new ToolStripMenuItem("关机", null, delegate { PowerSelected("shutdown"); }));
        var renameItem = new ToolStripMenuItem("重命名…", null, delegate { RenameSelected(); });
        var forgetItem = new ToolStripMenuItem("清除保存的凭据", null, delegate { ConfirmForgetSelected(); });
        var deleteItem = new ToolStripMenuItem("删除记录", null, delegate { ConfirmDeleteSelected(); });
        historyMenu.Items.Add(fileItem);
        historyMenu.Items.Add(updateItem);
        historyMenu.Items.Add(powerMenu);
        historyMenu.Items.Add(renameItem);
        historyMenu.Items.Add(forgetItem);
        historyMenu.Items.Add(deleteItem);
        Recent.ContextMenuStrip = historyMenu;
        // The list is a native ListBox, so it never gets WM_CONTEXTMENU itself when it does
        // not hold the focus: open the menu from the click instead of relying on the default.
        Recent.MouseUp += delegate(object sender, MouseEventArgs e) {
            if (e.Button != MouseButtons.Right) return;
            int index = Recent.IndexFromPoint(e.Location);
            if (index < 0) { Recent.ClearSelected(); return; }
            Recent.SelectedIndex = index;
            historyMenu.Show(Recent, e.Location);
        };
        historyMenu.Opening += delegate(object sender, CancelEventArgs e) {
            var entry = Recent.SelectedItem as TrialHistoryEntry;
            bool usable = phase == Phase.Idle && entry != null && entry.DeviceCode != localCode;
            fileItem.Enabled = usable;
            updateItem.Enabled = usable && numeric && entry != null && NumericDeviceCode(entry.DeviceCode);
            wakeItem.Enabled = usable && WakeMac(entry) != null;
            powerMenu.Enabled = usable && numeric && entry != null && NumericDeviceCode(entry.DeviceCode);
            renameItem.Enabled = usable;
            forgetItem.Enabled = usable && CanForget(entry);
            deleteItem.Enabled = usable;
        };

        var local = PanelAt(272, 56, 296, "允许控制本机");
        LabelAt(local, "本机设备码", 16, 44, 264, 18).ForeColor = ThemeSecondary;
        bool automatic = AutoDeviceCode(localCode);
        if (automatic) { codeFont.Dispose(); codeFont = new Font("Consolas", 10.5f, FontStyle.Bold); }
        LabelAt(local, localCode, 16, 62, 264, 44).Font = codeFont;
        var copyButton = Btn(local, "复制设备码", 16, 112, 264, 32);
        StyleSecondary(copyButton);
        copyButton.Click += delegate {
            // One paste should hand the other side everything it needs.
            string secret = passwordEnabled && SixDigits(LocalPassword.Text) ? LocalPassword.Text : lastLocalPassword;
            try {
                Clipboard.SetText(SixDigits(secret) ? localCode + Environment.NewLine + secret : localCode);
                localStatus.Text = SixDigits(secret) ? "已复制设备码和密码" : "已复制本机设备码（尚未启用密码）";
            }
            catch (System.Runtime.InteropServices.ExternalException) { localStatus.Text = "剪贴板忙，请稍后重试"; }
        };
        LabelAt(local, "设置本机密码（6 位数字）", 16, 158, 264, 18).ForeColor = ThemeSecondary;
        LocalPassword = Input(local, "本机密码", 16, 180, 120, true);
        var reveal = Box(local, "显示", 146, 176, 70);
        reveal.CheckedChanged += delegate { LocalPassword.UseSystemPasswordChar = !reveal.Checked; };
        SavePassword = Btn(local, "保存密码", 16, 212, 80, 32);
        RandomPassword = Btn(local, "随机生成", 102, 212, 84, 32);
        TogglePassword = Btn(local, "启用密码", 192, 212, 88, 32);
        StyleSecondary(SavePassword); StyleSecondary(RandomPassword); StyleSecondary(TogglePassword);
        TogglePassword.Visible = false;
        localStatus = LabelAt(local, "正在读取密码设置…", 16, 250, 264, 20);
        localStatus.ForeColor = ThemeMuted;
        localStatus.Font = new Font("Microsoft YaHei UI", 8.5f);
        Allow = Btn(local, "接受申请", 16, 282, 122, 36);
        Deny = Btn(local, "拒绝申请", 148, 282, 132, 36);
        StyleSecondary(Allow);
        StyleSecondary(Deny);

        var peer = PanelAt(584, 56, 296, "控制其他设备");
        LabelAt(peer, "对方设备码（跨网：设备码@IP）", 16, 44, 264, 18).ForeColor = ThemeSecondary;
        Target = Input(peer, "对方设备码", 16, 66, 264, false);
        Target.MaxLength = automatic ? 26 : 40;
        if (automatic) Target.CharacterCasing = CharacterCasing.Upper;
        LabelAt(peer, "对方密码（发起申请时可留空）", 16, 104, 264, 18).ForeColor = ThemeSecondary;
        Password = Input(peer, "对方密码", 16, 126, 190, true);
        var revealPeer = Box(peer, "显示", 214, 122, 70);
        revealPeer.AccessibleName = "显示对方密码";
        revealPeer.CheckedChanged += delegate { Password.UseSystemPasswordChar = !revealPeer.Checked; };
        RememberCode = Box(peer, "记住设备码", 16, 158, 120);
        RememberPassword = Box(peer, "记住密码", 146, 158, 120);
        // Remembering is the default: a second connection should not ask again.
        RememberCode.Checked = true;
        RememberPassword.Checked = true;
        WithPassword = Btn(peer, "用密码连接", 16, 192, 126, 36);
        Request = Btn(peer, "发起申请", 150, 192, 130, 36);
        StyleSecondary(WithPassword);
        StyleSecondary(Request);
        // Banner shown while this machine is being asked to allow control. It replaces the
        // status line, so a request is impossible to miss.
        notice = new Panel { Bounds = new Rectangle(S(20), S(330), S(860), S(66)), BackColor = Color.FromArgb(214, 92, 0), Visible = false };
        Controls.Add(notice);
        noticeText = LabelAt(notice, "", 18, 4, 600, 58);
        noticeText.Font = new Font("Microsoft YaHei UI", 11.5f, FontStyle.Bold);
        noticeText.ForeColor = Color.White;
        NoticeAllow = Btn(notice, "接受并开始", 640, 15, 108, 36);
        NoticeDeny = Btn(notice, "拒绝", 756, 15, 88, 36);
        StylePrimary(NoticeAllow);
        NoticeAllow.BackColor = Color.FromArgb(22, 163, 74);
        NoticeDeny.FlatStyle = FlatStyle.Flat;
        NoticeDeny.BackColor = ThemeCard; NoticeDeny.ForeColor = ThemeText;
        notice.BringToFront();
        Status = LabelAt(this, "正在启动试用后端…", 20, 424, 720, 48);
        Status.ForeColor = ThemeStatusText;
        Status.Font = new Font("Microsoft YaHei UI", 10);
        // A granted session has no reject button any more, so the controlled side needs its own
        // way out of a live lease; the same button aborts an attempt that is still being set up.
        Disconnect = Btn(this, "断开", 764, 428, 116, 38);
        StyleDanger(Disconnect);
        Disconnect.Visible = false;
        Disconnect.Click += delegate { if (CanCancel) CancelNow(); };
        SavePassword.Click += delegate { SetPassword(LocalPassword.Text); };
        RandomPassword.Click += delegate { SetPassword(RandomCode(lastLocalPassword)); };
        TogglePassword.Click += delegate {
            if (passwordEnabled) SetPassword("-");
            else SetPassword(SixDigits(LocalPassword.Text) ? LocalPassword.Text : RandomCode(lastLocalPassword));
        };
        Allow.Click += delegate { Answer(true); };
        Deny.Click += delegate { Answer(false); };
        NoticeAllow.Click += delegate { Answer(true); };
        NoticeDeny.Click += delegate { Answer(false); };
        WithPassword.Click += delegate { Connect(true); };
        Request.Click += delegate { Connect(false); };
        RememberCode.CheckedChanged += delegate { if (!RememberCode.Checked) RememberPassword.Checked = false; };
        RememberPassword.CheckedChanged += delegate { if (RememberPassword.Checked) RememberCode.Checked = true; };
        Target.TextChanged += delegate { if (!filling) { Recent.ClearSelected(); FillCredential(); } };
        if (!numeric) InitTarget();
        Set(Phase.Starting, Status.Text, 15000);
        poll.Tick += delegate { Tick(); };
        HandleCreated += delegate { ApplyThemeTitleBar(this); };
        Shown += delegate { ApplyRounded(); KeepOnScreen(); ApplyThemeTitleBar(this); };
        Shown += delegate {
            if (localOnly) {
                Set(Phase.Offline, "设备身份已就绪。请连接一个局域网后重新打开；当前没有唯一可用的局域网地址。", 0);
                if (!numeric) InitPassword(false);
                try {
                    string pin = backend.OfflineHistoryFingerprint(numeric);
                    if (numeric) {
                        if (!TrialHistory.IsFingerprint(pin)) throw new IOException("Missing offline device identity");
                        InitNumericStore(pin);
                        InitPassword(false);
                    }
                    InitHistory(pin);
                }
                catch (Exception e) { if (!StorageError(e) && !(e is FormatException)) throw; Status.Text += " · 无法读取连接历史"; }
                return;
            }
            try { backend.Start(); poll.Start(); }
            catch (Exception e) { if (!ProcessError(e)) throw; Fail("无法启动试用后端，请检查运行路径"); }
        };
    }

    protected override bool ShowWithoutActivation { get { return offscreen; } }
    protected override void Dispose(bool disposing)
    {
        if (disposing) {
            DisposeTrayIcon();
            Shutdown(); poll.Dispose();
            if (presenceTimer != null) presenceTimer.Dispose();
            if (themeTimer != null) { themeTimer.Stop(); themeTimer.Dispose(); }
        }
        base.Dispose(disposing);
        if (disposing) {
            titleFont.Dispose(); codeFont.Dispose(); bodyFont.Dispose();
            appFont.Dispose();
        }
    }
    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        Shutdown(); base.OnFormClosed(e);
    }
    static bool TrayMinimizeEnabled()
    {
        try {
            using (var key = Registry.CurrentUser.OpenSubKey(@"Software\yuankong\Client")) {
                var v = key == null ? null : key.GetValue("MinimizeToTray");
                return v == null || Convert.ToInt32(v) != 0;
            }
        } catch (Exception) { return true; }
    }
    static void SetTrayMinimize(bool on)
    {
        using (var key = Registry.CurrentUser.CreateSubKey(@"Software\yuankong\Client")) {
            if (key != null) key.SetValue("MinimizeToTray", on ? 1 : 0, RegistryValueKind.DWord);
        }
    }
    static string ThemeMode()
    {
        try {
            using (var key = Registry.CurrentUser.OpenSubKey(@"Software\yuankong\Client")) {
                var v = key == null ? null : key.GetValue("Theme");
                string mode = v == null ? "light" : v.ToString().ToLowerInvariant();
                return mode == "dark" || mode == "light" || mode == "system" ? mode : "light";
            }
        } catch (Exception) { return "light"; }
    }
    static bool SystemPrefersDark()
    {
        try {
            using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")) {
                var v = key == null ? null : key.GetValue("AppsUseLightTheme");
                return v != null && Convert.ToInt32(v) == 0;
            }
        } catch (Exception) { return false; }
    }
    static bool ThemeDarkEnabled()
    {
        string mode = ThemeMode();
        return mode == "dark" || (mode == "system" && SystemPrefersDark());
    }
    static void SetThemeMode(string mode)
    {
        using (var key = Registry.CurrentUser.CreateSubKey(@"Software\yuankong\Client")) {
            if (key != null) key.SetValue("Theme", mode == "dark" || mode == "system" ? mode : "light", RegistryValueKind.String);
        }
    }
    void InitTrayIcon()
    {
        if (offscreen || trayIcon != null) return;
        var menu = new ContextMenuStrip();
        menu.Items.Add("显示主界面", null, delegate { RestoreFromTray(); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("退出", null, delegate { exiting = true; Close(); });
        trayIcon = new NotifyIcon { Icon = this.Icon ?? SystemIcons.Application, Text = "远控桌面端", ContextMenuStrip = menu,
            Visible = TrayMinimizeEnabled() };
        trayIcon.DoubleClick += delegate { RestoreFromTray(); };
    }
    void RestoreFromTray()
    {
        if (IsDisposed) return;
        WindowState = FormWindowState.Normal;
        ShowInTaskbar = !offscreen;
        Show();
        Activate();
        BringToFront();
    }
    void HideToTray()
    {
        if (trayIcon == null) return;
        WindowState = FormWindowState.Normal;
        Hide();
        ShowInTaskbar = false;
        try { trayIcon.ShowBalloonTip(1500, "远控", "已最小化到托盘，双击图标恢复。", ToolTipIcon.Info); } catch (Exception) { }
    }
    void DisposeTrayIcon()
    {
        if (trayIcon == null) return;
        try { trayIcon.Visible = false; } catch (Exception) { }
        trayIcon.Dispose(); trayIcon = null;
    }
    protected override void OnResize(EventArgs e)
    {
        base.OnResize(e);
        if (!offscreen && WindowState == FormWindowState.Minimized && TrayMinimizeEnabled() && trayIcon != null) HideToTray();
    }
    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!exiting && !offscreen && e.CloseReason == CloseReason.UserClosing && TrayMinimizeEnabled() && trayIcon != null) {
            e.Cancel = true;
            HideToTray();
            return;
        }
        DisposeTrayIcon();
        base.OnFormClosing(e);
    }
    static string DesktopLogDir()
    {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "yuankong");
    }
    internal static void WriteLog(string msg)
    {
        try
        {
            string dir = DesktopLogDir();
            Directory.CreateDirectory(dir);
            File.AppendAllText(Path.Combine(dir, "desktop.log"),
                DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff ") + msg + "\r\n", Encoding.UTF8);
        }
        catch (Exception) { }
    }
    static string ReadLogTail(string path, int maxBytes)
    {
        try
        {
            if (!File.Exists(path)) return "";
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                long start = Math.Max(0, fs.Length - maxBytes);
                fs.Seek(start, SeekOrigin.Begin);
                byte[] buf = new byte[(int)(fs.Length - start)];
                int read = 0, n;
                while (read < buf.Length && (n = fs.Read(buf, read, buf.Length - read)) > 0) read += n;
                return Encoding.UTF8.GetString(buf, 0, read);
            }
        }
        catch (Exception ex) { return "(读取失败: " + ex.Message + ")"; }
    }
    static string CollectLogs()
    {
        var sb = new StringBuilder();
        string pd = DesktopLogDir();
        string service = Path.Combine(pd, "service");
        string la = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "yuankong");
        var files = new List<string>();
        Action<string> add = delegate(string f) { if (File.Exists(f) && !files.Contains(f)) files.Add(f); };
        add(Path.Combine(pd, "desktop.log"));
        add(Path.Combine(pd, "install.log"));
        add(Path.Combine(la, "diag.log"));
        try
        {
            if (Directory.Exists(service))
            {
                foreach (string f in Directory.GetFiles(service, "*.log")) add(f);
                foreach (string f in Directory.GetFiles(pd, "*.log")) add(f);
            }
        }
        catch (Exception) { }
        sb.AppendLine("远控桌面端日志  版本 " + AppVersion + "  " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"));
        sb.AppendLine("日志目录: " + pd);
        if (files.Count == 0) sb.AppendLine("暂无日志文件。");
        foreach (string f in files)
        {
            sb.AppendLine();
            sb.AppendLine("===== " + f + " =====");
            sb.AppendLine(ReadLogTail(f, 48000));
        }
        return sb.ToString();
    }
    void ShowLogsDialog()
    {
        using (var dlg = new Form())
        {
            dlg.HandleCreated += delegate { ApplyThemeTitleBar(dlg); };
            dlg.Text = "运行日志"; dlg.BackColor = ThemeBg; dlg.Font = bodyFont;
            dlg.ClientSize = new Size(S(760), S(560));
            dlg.MinimizeBox = dlg.MaximizeBox = false; dlg.StartPosition = FormStartPosition.CenterParent;
            var box = new TextBox
            {
                Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Both, WordWrap = false,
                Bounds = new Rectangle(S(20), S(20), S(720), S(478)),
                BackColor = ThemeInput, ForeColor = ThemeText,
                Font = new Font("Consolas", 9f), Text = CollectLogs()
            };
            dlg.Controls.Add(box);
            var refresh = Btn(dlg, "刷新", 20, 512, 90, 34); StyleSecondary(refresh);
            var copy = Btn(dlg, "复制", 120, 512, 90, 34); StyleSecondary(copy);
            var folder = Btn(dlg, "打开日志目录", 220, 512, 130, 34); StyleSecondary(folder);
            var close = Btn(dlg, "关闭", 650, 512, 90, 34); StylePrimary(close);
            refresh.Click += delegate { box.Text = CollectLogs(); };
            copy.Click += delegate { try { Clipboard.SetText(box.Text ?? ""); } catch (Exception) { } };
            folder.Click += delegate
            {
                try { Directory.CreateDirectory(DesktopLogDir()); Process.Start("explorer.exe", DesktopLogDir()); } catch (Exception) { }
            };
            close.Click += delegate { dlg.Close(); };
            dlg.ShowDialog(this);
        }
    }
    void ShowSettingsDialog()
    {
        bool serverChanged = false;
        using (var dlg = new Form()) {
            dlg.HandleCreated += delegate { ApplyThemeTitleBar(dlg); };
            dlg.Text = "设置"; dlg.BackColor = ThemeBg;
            dlg.Font = bodyFont; dlg.AutoScaleMode = AutoScaleMode.None;
            dlg.ClientSize = new Size(S(380), S(486));
            dlg.FormBorderStyle = FormBorderStyle.FixedDialog; dlg.StartPosition = FormStartPosition.CenterParent;
            dlg.MinimizeBox = dlg.MaximizeBox = false; dlg.ShowInTaskbar = false;
            var title = LabelAt(dlg, "设置", 20, 16, 200, 28);
            title.Font = new Font("Microsoft YaHei UI", 14, FontStyle.Bold);
            var trayBox = new CheckBox { Text = "是否最小化到任务栏托盘", Checked = TrayMinimizeEnabled(), Font = bodyFont,
                AutoSize = false, ForeColor = ThemeText, BackColor = Color.Transparent,
                Bounds = new Rectangle(S(20), S(58), S(340), S(24)) };
            dlg.Controls.Add(trayBox);
            var trayTip = LabelAt(dlg, "开启后，点最小化或关闭会收起到右下角托盘，不退出；托盘图标可恢复或退出。", 20, 86, 340, 38);
            trayTip.ForeColor = ThemeSecondary; trayTip.Font = new Font("Microsoft YaHei UI", 8.5f);
            var startBox = new CheckBox { Text = "是否开机启动", Checked = AutoStartEnabled(), Font = bodyFont,
                AutoSize = false, ForeColor = ThemeText, BackColor = Color.Transparent,
                Bounds = new Rectangle(S(20), S(134), S(340), S(24)) };
            dlg.Controls.Add(startBox);
            var startTip = LabelAt(dlg, "登录 Windows 后自动启动远控面板。", 20, 162, 340, 24);
            startTip.ForeColor = ThemeSecondary; startTip.Font = new Font("Microsoft YaHei UI", 8.5f);
            var themeLabel = LabelAt(dlg, "主题", 20, 196, 200, 20);
            themeLabel.ForeColor = ThemeSecondary; themeLabel.Font = new Font("Microsoft YaHei UI", 8.5f);
            string currentMode = ThemeMode();
            var systemRadio = new RadioButton { Text = "跟随系统", Checked = currentMode == "system", Font = bodyFont, ForeColor = ThemeText,
                BackColor = Color.Transparent, AutoSize = false, Bounds = new Rectangle(S(20), S(220), S(110), S(24)) };
            var lightRadio = new RadioButton { Text = "浅色", Checked = currentMode == "light", Font = bodyFont, ForeColor = ThemeText,
                BackColor = Color.Transparent, AutoSize = false, Bounds = new Rectangle(S(135), S(220), S(70), S(24)) };
            var darkRadio = new RadioButton { Text = "深色", Checked = currentMode == "dark", Font = bodyFont, ForeColor = ThemeText,
                BackColor = Color.Transparent, AutoSize = false, Bounds = new Rectangle(S(210), S(220), S(70), S(24)) };
            dlg.Controls.Add(systemRadio); dlg.Controls.Add(lightRadio); dlg.Controls.Add(darkRadio);

            var serverLabel = LabelAt(dlg, "自定义服务器（留空 = 仅局域网模式；可直接粘贴邀请码）", 20, 256, 340, 20);
            serverLabel.ForeColor = ThemeSecondary; serverLabel.Font = new Font("Microsoft YaHei UI", 8.5f);
            var urlBox = new TextBox { Bounds = new Rectangle(S(20), S(280), S(340), S(26)), Font = bodyFont,
                BackColor = ThemeInput, ForeColor = ThemeText, BorderStyle = BorderStyle.FixedSingle,
                Text = ServerConfig.SavedUrl ?? "" };
            dlg.Controls.Add(urlBox);
            var tokenLabel = LabelAt(dlg, "访问令牌（粘贴邀请码时可留空）", 20, 314, 340, 18);
            tokenLabel.ForeColor = ThemeSecondary; tokenLabel.Font = new Font("Microsoft YaHei UI", 8.5f);
            var tokenBox = new TextBox { Bounds = new Rectangle(S(20), S(336), S(340), S(26)), Font = bodyFont,
                BackColor = ThemeInput, ForeColor = ThemeText, BorderStyle = BorderStyle.FixedSingle,
                UseSystemPasswordChar = true, Text = ServerConfig.SavedToken ?? "" };
            dlg.Controls.Add(tokenBox);
            var serverTip = LabelAt(dlg, ServerConfig.StatusText() + "；保存服务器后会重启远控生效。", 20, 370, 340, 32);
            serverTip.ForeColor = ThemeSecondary; serverTip.Font = new Font("Microsoft YaHei UI", 8.5f);

            var save = Btn(dlg, "保存", 20, 426, 100, 38); StylePrimary(save);
            var cancel = Btn(dlg, "取消", 128, 426, 100, 38); StyleSecondary(cancel);
            var logBtn = Btn(dlg, "查看日志", 236, 426, 120, 38); StyleSecondary(logBtn);
            logBtn.Click += delegate { ShowLogsDialog(); };
            save.Click += delegate {
                try {
                    string newUrl = (urlBox.Text ?? "").Trim();
                    string newToken = (tokenBox.Text ?? "").Trim();
                    if (newUrl != (ServerConfig.SavedUrl ?? "") || newToken != (ServerConfig.SavedToken ?? "")) {
                        bool ok = newUrl.Length == 0 ? ServerConfig.Clear() : ServerConfig.Apply(newUrl, newToken);
                        if (!ok) { WriteLog("server config failed: " + ServerConfig.LastError); MessageBox.Show(dlg, "服务器配置失败：" + ServerConfig.LastError, "设置"); return; }
                        WriteLog("server config changed (invite=" + (newUrl.IndexOf("yk1.") == 0) + ")");
                        serverChanged = true;
                    }
                    bool wasDark = darkTheme;
                    string wantMode = systemRadio.Checked ? "system" : (darkRadio.Checked ? "dark" : "light");
                    bool wantDark = wantMode == "dark" || (wantMode == "system" && SystemPrefersDark());
                    SetTrayMinimize(trayBox.Checked);
                    SetAutoStart(startBox.Checked);
                    SetThemeMode(wantMode);
                    if (trayIcon != null) trayIcon.Visible = trayBox.Checked;
                    dlg.Close();
                    if (wantDark != wasDark) { darkTheme = wantDark; ApplyThemeLive(); }
                } catch (Exception ex) { WriteLog("settings failed: " + ex.Message); MessageBox.Show(dlg, "保存设置失败：" + ex.Message, "设置"); }
            };
            cancel.Click += delegate { dlg.Close(); };
            dlg.ShowDialog(this);
        }
        if (serverChanged) {
            try { if (RtcServiceExists()) RestartRtcService(); } catch (Exception) { }
            MessageBox.Show(this, "服务器配置已保存，远控将重新启动以应用配置。", "设置");
            Application.Restart();
        }
    }
    static bool AutoStartEnabled()
    {
        using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run"))
            return key != null && key.GetValue("yuankong-desktop") != null;
    }
    static void SetAutoStart(bool on)
    {
        using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", true)) {
            if (key == null) throw new IOException("无法打开注册表启动项");
            if (on) key.SetValue("yuankong-desktop", "\"" + Application.ExecutablePath + "\"");
            else key.DeleteValue("yuankong-desktop", false);
        }
    }
    static string HttpGet(string url, int timeoutMs)
    {
        var req = (HttpWebRequest)WebRequest.Create(url);
        req.Timeout = timeoutMs; req.ReadWriteTimeout = timeoutMs; req.Proxy = null;
        using (var resp = (HttpWebResponse)req.GetResponse())
        using (var reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
            return reader.ReadToEnd();
    }
    static string JsonField(string json, string name)
    {
        var m = System.Text.RegularExpressions.Regex.Match(json ?? "",
            "\"" + System.Text.RegularExpressions.Regex.Escape(name) + "\"\\s*:\\s*\"([^\"]*)\"");
        return m.Success ? m.Groups[1].Value : null;
    }
    static int CompareVersion(string a, string b)
    {
        string[] x = (a ?? "").Split('.'), y = (b ?? "").Split('.');
        for (int i = 0; i < Math.Max(x.Length, y.Length); i++) {
            int xi = 0, yi = 0;
            if (i < x.Length && !int.TryParse(x[i], out xi)) xi = 0;
            if (i < y.Length && !int.TryParse(y[i], out yi)) yi = 0;
            if (xi != yi) return xi < yi ? -1 : 1;
        }
        return 0;
    }
    bool VerifyUpdateSignature(string blob, string sigB64)
    {
        try {
            var p = new CspParameters(24, "Microsoft Enhanced RSA and AES Cryptographic Provider");
            using (var rsa = new RSACryptoServiceProvider(p)) {
                rsa.ImportParameters(new RSAParameters {
                    Modulus = Convert.FromBase64String(UpdateSignModulus),
                    Exponent = Convert.FromBase64String(UpdateSignExponent)
                });
                return rsa.VerifyData(Encoding.UTF8.GetBytes(blob), "SHA256", Convert.FromBase64String(sigB64));
            }
        } catch { return false; }
    }
    void CheckForUpdate()
    {
        if (updating) return;
        string updateBase = ServerConfig.UpdateBase;
        if (String.IsNullOrEmpty(updateBase)) {
            MessageBox.Show(this, "未配置服务器，局域网模式下不支持在线更新。\n请在「设置」中填写自定义服务器地址。", "检查更新");
            return;
        }
        updating = true; UpdateButton.Enabled = false;
        Status.Text = "正在检查更新…";
        var worker = new System.Threading.Thread(new System.Threading.ThreadStart(delegate {
            string error = null, version = null, file = null, sha = null, notes = null, sig = null;
            try {
                string json = HttpGet(updateBase + "version.json", 8000);
                version = JsonField(json, "version"); file = JsonField(json, "file");
                sha = JsonField(json, "sha256"); notes = JsonField(json, "notes"); sig = JsonField(json, "signature");
                if (string.IsNullOrEmpty(sig) || !VerifyUpdateSignature(version + "|" + file + "|" + sha, sig))
                    throw new Exception("更新包签名校验失败");
            } catch (Exception e) { error = e.Message; }
            try {
                BeginInvoke((MethodInvoker)delegate {
                    updating = false; UpdateButton.Enabled = true;
                    if (error != null) { Status.Text = "检查更新失败"; MessageBox.Show(this, "无法连接更新服务器：" + error, "检查更新"); return; }
                    if (version == null || file == null) { Status.Text = "检查更新失败"; MessageBox.Show(this, "更新服务器返回的内容无法识别。", "检查更新"); return; }
                    if (CompareVersion(version, AppVersion) <= 0) {
                        Status.Text = "已是最新版本 " + AppVersion;
                        MessageBox.Show(this, "当前已是最新版本（" + AppVersion + "）。", "检查更新");
                        return;
                    }
                    string msg = "发现新版本 " + version + "（当前 " + AppVersion + "）。" + (string.IsNullOrEmpty(notes) ? "" : "\n\n" + notes) + "\n\n是否立即下载并更新？";
                    if (MessageBox.Show(this, msg, "检查更新", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) { Status.Text = "已取消更新"; return; }
                    updating = true; UpdateButton.Enabled = false;
                    ShowUpdateWindow(version);
                    var dl = new System.Threading.Thread(new System.Threading.ThreadStart(delegate { DownloadAndApply(file, sha, version); }));
                    dl.IsBackground = true; dl.Start();
                });
            } catch (InvalidOperationException) { }
        }));
        worker.IsBackground = true; worker.Start();
    }
    void ShowUpdateWindow(string version)
    {
        if (updateWindow != null) { try { updateWindow.Dispose(); } catch (Exception) { } }
        var f = new Form();
        f.Text = "下载更新";
        f.FormBorderStyle = FormBorderStyle.FixedDialog;
        f.StartPosition = FormStartPosition.CenterScreen;
        f.ClientSize = new Size(S(440), S(154));
        f.MaximizeBox = false; f.MinimizeBox = false; f.ShowInTaskbar = false;
        f.BackColor = ThemeBg; f.ForeColor = ThemeText;
        f.Font = new Font("Microsoft YaHei UI", 9.5f);
        updateTitle = new Label { Bounds = new Rectangle(S(18), S(14), S(404), S(26)), Text = "正在下载新版本 " + version,
            ForeColor = ThemeText, BackColor = Color.Transparent, Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Bold) };
        updateProgress = new ProgressBar { Bounds = new Rectangle(S(18), S(50), S(404), S(24)), Minimum = 0, Maximum = 100, Style = ProgressBarStyle.Continuous };
        updateDetail = new Label { Bounds = new Rectangle(S(18), S(80), S(404), S(22)), Text = "正在连接更新服务器…", ForeColor = ThemeSecondary, BackColor = Color.Transparent };
        updateCancel = new Button { Bounds = new Rectangle(S(342), S(112), S(80), S(28)), Text = "取消", FlatStyle = FlatStyle.Flat,
            BackColor = ThemeCard, ForeColor = ThemeText, TabStop = false };
        updateCancel.FlatAppearance.BorderColor = ThemeBorder;
        updateCancel.Click += delegate { if (!updateInstalling) { updateCancelled = true; updateCancel.Enabled = false; updateDetail.Text = "正在取消…"; } };
        f.Controls.AddRange(new Control[] { updateTitle, updateProgress, updateDetail, updateCancel });
        f.FormClosing += delegate(object sender, FormClosingEventArgs e) {
            if (updating && !updateInstalling) { e.Cancel = true; updateCancelled = true; updateCancel.Enabled = false; updateDetail.Text = "正在取消…"; }
        };
        updateWindow = f;
        f.Show(this);
        f.BringToFront();
        f.Activate();
    }
    void UpdateWindowState(string title, string detail, int percent)
    {
        try {
            BeginInvoke((MethodInvoker)delegate {
                if (updateWindow == null || updateWindow.IsDisposed) return;
                if (title != null) updateTitle.Text = title;
                if (detail != null) updateDetail.Text = detail;
                if (percent >= 0) updateProgress.Value = Math.Max(0, Math.Min(100, percent));
            });
        } catch (Exception) { }
    }
    void DownloadAndApply(string file, string sha, string version)
    {
        string error = null;
        updateCancelled = false; updateInstalling = false;
        Stopwatch shownAt = Stopwatch.StartNew();
        try {
            string dir = Path.Combine(Path.GetTempPath(), "rtc-update-" + version);
            if (Directory.Exists(dir)) Directory.Delete(dir, true);
            Directory.CreateDirectory(dir);
            string zip = Path.Combine(dir, "update.zip");
            UpdateWindowState("正在下载新版本 " + version, "正在连接更新服务器…", 0);
            string updateBase = ServerConfig.UpdateBase;
            if (String.IsNullOrEmpty(updateBase)) throw new IOException("未配置服务器，无法下载更新");
            var req = (HttpWebRequest)WebRequest.Create(updateBase + file);
            req.Timeout = 15000; req.ReadWriteTimeout = 30000; req.Proxy = null;
            using (var resp = (HttpWebResponse)req.GetResponse())
            using (var src = resp.GetResponseStream())
            using (var fs = File.Create(zip)) {
                long total = resp.ContentLength;
                byte[] buf = new byte[65536];
                long got = 0, lastUi = -1;
                Stopwatch sw = Stopwatch.StartNew();
                int n;
                while ((n = src.Read(buf, 0, buf.Length)) > 0) {
                    if (updateCancelled) throw new IOException("已取消更新");
                    fs.Write(buf, 0, n); got += n;
                    long now = sw.ElapsedMilliseconds;
                    if (now - lastUi >= 100 || (total > 0 && got >= total)) {
                        lastUi = now;
                        int pct = total > 0 ? (int)Math.Min(100, got * 100 / total) : 0;
                        double mb = got / 1048576.0;
                        double speed = mb / Math.Max(0.001, now / 1000.0);
                        string size = total > 0 ? String.Format(CultureInfo.InvariantCulture, "{0:F1} / {1:F1} MB", mb, total / 1048576.0)
                                                : String.Format(CultureInfo.InvariantCulture, "{0:F1} MB", mb);
                        UpdateWindowState(null, size + " · " + pct + "% · " + String.Format(CultureInfo.InvariantCulture, "{0:F1} MB/s", speed), pct);
                    }
                }
            }
            if (updateCancelled) throw new IOException("已取消更新");
            UpdateWindowState(null, "下载完成，正在校验更新包…", 100);
            if (!string.IsNullOrEmpty(sha)) {
                string got;
                using (var s = File.OpenRead(zip))
                using (var h = SHA256.Create()) {
                    var bytes = h.ComputeHash(s);
                    var sb = new StringBuilder();
                    foreach (var byteValue in bytes) sb.Append(byteValue.ToString("x2"));
                    got = sb.ToString();
                }
                if (!string.Equals(got, sha, StringComparison.OrdinalIgnoreCase)) throw new IOException("更新包校验失败");
            }
            using (var za = ZipFile.OpenRead(zip)) {
                var en = za.GetEntry("yuankong-desktop.exe");
                if (en == null) throw new IOException("更新包缺少主程序");
                byte[] eb;
                using (var es = en.Open())
                using (var ms = new MemoryStream()) { es.CopyTo(ms); eb = ms.ToArray(); }
                if (!Encoding.Unicode.GetString(eb).Contains(version))
                    throw new IOException("更新包内主程序版本与目标版本不一致，已取消更新");
            }
            UpdateWindowState(null, "校验通过，正在准备安装…", 100);
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string work = Path.Combine(dir, "files");
            string ps = Path.Combine(dir, "apply.ps1");
            string rb = Path.Combine(root, "rollback", "pre-" + version + "-" + DateTime.Now.ToString("yyyyMMddHHmmss"));
            var psb = new StringBuilder();
            psb.Append("$ErrorActionPreference='Stop'\r\n");
            psb.Append("for($i=0;$i -lt 120;$i++){ if(-not (Get-Process -Name yuankong-desktop -ErrorAction SilentlyContinue)){ break }; Start-Sleep -Milliseconds 500 }\r\n");
            psb.Append("Start-Sleep -Milliseconds 700\r\n");
            psb.Append("Get-Process ffdec_client,vplenc-combined -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue\r\n");
            psb.Append("$zip=" + PsQ(zip) + "\r\n$work=" + PsQ(work) + "\r\n$root=" + PsQ(root.TrimEnd('\\')) + "\r\n$rb=" + PsQ(rb) + "\r\n$svcName='yuankong-service'\r\n");
            psb.Append("$svc=Get-Service -Name $svcName -ErrorAction SilentlyContinue\r\n");
            psb.Append("if($svc -and $svc.Status -ne 'Stopped'){ Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue; for($i=0;$i -lt 40;$i++){ if((Get-Service -Name $svcName -ea SilentlyContinue).Status -eq 'Stopped'){ break }; Start-Sleep -Milliseconds 500 } }\r\n");
            psb.Append("if(Test-Path -LiteralPath $rb){ Remove-Item -LiteralPath $rb -Recurse -Force }\r\nNew-Item -ItemType Directory -Force -Path $rb | Out-Null\r\n");
            psb.Append("Expand-Archive -LiteralPath $zip -DestinationPath $work -Force\r\n$files=@(Get-ChildItem -LiteralPath $work -Recurse -File)\r\n$newFiles=@()\r\n");
            psb.Append("try {\r\n");
            psb.Append("  foreach($f in $files){ $rel=$f.FullName.Substring($work.Length).TrimStart('\\'); $dst=Join-Path $root $rel; if(Test-Path -LiteralPath $dst){ $bak=Join-Path $rb $rel; $bd=Split-Path -Parent $bak; if(-not(Test-Path -LiteralPath $bd)){ New-Item -ItemType Directory -Force -Path $bd | Out-Null }; Copy-Item -LiteralPath $dst -Destination $bak -Force } else { $newFiles+=$rel } }\r\n");
            psb.Append("  foreach($f in $files){ $rel=$f.FullName.Substring($work.Length).TrimStart('\\'); $dst=Join-Path $root $rel; $dd=Split-Path -Parent $dst; if(-not(Test-Path -LiteralPath $dd)){ New-Item -ItemType Directory -Force -Path $dd | Out-Null }; Copy-Item -LiteralPath $f.FullName -Destination $dst -Force }\r\n");
            psb.Append("  $m='from_version=" + AppVersion + "'; $m+=[Environment]::NewLine+'to_version=" + version + "';\r\n");
            psb.Append("  foreach($n in $newFiles){ $m+=[Environment]::NewLine+'new='+$n }\r\n");
            psb.Append("  [IO.File]::WriteAllText((Join-Path $rb 'manifest.txt'), $m, (New-Object System.Text.UTF8Encoding($false)))\r\n");
            psb.Append("  if($svc){ Start-Service -Name $svcName; for($i=0;$i -lt 80;$i++){ if((Get-Service -Name $svcName -ea SilentlyContinue).Status -eq 'Running'){ break }; Start-Sleep -Milliseconds 500 } }\r\n");
            psb.Append("} catch {\r\n");
            psb.Append("  if(Test-Path -LiteralPath $rb){ Get-ChildItem -LiteralPath $rb -Recurse -File | ForEach-Object { $rel=$_.FullName.Substring($rb.Length).TrimStart('\\'); if($rel -ne 'manifest.txt'){ $dst=Join-Path $root $rel; $dd=Split-Path -Parent $dst; if(-not(Test-Path -LiteralPath $dd)){ New-Item -ItemType Directory -Force -Path $dd | Out-Null }; Copy-Item -LiteralPath $_.FullName -Destination $dst -Force } } }\r\n");
            psb.Append("  foreach($n in $newFiles){ $p=Join-Path $root $n; if(Test-Path -LiteralPath $p){ Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue } }\r\n");
            psb.Append("  if(Test-Path -LiteralPath (Join-Path $rb 'manifest.txt')){ Remove-Item -LiteralPath $rb -Recurse -Force -ErrorAction SilentlyContinue }\r\n");
            psb.Append("  if($svc){ try { Start-Service -Name $svcName -ErrorAction SilentlyContinue } catch {} }\r\n");
            psb.Append("  throw\r\n}\r\n");
            psb.Append("Start-Process -FilePath " + PsQ(Path.Combine(root, "yuankong-desktop.exe")) + "\r\n");
            File.WriteAllText(ps, psb.ToString(), new UTF8Encoding(false));
            updateInstalling = true;
            UpdateWindowState("正在安装更新 " + version, "正在替换文件，完成后将自动重启…", 100);
            int remain = 1800 - (int)shownAt.ElapsedMilliseconds;
            if (remain > 0) System.Threading.Thread.Sleep(remain);
            Process.Start(new ProcessStartInfo("powershell.exe",
                "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + ps + "\"") {
                UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden });
            System.Threading.Thread.Sleep(700);
        } catch (Exception e) { error = e.Message; }
        try {
            BeginInvoke((MethodInvoker)delegate {
                updating = false; UpdateButton.Enabled = true;
                if (updateWindow != null) { try { updateWindow.Close(); updateWindow.Dispose(); } catch (Exception) { } updateWindow = null; }
                if (error != null) {
                    Status.Text = updateCancelled ? "已取消更新" : "更新失败";
                    MessageBox.Show(this, updateCancelled ? "已取消更新。" : "更新失败：" + error, "检查更新");
                    return;
                }
                exiting = true;
                Close();
            });
        } catch (InvalidOperationException) { }
    }
    static string PsQ(string value) { return "'" + (value ?? "").Replace("'", "''") + "'"; }
    static string ManifestValue(string text, string key)
    {
        foreach (var raw in (text ?? "").Split(new char[] {'\r', '\n'}, StringSplitOptions.RemoveEmptyEntries)) {
            if (raw.StartsWith(key + "=", StringComparison.Ordinal)) return raw.Substring(key.Length + 1);
        }
        return "";
    }
    void RollbackUpdate()
    {
        if (updating) return;
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string rollbackRoot = Path.Combine(root, "rollback");
        string latest = null;
        DateTime latestAt = DateTime.MinValue;
        if (Directory.Exists(rollbackRoot)) {
            foreach (string dir in Directory.GetDirectories(rollbackRoot)) {
                string manifest = Path.Combine(dir, "manifest.txt");
                if (!File.Exists(manifest)) continue;
                DateTime at = File.GetLastWriteTimeUtc(manifest);
                if (at > latestAt) { latestAt = at; latest = dir; }
            }
        }
        if (latest == null) {
            MessageBox.Show(this, "没有可回滚的更新。只有通过“检查更新”升级后才会生成回滚点。", "回滚更新");
            return;
        }
        string text = "";
        try { text = File.ReadAllText(Path.Combine(latest, "manifest.txt")); } catch (Exception) { }
        string fromVer = ManifestValue(text, "from_version");
        if (MessageBox.Show(this, "回滚将恢复更新前的文件并重启远控" + (fromVer.Length > 0 ? "（回到 " + fromVer + "）" : "") + "。继续？", "回滚更新", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
        try {
            string ps = Path.Combine(Path.GetTempPath(), "rtc-rollback-" + DateTime.Now.Ticks + ".ps1");
            var sb = new StringBuilder();
            sb.Append("$ErrorActionPreference='Stop'\r\n");
            sb.Append("for($i=0;$i -lt 120;$i++){ if(-not (Get-Process -Name yuankong-desktop -ErrorAction SilentlyContinue)){ break }; Start-Sleep -Milliseconds 500 }\r\n");
            sb.Append("Start-Sleep -Milliseconds 700\r\n");
            sb.Append("Get-Process ffdec_client,vplenc-combined -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue\r\n");
            sb.Append("$root=" + PsQ(root.TrimEnd('\\')) + "\r\n$rb=" + PsQ(latest) + "\r\n$svcName='yuankong-service'\r\n");
            sb.Append("$svc=Get-Service -Name $svcName -ErrorAction SilentlyContinue\r\n");
            sb.Append("if($svc -and $svc.Status -ne 'Stopped'){ Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue; for($i=0;$i -lt 40;$i++){ if((Get-Service -Name $svcName -ea SilentlyContinue).Status -eq 'Stopped'){ break }; Start-Sleep -Milliseconds 250 } }\r\n");
            sb.Append("Get-ChildItem -LiteralPath $rb -Recurse -File | ForEach-Object { $rel=$_.FullName.Substring($rb.Length).TrimStart('\\'); if($rel -ne 'manifest.txt'){ $dst=Join-Path $root $rel; $dd=Split-Path -Parent $dst; if(-not (Test-Path -LiteralPath $dd)){ New-Item -ItemType Directory -Force -Path $dd | Out-Null }; Copy-Item -LiteralPath $_.FullName -Destination $dst -Force } }\r\n");
            sb.Append("$mf=Join-Path $rb 'manifest.txt'\r\n");
            sb.Append("if(Test-Path -LiteralPath $mf){ Get-Content -LiteralPath $mf | Where-Object { $_ -like 'new=*' } | ForEach-Object { $p=Join-Path $root $_.Substring(4); if(Test-Path -LiteralPath $p){ Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue } } }\r\n");
            sb.Append("if($svc){ Start-Service -Name $svcName -ErrorAction SilentlyContinue; for($i=0;$i -lt 80;$i++){ if((Get-Service -Name $svcName -ea SilentlyContinue).Status -eq 'Running'){ break }; Start-Sleep -Milliseconds 250 } }\r\n");
            sb.Append("Remove-Item -LiteralPath $rb -Recurse -Force -ErrorAction SilentlyContinue\r\n");
            sb.Append("Start-Process -FilePath " + PsQ(Path.Combine(root, "yuankong-desktop.exe")) + "\r\n");
            File.WriteAllText(ps, sb.ToString(), new UTF8Encoding(false));
            Process.Start(new ProcessStartInfo("powershell.exe",
                "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + ps + "\"") {
                UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden });
            exiting = true;
            Close();
        } catch (Exception e) {
            MessageBox.Show(this, "无法启动回滚：" + e.Message, "回滚更新");
        }
    }
    void Shutdown() { if (stopped) return; stopped = true; poll.Stop(); ClearPending(); backend.Dispose(); }
    static bool StorageError(Exception e) { return e is IOException || e is UnauthorizedAccessException || e is CryptographicException; }
    static bool ProcessError(Exception e) { return e is IOException || e is InvalidOperationException || e is Win32Exception || e is UnauthorizedAccessException; }
    internal static bool SixDigits(string value)
    { return Digits(value, 6); }
    internal static bool NumericDeviceCode(string value)
    { return Digits(value, 9); }
    internal static bool DeviceCode(string value)
    { return NumericDeviceCode(value) || AutoDeviceCode(value); }
    internal static bool AutoDeviceCode(string value)
    {
        if (value == null || value.Length != 26 || "AEIMQUY4".IndexOf(value[25]) < 0) return false;
        foreach (char c in value) if (!((c >= 'A' && c <= 'Z') || (c >= '2' && c <= '7'))) return false;
        return true;
    }
    bool PeerCode(string value)
    { return AutoDeviceCode(localCode) ? AutoDeviceCode(value) : NumericDeviceCode(value); }
    static bool Digits(string value, int length)
    {
        if (value == null || value.Length != length) return false;
        foreach (char c in value) if (c < '0' || c > '9') return false;
        return true;
    }
    static string RandomCode(string previous)
    {
        using (var rng = RandomNumberGenerator.Create()) {
            var bytes = new byte[4];
            while (true) {
                rng.GetBytes(bytes);
                uint n = BitConverter.ToUInt32(bytes, 0);
                if (n >= 4294000000u) continue;
                string code = (n % 1000000).ToString("D6", CultureInfo.InvariantCulture);
                if (code != previous) return code;
            }
        }
    }
    void InitTarget()
    {
        try { Target.Text = store.Last(); }
        catch (Exception e) { if (!StorageError(e)) throw; Status.Text += " · 无法读取试用凭据"; }
    }
    // A window dragged (or restored) outside the visible desktop looks like a ghost:
    // present in the taskbar, absent from the screen. Pull it back on every show.
    void KeepOnScreen()
    {
        var screen = Screen.FromControl(this) ?? Screen.PrimaryScreen;
        var area = screen.WorkingArea;
        int width = Math.Min(Width, area.Width), height = Math.Min(Height, area.Height);
        if (Width > area.Width || Height > area.Height) Size = new Size(width, height);
        int left = Math.Min(Math.Max(Left, area.Left), area.Right - Width);
        int top = Math.Min(Math.Max(Top, area.Top), area.Bottom - Height);
        if (Left != left || Top != top) Location = new Point(left, top);
    }
    string SelectedPin()
    {
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (entry == null || entry.DeviceCode != Target.Text || entry.DeviceCode == localCode ||
            !NumericDeviceCode(entry.DeviceCode) || !TrialHistory.IsFingerprint(entry.Fingerprint) ||
            entry.Fingerprint == localPin) return null;
        // Account sync can seed a history row before this PC has ever seen the peer;
        // such a row carries a synthetic account id, not the peer's TLS pin. Passing it
        // as a pin would reject the peer's genuine certificate, so treat it as unknown
        // and let the authenticated handshake record the real fingerprint.
        if (TrialAccount.IsSynthetic(entry.Fingerprint, entry.DeviceCode)) return null;
        return entry.Fingerprint;
    }
    void ResetPeerFields()
    {
        Password.Clear(); RememberCode.Checked = true; RememberPassword.Checked = true;
    }
    void ConnectSelected()
    {
        if (phase != Phase.Idle) return;
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (entry == null || !PeerCode(entry.DeviceCode) || entry.DeviceCode == localCode) return;
        string pin = numeric ? entry.Fingerprint : entry.DeviceCode;
        filling = true;
        try { Target.Text = entry.DeviceCode; }
        finally { filling = false; }
        if (pin == null) { Password.Clear(); Password.Focus(); Status.Text = "这台设备没有保存的密码，请输入 6 位密码"; return; }
        string saved;
        try { saved = store.Load(pin); }
        catch (Exception) { saved = null; }
        if (!SixDigits(saved)) {
            Password.Clear();
            Password.Focus();
            Status.Text = "这台设备没有保存的密码，请输入 6 位密码";
            return;
        }
        Password.Text = saved;
        RememberPassword.Checked = true;
        Connect(true);
    }
    void OpenFileManagerSelected()
    {
        if (phase != Phase.Idle) return;
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (entry == null || !PeerCode(entry.DeviceCode) || entry.DeviceCode == localCode) return;
        string pin = numeric ? entry.Fingerprint : entry.DeviceCode;
        string saved = null;
        try { if (pin != null) saved = store.Load(pin); }
        catch (Exception) { saved = null; }
        if (!SixDigits(saved)) {
            MessageBox.Show(this, "先连接这台设备一次并勾选“记住密码”，之后才能从历史记录直接打开文件管理。", "文件管理");
            return;
        }
        filling = true;
        try { Target.Text = entry.DeviceCode; }
        finally { filling = false; }
        Password.Text = saved;
        RememberPassword.Checked = true;
        pendingOpenFileManager = true;
        Connect(true);
    }
    void LaunchFileManager(int controlPort)
    {
        try {
            string exe = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "viewer", "RtcFileManager.exe");
            if (!File.Exists(exe)) { Status.Text = "未找到文件管理程序"; return; }
            Process.Start(new ProcessStartInfo(exe, "--control 127.0.0.1:" + Number(controlPort)) {
                UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(exe)
            });
        } catch (Exception e) {
            MessageBox.Show(this, "打开文件管理失败：" + e.Message, "文件管理");
        }
    }
    void PowerSelected(string action)
    {
        if (phase != Phase.Idle) return;
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (!numeric || entry == null || !NumericDeviceCode(entry.DeviceCode) || entry.DeviceCode == localCode) return;
        string label = action == "lock" ? "锁定" : (action == "reboot" ? "重启" : "关机");
        if (MessageBox.Show(this, "确定要" + label + "被控端“" + entry.DisplayName + "”吗？" + ((action == "reboot" || action == "shutdown") ? "\n当前会话会断开。" : ""),
                "电源操作", MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;
        string pin = TrialHistory.IsFingerprint(entry.Fingerprint) ? entry.Fingerprint : null;
        string saved = null;
        try { if (pin != null) saved = store.Load(pin); }
        catch (Exception) { saved = null; }
        if (!SixDigits(saved)) {
            MessageBox.Show(this, "这台设备没有保存的密码。请先手动连接一次并勾选“记住密码”，之后可直接右击执行电源操作。", "电源操作");
            return;
        }
        filling = true;
        try { Target.Text = entry.DeviceCode; }
        finally { filling = false; }
        Password.Text = saved;
        RememberPassword.Checked = true;
        pendingPowerAction = action;
        Connect(true);
    }
    void UpdateSelected()
    {
        if (phase != Phase.Idle) return;
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (!numeric || entry == null || !NumericDeviceCode(entry.DeviceCode) || entry.DeviceCode == localCode) return;
        string saved = null;
        try { saved = store.Load(entry.Fingerprint); }
        catch (Exception) { saved = null; }
        if (!SixDigits(saved)) {
            MessageBox.Show(this, "这台设备没有保存的密码。请先手动连接一次并勾选“记住密码”，之后可直接右击更新被控端。", "更新被控端");
            return;
        }
        filling = true;
        try { Target.Text = entry.DeviceCode; }
        finally { filling = false; }
        Password.Text = saved;
        RememberPassword.Checked = true;
        pendingRemoteUpdate = true;
        Connect(true);
    }
    static bool HostHttpGet(int port, string path, int timeoutMs, out string body, out string error)
    {
        body = null; error = null;
        try {
            var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + path);
            request.Proxy = null; request.Timeout = timeoutMs; request.ReadWriteTimeout = timeoutMs; request.KeepAlive = false;
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8)) {
                body = reader.ReadToEnd();
                Diag("hostget ok " + path + " " + body.Substring(0, Math.Min(160, body.Length)));
                return (int)response.StatusCode == 200;
            }
        } catch (Exception e) { error = e.Message; Diag("hostget err " + path + " " + e.Message); return false; }
    }
    string HandleRemoteUpdate(int port, string name, bool manual)
    {
        string body, error;
        if (!HostHttpGet(port, "/version", 8000, out body, out error)) {
            string msg = "无法读取被控端版本：" + (error ?? "连接失败");
            if (manual) MessageBox.Show(this, msg, "更新被控端");
            return msg;
        }
        string cur = JsonField(body, "current"), latest = JsonField(body, "latest");
        if (string.IsNullOrEmpty(cur) || string.IsNullOrEmpty(latest)) {
            string msg = "被控端返回的版本信息无法识别";
            if (manual) MessageBox.Show(this, msg, "更新被控端");
            return msg;
        }
        if (CompareVersion(latest, cur) <= 0) {
            string msg = "被控端“" + name + "”已是最新版本（" + cur + "）";
            if (manual) MessageBox.Show(this, msg, "更新被控端");
            return msg;
        }
        if (MessageBox.Show(this, "被控端“" + name + "”版本为 " + cur + "，最新版本为 " + latest + "。\n\n是否立即更新被控端？\n更新完成后被控端服务会重启，当前远控会断开。",
                "更新被控端", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes)
            return "已取消更新被控端";
        string ub, ue;
        bool ok = HostHttpGet(port, "/update", 30000, out ub, out ue);
        string result = ok ? ("已开始更新被控端“" + name + "”，服务重启后生效") : ("更新被控端失败：" + (ue ?? ub));
        if (manual) MessageBox.Show(this, result, "更新被控端");
        return result;
    }
    static void Diag(string msg)
    {
        try {
            string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "yuankong-desktop");
            Directory.CreateDirectory(dir);
            File.AppendAllText(Path.Combine(dir, "diag.log"), DateTime.Now.ToString("HH:mm:ss.fff ") + "+" + diagWatch.ElapsedMilliseconds + "ms " + msg + "\r\n", Encoding.UTF8);
        } catch (Exception) { }
    }
    void PromptHostUpdate(int port, string name)
    {
        if (remoteUpdateChecked) return;
        remoteUpdateChecked = true;
        Diag("prompt host update port=" + port + " name=" + name);
        var th = new System.Threading.Thread((System.Threading.ThreadStart)delegate {
            string body, error;
            if (!HostHttpGet(port, "/version", 8000, out body, out error)) return;
            string cur = JsonField(body, "current"), latest = JsonField(body, "latest");
            if (string.IsNullOrEmpty(cur) || string.IsNullOrEmpty(latest) || CompareVersion(latest, cur) <= 0) return;
            try {
                BeginInvoke((MethodInvoker)delegate {
                    if (phase != Phase.Viewing) return;
                    if (MessageBox.Show(this, "被控端“" + name + "”版本为 " + cur + "，最新版本为 " + latest + "。\n\n是否立即更新被控端？\n更新完成后被控端服务会重启，当前远控会断开。",
                            "更新被控端", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
                    Status.Text = "正在更新被控端…";
                    var up = new System.Threading.Thread((System.Threading.ThreadStart)delegate {
                        string ub, ue;
                        bool ok = HostHttpGet(port, "/update", 30000, out ub, out ue);
                        string result = ok ? ("已开始更新被控端“" + name + "”，服务重启后生效") : ("更新被控端失败：" + (ue ?? ub));
                        try {
                            BeginInvoke((MethodInvoker)delegate {
                                Status.Text = result;
                                MessageBox.Show(this, result, "更新被控端");
                            });
                        } catch (InvalidOperationException) { }
                    });
                    up.IsBackground = true; up.Start();
                });
            } catch (InvalidOperationException) { }
        });
        th.IsBackground = true; th.Start();
    }
    static bool SendPowerRequest(int port, string action, out string message)
    {
        string label = action == "lock" ? "锁定" : (action == "reboot" ? "重启" : "关机");
        try {
            var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/power?action=" + action);
            request.Proxy = null; request.Timeout = 6000; request.ReadWriteTimeout = 6000; request.KeepAlive = false;
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8)) {
                string body = reader.ReadToEnd();
                if ((int)response.StatusCode == 200 && body.Contains("\"ok\": true")) {
                    message = "已向被控端发送" + label + "指令";
                    return true;
                }
                message = "发送" + label + "指令失败：" + body;
                return false;
            }
        } catch (Exception e) {
            message = "发送" + label + "指令失败：" + e.Message;
            return false;
        }
    }
    void LoadSelectedPassword()
    {
        string pin = SelectedPin();
        if (phase != Phase.Idle || pin == null) return;
        Password.Clear();
        try {
            string value = store.Load(pin);
            if (value == null) Status.Text = "此设备没有保存的密码";
            else { Password.Text = value; Status.Text = "已填入所选设备的密码 · 尚未连接"; }
        } catch (Exception e) { if (!StorageError(e)) throw; Status.Text = "无法读取试用凭据"; }
    }
    void FillCredential()
    {
        filling = true;
        try {
            ResetPeerFields();
            if (numeric || !PeerCode(Target.Text) || Target.Text == localCode) return;
            var value = store.Load(Target.Text);
            RememberCode.Checked = store.Last() == Target.Text || value != null;
            if (value != null) { Password.Text = value; RememberPassword.Checked = true; }
        } catch (Exception e) { if (!StorageError(e)) throw; Status.Text = "无法读取试用凭据"; }
        finally { filling = false; }
    }
    void Set(Phase next, string status, int timeout)
    {
        phase = next; Status.Text = status;
        deadline = timeout == 0 ? 0 : clock.ElapsedMilliseconds + timeout;
        bool idle = next == Phase.Idle;
        Recent.Enabled = idle;
        WithPassword.Enabled = Request.Enabled = Target.Enabled = Password.Enabled = idle;
        RememberCode.Enabled = RememberPassword.Enabled = idle;
        SavePassword.Enabled = RandomPassword.Enabled = TogglePassword.Enabled = LocalPassword.Enabled = idle;
        bool incoming = next == Phase.Incoming;
        Allow.Enabled = incoming;
        Deny.Enabled = incoming;
        // An incoming request takes over the whole footer instead of one status line.
        notice.Visible = incoming;
        Status.Visible = !incoming;
        NoticeAllow.Enabled = NoticeDeny.Enabled = incoming;
        // While a request waits the banner already offers 拒绝; 断开 is for everything after that.
        Disconnect.Enabled = Disconnect.Visible = CanCancel && !incoming;
        if (!incoming) ClearPrompt();
    }
    void Idle(string status)
    {
        ClearPending(); pendingPowerAction = null; pendingRemoteUpdate = false; pendingPowerPort = 0; generation = 0; preparedView = null;
        Set(Phase.Idle, status, 0);
        if (!offscreen && history != null) {
            try { ReloadHistory(); } catch (Exception e) { if (!StorageError(e)) throw; }
            BeginPresenceProbe();
        }
    }
    void ClearPending() { pendingCode = pendingPassword = pendingPin = null; accepted = false; ClearPrompt(); }
    void ClearPrompt()
    {
        promptId = null; promptToken = null;
    }
    void Fail(string message)
    {
        pendingOpenFileManager = false; lastViewHttp = 0;
        passwordEnabled = false; localStatus.Text = "本机接收已停止";
        Shutdown(); Set(Phase.Offline, message, 0);
    }
    bool Send(string command)
    {
        try { backend.Send(command); return true; }
        catch (Exception e) { if (!ProcessError(e)) throw; Fail("试用后端已断开，请关闭后重开"); return false; }
    }
    void Connect(bool usePassword)
    {
        if (phase != Phase.Idle) return;
        remoteUpdateChecked = false;
        string raw = Target.Text.Trim(), code = raw, peerAddress = null;
        int at = raw.IndexOf('@');
        if (at >= 0) {
            code = raw.Substring(0, at).Trim();
            peerAddress = raw.Substring(at + 1).Trim();
            if (!RemoteAddress(peerAddress)) { Status.Text = "跨网地址要填对方的内网 IPv4，格式为 设备码@对方内网IP"; return; }
        }
        if (!PeerCode(code) || code == localCode) { Status.Text = "请输入对方的完整设备码"; return; }
        if (usePassword && !SixDigits(Password.Text)) { Status.Text = "请输入对方的 6 位密码"; return; }
        pendingCode = code; pendingPassword = usePassword ? Password.Text : null;
        pendingPin = numeric ? SelectedPin() : null;
        direct = usePassword; rememberCode = RememberCode.Checked; rememberPassword = RememberPassword.Checked;
        diagWatch.Restart(); Diag("connect-send code=" + code);
        Set(Phase.Connecting, usePassword ? (peerAddress == null ? "正在验证连接…" : "正在验证跨网连接…") : "等待对方接受申请…", 25000);
        if (numeric) generation = lastOutgoing = checked(lastOutgoing + 2);
        string command = "CONNECT " + (numeric ? Number(generation) + " " : "") + code + " " + (pendingPassword ?? "-");
        if (peerAddress != null) command += " " + (pendingPin ?? "-") + " " + peerAddress;
        else if (pendingPin != null) command += " " + pendingPin;
        Send(command);
    }
    static bool RemoteAddress(string value)
    {
        System.Net.IPAddress ip;
        if (String.IsNullOrEmpty(value) || !System.Net.IPAddress.TryParse(value, out ip) ||
            ip.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork) return false;
        byte[] b = ip.GetAddressBytes();
        if (b[3] == 0 || b[3] == 255) return false;
        if (b[0] == 10) return true;
        if (b[0] == 172 && b[1] >= 16 && b[1] <= 31) return true;
        if (b[0] == 192 && b[1] == 168) return true;
        if (b[0] == 100 && b[1] >= 64 && b[1] <= 127) return true;
        return false;
    }
    // The visible UI only ever turns the password on; the regression harness still needs
    // the old "off" path to exercise approval while password direct-connect is disabled.
    internal void SetPasswordForTest(string code) { SetPassword(code); }
    void SetPassword(string code)
    {
        if (phase != Phase.Idle) return;
        if (code != "-" && !SixDigits(code)) { localStatus.Text = "密码必须是 6 位数字"; return; }
        try { store.SaveLocalPassword(code); }
        catch (Exception e) { if (!StorageError(e)) throw; localStatus.Text = "无法保存密码设置，未更改"; return; }
        ApplyPassword(code);
        if (!offscreen && code != "-") {
            try { SyncServicePassword(code); }
            catch (Exception e) { localStatus.Text = "密码已保存，但同步后台服务失败：" + e.Message; }
        }
    }
    static string ServiceConfigDir()
    {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "yuankong", "service");
    }
    static bool RtcServiceExists()
    {
        try { using (var sc = new ServiceController("yuankong-service")) { sc.Refresh(); return true; } }
        catch (InvalidOperationException) { return false; }
        catch (Win32Exception) { return false; }
    }
    static string ServicePassword(string raw)
    {
        try {
            string b64 = JsonField(raw, "password_dpapi");
            if (String.IsNullOrEmpty(b64)) return null;
            byte[] blob = Convert.FromBase64String(b64);
            byte[] plain = ProtectedData.Unprotect(blob, null, DataProtectionScope.LocalMachine);
            return Encoding.ASCII.GetString(plain);
        } catch (Exception) { return null; }
    }
    static void RestartRtcService()
    {
        using (var sc = new ServiceController("yuankong-service")) {
            sc.Refresh();
            if (sc.Status != ServiceControllerStatus.Stopped) {
                sc.Stop();
                sc.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(12));
            }
            sc.Start();
            sc.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(20));
        }
    }
    void SyncServicePassword(string code)
    {
        string sj = Path.Combine(ServiceConfigDir(), "service.json");
        if (!File.Exists(sj)) return;
        string raw = File.ReadAllText(sj);
        byte[] blob = ProtectedData.Protect(Encoding.ASCII.GetBytes(code), null, DataProtectionScope.LocalMachine);
        var rx = new Regex("\"password_dpapi\"\\s*:\\s*\"[^\"]*\"");
        if (!rx.IsMatch(raw)) throw new InvalidDataException("service.json 缺少 password_dpapi");
        raw = rx.Replace(raw, "\"password_dpapi\":\"" + Convert.ToBase64String(blob) + "\"", 1);
        var ex = new Regex("\"password_enabled\"\\s*:\\s*false");
        if (ex.IsMatch(raw)) raw = ex.Replace(raw, "\"password_enabled\":true", 1);
        File.WriteAllText(sj, raw, new UTF8Encoding(false));
        RestartRtcService();
    }
    string FindLocalIdentity(string code, bool isNumeric)
    {
        try {
            string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "yuankong-identity-v2");
            if (!Directory.Exists(dir)) return null;
            string ip = TrialProgram.SelectPrivateAddress();
            string prefix = isNumeric ? "listen9-" : "listen-";
            string fallback = null;
            foreach (string file in Directory.GetFiles(dir, prefix + "*.json")) {
                try {
                    string raw = File.ReadAllText(file);
                    if (JsonField(raw, "device_code") != code) continue;
                    if (!String.IsNullOrEmpty(ip) && Path.GetFileName(file).IndexOf(ip, StringComparison.OrdinalIgnoreCase) >= 0) return file;
                    if (fallback == null) fallback = file;
                } catch (Exception) { }
            }
            return fallback;
        } catch (Exception) { return null; }
    }
    void InstallSharedService(string code)
    {
        string pkg = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "yuankong", "service-pkg");
        string installer = Path.Combine(pkg, "install_rtc_service.ps1");
        if (!File.Exists(installer)) throw new FileNotFoundException("缺少后台服务安装包", installer);
        string idPath = FindLocalIdentity(localCode, numeric);
        if (idPath == null) throw new FileNotFoundException("找不到本机设备身份文件");
        string spec = Path.Combine(Path.GetTempPath(), "rtc-shared-spec-" + Guid.NewGuid().ToString("N") + ".json");
        try {
            byte[] blob = ProtectedData.Protect(Encoding.ASCII.GetBytes(code), null, DataProtectionScope.LocalMachine);
            string esc = idPath.Replace("\\", "\\\\").Replace("\"", "\\\"");
            string specJson = "{\"identity\":\"" + esc + "\",\"device_code\":\"" + localCode +
                "\",\"password_dpapi\":\"" + Convert.ToBase64String(blob) + "\",\"password_enabled\":true}";
            File.WriteAllText(spec, specJson, new UTF8Encoding(false));
            string ip = TrialProgram.SelectPrivateAddress();
            string args = "-NoProfile -ExecutionPolicy Bypass -File \"" + installer + "\" -Action install -PackageDir \"" + pkg +
                "\" -ForceIdentity -SharedSpec \"" + spec + "\"" + (String.IsNullOrEmpty(ip) ? "" : " -ListenAddress \"" + ip + "\"");
            var psi = new ProcessStartInfo("powershell.exe", args) {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true
            };
            using (var proc = Process.Start(psi)) {
                string output = proc.StandardOutput.ReadToEnd() + proc.StandardError.ReadToEnd();
                if (!proc.WaitForExit(120000)) { try { proc.Kill(); } catch (Exception) { } throw new System.TimeoutException("后台服务安装超时"); }
                if (proc.ExitCode != 0) throw new InvalidOperationException(output.Length > 500 ? output.Substring(output.Length - 500) : output);
            }
        } finally {
            try { File.Delete(spec); } catch (Exception) { }
        }
    }
    void EnsureService()
    {
        if (offscreen || serviceChecking) return;
        string code = SixDigits(LocalPassword.Text) ? LocalPassword.Text : lastLocalPassword;
        if (!SixDigits(code) || localCode.Length == 0) return;
        serviceChecking = true;
        try {
            string sj = Path.Combine(ServiceConfigDir(), "service.json");
            if (RtcServiceExists() && File.Exists(sj)) {
                string raw = File.ReadAllText(sj);
                if (JsonField(raw, "device_code") == localCode) {
                    string current = ServicePassword(raw);
                    if (current == code) {
                        using (var sc = new ServiceController("yuankong-service")) {
                            sc.Refresh();
                            if (sc.Status == ServiceControllerStatus.Stopped) { sc.Start(); sc.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(20)); }
                            else if (sc.Status == ServiceControllerStatus.Paused) sc.Continue();
                        }
                        return;
                    }
                    SyncServicePassword(code);
                    localStatus.Text = "在线 · 可用设备码和密码直接连接";
                    return;
                }
            }
            InstallSharedService(code);
            localStatus.Text = "在线 · 可用设备码和密码直接连接";
        } catch (Exception e) {
            localStatus.Text = "后台服务检查失败：" + e.Message;
        } finally { serviceChecking = false; }
    }
    void InitPassword(bool online = true)
    {
        string code;
        try {
            code = store.LoadLocalPassword();
            if (code == null || code == "-") { code = RandomCode(null); store.SaveLocalPassword(code); }
        } catch (Exception e) {
            if (!StorageError(e)) throw;
            if (ApplyPassword("-", online)) localStatus.Text = "密码设置不可用 · 密码直连保持关闭";
            return;
        }
        ApplyPassword(code, online);
    }
    bool ApplyPassword(string code, bool online = true)
    {
        if (numeric && online) {
            requestedPassword = code;
            passwordEnabled = false;
            if (code != "-") lastLocalPassword = code;
            LocalPassword.Text = code == "-" ? "" : code;
            localStatus.Text = "正在应用密码设置…";
            return Send("PASSWORD " + Number(++passwordRevision) + " " + code);
        }
        if (online && !Send("PASSWORD " + code)) return false;
        passwordEnabled = code != "-";
        if (passwordEnabled) lastLocalPassword = code;
        LocalPassword.Text = passwordEnabled ? code : "";
        UpdateToggleLabel();
        localStatus.Text = !online ? "密码设置已保存 · 当前未联网"
            : passwordEnabled ? "在线 · 可用设备码和密码直接连接" : "密码未启用";
        return true;
    }
    void UpdateToggleLabel()
    {
        // The button always offers the opposite of the current state.
        TogglePassword.Text = passwordEnabled ? "不用密码" : "启用密码";
        TogglePassword.Visible = false;
    }
    void Answer(bool allow)
    {
        if (phase != Phase.Incoming && phase != Phase.Verifying) return;
        if (numeric) {
            if (promptId == null || (!allow && phase != Phase.Incoming)) return;
            if (clock.ElapsedMilliseconds >= deadline) { EndLease("等待超时，会话已结束"); return; }
            string id = promptId, token = promptToken ?? "";
            // The backend still exchanges a token, but the person answering only decides
            // yes or no: no code has to be read out and typed back. Read the token before
            // Set() clears the prompt, or the confirmation would go out empty.
            accepted = allow && phase == Phase.Incoming;
            Set(phase == Phase.Incoming ? Phase.Answering : Phase.Confirming,
                allow ? "已接受申请 · 正在建立连接…" : "正在拒绝申请…", 25000);
            Send((allow ? "CONFIRM " : "REJECT ") + Number(generation) + " " + id + (allow ? " " + token : ""));
            return;
        }
        accepted = allow;
        Set(Phase.Answering, allow ? "正在接受申请…" : "正在拒绝申请…", 10000);
        Send(allow ? "ACCEPT" : "REJECT");
    }
    void EndLease(string message)
    {
        if (phase == Phase.Ending || phase == Phase.Offline) return;
        backend.StopViewer(); ClearPending(); closingStatus = message; Set(Phase.Ending, "正在结束会话…", 8000); Send(numeric ? "END " + Number(generation) : "END");
    }
    void Tick()
    {
        if (backend.Broken) { Fail("试用后端已断开，请关闭后重开"); return; }
        string line;
        for (int i = 0; i < 64 && !stopped && backend.TryMessage(out line); i++) Receive(line);
        if (stopped) return;
        if (numeric && (phase == Phase.PreparingView || phase == Phase.ViewReady)) {
            try {
                if (backend.ViewerExited) EndLease("无法启动观看窗口，会话已结束");
                else if (phase == Phase.PreparingView && clock.ElapsedMilliseconds < deadline && backend.ViewerReady) {
                    Diag("viewer-ready");
                    Set(Phase.ViewReady, "观看窗口已准备 · 等待会话确认…", 20000);
                    Send("VIEW_READY " + Number(generation));
                }
            } catch (Exception e) { if (!ProcessError(e)) throw; EndLease("无法启动观看窗口，会话已结束"); }
        }
        if (phase == Phase.Viewing && backend.ViewingWindowClosed) EndLease("远控窗口已关闭，会话已结束");
        if (deadline != 0 && clock.ElapsedMilliseconds >= deadline) {
            if (phase == Phase.Starting || phase == Phase.Ending) Fail("试用后端响应超时，请关闭后重开");
            else EndLease("等待超时，会话已结束");
        }
    }
    static bool Port(string value, out int port)
    { return Int32.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out port) && port > 0 && port <= 65535; }
    void InitNumericStore(string pin)
    {
        localPin = pin;
        store = store.ForNumericIdentity(pin);
        InitTarget();
    }
    void InitHistory(string pin)
    {
        if (!TrialHistory.IsFingerprint(pin)) return;
        try {
            history = store.History(pin);
            if (account != null) { account.SetStore(store); account.AttachHistory(history, pin); }
            ReloadHistory();
            UpdateAccountLabel();
            if (!offscreen) BeginAccountSync(false);
        }
        catch (Exception e) { if (!StorageError(e)) throw; Status.Text += " · 无法读取连接历史"; }
    }
    void RefreshHistory()
    {
        if (history == null) return;
        try { ReloadHistory(); } catch (Exception e) { if (!StorageError(e)) throw; }
        if (!offscreen) BeginPresenceProbe();
        if (!offscreen && account != null && account.LoggedIn) BeginAccountSync(true);
    }
    void ReloadHistory()
    {
        var entries = history.Load();
        Recent.BeginUpdate();
        try {
            Recent.Items.Clear();
            foreach (var entry in entries) if (onlineSet.Contains(entry.DeviceCode)) Recent.Items.Add(entry);
            foreach (var entry in entries) if (!onlineSet.Contains(entry.DeviceCode)) Recent.Items.Add(entry);
        } finally { Recent.EndUpdate(); }
        // Reloading clears selection. Never leave an explicitly loaded password unbound.
        if (numeric) ResetPeerFields();
        UpdatePresenceLabels();
        if (!offscreen) StartPresence();
    }
    void SortHistoryByPresence()
    {
        if (Recent == null) return;
        var current = new List<TrialHistoryEntry>();
        foreach (TrialHistoryEntry e in Recent.Items) current.Add(e);
        bool already = true, seenOffline = false;
        foreach (var e in current) {
            bool on = onlineSet.Contains(e.DeviceCode);
            if (on && seenOffline) { already = false; break; }
            if (!on) seenOffline = true;
        }
        if (already) return;
        var selected = Recent.SelectedItem as TrialHistoryEntry;
        bool fillWas = filling;
        filling = true;
        Recent.BeginUpdate();
        try {
            Recent.Items.Clear();
            foreach (var e in current) if (onlineSet.Contains(e.DeviceCode)) Recent.Items.Add(e);
            foreach (var e in current) if (!onlineSet.Contains(e.DeviceCode)) Recent.Items.Add(e);
        } finally { Recent.EndUpdate(); }
        if (selected != null) { int idx = Recent.Items.IndexOf(selected); if (idx >= 0) Recent.SelectedIndex = idx; }
        filling = fillWas;
    }
    void UpdatePresenceLabels()
    {
        if (history == null) return;
        int total = Recent.Items.Count, online = 0;
        foreach (TrialHistoryEntry item in Recent.Items) if (onlineSet.Contains(item.DeviceCode)) online++;
        string text = total == 0 ? "暂无连接记录" : online + " 台在线 · " + total + " 台设备";
        if (recentNote.Text != text) recentNote.Text = text;
    }
    void DrawHistoryItem(DrawItemEventArgs e)
    {
        if (e.Index < 0) return;
        var entry = Recent.Items[e.Index] as TrialHistoryEntry;
        bool selected = (e.State & DrawItemState.Selected) != 0;
        bool online = entry != null && onlineSet.Contains(entry.DeviceCode);
        using (var bg = new SolidBrush(selected ? ThemeSelected : ThemeCard))
            e.Graphics.FillRectangle(bg, e.Bounds);
        if (entry == null) return;
        var g = e.Graphics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
        float k = e.Bounds.Height / 46f;   // row height follows the monitor's DPI
        using (var dot = new SolidBrush(online ? Color.FromArgb(34, 197, 94) : ThemeOfflineDot))
            g.FillEllipse(dot, e.Bounds.X + 10 * k, e.Bounds.Y + 13 * k, 8 * k, 8 * k);
        using (var nameFont = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Bold))
        using (var sub = new Font("Consolas", 8.5f))
        using (var ink = new SolidBrush(ThemeText))
        using (var muted = new SolidBrush(ThemeMuted)) {
            g.DrawString(entry.DisplayName, nameFont, ink, e.Bounds.X + 26 * k, e.Bounds.Y + 3 * k);
            g.DrawString(entry.DeviceCode, sub, muted, e.Bounds.X + 26 * k, e.Bounds.Y + 23 * k);
        }
    }
    void StartPresence()
    {
        if (offscreen || history == null) return;
        if (presenceTimer == null) {
            presenceTimer = new Timer { Interval = 4000 };
            presenceTimer.Tick += delegate { BeginPresenceProbe(); };
        }
        presenceTimer.Stop();
        presenceTimer.Start();
        BeginPresenceProbe();
    }
    void BeginPresenceProbe()
    {
        if (probing || history == null || offscreen) return;
        var entries = history.Load();
        var codes = new List<string>();
        foreach (var entry in entries) if (NumericDeviceCode(entry.DeviceCode)) codes.Add(entry.DeviceCode);
        if (codes.Count == 0) {
            if (onlineSet.Count > 0) { onlineSet.Clear(); SortHistoryByPresence(); UpdatePresenceLabels(); Recent.Invalidate(); }
            return;
        }
        probing = true;
        var worker = new System.Threading.Thread(new System.Threading.ThreadStart(delegate {
            Dictionary<string, string> found;
            try { found = ProbeDevices(codes); } catch (Exception) { found = new Dictionary<string, string>(); }
            foreach (var code in codes) {
                if (found.ContainsKey(code)) continue;
                try { if (RemoteReachable(code)) found[code] = ""; } catch (Exception) { }
            }
            try {
                BeginInvoke((MethodInvoker)delegate {
                    probing = false;
                    bool changed = found.Count != onlineSet.Count;
                    if (!changed) foreach (var pair in found) if (!onlineSet.Contains(pair.Key)) { changed = true; break; }
                    foreach (var pair in found) {
                        string mac = MacOf(pair.Value);
                        if (mac != null && !wakeMacs.ContainsKey(pair.Key)) {
                            wakeMacs[pair.Key] = mac;
                            try { if (store != null) store.SaveWake(pair.Key, mac); } catch (Exception) { }
                        }
                    }
                    if (changed) {
                        onlineSet.Clear();
                        foreach (var pair in found) onlineSet.Add(pair.Key);
                        SortHistoryByPresence();
                        UpdatePresenceLabels();
                        Recent.Invalidate();
                    }
                });
            } catch (InvalidOperationException) { }
        }));
        worker.IsBackground = true;
        worker.Start();
    }
    string WakeMac(TrialHistoryEntry entry)
    {
        if (entry == null || !NumericDeviceCode(entry.DeviceCode)) return null;
        string mac;
        if (wakeMacs.TryGetValue(entry.DeviceCode, out mac)) return mac;
        try {
            if (store != null) mac = store.LoadWake(entry.DeviceCode);
        } catch (Exception) { mac = null; }
        if (mac != null && mac.Length == 17) { wakeMacs[entry.DeviceCode] = mac; return mac; }
        return null;
    }
    void WakeSelected()
    {
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (entry == null) return;
        string mac = WakeMac(entry);
        if (mac == null) {
            MessageBox.Show(this, "还没有这台设备的网卡地址。先和它连接一次（同一局域网内），之后就可以远程唤醒。", "远程唤醒");
            return;
        }
        try {
            SendWakeOnLan(mac);
            Status.Text = "已向 " + entry.DisplayName + " 发送唤醒包，正在等待它上线…";
        } catch (Exception e) {
            MessageBox.Show(this, "发送唤醒包失败：" + e.Message, "远程唤醒");
        }
    }
    static void SendWakeOnLan(string mac)
    {
        string[] parts = mac.Split('-', ':');
        if (parts.Length != 6) throw new FormatException("网卡地址格式不对");
        var addr = new byte[6];
        for (int i = 0; i < 6; i++) addr[i] = Convert.ToByte(parts[i], 16);
        var packet = new byte[102];
        for (int i = 0; i < 6; i++) packet[i] = 0xFF;
        for (int i = 6; i < packet.Length; i++) packet[i] = addr[(i - 6) % 6];
        var targets = new List<IPAddress> { IPAddress.Parse("255.255.255.255") };
        targets.AddRange(BroadcastTargets());
        foreach (var target in targets) {
            try {
                using (var udp = new UdpClient()) {
                    udp.EnableBroadcast = true;
                    udp.Send(packet, packet.Length, new IPEndPoint(target, 9));
                }
            } catch (SocketException) { }
        }
    }
    static List<IPAddress> BroadcastTargets()
    {
        var list = new List<IPAddress>();
        try {
            foreach (var nic in NetworkInterface.GetAllNetworkInterfaces()) {
                if (nic.OperationalStatus != OperationalStatus.Up) continue;
                if (nic.NetworkInterfaceType == NetworkInterfaceType.Loopback || nic.NetworkInterfaceType == NetworkInterfaceType.Tunnel) continue;
                foreach (var ua in nic.GetIPProperties().UnicastAddresses) {
                    if (ua.Address.AddressFamily != AddressFamily.InterNetwork) continue;
                    var mask = ua.IPv4Mask;
                    if (mask == null) continue;
                    byte[] a = ua.Address.GetAddressBytes(), m = mask.GetAddressBytes();
                    if (a[0] == 127 || (a[0] == 169 && a[1] == 254)) continue;
                    var b = new byte[4];
                    for (int i = 0; i < 4; i++) b[i] = (byte)(a[i] | (byte)~m[i]);
                    list.Add(new IPAddress(b));
                }
            }
        } catch (NetworkInformationException) { }
        if (list.Count == 0) list.Add(IPAddress.Parse("255.255.255.255"));
        return list;
    }
    static string DirectoryResolve(string code, bool mobile)
    {
        string baseUrl = ServerConfig.DirectoryUrl;
        if (String.IsNullOrEmpty(baseUrl)) return null;
        try {
            var req = (HttpWebRequest)WebRequest.Create(baseUrl + "/resolve?code=" + code + (mobile ? "&mobile=1" : ""));
            string dirToken = ServerConfig.DirectoryToken;
            if (!String.IsNullOrEmpty(dirToken)) req.Headers["X-Dir-Token"] = dirToken;
            req.Timeout = 1500; req.ReadWriteTimeout = 1500; req.Proxy = null; req.KeepAlive = false;
            ServerConfig.PinRequest(req);
            using (var resp = (HttpWebResponse)req.GetResponse())
            using (var reader = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                return reader.ReadToEnd();
        } catch (Exception) { return null; }
    }
    static bool TcpReachable(string host, int port, int timeoutMs)
    {
        try {
            using (var tcp = new TcpClient()) {
                var ar = tcp.BeginConnect(host, port, null, null);
                if (!ar.AsyncWaitHandle.WaitOne(timeoutMs)) return false;
                tcp.EndConnect(ar);
                return true;
            }
        } catch (Exception) { return false; }
    }
    static bool RelayReachable(string code)
    {
        string body = DirectoryResolve(code, true);
        if (body == null) return false;
        var m = System.Text.RegularExpressions.Regex.Match(body, "\"slot\"\\s*:\\s*\"([^\"]+)\"");
        if (!m.Success) return false;
        string slot = m.Groups[1].Value;
        if (!System.Text.RegularExpressions.Regex.IsMatch(slot, "^[0-9]{10}\\.[a-f0-9]{24}\\.[a-f0-9]{64}$")) return false;
        string relayHost = ServerConfig.RelayHost;
        int relayPort = ServerConfig.RelayPort;
        if (String.IsNullOrEmpty(relayHost) || relayPort <= 0) return false;
        try {
            using (var tcp = new TcpClient()) {
                var ar = tcp.BeginConnect(relayHost, relayPort, null, null);
                if (!ar.AsyncWaitHandle.WaitOne(1500)) return false;
                tcp.EndConnect(ar);
                tcp.ReceiveTimeout = 1800; tcp.SendTimeout = 1500;
                var stream = tcp.GetStream();
                var b = Encoding.ASCII.GetBytes("MDIAL " + code + " " + slot + "\n");
                stream.Write(b, 0, b.Length);
                using (var reader = new StreamReader(stream, Encoding.ASCII))
                    return reader.ReadLine() == "OK";
            }
        } catch (Exception) { return false; }
    }
    static bool RemoteReachable(string code)
    {
        string body = DirectoryResolve(code, false);
        if (body == null) return false;
        string v6 = System.Text.RegularExpressions.Regex.Match(body, "\"address6\"\\s*:\\s*\"([^\"]+)\"").Groups[1].Value;
        if (System.Text.RegularExpressions.Regex.IsMatch(v6, "^[23][0-9a-fA-F:]{4,38}$") && TcpReachable(v6, 9460, 700)) return true;
        string v4 = System.Text.RegularExpressions.Regex.Match(body, "\"address\"\\s*:\\s*\"([^\"]+)\"").Groups[1].Value;
        if (System.Text.RegularExpressions.Regex.IsMatch(v4, "^[0-9]{1,3}(\\.[0-9]{1,3}){3}$") && TcpReachable(v4, 9460, 400)) return true;
        return RelayReachable(code);
    }
    static Dictionary<string, string> ProbeDevices(IList<string> codes)
    {
        // Same UDP locator the backend uses (lan_discovery.py) on port 49873: RCLD2Q + 9-digit
        // code + 16-byte nonce + two zero bytes out, RCLD2R + code + nonce + port back.
        var result = new Dictionary<string, string>(StringComparer.Ordinal);
        var nonces = new Dictionary<string, string>(StringComparer.Ordinal);
        var rng = new Random();
        using (var udp = new UdpClient(AddressFamily.InterNetwork)) {
            udp.EnableBroadcast = true;
            var targets = BroadcastTargets();
            foreach (var code in codes) {
                if (!NumericDeviceCode(code)) continue;
                var nonce = new byte[16];
                lock (rng) rng.NextBytes(nonce);
                nonces[BitConverter.ToString(nonce)] = code;
                var pkt = new byte[33];
                Encoding.ASCII.GetBytes("RCLD2Q").CopyTo(pkt, 0);
                Encoding.ASCII.GetBytes(code).CopyTo(pkt, 6);
                nonce.CopyTo(pkt, 15);
                foreach (var target in targets) {
                    try { udp.Send(pkt, pkt.Length, new IPEndPoint(target, 49873)); } catch (SocketException) { }
                }
            }
            int deadline = Environment.TickCount + 700;
            while (true) {
                int left = deadline - Environment.TickCount;
                if (left <= 0) break;
                udp.Client.ReceiveTimeout = Math.Min(left, 150);
                try {
                    var ep = new IPEndPoint(IPAddress.Any, 0);
                    byte[] data = udp.Receive(ref ep);
                    if (data.Length != 33) continue;
                    if (Encoding.ASCII.GetString(data, 0, 6) != "RCLD2R") continue;
                    string code = Encoding.ASCII.GetString(data, 6, 9);
                    string want;
                    if (!nonces.TryGetValue(BitConverter.ToString(data, 15, 16), out want) || want != code) continue;
                    if (!result.ContainsKey(code)) result[code] = ep.Address.ToString();
                } catch (SocketException) { }
            }
        }
        return result;
    }
    [DllImport("iphlpapi.dll", ExactSpelling = true)]
    static extern uint SendARP(uint dest, uint src, byte[] mac, ref uint length);
    static string MacOf(string ip)
    {
        try {
            var parsed = IPAddress.Parse(ip);
            byte[] a = parsed.GetAddressBytes();
            uint dest = BitConverter.ToUInt32(a, 0);
            var mac = new byte[6];
            uint len = 6;
            if (SendARP(dest, 0, mac, ref len) != 0 || len < 6) return null;
            return BitConverter.ToString(mac, 0, 6);
        } catch (Exception) { return null; }
    }
    string PeerName(string[] parts, int index)
    {
        if (history == null || !PeerCode(parts[index]) || parts[index] == localCode ||
            !TrialHistory.IsFingerprint(parts[index + 1]) || (numeric && parts[index + 1] == localPin) ||
            parts[index + 2].Length > 128) return null;
        try {
            string name = new UTF8Encoding(false, true).GetString(Convert.FromBase64String(parts[index + 2]));
            return TrialHistory.IsDisplayName(name) ? name : null;
        }
        catch (FormatException) { return null; }
        catch (DecoderFallbackException) { return null; }
    }
    void RecordPeer(string[] parts, int index, string name)
    {
        if (name == null) return;
        try {
            if (history.RecordSuccess(parts[index + 1], parts[index], name)) {
                TrialAccount.MigrateSynthetic(history, store, numeric, parts[index + 1], parts[index]);
                TrialAccount.TouchConnection(history, parts[index + 1]);
                ReloadHistory();
                if (!offscreen) BeginAccountSync(false);
            }
        }
        catch (Exception e) { if (!StorageError(e)) throw; Status.Text += " · 无法保存连接历史"; }
    }
    static string Number(int n) { return n.ToString(CultureInfo.InvariantCulture); }
    static bool Generation(string text, out int value)
    { return Int32.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out value) && value > 0 && Number(value) == text; }
    static bool UdpEndpoint(string value)
    {
        if (String.IsNullOrEmpty(value)) return true;
        string host, portText;
        if (value[0] == '[') {
            int close = value.IndexOf(']');
            if (close < 2 || close + 2 >= value.Length || value[close + 1] != ':') return false;
            host = value.Substring(1, close - 1);
            portText = value.Substring(close + 2);
        } else {
            int colon = value.IndexOf(':');
            if (colon <= 0 || value.LastIndexOf(':') != colon) return false;
            host = value.Substring(0, colon);
            portText = value.Substring(colon + 1);
        }
        IPAddress addr;
        int port;
        if (!IPAddress.TryParse(host, out addr) || !Port(portText, out port)) return false;
        if (addr.AddressFamily == AddressFamily.InterNetwork) return true;
        if (addr.AddressFamily != AddressFamily.InterNetworkV6 || addr.ScopeId != 0 ||
            addr.IsIPv6LinkLocal || addr.IsIPv6Multicast || addr.Equals(IPAddress.IPv6Any)) return false;
        return true;
    }
    static string UdpToken(string a, string b)
    {
        if (String.IsNullOrEmpty(a) || String.IsNullOrEmpty(b)) return null;
        string lo = a.ToLowerInvariant(), hi = b.ToLowerInvariant();
        if (String.CompareOrdinal(lo, hi) > 0) { string tmp = lo; lo = hi; hi = tmp; }
        using (SHA256 sha = SHA256.Create())
        {
            byte[] hash = sha.ComputeHash(Encoding.ASCII.GetBytes("rtc-udp-v1|" + lo + "|" + hi));
            StringBuilder sb = new StringBuilder(hash.Length * 2);
            foreach (byte x in hash) sb.Append(x.ToString("x2"));
            return sb.ToString();
        }
    }
    void NumericReceipt(string[] p)
    {
        string op = p[0];
        int g;
        if (p.Length < 2 || !Generation(p[1], out g)) { Fail("试用后端协议不匹配，试用已停止"); return; }
        if (op == "HOST_PREPARE" || op == "HOST" || op == "VIEW_PREPARE" || op == "VIEW" || op == "ERROR" || op == "CLOSED" || op == "VERIFY" || op == "REQUEST")
            Diag("rx " + op);
        if (op == "PASSWORD_APPLIED" || op == "PASSWORD_FAILED") {
            if (g != passwordRevision || requestedPassword == null) return;
            if (op == "PASSWORD_FAILED" && p.Length == 2) {
                passwordEnabled = false; requestedPassword = null;
                UpdateToggleLabel();
                localStatus.Text = "无法启用密码直连 · 仍可处理申请";
            } else if (op == "PASSWORD_APPLIED" && p.Length == 3 && p[2] == (requestedPassword == "-" ? "0" : "1")) {
                passwordEnabled = p[2] == "1"; requestedPassword = null;
                UpdateToggleLabel();
                localStatus.Text = passwordEnabled ? "在线 · 可用设备码和密码直接连接" : "密码未启用";
            } else Fail("试用后端协议不匹配，试用已停止");
            return;
        }
        if (g != generation) {
            // A late/simultaneous inbound offer never displaces the current UI attempt.
            if (g % 2 == 0 || g <= lastIncoming || (op != "REQUEST" && op != "HOST_PREPARE")) return;
            lastIncoming = g;
            if (generation != 0 || phase != Phase.Idle) { Send("END " + Number(g)); return; }
            generation = g;
        }
        if (op == "CLOSED" && p.Length == 2) {
            backend.StopViewer();
            Idle(closingStatus ?? "会话已结束"); closingStatus = null; return;
        }
        if (phase == Phase.Ending) return;
        if (deadline != 0 && clock.ElapsedMilliseconds >= deadline) { EndLease("等待超时，会话已结束"); return; }
        switch (op) {
        case "REQUEST": case "VERIFY":
            bool inbound = op == "REQUEST";
            int id;
            if (p.Length != 4 || !AutoDeviceCode(p[2]) || !Generation(p[3], out id) ||
                (inbound ? phase != Phase.Idle || g % 2 != 1 : phase != Phase.Connecting || direct || g % 2 != 0)) break;
            promptId = p[3]; promptToken = p[2];
            if (inbound) {
                noticeText.Text = "有设备请求控制本机\n接受后立即开始远程控制";
                Set(Phase.Incoming, "收到控制本机的申请", 25000);   // the sidecar drops a pending request at 25 s
                return;
            }
            // VERIFY confirms only the controller side; host approval is independent.
            {
                string request = promptId, token = promptToken;
                Set(Phase.Confirming, "申请已发送 · 等待对方确认…", 25000);
                Send("CONFIRM " + Number(generation) + " " + request + " " + token);
            }
            return;
        case "HOST_PREPARE":
            if (p.Length != 2 || g % 2 != 1 || !((phase == Phase.Answering && accepted) || (phase == Phase.Idle && passwordEnabled))) break;
            Set(Phase.PreparingHost, "正在准备本机接收…", 20000);
            Send("HOST_READY " + Number(g)); return;
        case "VIEW_PREPARE":
            int http, input, cursor;
            string udp = p.Length == 9 ? p[8] : null;
            if (!(phase == Phase.Connecting && direct || phase == Phase.Confirming && !direct) || (p.Length != 8 && p.Length != 9) ||
                PeerName(p, 5) == null || pendingCode != p[5] || pendingPin != null && pendingPin != p[6] ||
                !Port(p[2], out http) || !Port(p[3], out input) || !Port(p[4], out cursor) ||
                http == input || http == cursor || input == cursor || !UdpEndpoint(udp)) break;
            if (pendingPowerAction != null || pendingRemoteUpdate) {
                pendingPowerPort = http;
                preparedView = String.Join(" ", p, 1, p.Length - 1);
                Set(Phase.ViewReady, pendingRemoteUpdate ? "正在检查被控端版本…" : "正在连接被控端…", 12000);
                Send("VIEW_READY " + Number(g));
                return;
            }
            string udpToken = udp == null ? null : UdpToken(localPin, p[6]);
            Diag("viewer-start");
            try { backend.StartViewer(http, input, cursor, udp, udpToken); }
            catch (Exception e) { if (!ProcessError(e)) throw; EndLease("无法启动观看窗口，会话已结束"); return; }
            Diag("viewer-started");
            lastViewHttp = http;
            preparedView = String.Join(" ", p, 1, p.Length - 1);
            Set(Phase.PreparingView, "正在准备观看窗口…", 12000); return;
        case "HOST":
            string name = p.Length == 5 ? PeerName(p, 2) : null;
            if (phase != Phase.PreparingHost || name == null) break;
            ClearPending(); Set(Phase.Hosting, "已连接 · " + name + " 正在控制本机", 0);
            RecordPeer(p, 2, name); return;
        case "VIEW":
            if (pendingRemoteUpdate) {
                if (preparedView != String.Join(" ", p, 1, p.Length - 1)) break;
                string updatePeerName = PeerName(p, 5) ?? pendingCode ?? "被控端";
                pendingRemoteUpdate = false;
                string updateResult = HandleRemoteUpdate(pendingPowerPort, updatePeerName, true);
                closingStatus = updateResult;
                EndLease(updateResult);
                return;
            }
            if (pendingPowerAction != null) {
                if (preparedView != String.Join(" ", p, 1, p.Length - 1)) break;
                string action = pendingPowerAction;
                pendingPowerAction = null;
                string powerMessage;
                SendPowerRequest(pendingPowerPort, action, out powerMessage);
                closingStatus = powerMessage;
                EndLease(powerMessage);
                return;
            }
            if ((phase != Phase.ViewReady && phase != Phase.PreparingView) || preparedView != String.Join(" ", p, 1, p.Length - 1) || backend.ViewerExited) break;
            string viewName = PeerName(p, 5);
            Set(Phase.Viewing, "已连接 · 正在控制设备 " + viewName, 0);
            RecordPeer(p, 5, viewName);
            try { if (rememberCode) store.RememberIdentity(p[6], pendingCode, rememberPassword ? pendingPassword : null, direct); }
            catch (Exception e) { if (!StorageError(e)) throw; Status.Text += " · 无法保存凭据"; }
            finally { ClearPending(); preparedView = null; }
            if (pendingOpenFileManager) { pendingOpenFileManager = false; LaunchFileManager(lastViewHttp); }
            PromptHostUpdate(lastViewHttp, viewName);
            return;
        case "ERROR":
            if (p.Length != 3) break;
            // The sidecar follows each attempt error with its own terminal receipt.
            backend.StopViewer(); ClearPending(); closingStatus = ErrorText(p[2]);
            Set(Phase.Ending, closingStatus, 8000); return;
        }
        EndLease("收到与当前会话不符的回执，会话已结束");
    }
    void Receive(string line)
    {
        var parts = line.Split(' ');
        if (numeric && parts[0] != "READY") {
            if (phase == Phase.Starting) { Fail("试用后端启动失败"); return; }
            NumericReceipt(parts); return;
        }
        switch (parts[0]) {
        case "READY":
            if (phase == Phase.Starting && ((!numeric && parts.Length == 1) || (parts.Length == 2 && TrialHistory.IsFingerprint(parts[1])))) {
                Idle("空闲 · 可发起连接或处理申请");
                if (numeric) InitNumericStore(parts[1]);
                InitPassword();
                EnsureService();
                if (parts.Length == 2) InitHistory(parts[1]);
                return;
            }
            break;
        case "REQUEST":
            if (parts.Length != 2 || !PeerCode(parts[1]) || parts[1] == localCode) break;
            if (phase == Phase.Idle || phase == Phase.Connecting) {
                ClearPending();
                noticeText.Text = "设备 " + parts[1] + " 请求控制本机\n接受后立即开始远程控制";
                Set(Phase.Incoming, "设备 " + parts[1] + " 请求控制本机", 25000);   // matcher of the sidecar 25 s
            } else Fail("收到与当前会话冲突的申请，试用已停止");
            return;
        case "VIEW":
            int http, input, cursor;
            string viewName = parts.Length == 7 ? PeerName(parts, 4) : null;
            bool canView = numeric ? (phase == Phase.Connecting && direct) || (phase == Phase.Confirming && !direct) : phase == Phase.Connecting;
            if (!canView || !((!numeric && parts.Length == 4) || (viewName != null && parts[4] == pendingCode &&
                    (pendingPin == null || parts[5] == pendingPin)))
                || !Port(parts[1], out http) || !Port(parts[2], out input) || !Port(parts[3], out cursor)
                || http == input || http == cursor || input == cursor) { EndLease("无效的观看会话，已结束"); return; }
            try { backend.StartViewer(http, input, cursor); }
            catch (Exception e) { if (!ProcessError(e)) throw; EndLease("无法启动观看窗口，会话已结束"); return; }
            lastViewHttp = http;
            Set(Phase.Viewing, "已连接 · 正在控制设备 " + (viewName ?? pendingCode), 0);
            RecordPeer(parts, 4, viewName);
            if (pendingOpenFileManager) { pendingOpenFileManager = false; LaunchFileManager(http); }
            try {
                if (rememberCode) {
                    string saved = rememberPassword ? pendingPassword : null;
                    if (numeric) store.RememberIdentity(parts[5], pendingCode, saved, direct);
                    else store.Remember(pendingCode, saved, direct);
                }
            }
            catch (Exception e) { if (!StorageError(e)) throw; Status.Text += " · 无法保存凭据"; }
            finally { ClearPending(); }
            return;
        case "HOST":
            string hostName = parts.Length == 4 ? PeerName(parts, 1) : null;
            if (!((!numeric && parts.Length == 1) || hostName != null) || !((phase == Phase.Answering && accepted) ||
                                      (passwordEnabled && (phase == Phase.Idle || phase == Phase.Connecting)))) {
                EndLease("未经本机允许的会话，已结束"); return;
            }
            ClearPending(); Set(Phase.Hosting, "已连接 · " + (hostName ?? "对方") + " 正在控制本机", 0);
            RecordPeer(parts, 1, hostName);
            return;
        case "CLOSED":
            if (parts.Length != 1 || phase == Phase.Starting) break;
            backend.StopViewer(); Idle(phase == Phase.Ending && closingStatus != null ? closingStatus : "会话已结束");
            closingStatus = null; return;
        case "ERROR":
            if (parts.Length != 2 || parts[1].Length == 0) break;
            if (parts[1] == "NO_REQUEST") {
                if (phase == Phase.Idle || phase == Phase.Answering || phase == Phase.Verifying ||
                    phase == Phase.Confirming || (numeric && phase == Phase.Incoming)) Idle(ErrorText(parts[1]));
                else if (phase == Phase.Ending) closingStatus = ErrorText(parts[1]);
            }
            else if (parts[1] == "ENGINE_START" && (phase == Phase.Idle || phase == Phase.Answering || phase == Phase.Confirming || phase == Phase.Ending)) {
                closingStatus = ErrorText(parts[1]); Set(Phase.Ending, closingStatus, 8000);
            }
            else if ((phase == Phase.Connecting || phase == Phase.Verifying || phase == Phase.Confirming ||
                      (numeric && (phase == Phase.Incoming || phase == Phase.Answering))) && parts[1] == "NOT_ADMITTED") {
                // Backend emits CLOSED after it releases the failed password/approval attempt.
                ClearPending(); closingStatus = ErrorText(parts[1]); Set(Phase.Ending, closingStatus, 8000);
            }
            else if (parts[1] == "NOT_ADMITTED" && phase == Phase.Ending) { /* Await CLOSED. */ }
            else if (parts[1] == "BUSY" && (phase == Phase.Connecting || phase == Phase.Incoming || phase == Phase.Hosting)) {
                // An incoming lease won the race with our CONNECT; its REQUEST/HOST/CLOSED owns the UI.
            }
            else if (phase == Phase.Connecting || phase == Phase.Answering || phase == Phase.Verifying || phase == Phase.Confirming) Idle(ErrorText(parts[1]));
            else if (phase == Phase.Starting || phase == Phase.Ending || phase == Phase.Idle) Fail(ErrorText(parts[1]) + "，试用已停止");
            else EndLease(ErrorText(parts[1]) + "，会话已结束");
            return;
        }
        Fail("试用后端协议不匹配，试用已停止");
    }
    static string ErrorText(string code)
    {
        switch (code) {
        case "NOT_ADMITTED": case "DENIED": case "BAD_PASSWORD": case "REJECTED": return "未能建立连接，请确认对方在线、密码或审批结果";
        case "UNKNOWN_DEVICE": return "此试用配置中没有该设备";
        case "TIMEOUT": return "连接超时";
        case "BUSY": return "对方设备正在使用中";
        case "NO_REQUEST": return "申请已结束，请让对方重新发起";
        case "TRUST_STORE": return "无法读取或保存对端身份，本次会话未建立";
        case "VIEW_START": return "无法准备观看窗口，本次会话未建立";
        case "ENGINE_START": return "本机无法启动屏幕采集，本次会话未建立";
        case "BAD_CONFIG": return "试用设备配置无效";
        case "BACKEND_IO": return "试用后端无法打开监听，请确认没有重复启动";
        case "BAD_COMMAND": return "试用界面与后端指令不匹配";
        default: return "试用后端发生未知错误";
        }
    }
    // The "cancel / disconnect" button is gone from the window; the regression harness and
    // the timeouts still need the same transition.
    internal bool CanCancel
    {
        get {
            return phase == Phase.Connecting || phase == Phase.Incoming || phase == Phase.Verifying ||
                   phase == Phase.Confirming || phase == Phase.Answering || phase == Phase.PreparingView ||
                   phase == Phase.ViewReady || phase == Phase.PreparingHost || phase == Phase.Viewing || phase == Phase.Hosting;
        }
    }
    internal void CancelNow() { EndLease("会话已结束"); }
    bool CanForget(TrialHistoryEntry entry)
    {
        if (entry == null) return false;
        string key = numeric ? entry.Fingerprint : entry.DeviceCode;
        if (numeric ? !TrialHistory.IsFingerprint(key) : !PeerCode(key)) return false;
        try { return store.Load(key) != null; } catch (Exception) { return false; }
    }
    internal bool CanForgetSelected
    {
        get {
            var entry = Recent.SelectedItem as TrialHistoryEntry;
            return phase == Phase.Idle && entry != null && entry.DeviceCode == Target.Text &&
                   entry.DeviceCode != localCode && CanForget(entry);
        }
    }
    // Clears only the saved password for one peer; the history entry itself stays.
    // Numeric mode keys credentials by fingerprint, so it needs the selected history row;
    // the plain mode keys them by device code, which is whatever is in the target box.
    void ConfirmForgetSelected()
    {
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        string name = entry == null ? "这台设备" : entry.DisplayName;
        if (MessageBox.Show(this, "确定要清除“" + name + "”保存的密码吗？", "清除保存的凭据",
                MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;
        ForgetSelected();
    }
    void ConfirmDeleteSelected()
    {
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        string name = entry == null ? "这台设备" : entry.DisplayName;
        string extra = (account != null && account.LoggedIn) ? "\n账号同步记录也会删除。" : "";
        if (MessageBox.Show(this, "确定要删除“" + name + "”的连接记录吗？" + extra, "删除记录",
                MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;
        DeleteSelected();
    }
    internal void ForgetSelected()
    {
        if (phase != Phase.Idle) return;
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        string key, label;
        if (numeric) {
            key = entry != null ? entry.Fingerprint : SelectedPin();
            label = entry != null ? entry.DisplayName : key;
            if (!TrialHistory.IsFingerprint(key)) { Status.Text = "请选择一个要清除凭据的设备"; return; }
        } else {
            key = Target.Text;
            label = entry != null && entry.DeviceCode == key ? entry.DisplayName : key;
            if (!PeerCode(key) || key == localCode) { Status.Text = "请选择要清除凭据的设备"; return; }
        }
        try {
            store.Forget(key);
            FillCredential();
            Status.Text = "已清除 " + label + " 的保存密码";
        } catch (Exception e) {
            if (!StorageError(e)) throw;
            Status.Text = "无法清除此设备的记录";
        }
    }
    internal void DeleteSelected()
    {
        if (phase != Phase.Idle) return;
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (entry == null || history == null) { Status.Text = "请选择要删除记录的设备"; return; }
        string code = entry.DeviceCode, fingerprint = entry.Fingerprint;
        try {
            if (!history.Remove(fingerprint)) { Status.Text = "无法删除这条记录"; return; }
            try { store.Forget(numeric ? fingerprint : code); } catch (Exception) { }
            TrialAccount.RemoveMeta(history, fingerprint);
            ReloadHistory();
            Status.Text = "已删除记录";
            if (account != null && account.LoggedIn) DeleteAccountHistory(code);
        } catch (Exception e) {
            if (!StorageError(e)) throw;
            Status.Text = "无法删除记录";
        }
    }
    void DeleteAccountHistory(string code)
    {
        if (account == null || !account.LoggedIn) return;
        System.Threading.ThreadPool.QueueUserWorkItem(delegate {
            string error = null;
            try { account.DeleteHistory(code); }
            catch (Exception e) { error = e.Message; }
            try {
                if (!IsDisposed && IsHandleCreated) BeginInvoke((MethodInvoker)delegate {
                    if (IsDisposed) return;
                    if (error == null) BeginAccountSync(false);
                    else if (phase == Phase.Idle) Status.Text = "账号记录删除失败：" + TrialAccount.ErrorText(error);
                });
            } catch (InvalidOperationException) { }
        });
    }
    internal void RenameSelected()
    {
        var entry = Recent.SelectedItem as TrialHistoryEntry;
        if (phase != Phase.Idle || entry == null || history == null) return;
        string name;
        if (!PromptText("重命名设备", "设备 " + entry.DeviceCode + " 在这台电脑上显示为：", entry.DisplayName, out name)) return;
        try {
            if (!history.Rename(entry.Fingerprint, name)) { Status.Text = "无法重命名此设备"; return; }
            TrialAccount.TouchUpdated(history, entry.Fingerprint);
            int index = Recent.SelectedIndex;
            ReloadHistory();
            if (index >= 0 && index < Recent.Items.Count) Recent.SelectedIndex = index;
            Status.Text = "已重命名为 " + name;
            if (!offscreen) BeginAccountSync(false);
        } catch (Exception e) {
            if (!StorageError(e)) throw;
            Status.Text = "无法保存新名称";
        }
    }
    void UpdateAccountLabel()
    {
        if (accountLabel != null) {
            if (account != null && account.LoggedIn) accountLabel.Text = "已登录：" + account.Username + " · 连接历史自动同步";
            else accountLabel.Text = "未登录 · 登录后同步连接历史";
        }
        if (AccountButton != null) {
            string text = account != null && account.LoggedIn ? account.Username : "账号";
            if (text.Length > 9) text = text.Substring(0, 9);
            AccountButton.Text = text;
        }
    }
    void BeginAccountSync(bool notify)
    {
        if (offscreen || account == null || !account.LoggedIn) return;
        System.Threading.ThreadPool.QueueUserWorkItem(delegate {
            string error = null;
            try { account.SyncHistory(); }
            catch (Exception e) { error = e.Message; }
            try {
                if (!IsDisposed && IsHandleCreated) BeginInvoke((MethodInvoker)delegate {
                    if (IsDisposed) return;
                    UpdateAccountLabel();
                    if (history != null) ReloadHistory();
                    if (error == null) {
                        if (notify && phase == Phase.Idle) Status.Text = "连接历史已同步";
                    } else if (notify && phase == Phase.Idle) {
                        Status.Text = "同步失败：" + TrialAccount.ErrorText(error);
                    }
                });
            } catch (InvalidOperationException) { }
        });
    }
    void ShowAccountDialog()
    {
        if (account == null) return;
        if (account.LoggedIn) ShowAccountLoggedDialog();
        else ShowAccountForm(0, "", "", "");
    }
    void ShowAccountLoggedDialog()
    {
        using (var dlg = new Form()) {
            dlg.HandleCreated += delegate { ApplyThemeTitleBar(dlg); };
            dlg.BackColor = ThemeBg;
            dlg.Text = "账号同步";
            dlg.Font = bodyFont; dlg.AutoScaleMode = AutoScaleMode.None;
            dlg.ClientSize = new Size(S(420), S(230));
            dlg.FormBorderStyle = FormBorderStyle.FixedDialog; dlg.StartPosition = FormStartPosition.CenterParent;
            dlg.MinimizeBox = dlg.MaximizeBox = false; dlg.ShowInTaskbar = false;
            var title = LabelAt(dlg, "账号同步", 20, 16, 240, 28);
            title.Font = new Font("Microsoft YaHei UI", 14, FontStyle.Bold);
            var who = LabelAt(dlg, "已登录：" + account.Username, 20, 60, 380, 24);
            who.Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Bold);
            var tip = LabelAt(dlg, "连接历史和保存的密码会在手机和电脑之间自动同步。", 20, 90, 380, 40);
            tip.ForeColor = ThemeSecondary; tip.Font = new Font("Microsoft YaHei UI", 8.5f);
            var sync = Btn(dlg, "立即同步", 20, 164, 118, 38); StylePrimary(sync);
            var logout = Btn(dlg, "退出登录", 150, 164, 118, 38); StyleSecondary(logout);
            var close = Btn(dlg, "关闭", 280, 164, 120, 38); StyleSecondary(close);
            sync.Click += delegate { dlg.DialogResult = DialogResult.OK; dlg.Close(); };
            logout.Click += delegate { account.Logout(); UpdateAccountLabel(); dlg.DialogResult = DialogResult.Abort; dlg.Close(); };
            close.Click += delegate { dlg.Close(); };
            DialogResult r = dlg.ShowDialog(this);
            if (r == DialogResult.OK) BeginAccountSync(true);
            else if (r == DialogResult.Abort && phase == Phase.Idle) Status.Text = "已退出账号";
        }
    }
    void ShowAccountForm(int mode, string preUser, string preEmail, string prePass)
    {
        int nav = -1;
        bool ok = false;
        string navUser = preUser, navEmail = preEmail, navPass = prePass;
        using (var dlg = new Form()) {
            dlg.HandleCreated += delegate { ApplyThemeTitleBar(dlg); };
            bool register = mode == 1, reset = mode == 2;
            dlg.BackColor = ThemeBg;
            dlg.Text = register ? "注册账号" : (reset ? "重置密码" : "账号同步");
            dlg.Font = bodyFont; dlg.AutoScaleMode = AutoScaleMode.None;
            dlg.ClientSize = new Size(S(420), S(register || reset ? 400 : 330));
            dlg.FormBorderStyle = FormBorderStyle.FixedDialog; dlg.StartPosition = FormStartPosition.CenterParent;
            dlg.MinimizeBox = dlg.MaximizeBox = false; dlg.ShowInTaskbar = false;
            var title = LabelAt(dlg, dlg.Text, 20, 16, 260, 28);
            title.Font = new Font("Microsoft YaHei UI", 14, FontStyle.Bold);
            var side = Btn(dlg, mode == 0 ? "注册" : "返回登录", 316, 14, 84, 30);
            StyleSecondary(side);
            int y = 52;
            var tip = LabelAt(dlg, register ? "填写用户名、邮箱和密码完成注册；邮箱用于以后找回密码。"
                : (reset ? "输入用户名和注册邮箱，设置新密码；验证通过后会自动登录。"
                : "登录同一账号可在手机和电脑间同步连接历史。不登录也能直接连接。"), 20, y, 380, 38);
            tip.ForeColor = ThemeSecondary; tip.Font = new Font("Microsoft YaHei UI", 8.5f);
            y += 36;
            LabelAt(dlg, "用户名", 20, y, 380, 18).ForeColor = ThemeSecondary;
            var user = new TextBox { Location = new Point(S(20), S(y + 20)), Width = S(380), Text = preUser ?? "", MaxLength = 64, BackColor = ThemeInput, ForeColor = ThemeText };
            dlg.Controls.Add(user); y += 58;
            TextBox email = null;
            if (register || reset) {
                LabelAt(dlg, "邮箱", 20, y, 380, 18).ForeColor = ThemeSecondary;
                email = new TextBox { Location = new Point(S(20), S(y + 20)), Width = S(380), Text = preEmail ?? "", MaxLength = 128, BackColor = ThemeInput, ForeColor = ThemeText };
                dlg.Controls.Add(email); y += 58;
            }
            LabelAt(dlg, reset ? "新密码" : (register ? "密码" : "账号密码"), 20, y, 380, 18).ForeColor = ThemeSecondary;
            var pass = new TextBox { Location = new Point(S(20), S(y + 20)), Width = S(380), Text = prePass ?? "", MaxLength = 128, UseSystemPasswordChar = true, BackColor = ThemeInput, ForeColor = ThemeText };
            dlg.Controls.Add(pass); y += 58;
            TextBox confirm = null;
            if (register || reset) {
                LabelAt(dlg, "确认密码", 20, y, 380, 18).ForeColor = ThemeSecondary;
                confirm = new TextBox { Location = new Point(S(20), S(y + 20)), Width = S(380), Text = prePass ?? "", MaxLength = 128, UseSystemPasswordChar = true, BackColor = ThemeInput, ForeColor = ThemeText };
                dlg.Controls.Add(confirm); y += 58;
            }
            if (mode == 0) {
                var forgot = new Label { Text = "忘记密码？", Location = new Point(S(320), S(y - 4)), Size = new Size(S(80), S(22)),
                    TextAlign = ContentAlignment.MiddleRight, ForeColor = ThemeLink, BackColor = Color.Transparent, Cursor = Cursors.Hand };
                dlg.Controls.Add(forgot);
                y += 22;
            }
            var err = LabelAt(dlg, "", 20, y, 380, 34);
            err.ForeColor = ThemeDangerText; err.Font = new Font("Microsoft YaHei UI", 8.5f);
            y += 38;
            var primary = Btn(dlg, register ? "注册" : (reset ? "重置密码" : "登录"), 20, y, 184, 38);
            StylePrimary(primary);
            var cancel = Btn(dlg, "取消", 216, y, 184, 38);
            StyleSecondary(cancel);
            dlg.AcceptButton = primary;
            cancel.Click += delegate { dlg.Close(); };
            side.Click += delegate {
                nav = mode == 0 ? 1 : 0;
                navUser = user.Text; navEmail = email != null ? email.Text : preEmail; navPass = pass.Text;
                dlg.Close();
            };
            if (mode == 0) {
                foreach (Control c in dlg.Controls) {
                    var lab = c as Label;
                    if (lab != null && lab.Text == "忘记密码？") {
                        lab.Click += delegate {
                            nav = 2;
                            navUser = user.Text; navEmail = ""; navPass = pass.Text;
                            dlg.Close();
                        };
                    }
                }
            }
            primary.Click += delegate {
                string u = user.Text.Trim(), p = pass.Text, em = email != null ? email.Text.Trim() : "";
                if (!Regex.IsMatch(u, "^[A-Za-z0-9_.@+-]{3,64}$")) { err.ForeColor = ThemeDangerText; err.Text = "用户名需为 3-64 位字母、数字或 . _ @ + -"; return; }
                if ((register || reset) && !Regex.IsMatch(em, "^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}$")) { err.ForeColor = ThemeDangerText; err.Text = "请输入有效的邮箱地址"; return; }
                if (p.Length < 8) { err.ForeColor = ThemeDangerText; err.Text = "密码至少 8 位"; return; }
                if ((register || reset) && p != confirm.Text) { err.ForeColor = ThemeDangerText; err.Text = "两次输入的密码不一致"; return; }
                err.ForeColor = ThemeSecondary;
                err.Text = reset ? "重置中…" : (register ? "注册中…" : "登录中…");
                primary.Enabled = false; side.Enabled = false; user.Enabled = false; pass.Enabled = false;
                if (email != null) email.Enabled = false;
                if (confirm != null) confirm.Enabled = false;
                System.Threading.ThreadPool.QueueUserWorkItem(delegate {
                    string error = null;
                    try {
                        if (mode == 0) account.Login(u, p);
                        else if (mode == 1) account.Register(u, p, em);
                        else account.ResetPassword(u, em, p);
                    } catch (Exception ex) { error = ex.Message; }
                    try {
                        dlg.BeginInvoke((MethodInvoker)delegate {
                            if (error == null) { ok = true; dlg.DialogResult = DialogResult.OK; dlg.Close(); return; }
                            primary.Enabled = true; side.Enabled = true; user.Enabled = true; pass.Enabled = true;
                            if (email != null) email.Enabled = true;
                            if (confirm != null) confirm.Enabled = true;
                            err.ForeColor = ThemeDangerText;
                            err.Text = TrialAccount.ErrorText(error);
                        });
                    } catch (InvalidOperationException) { }
                });
            };
            dlg.ShowDialog(this);
        }
        if (ok) {
            UpdateAccountLabel();
            if (phase == Phase.Idle) Status.Text = "已登录：" + account.Username + "，正在同步连接历史…";
            BeginAccountSync(true);
        } else if (nav >= 0) {
            ShowAccountForm(nav, navUser, navEmail, navPass);
        }
    }
    // Small single-field dialog: the app ships without a form designer file.
    internal static bool PromptText(string title, string label, string initial, out string value)
    {
        value = null;
        float k = ScreenScale();
        Func<int, int> q = delegate(int v) { return (int)Math.Round(v * k); };
        using (var dialog = new Form()) {
            dialog.BackColor = ThemeBg;
            dialog.HandleCreated += delegate { ApplyThemeTitleBar(dialog); };
            dialog.Text = title;
            dialog.Font = new Font("Microsoft YaHei UI", 10);
            dialog.AutoScaleMode = AutoScaleMode.None;
            dialog.ClientSize = new Size(q(380), q(150));
            dialog.FormBorderStyle = FormBorderStyle.FixedDialog;
            dialog.StartPosition = FormStartPosition.CenterParent;
            dialog.MinimizeBox = dialog.MaximizeBox = false;
            dialog.ShowInTaskbar = false;
            dialog.Controls.Add(new Label { Text = label, Bounds = new Rectangle(q(16), q(14), q(348), q(22)), TextAlign = ContentAlignment.MiddleLeft, ForeColor = ThemeText, BackColor = Color.Transparent });
            var input = new TextBox { Bounds = new Rectangle(q(16), q(42), q(348), q(24)), Text = initial ?? "", MaxLength = 255, BackColor = ThemeInput, ForeColor = ThemeText };
            dialog.Controls.Add(input);
            var ok = new Button { Text = "确定", Bounds = new Rectangle(q(180), q(88), q(88), q(32)), DialogResult = DialogResult.OK, FlatStyle = FlatStyle.Flat, BackColor = ThemeAccent, ForeColor = Color.White };
            var cancel = new Button { Text = "取消", Bounds = new Rectangle(q(276), q(88), q(88), q(32)), DialogResult = DialogResult.Cancel, FlatStyle = FlatStyle.Flat, BackColor = ThemeChip, ForeColor = ThemeButtonText };
            ok.FlatAppearance.BorderSize = 0; cancel.FlatAppearance.BorderSize = 0;
            dialog.Controls.Add(ok);
            dialog.Controls.Add(cancel);
            dialog.AcceptButton = ok;
            dialog.CancelButton = cancel;
            dialog.Shown += delegate { input.Focus(); input.SelectAll(); };
            if (dialog.ShowDialog() != DialogResult.OK) return false;
            string text = (input.Text ?? "").Trim();
            if (!TrialHistory.IsDisplayName(text)) return false;
            value = text;
            return true;
        }
    }
    Panel PanelAt(int x, int y, int w, string title)
    {
        var panel = new Panel { Bounds = new Rectangle(S(x), S(y), S(w), S(356)), BackColor = ThemeCard };
        panel.Paint += delegate(object sender, PaintEventArgs e) {
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using (var pen = new Pen(ThemeBorder))
            using (var path = Rounded(new Rectangle(0, 0, panel.Width - 1, panel.Height - 1), 10))
                e.Graphics.DrawPath(pen, path);
            using (var pen = new Pen(ThemeLine))
                e.Graphics.DrawLine(pen, 16, 40, panel.Width - 16, 40);
        };
        Controls.Add(panel);
        rounded[panel] = 10;
        LabelAt(panel, title, 16, 12, w - 32, 24).Font = titleFont;
        return panel;
    }
    static GraphicsPath Rounded(Rectangle r, int radius)
    {
        var path = new GraphicsPath();
        int d = radius * 2;
        if (d > r.Width) d = r.Width;
        if (d > r.Height) d = r.Height;
        path.AddArc(r.X, r.Y, d, d, 180, 90);
        path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
        path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
        path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }
    void StyleButton(Button b, Color back, Color fore, Color border, Color hover)
    {
        b.FlatStyle = FlatStyle.Flat;
        b.FlatAppearance.BorderSize = border.IsEmpty ? 0 : 1;
        b.FlatAppearance.BorderColor = border;
        b.FlatAppearance.MouseOverBackColor = hover;
        b.FlatAppearance.MouseDownBackColor = hover;
        b.BackColor = back;
        b.ForeColor = fore;
        b.Font = new Font("Microsoft YaHei UI", 9.5f);
        b.Cursor = Cursors.Hand;
        b.UseVisualStyleBackColor = false;
        rounded[b] = 6;
    }
    void StylePrimary(Button b)
    {
        StyleButton(b, ThemeAccent, Color.White, Color.Empty, ThemeAccentHover);
    }
    void StyleSecondary(Button b)
    {
        StyleButton(b, ThemeChip, ThemeButtonText, ThemeChipBorder, ThemeChipHover);
    }
    void StyleDanger(Button b)
    {
        StyleButton(b, Color.FromArgb(220, 38, 38), Color.White, Color.Empty, Color.FromArgb(185, 28, 28));
    }
    // Regions are in pixels, so they are applied once the layout has been scaled to the
    // monitor's DPI; setting them before that clips the scaled controls.
    void ApplyRounded()
    {
        float scale = ui;
        foreach (var pair in rounded) {
            var c = pair.Key;
            if (c.Width <= 0 || c.Height <= 0) continue;
            c.Region = new Region(Rounded(new Rectangle(0, 0, c.Width, c.Height),
                                          (int)Math.Round(pair.Value * scale)));
        }
    }
    Label LabelAt(Control parent, string text, int x, int y, int w, int h)
    {
        var label = new Label { Text = text, Bounds = new Rectangle(S(x),S(y),S(w),S(h)), TextAlign = ContentAlignment.MiddleLeft, ForeColor = ThemeText, BackColor = Color.Transparent };
        parent.Controls.Add(label); return label;
    }
    TextBox Input(Control parent, string name, int x, int y, int w, bool masked)
    {
        var box = new TextBox { AccessibleName = name, Location = new Point(S(x),S(y)), Width = S(w), MaxLength = 6, UseSystemPasswordChar = masked, BackColor = ThemeInput, ForeColor = ThemeText };
        parent.Controls.Add(box); return box;
    }
    CheckBox Box(Control parent, string text, int x, int y, int w)
    {
        var box = new CheckBox { Text = text, Bounds = new Rectangle(S(x),S(y),S(w),S(30)), ForeColor = ThemeText, BackColor = Color.Transparent };
        parent.Controls.Add(box); return box;
    }
    Button Btn(Control parent, string text, int x, int y, int w)
    {
        return Btn(parent, text, x, y, w, 33);
    }
    Button Btn(Control parent, string text, int x, int y, int w, int h)
    {
        var button = new Button { Text = text, Bounds = new Rectangle(S(x),S(y),S(w),S(h)) };
        parent.Controls.Add(button); return button;
    }
}

internal static class TrialProgram
{
    const string NumericFlag = "--numeric";
    internal static bool StartupNumeric(string[] args)
    {
#if TRIAL_NUMERIC_DEFAULT
        if (args.Length == 0) return true;
#endif
        return args.Length == 1 && args[0] == NumericFlag;
    }
    internal static string SelectPrivateAddress()
    {
        var all = new HashSet<string>(StringComparer.Ordinal);
        var routed = new HashSet<string>(StringComparer.Ordinal);
        foreach (var nic in NetworkInterface.GetAllNetworkInterfaces()) {
            if (nic.OperationalStatus != OperationalStatus.Up ||
                nic.NetworkInterfaceType == NetworkInterfaceType.Loopback ||
                nic.NetworkInterfaceType == NetworkInterfaceType.Tunnel) continue;
            var properties = nic.GetIPProperties();
            bool gateway = false;
            foreach (var route in properties.GatewayAddresses)
                if (route.Address.AddressFamily == System.Net.Sockets.AddressFamily.InterNetwork &&
                    !route.Address.Equals(IPAddress.Any)) gateway = true;
            foreach (var info in properties.UnicastAddresses) {
                var octets = info.Address.GetAddressBytes();
                if (octets.Length != 4 || octets[3] == 0 || octets[3] == 255) continue;
                if (!(octets[0] == 10 || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31) ||
                      (octets[0] == 192 && octets[1] == 168))) continue;
                string ip = info.Address.ToString();
                all.Add(ip);
                if (gateway) routed.Add(ip);
            }
        }
        var candidates = routed.Count > 0 ? routed : all;
        if (candidates.Count == 1) foreach (var ip in candidates) return ip;
        return "127.0.0.1";
    }

    internal static string[] Bootstrap(string root, string profile, string address, bool numeric = false)
    {
        var runtime = Path.Combine(root, "runtime", "python.exe");
        var script = Path.Combine(root, "lan_auto_identity.py");
        if (!File.Exists(runtime) || !File.Exists(script)) throw new IOException("Missing identity runtime");
        var info = new ProcessStartInfo(runtime, "-I -B " + TrialProcess.Quote(script) + " " + address + " " +
                                        TrialProcess.Quote(profile) + (numeric ? " " + NumericFlag : "")) {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        using (var process = Process.Start(info)) {
            var stdout = process.StandardOutput.ReadToEndAsync();
            process.ErrorDataReceived += delegate { };
            process.BeginErrorReadLine();
            if (!process.WaitForExit(12000)) {
                if (!process.HasExited) process.Kill();
                throw new IOException("Identity startup timed out");
            }
            if (process.ExitCode != 0 || !stdout.Wait(1500) || stdout.Result.Length > 4096)
                throw new IOException("Identity startup failed");
            using (var result = new StringReader(stdout.Result)) {
                string code = result.ReadLine(), config = result.ReadLine();
                string expected = Path.Combine(profile, "yuankong-identity-v2", (numeric ? "listen9-" : "listen-") + address + ".json");
                if (!(numeric ? TrialForm.NumericDeviceCode(code) : TrialForm.AutoDeviceCode(code)) || result.ReadLine() != null ||
                    !String.Equals(config, expected, StringComparison.OrdinalIgnoreCase) || !File.Exists(expected))
                    throw new IOException("Unexpected identity receipt");
                var command = new[] { runtime, Path.Combine(root, "lan_backend.py"), expected, code,
                                      Path.Combine(root, "viewer", "ffdec_client.exe") };
                if (numeric) { Array.Resize(ref command, 6); command[5] = NumericFlag; }
                return command;
            }
        }
    }

    internal static string[] BundleArguments(string root, string code)
    {
        if (!TrialForm.DeviceCode(code)) throw new ArgumentException("Invalid enrolled device code");
        return new[] { Path.Combine(root, "runtime", "python.exe"), Path.Combine(root, "lan_backend.py"),
            Path.Combine(root, "device", "config.json"), code, Path.Combine(root, "viewer", "ffdec_client.exe") };
    }
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hWnd, int cmd);
    static System.Threading.Mutex singleInstance;

    delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextLength(IntPtr hWnd);

    // Bring the window that is already open to the front, even if the user closed it to
    // the tray (a hidden window has no MainWindowHandle, so enumerate the process windows).
    // A second copy starts its own backend, fights the first one for local ports and dies
    // with "backend disconnected"; there should only ever be one window.
    static void ActivateOpenWindow()
    {
        uint me = (uint)Process.GetCurrentProcess().Id;
        string name = Process.GetCurrentProcess().ProcessName;
        for (int attempt = 0; attempt < 40; attempt++) {
            var others = new HashSet<uint>();
            foreach (var p in Process.GetProcessesByName(name)) {
                using (p) { if ((uint)p.Id != me) others.Add((uint)p.Id); }
            }
            IntPtr found = IntPtr.Zero;
            if (others.Count > 0) {
                EnumWindows(delegate(IntPtr h, IntPtr l) {
                    uint pid;
                    GetWindowThreadProcessId(h, out pid);
                    if (!others.Contains(pid) || GetWindowTextLength(h) == 0) return true;
                    found = h;
                    return false;
                }, IntPtr.Zero);
            }
            if (found != IntPtr.Zero) {
                if (IsIconic(found)) ShowWindow(found, 9);   // SW_RESTORE
                ShowWindow(found, 5);                         // SW_SHOW
                SetForegroundWindow(found);
                return;
            }
            System.Threading.Thread.Sleep(50);
        }
    }

    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hWnd);

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool localOnly = false;
        string home = AppDomain.CurrentDomain.BaseDirectory;
        if (args.Length == 1 && args[0] == TrialFirewall.SetupFlag) return TrialFirewall.Install(home);
        bool createdNew = false;
        singleInstance = new System.Threading.Mutex(true, @"Local\yuankong", out createdNew);
        if (!createdNew) {
            singleInstance = null;
            ActivateOpenWindow();
            return 0;
        }
        try {
            // Open the firewall before anything listens: Windows otherwise drops
            // inbound connections and the machine silently stops being controllable.
            if (File.Exists(Path.Combine(home, "lan_auto_identity.py"))) TrialFirewall.Ensure(home, false);
            bool startupNumeric = StartupNumeric(args);
            if (args.Length == 0 || startupNumeric) {
                string root = AppDomain.CurrentDomain.BaseDirectory;
                string codeFile = Path.Combine(root, "device", "code.txt");
                if (!startupNumeric && File.Exists(codeFile)) args = BundleArguments(root, File.ReadAllText(codeFile).Trim());
                else if (File.Exists(Path.Combine(root, "lan_auto_identity.py"))) {
                    try {
                        string ip = SelectPrivateAddress();
                        localOnly = ip == "127.0.0.1";
                        if (startupNumeric && !File.Exists(Path.Combine(root, "rtc-lan-auth9.exe")))
                            throw new IOException("Missing numeric broker");
                        args = Bootstrap(root, Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), ip, startupNumeric);
                    } catch (Exception e) {
                        if (!(e is IOException || e is ArgumentException || e is Win32Exception ||
                              e is UnauthorizedAccessException || e is NetworkInformationException)) throw;
                        MessageBox.Show("无法初始化本机设备身份。请完整解压试用包，再用当前 Windows 账户重试。", "安全局域网试用");
                        return 2;
                    }
                } else {
                    MessageBox.Show("这台设备尚未配对。此试用包不会自动信任陌生设备。", "安全局域网试用");
                    return 2;
                }
            }
            bool numeric = args.Length == 6 && args[5] == NumericFlag;
            if (numeric ? !TrialForm.NumericDeviceCode(args[3]) : args.Length != 5 || !TrialForm.DeviceCode(args[3]))
                throw new ArgumentException("Invalid trial arguments");
            string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "yuankong", "credentials");
            using (var form = new TrialForm(new TrialProcess(args[0], args[1], args[2], args[4]), args[3], new TrialStore(data, args[3]), false, localOnly, numeric)) Application.Run(form);
            return 0;
        } catch (Exception e) {
            if (!(e is ArgumentException || e is IOException || e is Win32Exception || e is NotSupportedException)) throw;
            MessageBox.Show("无法启动，请检查试用路径和设备码。", "安全局域网试用"); return 1;
        }
    }
}
