using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Windows.Forms;

internal sealed class PreviewForm : Form
{
    internal readonly TextBox Target, Password, LocalPassword;
    internal readonly Button WithPassword, Request, Allow, Deny, End, Forget, SavePassword, RandomPassword;
    internal readonly CheckBox RememberCode, RememberPassword;
    internal string DeviceCode { get; private set; }
    internal string DeviceName { get; private set; }
    internal string ActivePassword { get; private set; }
    readonly Label status, localStatus;
    readonly DemoPair pair;
    readonly Color ink = Color.FromArgb(23, 38, 58), muted = Color.FromArgb(82, 101, 125), accent = Color.FromArgb(29, 83, 203);
    readonly Font codeFont = new Font("Consolas", 25, FontStyle.Bold);
    readonly Font titleFont = new Font("Microsoft YaHei UI", 21, FontStyle.Bold);
    readonly Font panelFont = new Font("Microsoft YaHei UI", 13, FontStyle.Bold);
    readonly Font bodyFont = new Font("Microsoft YaHei UI", 10);

    internal PreviewForm(DemoPair pair, DemoStore store, string name, string code)
    {
        this.pair = pair;
        DeviceCode = code; DeviceName = name;
        ActivePassword = DemoPair.Generate(null);
        Text = "自研远程桌面 · " + name + "（雏形）";
        Font = bodyFont; ForeColor = ink;
        BackColor = Color.FromArgb(241, 245, 250);
        AutoScaleDimensions = new SizeF(96, 96); AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(768, 474); FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false; StartPosition = FormStartPosition.CenterScreen;

        LabelAt(this, "自研远程桌面", 24, 15, 410, 43).Font = titleFont;
        LabelAt(this, "本地交互雏形 · 不联网、不控制真实设备", 25, 63, 510, 25).ForeColor = muted;
        var openPeer = ButtonAt(this, "打开另一演示设备", 568, 26, 176, false);
        openPeer.Click += delegate {
            var other = pair.Peer(this);
            if (!other.Visible) { other.Show(); }
            if (other.WindowState == FormWindowState.Minimized) other.WindowState = FormWindowState.Normal;
            other.Activate();
        };
        var local = PanelAt(24, 102, 350, 304, "允许控制本机");
        LabelAt(local, name + " · 本机设备码", 16, 54, 285, 23).ForeColor = muted;
        LabelAt(local, code, 15, 76, 170, 44).Font = codeFont;
        ButtonAt(local, "复制设备码", 207, 82, 125, false).Click += delegate { try { Clipboard.SetText(code); Report("已复制本机设备码"); } catch (System.Runtime.InteropServices.ExternalException) { Report("剪贴板忙，请稍后重试"); } };
        LabelAt(local, "本机密码（6 位）", 16, 130, 165, 24).ForeColor = muted;
        LocalPassword = Input(local, "本机密码", 16, 158, 170, true);
        LocalPassword.Text = ActivePassword;
        var show = Box(local, "显示", 203, 155, 90);
        show.CheckedChanged += delegate { LocalPassword.UseSystemPasswordChar = !show.Checked; };
        SavePassword = ButtonAt(local, "保存自定义密码", 16, 198, 151, false);
        RandomPassword = ButtonAt(local, "随机生成", 175, 198, 104, false);
        localStatus = LabelAt(local, "本机密码仅用于此轮模拟", 16, 237, 317, 23);
        localStatus.ForeColor = muted;
        Allow = ButtonAt(local, "接受申请", 16, 263, 132, true);
        Deny = ButtonAt(local, "拒绝申请", 155, 263, 132, false);
        SavePassword.Click += delegate {
            if (!DemoPair.ValidPassword(LocalPassword.Text)) { localStatus.Text = "密码必须是 6 位数字"; return; }
            ActivePassword = LocalPassword.Text; localStatus.Text = "自定义密码已更新";
        };
        RandomPassword.Click += delegate {
            ActivePassword = DemoPair.Generate(ActivePassword);
            LocalPassword.Text = ActivePassword; localStatus.Text = "已生成新密码，旧密码不能连接";
        };
        Allow.Click += delegate { pair.Reply(this, true); };
        Deny.Click += delegate { pair.Reply(this, false); };

        var remote = PanelAt(386, 102, 358, 304, "控制其他设备");
        LabelAt(remote, "对方设备码", 16, 54, 315, 23).ForeColor = muted;
        Target = Input(remote, "对方设备码", 16, 81, 325, false);
        LabelAt(remote, "对方密码（发起申请时可留空）", 16, 124, 325, 24).ForeColor = muted;
        Password = Input(remote, "对方密码", 16, 151, 325, true);
        RememberCode = Box(remote, "记住设备码", 16, 191, 125);
        RememberPassword = Box(remote, "记住密码", 145, 191, 126);
        RememberPassword.CheckedChanged += delegate { if (RememberPassword.Checked) RememberCode.Checked = true; };
        RememberCode.CheckedChanged += delegate { if (!RememberCode.Checked) RememberPassword.Checked = false; };
        WithPassword = ButtonAt(remote, "用密码连接", 16, 226, 159, true);
        Request = ButtonAt(remote, "发起申请", 182, 226, 159, false);
        Forget = ButtonAt(remote, "清除已记住的信息", 16, 263, 173, false);
        WithPassword.Click += delegate { pair.Connect(this, true); };
        Request.Click += delegate { pair.Connect(this, false); };
        Target.TextChanged += delegate { FillCredential(store); };
        Forget.Click += delegate {
            var target = Target.Text.Trim();
            try {
                if (!Known(target)) target = store.Last(DeviceCode);
                if (!Known(target)) { Report("没有已记住的信息"); return; }
                store.Forget(DeviceCode, target); Target.Clear(); Password.Clear(); Report("已清除设备码与密码");
            } catch (Exception ex) {
                if (!(ex is IOException || ex is UnauthorizedAccessException)) throw;
                Report("无法清除本地记录");
            }
        };
        status = LabelAt(this, "空闲 · 可控制其他设备，也可收到连接申请", 24, 423, 548, 33);
        status.ForeColor = accent;
        End = ButtonAt(this, "取消 / 断开", 590, 423, 154, false);
        End.Click += delegate { pair.End(this); };
        try { Target.Text = store.Last(DeviceCode); }
        catch (Exception ex) {
            if (!(ex is IOException || ex is UnauthorizedAccessException)) throw;
            Report("无法读取本地演示记录");
        }
    }

