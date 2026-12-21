using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;

// The controlled side is useless if Windows' own firewall is not opened for it.
// Windows asks once per binary path; when nobody answers it writes a *block*
// rule that beats every later allow rule, and the machine silently stops being
// controllable. So the client opens its own door: it checks the rules for the
// three binaries that accept connections, and, when they are missing, restarts
// itself elevated once (single UAC prompt) to install them and to clear any
// stale block rules for its own folder.
internal static class TrialFirewall
{
    internal const string SetupFlag = "--firewall-setup";

    static readonly string[] Relative = { "RemoteClientLanTrial.exe", @"runtime\python.exe", @"rtc-lan-auth9.exe" };

    static IEnumerable<string> Programs(string root)
    {
        foreach (var rel in Relative)
        {
            var path = Path.Combine(root, rel);
            if (File.Exists(path)) yield return path;
        }
    }

    internal static string Tag(string root)
    {
        using (var sha = SHA256.Create())
        {
            var bytes = sha.ComputeHash(Encoding.UTF8.GetBytes(Path.GetFullPath(root).TrimEnd('\\').ToLowerInvariant()));
            var text = new StringBuilder("HermesRemoteClient-");
            for (int i = 0; i < 6; i++) text.Append(bytes[i].ToString("X2"));
            return text.ToString();
        }
    }

    static string RuleName(string tag, string program, string protocol)
    {
        return tag + "-" + Path.GetFileNameWithoutExtension(program) + "-" + protocol;
    }

    static int Netsh(string arguments)
    {
        var info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "netsh.exe"), arguments)
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        using (var process = Process.Start(info))
        {
            process.StandardOutput.ReadToEnd();
            process.StandardError.ReadToEnd();
            process.WaitForExit();
            return process.ExitCode;
        }
    }

    internal static bool Ready(string root)
    {
        var tag = Tag(root);
        bool any = false;
        foreach (var program in Programs(root))
            foreach (var protocol in new[] { "TCP", "UDP" })
            {
                any = true;
                if (Netsh("advfirewall firewall show rule name=\"" + RuleName(tag, program, protocol) + "\"") != 0) return false;
            }
        return any;
    }

    // Elevates this same executable once; returns whether the rules are in place.
    internal static bool Ensure(string root, bool quiet)
    {
        if (Ready(root)) return true;
        try
        {
            var info = new ProcessStartInfo(System.Windows.Forms.Application.ExecutablePath, SetupFlag)
            {
                UseShellExecute = true, Verb = "runas", WindowStyle = ProcessWindowStyle.Hidden,
                WorkingDirectory = root
            };
            using (var process = Process.Start(info))
            {
                if (process == null) return false;
                if (!process.WaitForExit(180000)) return false;
            }
        }
        catch (Exception)
        {
            // UAC declined or elevation unavailable: stay usable, just not controllable.
            if (!quiet) Inform("本机暂时不能被控制。\n\n放行防火墙需要一次管理员授权（会弹出“是否允许此应用对你的设备进行更改”，点“是”）。\n下次启动时会再问一次。");
            return false;
        }
        bool ready = Ready(root);
        if (!ready && !quiet) Inform("防火墙放行失败，本机可能无法被连接。请检查是否有安全软件阻止了防火墙规则。");
        return ready;
    }

    static void Inform(string message)
    {
        try { System.Windows.Forms.MessageBox.Show(message, "安全局域网试用"); } catch (Exception) { }
    }

    // Elevated entry point: install the rules and drop Windows' stale block rules.
    internal static int Install(string root)
    {
        root = Path.GetFullPath(root).TrimEnd('\\');
        var tag = Tag(root);
        int added = 0;
        foreach (var program in Programs(root))
            foreach (var protocol in new[] { "TCP", "UDP" })
            {
                var name = RuleName(tag, program, protocol);
                Netsh("advfirewall firewall delete rule name=\"" + name + "\"");
                if (Netsh("advfirewall firewall add rule name=\"" + name + "\" dir=in action=allow program=\"" + program +
                          "\" protocol=" + protocol + " enable=yes profile=any") == 0) added++;
            }
        int removed = PurgeBlocks(root);
        try
        {
            File.WriteAllText(Path.Combine(root, "firewall.ok"), tag + " rules=" + added + " blocks_removed=" + removed);
        }
        catch (Exception) { }
        return Ready(root) ? 0 : 1;
    }

    // Block rules win over allow rules, so a single stale one keeps the machine
    // unreachable no matter how many allow rules exist.
    static int PurgeBlocks(string root)
    {
        var escaped = root.Replace("'", "''");
        var command = "Get-NetFirewallRule -Action Block -Enabled True -ErrorAction SilentlyContinue | ForEach-Object { " +
                      "$a = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue; " +
                      "if ($a -and $a.Program -and $a.Program.StartsWith('" + escaped + "', [StringComparison]::OrdinalIgnoreCase)) { " +
                      "$_ | Remove-NetFirewallRule -ErrorAction SilentlyContinue; $script:n++ } }; " +
                      "[int]$script:n";
        var info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
            "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command \"" + command.Replace("\"", "\\\"") + "\"")
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        try
        {
            using (var process = Process.Start(info))
            {
                string text = process.StandardOutput.ReadToEnd().Trim();
                process.StandardError.ReadToEnd();
                process.WaitForExit(60000);
                int count;
                return int.TryParse(text, out count) ? count : 0;
            }
        }
        catch (Exception) { return 0; }
    }
}
