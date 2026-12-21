using System;
using System.IO;
using System.Text;
using System.Security.Cryptography;

internal sealed class TrialStore
{
    readonly string folder;
    readonly string historyRoot;
    readonly string root;
    readonly bool numeric;
    readonly byte[] context;
    internal TrialStore(string root, string local) : this(root, local, false) { }
    TrialStore(string root, string local, bool numeric)
    {
        if (numeric ? !TrialHistory.IsFingerprint(local) : !TrialForm.DeviceCode(local))
            throw new ArgumentException("Invalid local credential identity");
        this.root = root; this.numeric = numeric;
        folder = numeric ? Path.Combine(root, "numeric-v1", local) : Path.Combine(root, local);
        historyRoot = Path.GetFullPath(Path.Combine(root, "..", "connection-history"));
        if (numeric) historyRoot = Path.Combine(historyRoot, "numeric-v1");
        context = Encoding.ASCII.GetBytes((numeric ? "RTC LAN numeric v1 " : "RTC LAN trial ") + local + ":");
    }
    internal TrialStore ForNumericIdentity(string pin) { return new TrialStore(root, pin, true); }
    internal TrialHistory History(string fingerprint) { return new TrialHistory(historyRoot, fingerprint); }
    string Peer(string code)
    {
        if (numeric ? !TrialHistory.IsFingerprint(code) : !TrialForm.DeviceCode(code))
            throw new ArgumentException("Invalid peer credential identity");
        return Path.Combine(folder, code + ".dpapi");
    }
    byte[] Entropy(string code) { return Encoding.ASCII.GetBytes(Encoding.ASCII.GetString(context) + code); }
    string LastPath { get { return Path.Combine(folder, "last"); } }
    string LocalPasswordPath { get { return Path.Combine(folder, "local-password.dpapi"); } }
    // Wake-on-LAN needs the peer's MAC. It is learned from the LAN presence probe (SendARP)
    // and kept per device code; not a credential, so plain text is fine.
    string WakePath(string code)
    {
        if (!TrialForm.NumericDeviceCode(code)) return null;
        return Path.Combine(folder, "wake-" + code + ".txt");
    }
    internal string LoadWake(string code)
    {
        string path = WakePath(code);
        if (path == null) return null;
        try {
            string mac = File.ReadAllText(path).Trim().ToUpperInvariant();
            return mac.Length == 17 && mac.Split('-', ':').Length == 6 ? mac.Replace(':', '-') : null;
        } catch (Exception) { return null; }
    }
    internal void SaveWake(string code, string mac)
    {
        string path = WakePath(code);
        if (path == null || mac == null || mac.Length != 17) return;
        try {
            Directory.CreateDirectory(folder);
            File.WriteAllText(path, mac.Replace(':', '-'));
        } catch (Exception) { }
    }
    internal string LoadLocalPassword()
    {
        byte[] protectedBytes;
        try { protectedBytes = File.ReadAllBytes(LocalPasswordPath); }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
        byte[] bytes = ProtectedData.Unprotect(protectedBytes, Entropy("local-password"), DataProtectionScope.CurrentUser);
        try {
            string value = Encoding.ASCII.GetString(bytes);
            if (value == "-" || TrialForm.SixDigits(value)) return value;
            throw new IOException("Invalid local password record");
        } finally { Array.Clear(bytes, 0, bytes.Length); }
    }
    internal void SaveLocalPassword(string value)
    {
        if (value != "-" && !TrialForm.SixDigits(value)) throw new ArgumentException("Invalid local password state");
        Directory.CreateDirectory(folder);
        byte[] bytes = Encoding.ASCII.GetBytes(value);
        try { Replace(LocalPasswordPath, ProtectedData.Protect(bytes, Entropy("local-password"), DataProtectionScope.CurrentUser)); }
        finally { Array.Clear(bytes, 0, bytes.Length); }
    }
    internal string Last()
    {
        if (numeric) {
            var record = LastIdentity();
            return record == null ? "" : record[1];
        }
        if (!File.Exists(LastPath)) return "";
        var value = File.ReadAllText(LastPath);
        return TrialForm.DeviceCode(value) ? value : "";
    }
    string[] LastIdentity()
    {
        if (!File.Exists(LastPath)) return null;
        var fields = File.ReadAllText(LastPath).Split(' ');
        return fields.Length == 2 && TrialHistory.IsFingerprint(fields[0]) && TrialForm.NumericDeviceCode(fields[1]) ? fields : null;
    }
    internal string Load(string code)
    {
        var path = Peer(code);
        if (!File.Exists(path)) return null;
        byte[] bytes = ProtectedData.Unprotect(File.ReadAllBytes(path), Entropy(code), DataProtectionScope.CurrentUser);
        try {
            var value = Encoding.ASCII.GetString(bytes);
            return TrialForm.SixDigits(value) ? value : null;
        } finally { Array.Clear(bytes, 0, bytes.Length); }
    }
    internal void Remember(string code, string password, bool changePassword)
    {
        if (numeric) throw new InvalidOperationException("Numeric credentials require an authenticated identity");
        WritePeerPassword(code, password, changePassword);
        Replace(LastPath, Encoding.ASCII.GetBytes(code));
    }
    internal void RememberIdentity(string pin, string code, string password, bool changePassword)
    {
        if (!numeric || !TrialForm.NumericDeviceCode(code)) throw new ArgumentException("Invalid numeric locator");
        WritePeerPassword(pin, password, changePassword);
        Replace(LastPath, Encoding.ASCII.GetBytes(pin + " " + code));
    }
    void WritePeerPassword(string key, string password, bool changePassword)
    {
        var path = Peer(key);
        Directory.CreateDirectory(folder);
        if (changePassword) {
            if (password == null) File.Delete(path);
            else {
                byte[] bytes = Encoding.ASCII.GetBytes(password);
                try { Replace(path, ProtectedData.Protect(bytes, Entropy(key), DataProtectionScope.CurrentUser)); }
                finally { Array.Clear(bytes, 0, bytes.Length); }
            }
        }
    }
    internal void SavePassword(string key, string password)
    {
        if (password == null) throw new ArgumentNullException("password");
        WritePeerPassword(key, password, true);
    }
    internal void Forget(string code)
    {
        File.Delete(Peer(code));
        if (numeric) {
            var record = LastIdentity();
            if (record != null && record[0] == code) File.Delete(LastPath);
        } else if (Last() == code) File.Delete(LastPath);
    }
    static void Replace(string path, byte[] bytes)
    {
        // Keep the staging leaf short: the final numeric peer leaf already contains a full pin.
        var staging = Path.Combine(Path.GetDirectoryName(path), "." + Guid.NewGuid().ToString("N") + ".tmp");
        try {
            File.WriteAllBytes(staging, bytes);
            if (File.Exists(path)) File.Replace(staging, path, null);
            else File.Move(staging, path);
        } finally { File.Delete(staging); }
    }
}
