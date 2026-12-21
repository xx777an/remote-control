using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

internal sealed class DemoStore
{
    readonly string folder;
    public DemoStore(string folder) { this.folder = folder; }
    static string Key(string code)
    {
        if (code != "310001" && code != "310002") throw new ArgumentException("Not a demo device");
        return code;
    }
    string Cred(string owner, string target) { return Path.Combine(folder, Key(owner) + "-" + Key(target) + ".dpapi"); }
    string Recent(string owner) { return Path.Combine(folder, Key(owner) + ".device"); }
    public string Last(string owner)
    {
        var path = Recent(owner);
        if (!File.Exists(path)) return "";
        var value = File.ReadAllText(path);
        return value == "310001" || value == "310002" ? value : "";
    }
    static byte[] Scope(string owner, string target) { return Encoding.UTF8.GetBytes("RemoteClientPreview:" + Key(owner) + ":" + Key(target)); }
    public string Load(string owner, string target)
    {
        var path = Cred(owner, target);
        if (!File.Exists(path)) return null;
        try {
            return Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(path), Scope(owner, target), DataProtectionScope.CurrentUser));
        } catch (CryptographicException) { return null; }
    }
    public void Save(string owner, string target, bool keepCode, string password)
    {
        if (!keepCode) return;
        Directory.CreateDirectory(folder);
        if (password != null)
            File.WriteAllBytes(Cred(owner, target), ProtectedData.Protect(Encoding.UTF8.GetBytes(password), Scope(owner, target), DataProtectionScope.CurrentUser));
        else
            File.Delete(Cred(owner, target));
        File.WriteAllText(Recent(owner), Key(target));
    }
    public void Forget(string owner, string target)
    {
        File.Delete(Cred(owner, target));
        if (Last(owner) == target) File.Delete(Recent(owner));
    }
}

internal sealed class DemoPair : IDisposable
{
    public readonly PreviewForm First;
    public readonly PreviewForm Second;
    public PreviewForm Controller { get; private set; }
    PreviewForm pending;
    readonly Timer timer = new Timer { Interval = 30000 };
    readonly DemoStore store;
    public bool Connected { get { return Controller != null; } }
    public DemoPair(DemoStore store)
    {
        this.store = store;
        First = new PreviewForm(this, store, "设备 A", "310001");
        Second = new PreviewForm(this, store, "设备 B", "310002");
        timer.Tick += delegate { if (pending != null) Clear("申请已超时"); };
        Second.FormClosing += delegate(object sender, FormClosingEventArgs e) {
            if (e.CloseReason == CloseReason.UserClosing) {
                e.Cancel = true; Second.Hide();
                if (Connected || pending != null) Clear("演示对端已关闭");
            }
        };
        Refresh();
    }
    public PreviewForm Peer(PreviewForm form) { return form == First ? Second : First; }
    public bool IsBusy { get { return pending != null || Connected; } }
    public bool HasRequest(PreviewForm f) { return pending != null && Peer(pending) == f; }
    public bool CanEnd(PreviewForm f) { return Connected || pending == f; }
    public static bool ValidPassword(string value) { return Regex.IsMatch(value, "^[0-9]{6}$", RegexOptions.CultureInvariant) && value.Length == 6; }
    public static string Generate(string previous)
    {
        var bytes = new byte[1];
        using (var random = RandomNumberGenerator.Create()) {
            while (true) {
                var chars = new char[6];
                for (int i = 0; i < chars.Length; ++i) {
                    do { random.GetBytes(bytes); } while (bytes[0] >= 250);
                    chars[i] = (char)('0' + bytes[0] % 10);
                }
                var result = new string(chars);
                if (result != previous) return result;
            }
        }
    }
    public void Connect(PreviewForm from, bool password)
    {
        if (IsBusy) return;
        var to = Peer(from);
        if (from.Target.Text.Trim() != to.DeviceCode) { from.Report("找不到该演示设备，请核对设备码"); return; }
        if (password) {
            var value = from.Password.Text;
            if (!ValidPassword(value)) { from.Report("请输入 6 位数字密码"); return; }
            if (value != to.ActivePassword) { from.Report("密码不正确，未发起申请"); return; }
            var saved = from.RememberCode.Checked || from.RememberPassword.Checked;
            Start(from);
            if (saved) {
                try { store.Save(from.DeviceCode, to.DeviceCode, true, from.RememberPassword.Checked ? value : null); }
                catch (Exception ex) {
                    if (!(ex is IOException || ex is UnauthorizedAccessException || ex is CryptographicException)) throw;
                    from.Report("演示会话已建立，但凭据未能保存");
                }
            }
        } else {
            pending = from;
            timer.Start();
            from.Report("等待对端接受（30 秒）");
            to.Report(from.DeviceName + " 正在申请控制本机");
            Refresh();
        }
    }
    public void Reply(PreviewForm from, bool accept)
    {
        if (!HasRequest(from)) return;
        if (accept) Start(pending);
        else Clear("申请已拒绝");
    }
    public void End(PreviewForm from)
    {
        if (!CanEnd(from)) return;
        Clear(Connected ? "演示会话已断开" : "申请已取消");
    }
    void Start(PreviewForm from)
    {
        timer.Stop(); pending = null; Controller = from;
        from.Report("模拟已连接 · 本机为主控端");
        Peer(from).Report("模拟已连接 · 本机为被控端");
        Refresh();
    }
    void Clear(string reason)
    {
        timer.Stop(); pending = null; Controller = null;
        First.Report(reason); Second.Report(reason);
        Refresh();
    }
    void Refresh() { First.UpdateActions(); Second.UpdateActions(); }
    public void Dispose() { timer.Dispose(); Second.Dispose(); First.Dispose(); }
}