    static bool Known(string code) { return code == "310001" || code == "310002"; }
    void FillCredential(DemoStore store)
    {
        Password.Clear(); RememberCode.Checked = false; RememberPassword.Checked = false;
        string target = Target.Text.Trim();
        if (!Known(target)) return;
        try {
            string value = store.Load(DeviceCode, target);
            RememberCode.Checked = store.Last(DeviceCode) == target || value != null;
            if (value != null) { Password.Text = value; RememberPassword.Checked = true; }
        } catch (Exception ex) {
            if (!(ex is IOException || ex is UnauthorizedAccessException)) throw;
            Report("无法读取已保存的凭据");
        }
    }
    internal void Report(string text) { status.Text = text; }
    internal void UpdateActions()
    {
        Allow.Enabled = Deny.Enabled = pair.HasRequest(this);
        End.Enabled = pair.CanEnd(this);
        WithPassword.Enabled = Request.Enabled = !pair.IsBusy;
    }
    internal void PreviewCreate() { ShowInTaskbar = false; StartPosition = FormStartPosition.Manual; Location = new Point(-20000, -20000); Show(); }
    protected override bool ShowWithoutActivation { get { return !ShowInTaskbar; } }
    internal void ExportImage(string path)
    {
        using (var bmp = new Bitmap(Width, Height)) { DrawToBitmap(bmp, new Rectangle(0, 0, Width, Height)); bmp.Save(path, ImageFormat.Png); }
    }
    protected override void Dispose(bool disposing)
    {
        base.Dispose(disposing);
        if (disposing) { codeFont.Dispose(); titleFont.Dispose(); panelFont.Dispose(); bodyFont.Dispose(); }
    }
    Panel PanelAt(int x, int y, int width, int height, string title)
    {
        var p = new Panel { Bounds = new Rectangle(x, y, width, height), BackColor = Color.White, BorderStyle = BorderStyle.FixedSingle };
        Controls.Add(p); LabelAt(p, title, 16, 14, width - 32, 30).Font = panelFont; return p;
    }
    Label LabelAt(Control p, string text, int x, int y, int w, int h)
    {
        var label = new Label { Text = text, Bounds = new Rectangle(x, y, w, h), TextAlign = ContentAlignment.MiddleLeft, ForeColor = ink };
        p.Controls.Add(label); return label;
    }
    TextBox Input(Control p, string name, int x, int y, int width, bool masked)
    {
        var box = new TextBox { AccessibleName = name, Location = new Point(x, y), Width = width, UseSystemPasswordChar = masked, MaxLength = 16 };
        p.Controls.Add(box); return box;
    }
    CheckBox Box(Control p, string label, int x, int y, int width)
    {
        var box = new CheckBox { Text = label, Bounds = new Rectangle(x, y, width, 30) };
        p.Controls.Add(box); return box;
    }
    Button ButtonAt(Control p, string label, int x, int y, int width, bool primary)
    {
        var button = new Button { Text = label, Bounds = new Rectangle(x, y, width, 32), FlatStyle = FlatStyle.Flat, UseVisualStyleBackColor = false };
        button.BackColor = primary ? accent : Color.White;
        button.ForeColor = primary ? Color.White : ink;
        button.FlatAppearance.BorderColor = primary ? accent : Color.FromArgb(189, 202, 219);
        button.EnabledChanged += delegate {
            button.BackColor = !button.Enabled ? Color.FromArgb(238, 242, 248) : primary ? accent : Color.White;
        };
        p.Controls.Add(button); return button;
    }
}

internal static class Program
{
    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length >= 2 && args[0] == "--self-test") {
            string folder = Path.Combine(args[1], "rtc-preview-" + Guid.NewGuid().ToString("N"));
            try { PreviewCheck.Run(folder, args.Length > 2 ? args[2] : null); return 0; }
            catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
            finally { if (Directory.Exists(folder)) Directory.Delete(folder, true); }
        }
        var home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "RemoteClientPreview");
        using (var pair = new DemoPair(new DemoStore(home))) Application.Run(pair.First);
        return 0;
    }
}
