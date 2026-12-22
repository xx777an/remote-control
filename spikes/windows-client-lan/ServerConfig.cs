using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Security;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

// Custom server profile loaded from ProgramData\yuankong\server.json.
// Empty profile == LAN-only tool: no directory/account/relay endpoints.
internal static class ServerConfig
{
    static readonly object Gate = new object();
    static Dictionary<string, object> cached = new Dictionary<string, object>();
    static string savedUrl = "", savedToken = "", savedTlsFp = "";

    internal static string DataRoot
    {
        get
        {
            string env = Environment.GetEnvironmentVariable("RTC_DATA_DIR");
            if (!String.IsNullOrEmpty(env)) return env;
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "yuankong");
        }
    }

    internal static string ProfilePath
    {
        get
        {
            string env = Environment.GetEnvironmentVariable("RTC_SERVER_CONFIG");
            if (!String.IsNullOrEmpty(env)) return env;
            return Path.Combine(DataRoot, "server.json");
        }
    }

    static string Field(string name)
    {
        object v;
        lock (Gate) { cached.TryGetValue(name, out v); }
        return v == null ? "" : Convert.ToString(v);
    }

    internal static void Load()
    {
        var next = new Dictionary<string, object>();
        string url = "", token = "", tlsFp = "";
        try
        {
            string raw = File.ReadAllText(ProfilePath, Encoding.UTF8);
            var js = new JavaScriptSerializer();
            var top = js.Deserialize<Dictionary<string, object>>(raw);
            if (top != null && top.ContainsKey("config") && top["config"] is Dictionary<string, object>)
                next = (Dictionary<string, object>)top["config"];
            if (top != null && top.ContainsKey("url")) url = Convert.ToString(top["url"]);
            if (top != null && top.ContainsKey("token")) token = Convert.ToString(top["token"]);
            if (top != null && top.ContainsKey("tls_fp")) tlsFp = Convert.ToString(top["tls_fp"]);
            if (!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("RTC_SERVER_URL")))
            {
                next = new Dictionary<string, object>(next);
                next["directory"] = Environment.GetEnvironmentVariable("RTC_DIRECTORY_URL") ?? "";
                next["account"] = Environment.GetEnvironmentVariable("RTC_ACCOUNT_URL") ?? "";
                next["relay"] = new object[] { Environment.GetEnvironmentVariable("RTC_RELAY_ENDPOINTS") ?? "" };
                next["update_windows"] = Environment.GetEnvironmentVariable("RTC_UPDATE_URL") ?? "";
            }
        }
        catch (Exception) { next = new Dictionary<string, object>(); }
        lock (Gate) { cached = next; savedUrl = url; savedToken = token; savedTlsFp = (tlsFp ?? "").Trim().ToLowerInvariant(); }
    }

    internal static string SavedUrl { get { lock (Gate) { return savedUrl; } } }
    internal static string SavedToken { get { lock (Gate) { return savedToken; } } }
    internal static string TlsFingerprint { get { lock (Gate) { return savedTlsFp; } } }

    internal static string BaseUrl { get { return Field("base_url"); } }
    internal static string ServerName { get { return Field("name"); } }
    internal static string DirectoryUrl { get { return Field("directory").TrimEnd('/'); } }
    internal static string DirectoryToken { get { return Field("directory_token"); } }
    internal static string AccountUrl { get { return Field("account").TrimEnd('/'); } }
    internal static string UpdateBase
    {
        get
        {
            string u = Field("update_windows").TrimEnd('/');
            if (u.Length == 0) return "";
            return u + "/";
        }
    }

    internal static string RelayHost
    {
        get
        {
            object v;
            lock (Gate) { cached.TryGetValue("relay", out v); }
            var arr = v as System.Collections.IEnumerable;
            if (arr != null && !(v is string))
            {
                foreach (object item in arr)
                {
                    string text = Convert.ToString(item);
                    if (!String.IsNullOrEmpty(text))
                    {
                        int idx = text.LastIndexOf(':');
                        if (idx > 0 && idx < text.Length - 1) return text.Substring(0, idx).Trim('[', ']');
                        return text;
                    }
                }
            }
            return "";
        }
    }

    internal static int RelayPort
    {
        get
        {
            object v;
            lock (Gate) { cached.TryGetValue("relay", out v); }
            var arr = v as System.Collections.IEnumerable;
            if (arr != null && !(v is string))
            {
                foreach (object item in arr)
                {
                    string text = Convert.ToString(item);
                    if (String.IsNullOrEmpty(text)) continue;
                    int idx = text.LastIndexOf(':');
                    int port;
                    if (idx > 0 && idx < text.Length - 1 && Int32.TryParse(text.Substring(idx + 1), out port)) return port;
                    return 9450;
                }
            }
            return 0;
        }
    }

    internal static string GatewayFingerprint { get { return Field("gateway_fp").ToLowerInvariant(); } }
    internal static bool Configured { get { return !String.IsNullOrEmpty(DirectoryUrl) || !String.IsNullOrEmpty(BaseUrl); } }

    internal static string StatusText()
    {
        if (!Configured) return "未配置服务器：当前为局域网模式";
        string name = ServerName;
        return "已配置服务器：" + (String.IsNullOrEmpty(name) ? BaseUrl : name + "（" + BaseUrl + "）");
    }

    internal static bool Apply(string url, string token)
    {
        string fp = "";
        if (!String.IsNullOrEmpty(url) && url.Trim().StartsWith("yk1."))
        {
            try
            {
                string[] parts = url.Trim().Split('.');
                if (parts.Length == 4) fp = parts[3].Trim().ToLowerInvariant();
            }
            catch (Exception) { }
        }
        return RunHelper(url, token, false, out lastMessage);
    }

    static bool CertificateMatches(X509Certificate cert)
    {
        string expected;
        lock (Gate) { expected = savedTlsFp; }
        if (String.IsNullOrEmpty(expected) || cert == null) return false;
        try
        {
            using (var sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(cert.GetRawCertData());
                var sb = new StringBuilder(64);
                foreach (byte b in hash) sb.Append(b.ToString("x2"));
                return String.Equals(sb.ToString(), expected, StringComparison.OrdinalIgnoreCase);
            }
        }
        catch (Exception) { return false; }
    }

    internal static void PinRequest(HttpWebRequest req)
    {
        if (req == null || req.RequestUri == null || req.RequestUri.Scheme != "https") return;
        if (String.IsNullOrEmpty(TlsFingerprint)) return;
        req.ServerCertificateValidationCallback = delegate(object sender, X509Certificate cert,
            X509Chain chain, SslPolicyErrors errors) { return CertificateMatches(cert); };
    }

    internal static bool Clear()
    {
        return RunHelper("", "", true, out lastMessage);
    }

    static string lastMessage = "";
    internal static string LastMessage { get { return lastMessage; } }
    internal static string LastError { get { return lastError; } }
    static string lastError = "";

    static bool RunHelper(string url, string token, bool clear, out string message)
    {
        message = "";
        lastError = "";
        try
        {
            string app = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            string python = Path.Combine(app, @"runtime\python.exe");
            string helper = Path.Combine(app, "rtc_apply_server.py");
            if (!File.Exists(python) || !File.Exists(helper))
                throw new IOException("缺少服务器配置组件");
            var psi = new ProcessStartInfo(python)
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
                RedirectStandardError = true, WorkingDirectory = app,
                StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
            };
            psi.Arguments = "-B \"" + helper + "\" " + (clear ? "--clear" : "--url \"" + url.Replace("\"", "") + "\"");
            if (!clear && !String.IsNullOrEmpty(token)) psi.EnvironmentVariables["RTC_SERVER_TOKEN"] = token;
            using (var p = Process.Start(psi))
            {
                string stdout = p.StandardOutput.ReadToEnd();
                string stderr = p.StandardError.ReadToEnd();
                if (!p.WaitForExit(30000)) { try { p.Kill(); } catch (Exception) { } throw new TimeoutException("连接服务器超时"); }
                if (p.ExitCode != 0)
                {
                    string err = JsonField(stdout, "error");
                    if (String.IsNullOrEmpty(err)) err = String.IsNullOrEmpty(stderr) ? "服务器配置失败" : stderr.Trim();
                    throw new InvalidOperationException(err);
                }
            }
            Load();
            message = StatusText();
            return true;
        }
        catch (Exception ex)
        {
            lastError = ex.Message;
            message = ex.Message;
            return false;
        }
    }

    static string JsonField(string json, string name)
    {
        var m = Regex.Match(json ?? "", "\"" + Regex.Escape(name) + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
        if (!m.Success) return "";
        try { return Regex.Unescape(m.Groups[1].Value); } catch (Exception) { return m.Groups[1].Value; }
    }
}
