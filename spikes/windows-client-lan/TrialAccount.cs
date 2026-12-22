using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

internal sealed class TrialAccount
{
    internal static string BaseUrl { get { return ServerConfig.AccountUrl; } }
    static readonly object Gate = new object();
    static readonly object MetaGate = new object();
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
    static readonly byte[] StateEntropy = Encoding.UTF8.GetBytes("rtc-account-state-v1");
    readonly string stateDir;
    readonly string statePath;
    TrialStore store;
    readonly string localCode;
    readonly bool numeric;
    TrialHistory history;
    string localPin;
    internal string Username { get; private set; }
    string token;
    string password;
    internal bool LoggedIn { get { return !String.IsNullOrEmpty(Username) && !String.IsNullOrEmpty(token) && !String.IsNullOrEmpty(password); } }

    internal TrialAccount(TrialStore store, string localCode, bool numeric)
    {
        this.store = store; this.localCode = localCode; this.numeric = numeric;
        stateDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "yuankong", "account");
        statePath = Path.Combine(stateDir, "account-v1.dat");
        LoadState();
    }

    internal void AttachHistory(TrialHistory value, string pin) { history = value; localPin = pin; }
    internal void SetStore(TrialStore value) { if (value != null) store = value; }
    internal string LocalCode { get { return localCode; } }
    internal string LocalPin { get { return localPin; } }

    void LoadState()
    {
        Username = token = password = null;
        try {
            if (!File.Exists(statePath)) return;
            string user = null, tok = null, pwd = null;
            foreach (string raw in File.ReadAllLines(statePath, Utf8)) {
                if (raw.StartsWith("username=", StringComparison.Ordinal)) user = raw.Substring(9);
                else if (raw.StartsWith("token=", StringComparison.Ordinal)) tok = raw.Substring(6);
                else if (raw.StartsWith("password=", StringComparison.Ordinal)) pwd = raw.Substring(9);
            }
            if (String.IsNullOrEmpty(user) || String.IsNullOrEmpty(tok) || String.IsNullOrEmpty(pwd)) return;
            Username = user;
            token = Encoding.UTF8.GetString(ProtectedData.Unprotect(Convert.FromBase64String(tok), StateEntropy, DataProtectionScope.CurrentUser));
            password = Encoding.UTF8.GetString(ProtectedData.Unprotect(Convert.FromBase64String(pwd), StateEntropy, DataProtectionScope.CurrentUser));
        } catch (Exception) { Username = token = password = null; }
    }

    void SaveState(string user, string tok, string pwd)
    {
        Directory.CreateDirectory(stateDir);
        var text = new StringBuilder();
        text.Append("username=").Append(user).Append('\n');
        text.Append("token=").Append(Convert.ToBase64String(ProtectedData.Protect(Encoding.UTF8.GetBytes(tok), StateEntropy, DataProtectionScope.CurrentUser))).Append('\n');
        text.Append("password=").Append(Convert.ToBase64String(ProtectedData.Protect(Encoding.UTF8.GetBytes(pwd), StateEntropy, DataProtectionScope.CurrentUser))).Append('\n');
        File.WriteAllText(statePath, text.ToString(), Utf8);
        Username = user; token = tok; password = pwd;
    }

    internal void Logout()
    {
        Username = token = password = null;
        try { if (File.Exists(statePath)) File.Delete(statePath); } catch (Exception) { }
    }

    internal static void SetTls()
    {
        try { ServicePointManager.SecurityProtocol = ServicePointManager.SecurityProtocol | (SecurityProtocolType)3072; } catch (Exception) { }
    }

    internal void Register(string user, string password, string email)
    {
        var body = new Dictionary<string, object>();
        body["username"] = user; body["password"] = password; body["email"] = email;
        var resp = Request("POST", "/register", body, null);
        string tok = Str(resp, "token");
        if (String.IsNullOrEmpty(tok)) throw new Exception("bad response");
        SaveState(user, tok, password);
    }

    internal void Login(string user, string password)
    {
        var body = new Dictionary<string, object>();
        body["username"] = user; body["password"] = password;
        var resp = Request("POST", "/login", body, null);
        string tok = Str(resp, "token");
        if (String.IsNullOrEmpty(tok)) throw new Exception("bad response");
        SaveState(user, tok, password);
    }

    internal void ResetPassword(string user, string email, string newPassword)
    {
        var body = new Dictionary<string, object>();
        body["username"] = user; body["email"] = email; body["new_password"] = newPassword;
        var resp = Request("POST", "/reset", body, null);
        string tok = Str(resp, "token");
        if (String.IsNullOrEmpty(tok)) throw new Exception("bad response");
        SaveState(user, tok, newPassword);
    }

    internal static string ErrorText(string message)
    {
        string m = (message ?? "").ToLowerInvariant();
        if (m.Contains("invalid") || m.Contains("no_such") || m.Contains("credential") || m.Contains("password")) return "用户名或密码不对";
        if (m.Contains("exist") || m.Contains("taken") || m.Contains("duplicate")) return "账号已存在，请直接点登录";
        if (m.Contains("email")) return "邮箱格式不对或与注册邮箱不匹配";
        if (m.Contains("unauthorized") || m.Contains("401")) return "登录已失效，请重新登录";
        if (m.Contains("timed out") || m.Contains("timeout")) return "网络超时";
        if (m.Length == 0) return "网络错误";
        return message;
    }

    static JavaScriptSerializer Json()
    {
        var s = new JavaScriptSerializer();
        s.MaxJsonLength = 4 * 1024 * 1024;
        return s;
    }

    static Dictionary<string, object> Request(string method, string path, Dictionary<string, object> body, string bearer)
    {
        SetTls();
        if (String.IsNullOrEmpty(BaseUrl)) throw new InvalidOperationException("未配置服务器，无法使用账号同步");
        var req = (HttpWebRequest)WebRequest.Create(BaseUrl + path);
        req.Method = method;
        req.Timeout = 15000; req.ReadWriteTimeout = 20000;
        req.ContentType = "application/json";
        ServerConfig.PinRequest(req);
        if (!String.IsNullOrEmpty(bearer)) req.Headers[HttpRequestHeader.Authorization] = "Bearer " + bearer;
        try {
            if (body != null) {
                byte[] bytes = Utf8.GetBytes(Json().Serialize(body));
                req.ContentLength = bytes.Length;
                using (var s = req.GetRequestStream()) s.Write(bytes, 0, bytes.Length);
            }
            using (var resp = (HttpWebResponse)req.GetResponse()) {
                string text;
                using (var r = new StreamReader(resp.GetResponseStream(), Utf8)) text = r.ReadToEnd();
                var dict = Json().DeserializeObject(text) as Dictionary<string, object>;
                if (dict == null) throw new Exception("bad response");
                return dict;
            }
        } catch (WebException we) {
            string detail = null;
            try {
                if (we.Response != null) {
                    using (var r = new StreamReader(we.Response.GetResponseStream(), Utf8)) detail = r.ReadToEnd();
                    if (!String.IsNullOrEmpty(detail)) {
                        var d = Json().DeserializeObject(detail) as Dictionary<string, object>;
                        if (d != null && d.ContainsKey("error")) detail = Convert.ToString(d["error"], CultureInfo.InvariantCulture);
                    }
                }
            } catch (Exception) { }
            throw new Exception(String.IsNullOrEmpty(detail) ? (we.Status == WebExceptionStatus.Timeout ? "timeout" : we.Message) : detail);
        }
    }

    static string Str(Dictionary<string, object> d, string key)
    {
        object v;
        return d != null && d.TryGetValue(key, out v) && v != null ? Convert.ToString(v, CultureInfo.InvariantCulture) : "";
    }
    static long Long(Dictionary<string, object> d, string key)
    {
        object v;
        if (d == null || !d.TryGetValue(key, out v) || v == null) return 0;
        try { return Convert.ToInt64(v, CultureInfo.InvariantCulture); } catch (Exception) { return 0; }
    }
    static int Int(Dictionary<string, object> d, string key)
    {
        long v = Long(d, key);
        return v < 0 ? 0 : (v > Int32.MaxValue ? Int32.MaxValue : (int)v);
    }
    static List<Dictionary<string, object>> Items(Dictionary<string, object> resp)
    {
        var result = new List<Dictionary<string, object>>();
        object raw;
        if (resp == null || !resp.TryGetValue("items", out raw) || raw == null) return result;
        var arr = raw as object[];
        if (arr != null) {
            foreach (object o in arr) { var d = o as Dictionary<string, object>; if (d != null) result.Add(d); }
            return result;
        }
        var en = raw as IEnumerable;
        if (en != null) foreach (object o in en) { var d = o as Dictionary<string, object>; if (d != null) result.Add(d); }
        return result;
    }

    static long NowMs()
    {
        return (long)(DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
    }

    internal static string SyntheticPin(string code)
    {
        using (var sha = SHA256.Create()) {
            byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes("rtc-account-device|" + code));
            var sb = new StringBuilder(64);
            foreach (byte b in hash) sb.Append(b.ToString("x2", CultureInfo.InvariantCulture));
            return sb.ToString();
        }
    }
    internal static bool IsSynthetic(string fingerprint, string code)
    { return String.Equals(fingerprint, SyntheticPin(code), StringComparison.OrdinalIgnoreCase); }
    static bool SyncedCode(string code)
    {
        if (String.IsNullOrEmpty(code) || code.Length > 64) return false;
        foreach (char c in code) if (!((c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_' || c == '-')) return false;
        return true;
    }

    // ---------- AES-256-GCM (no AAD), matching Android AES/GCM/NoPadding ----------
    static byte[] XorBlock(byte[] state, byte[] data, int offset, int length)
    {
        var outb = new byte[16];
        for (int i = 0; i < 16; i++) outb[i] = (byte)(state[i] ^ (i < length ? data[offset + i] : (byte)0));
        return outb;
    }
    static byte[] GMul(byte[] x, byte[] y)
    {
        var z = new byte[16];
        var v = (byte[])y.Clone();
        for (int i = 0; i < 128; i++) {
            if (((x[i >> 3] >> (7 - (i & 7))) & 1) != 0) for (int j = 0; j < 16; j++) z[j] ^= v[j];
            bool lsb = (v[15] & 1) != 0;
            for (int j = 15; j > 0; j--) v[j] = (byte)((v[j] >> 1) | ((v[j - 1] & 1) << 7));
            v[0] = (byte)(v[0] >> 1);
            if (lsb) v[0] ^= 0xE1;
        }
        return z;
    }
    static void Inc32(byte[] ctr, uint value)
    {
        ctr[12] = (byte)(value >> 24); ctr[13] = (byte)(value >> 16); ctr[14] = (byte)(value >> 8); ctr[15] = (byte)value;
    }
    static Aes MakeAes(byte[] key)
    {
        var aes = new AesCryptoServiceProvider();
        aes.Key = key; aes.Mode = CipherMode.ECB; aes.Padding = PaddingMode.None;
        return aes;
    }
    static byte[] EncryptBlock(Aes aes, byte[] block)
    {
        using (var enc = aes.CreateEncryptor()) {
            var outb = new byte[16];
            enc.TransformBlock(block, 0, 16, outb, 0);
            return outb;
        }
    }
    static byte[] GcmCore(byte[] key, byte[] nonce, byte[] input, bool encrypt, byte[] tagToCheck)
    {
        using (var aes = MakeAes(key)) {
            byte[] h = EncryptBlock(aes, new byte[16]);
            var j0 = new byte[16];
            Buffer.BlockCopy(nonce, 0, j0, 0, 12); j0[15] = 1;
            byte[] tagMask = EncryptBlock(aes, j0);
            byte[] output = encrypt ? new byte[input.Length] : new byte[input.Length];
            var ctr = new byte[16];
            Buffer.BlockCopy(nonce, 0, ctr, 0, 12);
            uint counter = 2;
            int pos = 0;
            while (pos < input.Length) {
                Inc32(ctr, counter++);
                byte[] ks = EncryptBlock(aes, ctr);
                int take = Math.Min(16, input.Length - pos);
                for (int i = 0; i < take; i++) output[pos + i] = (byte)(input[pos + i] ^ ks[i]);
                pos += take;
            }
            byte[] ciphertext = encrypt ? output : input;
            var y = new byte[16];
            for (int offset = 0; offset < ciphertext.Length; offset += 16) {
                int take = Math.Min(16, ciphertext.Length - offset);
                y = GMul(XorBlock(y, ciphertext, offset, take), h);
            }
            var lens = new byte[16];
            long bits = (long)ciphertext.Length * 8;
            for (int i = 0; i < 8; i++) lens[15 - i] = (byte)(bits >> (8 * i));
            y = GMul(XorBlock(y, lens, 0, 16), h);
            var tag = new byte[16];
            for (int i = 0; i < 16; i++) tag[i] = (byte)(y[i] ^ tagMask[i]);
            if (!encrypt) {
                byte diff = 0;
                for (int i = 0; i < 16; i++) diff |= (byte)(tag[i] ^ tagToCheck[i]);
                if (diff != 0) throw new CryptographicException("GCM tag mismatch");
                return output;
            }
            byte[] result = new byte[output.Length + 16];
            Buffer.BlockCopy(output, 0, result, 0, output.Length);
            Buffer.BlockCopy(tag, 0, result, output.Length, 16);
            return result;
        }
    }
    static byte[] EncryptBlobBytes(byte[] key, string plain)
    {
        var nonce = new byte[12];
        using (var rng = new RNGCryptoServiceProvider()) rng.GetBytes(nonce);
        byte[] body = GcmCore(key, nonce, Utf8.GetBytes(plain), true, null);
        byte[] all = new byte[12 + body.Length];
        Buffer.BlockCopy(nonce, 0, all, 0, 12);
        Buffer.BlockCopy(body, 0, all, 12, body.Length);
        return all;
    }
    internal static string EncryptBlob(byte[] key, string plain)
    {
        return Convert.ToBase64String(EncryptBlobBytes(key, plain));
    }
    internal static string DecryptBlob(byte[] key, string blob)
    {
        try {
            byte[] all = Convert.FromBase64String(blob);
            if (all.Length < 12 + 16) return "";
            var nonce = new byte[12];
            Buffer.BlockCopy(all, 0, nonce, 0, 12);
            int ctLen = all.Length - 12 - 16;
            var ct = new byte[ctLen];
            Buffer.BlockCopy(all, 12, ct, 0, ctLen);
            var tag = new byte[16];
            Buffer.BlockCopy(all, all.Length - 16, tag, 0, 16);
            byte[] plain = GcmCore(key, nonce, ct, false, tag);
            return Utf8.GetString(plain);
        } catch (Exception) { return ""; }
    }
    internal static byte[] SyncKey(string user, string password)
    {
        return Pbkdf2(Encoding.UTF8.GetBytes(password), Encoding.UTF8.GetBytes("rtc-account-sync-v1|" + user), 200000, 32);
    }
    static byte[] Pbkdf2(byte[] password, byte[] salt, int iterations, int length)
    {
        using (var hmac = new HMACSHA256(password)) {
            int blocks = (length + 31) / 32;
            var result = new byte[length];
            int offset = 0;
            for (int block = 1; block <= blocks; block++) {
                var buf = new byte[salt.Length + 4];
                Buffer.BlockCopy(salt, 0, buf, 0, salt.Length);
                buf[buf.Length - 4] = (byte)(block >> 24); buf[buf.Length - 3] = (byte)(block >> 16);
                buf[buf.Length - 2] = (byte)(block >> 8); buf[buf.Length - 1] = (byte)block;
                byte[] u = hmac.ComputeHash(buf);
                var t = (byte[])u.Clone();
                for (int j = 1; j < iterations; j++) {
                    u = hmac.ComputeHash(u);
                    for (int k = 0; k < 32; k++) t[k] ^= u[k];
                }
                int take = Math.Min(32, length - offset);
                Buffer.BlockCopy(t, 0, result, offset, take);
                offset += take;
            }
            return result;
        }
    }

    // ---------- account metadata (per local history folder) ----------
    internal sealed class AccountMeta
    {
        internal long Last, Count, Updated;
        internal string Note = "";
    }
    static string MetaPath(TrialHistory h) { return Path.Combine(h.Folder, "account-meta-v1.tsv"); }
    internal static Dictionary<string, AccountMeta> LoadMeta(TrialHistory h)
    {
        var map = new Dictionary<string, AccountMeta>(StringComparer.Ordinal);
        lock (MetaGate) {
            try {
                if (h == null || !File.Exists(MetaPath(h))) return map;
                foreach (string line in File.ReadAllLines(MetaPath(h), Utf8)) {
                    string[] p = line.Split('\t');
                    if (p.Length < 4) continue;
                    if (!TrialHistory.IsFingerprint(p[0])) continue;
                    var m = new AccountMeta();
                    long.TryParse(p[1], NumberStyles.None, CultureInfo.InvariantCulture, out m.Last);
                    long.TryParse(p[2], NumberStyles.None, CultureInfo.InvariantCulture, out m.Count);
                    long.TryParse(p[3], NumberStyles.None, CultureInfo.InvariantCulture, out m.Updated);
                    if (p.Length > 4 && p[4].Length > 0) {
                        try { m.Note = Utf8.GetString(Convert.FromBase64String(p[4])); } catch (Exception) { m.Note = ""; }
                    }
                    map[p[0]] = m;
                }
            } catch (Exception) { }
        }
        return map;
    }
    internal static void SaveMeta(TrialHistory h, Dictionary<string, AccountMeta> map)
    {
        if (h == null) return;
        lock (MetaGate) {
            var sb = new StringBuilder();
            foreach (var kv in map) {
                var m = kv.Value;
                if (m == null) continue;
                string note = m.Note ?? "";
                if (note.Length > 1024) note = note.Substring(0, 1024);
                sb.Append(kv.Key).Append('\t').Append(m.Last).Append('\t').Append(m.Count).Append('\t').Append(m.Updated).Append('\t')
                  .Append(note.Length == 0 ? "" : Convert.ToBase64String(Encoding.UTF8.GetBytes(note))).Append('\n');
            }
            Directory.CreateDirectory(h.Folder);
            string path = MetaPath(h);
            string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try {
                File.WriteAllText(tmp, sb.ToString(), Utf8);
                if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
            } finally { try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { } }
        }
    }
    internal static void TouchConnection(TrialHistory h, string pin)
    {
        if (h == null || !TrialHistory.IsFingerprint(pin)) return;
        var map = LoadMeta(h);
        AccountMeta m;
        if (!map.TryGetValue(pin, out m)) { m = new AccountMeta(); map[pin] = m; }
        long now = NowMs();
        m.Last = now; m.Count += 1; m.Updated = now;
        SaveMeta(h, map);
    }
    internal static void TouchUpdated(TrialHistory h, string pin)
    {
        if (h == null || !TrialHistory.IsFingerprint(pin)) return;
        var map = LoadMeta(h);
        AccountMeta m;
        if (!map.TryGetValue(pin, out m)) { m = new AccountMeta(); map[pin] = m; }
        m.Updated = NowMs();
        SaveMeta(h, map);
    }
    internal static void MigrateSynthetic(TrialHistory h, TrialStore store, bool numeric, string pin, string code)
    {
        if (h == null || !TrialHistory.IsFingerprint(pin)) return;
        string synth = SyntheticPin(code);
        if (String.Equals(pin, synth, StringComparison.OrdinalIgnoreCase)) return;
        bool hadSynth = false;
        try { hadSynth = h.Remove(synth); } catch (Exception) { }
        var map = LoadMeta(h);
        AccountMeta sm;
        if (map.TryGetValue(synth, out sm)) { if (!map.ContainsKey(pin)) map[pin] = sm; map.Remove(synth); }
        if (numeric) {
            try {
                string saved = store.Load(synth);
                if (!String.IsNullOrEmpty(saved)) {
                    string cur = null;
                    try { cur = store.Load(pin); } catch (Exception) { }
                    if (String.IsNullOrEmpty(cur)) store.SavePassword(pin, saved);
                }
                store.Forget(synth);
            } catch (Exception) { }
        }
        if (hadSynth || sm != null) SaveMeta(h, map);
    }
    static string LoadLocalPassword(TrialStore store, TrialHistoryEntry entry, bool numeric)
    {
        string key = numeric ? entry.Fingerprint : entry.DeviceCode;
        try { return store.Load(key) ?? ""; } catch (Exception) { return ""; }
    }
    static TrialHistoryEntry FindByCode(TrialHistory h, string code)
    {
        TrialHistoryEntry best = null;
        foreach (var e in h.Load()) {
            if (!String.Equals(e.DeviceCode, code, StringComparison.Ordinal)) continue;
            if (best == null) best = e;
            else if (IsSynthetic(best.Fingerprint, code) && !IsSynthetic(e.Fingerprint, code)) best = e;
        }
        return best;
    }

    internal void DeleteHistory(string code)
    {
        if (!LoggedIn) return;
        Request("DELETE", "/history?device_code=" + Uri.EscapeDataString(code), null, token);
    }
    internal static void RemoveMeta(TrialHistory h, string pin)
    {
        if (h == null || !TrialHistory.IsFingerprint(pin)) return;
        var map = LoadMeta(h);
        if (map.Remove(pin)) SaveMeta(h, map);
    }

    internal void SyncHistory()
    {
        lock (Gate) {
            if (!LoggedIn) throw new Exception("not_logged_in");
            if (history == null) throw new Exception("no_history");
            byte[] key = SyncKey(Username, password);
            var getResp = Request("GET", "/history", null, token);
            var remote = Items(getResp);
            var remoteByCode = new Dictionary<string, Dictionary<string, object>>(StringComparer.Ordinal);
            foreach (var r in remote) {
                string c = Str(r, "device_code");
                if (c.Length > 0) remoteByCode[c] = r;
            }
            var meta = LoadMeta(history);
            var localByCode = new Dictionary<string, TrialHistoryEntry>(StringComparer.Ordinal);
            foreach (var e in history.Load()) {
                if (String.IsNullOrEmpty(e.DeviceCode) || e.DeviceCode == localCode || !SyncedCode(e.DeviceCode)) continue;
                TrialHistoryEntry cur;
                if (!localByCode.TryGetValue(e.DeviceCode, out cur)) localByCode[e.DeviceCode] = e;
                else if (IsSynthetic(cur.Fingerprint, e.DeviceCode) && !IsSynthetic(e.Fingerprint, e.DeviceCode)) localByCode[e.DeviceCode] = e;
            }
            var push = new List<object>();
            long now = NowMs();
            foreach (var kv in localByCode) {
                string code = kv.Key;
                TrialHistoryEntry entry = kv.Value;
                AccountMeta m;
                meta.TryGetValue(entry.Fingerprint, out m);
                string lp = LoadLocalPassword(store, entry, numeric);
                var item = new Dictionary<string, object>();
                item["device_code"] = code;
                item["name"] = entry.DisplayName;
                item["last_connected"] = m == null ? 0 : m.Last;
                item["connect_count"] = m == null ? 0 : (m.Count > Int32.MaxValue ? Int32.MaxValue : (int)m.Count);
                item["updated_at"] = m == null ? 0 : m.Updated;
                item["note"] = m == null ? "" : (m.Note ?? "");
                item["secret_blob"] = lp.Length > 0 ? EncryptBlob(key, lp) : "";
                bool add = false;
                Dictionary<string, object> r;
                if (remoteByCode.TryGetValue(code, out r)) {
                    long ru = Long(r, "updated_at");
                    string rb = Str(r, "secret_blob");
                    if (m == null || m.Updated == 0) {
                        if (lp.Length > 0 && rb.Length == 0) {
                            string rn = Str(r, "name");
                            item["name"] = rn.Length > 0 ? rn : entry.DisplayName;
                            item["last_connected"] = Long(r, "last_connected");
                            item["connect_count"] = Int(r, "connect_count");
                            item["updated_at"] = ru;
                            item["note"] = Str(r, "note");
                            add = true;
                        }
                    } else if (m.Updated >= ru) add = true;
                } else {
                    if (m == null || m.Updated == 0) item["updated_at"] = now;
                    add = true;
                }
                if (add) push.Add(item);
            }
            List<Dictionary<string, object>> merged = remote;
            if (push.Count > 0) {
                var body = new Dictionary<string, object>();
                body["items"] = push;
                var putResp = Request("PUT", "/history", body, token);
                merged = Items(putResp);
            }
            foreach (var ro in merged) {
                string code = Str(ro, "device_code");
                if (code.Length == 0 || code == localCode || !SyncedCode(code)) continue;
                string name = Str(ro, "name");
                if (name.Trim().Length == 0 || !TrialHistory.IsDisplayName(name)) name = code;
                string rb = Str(ro, "secret_blob");
                string rp = rb.Length > 0 ? DecryptBlob(key, rb) : "";
                TrialHistoryEntry entry = FindByCode(history, code);
                if (entry == null) {
                    if (!TrialHistory.IsDisplayName(name)) name = code;
                    string pin = SyntheticPin(code);
                    if (!history.RecordSuccess(pin, code, name)) continue;
                    entry = new TrialHistoryEntry(pin, code, name);
                    localByCode[code] = entry;
                } else if (!String.Equals(name, entry.DisplayName, StringComparison.Ordinal)) {
                    try { history.Rename(entry.Fingerprint, name); } catch (Exception) { }
                }
                if (rp.Length > 0) {
                    string existing = LoadLocalPassword(store, entry, numeric);
                    if (existing.Length == 0) {
                        try { store.SavePassword(numeric ? entry.Fingerprint : entry.DeviceCode, rp); } catch (Exception) { }
                    }
                }
                var rm = new AccountMeta();
                rm.Last = Long(ro, "last_connected");
                rm.Count = Int(ro, "connect_count");
                rm.Updated = Long(ro, "updated_at");
                rm.Note = Str(ro, "note");
                meta[entry.Fingerprint] = rm;
            }
            SaveMeta(history, meta);
        }
    }
}
