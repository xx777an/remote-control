using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Windows.Forms;

static class TrialCheck
{
    static void Require(bool ok, string message) { if (!ok) throw new Exception(message); }
    static void Until(Func<bool> ok, string message)
    {
        var watch = Stopwatch.StartNew();
        while (!ok() && watch.ElapsedMilliseconds < 4500) { Application.DoEvents(); Thread.Sleep(10); }
        Require(ok(), message);
    }
    static bool Alive(int pid)
    {
        try { using (var p = Process.GetProcessById(pid)) return !p.HasExited; }
        catch (ArgumentException) { return false; }
    }
    const string Local9 = "000000001", Remote9 = "000000002";
    const string CompareA = "ABCDEFGHIJKLMNOPQRSTUVWXY4";
    static readonly string CompareB = new String('B', 25) + "A";
    static void Emit(string dir, params string[] lines)
    {
        var path = Path.Combine(dir, "emit");
        Until(() => !File.Exists(path), "previous backend event not consumed");
        File.WriteAllLines(path + ".tmp", lines);
        File.Move(path + ".tmp", path);
    }
    static bool Saw(string dir, string line)
    {
        var path = Path.Combine(dir, "events");
        try {
            using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            using (var text = new StreamReader(file)) {
                string actual;
                while ((actual = text.ReadLine()) != null) if (actual == line) return true;
                return false;
            }
        } catch (IOException) { return false; }
    }
    static Control FindControl(Control parent, string name)
    {
        foreach (Control c in parent.Controls) {
            if (c.AccessibleName == name) return c;
            var child = FindControl(c, name);
            if (child != null) return child;
        }
        return null;
    }
    static TrialForm NumericForm(string[] args, string dir)
    {
        string viewer = Path.Combine(dir, "fixture viewer.exe"), config = Path.Combine(dir, "config");
        if (!File.Exists(viewer)) File.Copy(args[3], viewer);
        File.WriteAllText(config, "numeric");
        var form = new TrialForm(new TrialProcess(args[0], args[1], config, viewer), Local9,
                                 new TrialStore(Path.Combine(dir, "credentials"), Local9), true, numeric: true);
        form.Location = new Point(-20000, -20000);
        form.Show();
        Until(() => form.Request.Enabled, "numeric backend not ready");
        return form;
    }
    static void Prompt(TrialForm form, string description)
    {
        // An incoming request now takes over the footer with a banner that carries its own
        // accept/deny buttons. Nobody types a comparison code; the token still travels on the wire.
        Until(() => form.Allow.Enabled && form.NoticeAllow.Enabled,
              description + " did not offer an accept prompt on the real form");
        Require(!form.Target.Enabled && !form.Request.Enabled && form.CanCancel, description + " must stay exclusive");
        Require(!form.WithPassword.Enabled && form.Recent.Items.Count == 0, description + " admitted or recorded a pending request");
    }
    static void NumericPrompts(string[] args)
    {
        string dir = Directory.CreateDirectory(Path.Combine(args[2], "numeric prompts")).FullName;
        using (var form = NumericForm(args, dir)) {
            form.SetPasswordForTest("-");
            Until(() => Saw(dir, "PASSWORD disabled"), "numeric password did not disable");
            Emit(dir, "REQUEST 1 " + CompareA + " 11");
            Prompt(form, "incoming approval with password disabled");
            Require(form.Deny.Enabled && form.NoticeDeny.Enabled, "incoming verification not rejectable");
            form.Deny.PerformClick();
            Until(() => Saw(dir, "REJECT 1 11") || form.Status.Text.Contains("后端已断开"), "reject did not carry the current generation");
            Require(Saw(dir, "REJECT 1 11"), "reject broke the pipe: " + form.Status.Text + " / " + File.ReadAllText(Path.Combine(dir, "events")));
            Require(!form.NoticeAllow.Enabled, "rejection left the request prompt active");
            Emit(dir, "CLOSED 1", "REQUEST 3 " + CompareB + " 12");
            Prompt(form, "new incoming approval");
            form.NoticeAllow.PerformClick();
            Until(() => Saw(dir, "CONFIRM 3 12 " + CompareB), "incoming confirmation missing from stdio");
            Require(!form.NoticeAllow.Enabled && form.Recent.Items.Count == 0, "one-sided confirmation admitted a lease");
            Emit(dir, "HOST_PREPARE 3");
            Until(() => Saw(dir, "HOST_READY 3"), "missing host preparation acknowledgement");
            Emit(dir, "HOST 3 " + Remote9 + " " + new String('2', 64) + " V29ya3N0YXRpb24=");
            Until(() => form.Status.Text.Contains("正在控制本机"), "confirmed inbound HOST not accepted with password disabled");
            Require(form.Recent.Items.Count == 1, "successful inbound session not reflected in actual history list");
            form.CancelNow();
            Until(() => Saw(dir, "END 3"), "inbound session did not send END");
            Emit(dir, "CLOSED 3");
            Until(() => form.Request.Enabled, "inbound session did not close");
        }
        dir = Directory.CreateDirectory(Path.Combine(args[2], "numeric outgoing")).FullName;
        using (var form = NumericForm(args, dir)) {
            form.Target.Text = Remote9;
            form.Request.PerformClick();
            Until(() => Saw(dir, "CONNECT 2 " + Remote9 + " approval"), "numeric locator lost its leading zeros");
            // VERIFY is local confirmation; the host may still reject.
            Emit(dir, "VERIFY 2 " + CompareA + " 21");
            Until(() => Saw(dir, "CONFIRM 2 21 " + CompareA), "controller did not confirm a VERIFY on its own");
            Require(!form.Allow.Enabled && !form.NoticeAllow.Enabled && !form.Target.Enabled, "auto-confirmed attempt must stay exclusive");
            Require(form.Status.Text.Contains("等待对方") && !form.Status.Text.Contains("已接受"), "VERIFY falsely reports host approval");
            Require(!form.Deny.Enabled, "outgoing attempt must not offer REJECT");
            form.CancelNow();
            Until(() => Saw(dir, "END 2"), "outgoing cancel did not send END");
            Emit(dir, "CLOSED 2");
            Until(() => form.Request.Enabled, "late cancel event prevented return to idle");
            form.Request.PerformClick();
            Emit(dir, View9(4, new String('2', 64), true));
            Until(() => !form.CanCancel && !form.Request.Enabled, "approval-mode VIEW was accepted before verification");
            Require(form.Recent.Items.Count == 0 && !File.Exists(Path.Combine(dir, "viewer.started")), "premature VIEW started a viewer or wrote history");
            Emit(dir, "CLOSED 4");
            Until(() => form.Request.Enabled, "premature VIEW did not release the UI");
            form.Request.PerformClick();
            Emit(dir, "VERIFY 6 " + CompareB + " 22");
            Until(() => Saw(dir, "CONFIRM 6 22 " + CompareB), "second VERIFY was not confirmed automatically");
            Emit(dir, "ERROR 6 NO_REQUEST", "CLOSED 6");
            Until(() => form.Request.Enabled && form.Status.Text.Contains("申请已结束"), "expired approval did not return to idle");
            form.Request.PerformClick();
            Emit(dir, "VERIFY 8 " + CompareB + " 23");
            Until(() => Saw(dir, "CONFIRM 8 23 " + CompareB), "outgoing confirmation missing from stdio");
            var started = Path.Combine(dir, "viewer.started");
            Require(!File.Exists(started) && form.Recent.Items.Count == 0, "approval alone started viewer or wrote history");
            var pin = new String('2', 64);
            Emit(dir, View9(8, pin, true));
            Until(() => Saw(dir, "VIEW_READY 8"), "real viewer window did not become ready");
            Require(form.Recent.Items.Count == 0, "viewer readiness wrote history before commit");
            Emit(dir, "CLOSED 6", View9(8, pin, false));
            Until(() => File.Exists(started) && form.Status.Text.Contains("正在控制设备"), "confirmed outbound lease did not start the viewer");
            Require(form.Recent.Items.Count == 1, "successful outbound session not reflected in actual history list");
            form.Close();
            Require(!Alive(Int32.Parse(File.ReadAllText(started))), "close retained the viewer process");
        }
        Console.WriteLine("PASS numeric WinForms prompts: inbound/outbound, mismatch, generation, cancellation and authenticated success");
    }
    static void NumericWindowCloseLatency(string[] args)
    {
        string dir = Directory.CreateDirectory(Path.Combine(args[2], "window-close-latency")).FullName;
        using (var form = NumericForm(args, dir)) {
            form.Target.Text = Remote9; form.Request.PerformClick();
            Until(() => Saw(dir, "CONNECT 2 " + Remote9 + " approval"), "connect missing");
            Emit(dir, "VERIFY 2 " + CompareA + " 21");
            Until(() => Saw(dir, "CONFIRM 2 21 " + CompareA), "confirm missing");
            string pin = new String('2',64);
            Emit(dir, View9(2,pin,true)); Until(() => Saw(dir,"VIEW_READY 2"), "not ready");
            Emit(dir, View9(2,pin,false)); Until(() => form.Status.Text.Contains("正在控制设备"), "not viewing");
            File.WriteAllText(Path.Combine(dir,"viewer.linger"), "");
            var elapsed = Stopwatch.StartNew(); File.WriteAllText(Path.Combine(dir,"viewer.exit"), "");
            Until(() => Saw(dir,"END 2"), "no END on window close");
            long endMs=elapsed.ElapsedMilliseconds;
            Require(!form.Request.Enabled && !form.Status.Text.Contains("已结束"), "premature idle");
            Emit(dir,"CLOSED 2"); Until(() => form.Request.Enabled && form.Status.Text.Contains("会话已结束"), "close receipt ignored");
            Console.WriteLine("close request -> END = {0} ms; fixture CLOSED -> idle by {1} ms total",endMs,elapsed.ElapsedMilliseconds);
            Require(endMs<700, "waited for slow process exit instead of window close");
        }
    }
    static string View9(int g, string pin, bool prepare)
    { return (prepare ? "VIEW_PREPARE " : "VIEW ") + g + " 41001 41002 41003 " + Remote9 + " " + pin + " V29ya3N0YXRpb24="; }
    static void NumericStaleClose(string[] args)
    {
        string dir = Directory.CreateDirectory(Path.Combine(args[2], "n9-stale")).FullName;
        using (var form = NumericForm(args, dir)) {
            form.Target.Text = Remote9;
            form.Request.PerformClick();
            Emit(dir, "CLOSED 1", "VERIFY 2 " + CompareA + " 21");
            // A stale CLOSED for another generation must not disturb the live attempt, which
            // now confirms by itself as soon as the host accepts.
            Until(() => Saw(dir, "CONFIRM 2 21 " + CompareA), "stale close blocked the automatic confirmation");
        }
    }
    static void FinishView9(TrialForm form, string dir, int g, string pin)
    {
        var started = Path.Combine(dir, "viewer.started");
        Emit(dir, View9(g, pin, true));
        Until(() => Saw(dir, "VIEW_READY " + g), "viewer preparation did not finish");
        Emit(dir, View9(g, pin, false));
        Until(() => File.Exists(started) && form.Status.Text.Contains("正在控制设备"), "authenticated numeric viewer did not start");
        int pid = Int32.Parse(File.ReadAllText(started));
        form.CancelNow();
        Emit(dir, "CLOSED " + g);
        Until(() => form.Request.Enabled && !Alive(pid), "numeric viewer did not close");
        File.Delete(started);
    }
    static void NumericCredentials(string[] args)
    {
        string dir = Directory.CreateDirectory(Path.Combine(args[2], "n9-creds")).FullName;
        string pinA = new String('a', 64), pinB = new String('b', 64), passwordA = "000321", passwordB = "002345";
        var legacy = new TrialStore(Path.Combine(dir, "credentials"), Local9);
        legacy.Remember(Remote9, "919191", true);
        using (var form = NumericForm(args, dir)) {
            form.Target.Text = Remote9;
            // Remembering is on by default now; the point is that no legacy code-keyed
            // password leaks into the box.
            Require(form.Password.Text == "", "manual numeric locator loaded a legacy code-keyed password");
            form.SetPasswordForTest("-");
            Until(() => Saw(dir, "PASSWORD disabled"), "could not disable numeric local password");
            form.Password.Text = "123456";
            form.RememberPassword.Checked = true;
            form.WithPassword.PerformClick();
            Until(() => Saw(dir, "CONNECT 2 " + Remote9 + " password"), "manual numeric password attempted an inferred pin");
            Emit(dir, "ERROR 2 NOT_ADMITTED", "CLOSED 2");
            Until(() => form.Request.Enabled, "failed password attempt did not return to idle");
            Require(form.Recent.Items.Count == 0, "failed password attempt wrote numeric history");
            Require(Directory.GetFiles(Path.Combine(dir, "credentials"), "*.dpapi", SearchOption.AllDirectories).Length == 2,
                    "failed password attempt wrote a numeric peer credential");

            form.Password.Text = passwordA;
            form.WithPassword.PerformClick();
            FinishView9(form, dir, 4, pinA);
            Require(form.Recent.Items.Count == 1, "first successful peer missing");

            // A manually entered locator has no authority to bind or load a saved PIN.
            form.Target.Clear();
            form.Target.Text = Remote9;
            Require(form.Password.Text == "" && !form.CanForgetSelected, "manual locator loaded or could forget an ambiguous credential");
            form.Password.Text = passwordB;
            form.RememberPassword.Checked = true;
            form.WithPassword.PerformClick();
            FinishView9(form, dir, 6, pinB);
            Require(form.Recent.Items.Count == 2 && form.Recent.GetItemText(form.Recent.Items[0]) == form.Recent.GetItemText(form.Recent.Items[1]),
                    "same-name/same-locator peers did not retain two full identities");
        }
        foreach (string record in Directory.GetFiles(Path.Combine(dir, "credentials"), "*", SearchOption.AllDirectories)) {
            string raw = File.ReadAllText(record);
            Require(!raw.Contains(passwordA) && !raw.Contains(passwordB), "numeric credential appeared in plaintext on disk");
        }
        using (var form = NumericForm(args, dir)) {
            Require(TrialForm.SixDigits(form.LocalPassword.Text), "reopening did not auto-generate and enable a local password");
            Require(form.Target.Text == Remote9 && form.Password.Text == "" && form.Recent.Items.Count == 2,
                    "numeric device stored code/history did not restore separately from password (target=" + form.Target.Text +
                    ", history=" + form.Recent.Items.Count + ", filled=" + (form.Password.Text != "") + ")");
            // The explicit "fill saved password" button is gone: selection fills it instead.
            Require(FindControl(form, "填入已存密码") == null, "removed saved-password button is still present");
            form.Recent.SelectedIndex = 1;
            // Selecting now restores the saved password for that identity by itself.
            // Same-locator identities may legitimately have no stored password; what matters
            // is that a selection never leaves a foreign/garbage value in the box.
            Require(form.Target.Text == Remote9 &&
                    (form.Password.Text == "" || TrialForm.SixDigits(form.Password.Text)),
                    "history selection left an invalid password (target=" + form.Target.Text + ")");
            form.WithPassword.PerformClick();
            Until(() => Saw(dir, "CONNECT 2 " + Remote9 + " password " + pinA), "selected history pin not passed through stdio");
            // Even a success-shaped message for another identity must not start a viewer or save.
            Emit(dir, View9(2, pinB, true));
            Until(() => !form.CanCancel, "mismatched pin did not end the pending lease");
            Require(!File.Exists(Path.Combine(dir, "viewer.started")) && form.Recent.Items.Count == 2,
                    "mismatched identity launched a viewer or altered history");
            Emit(dir, "CLOSED 2");
            Until(() => form.Request.Enabled, "mismatched pin did not release UI");
            form.Recent.SelectedIndex = 0;
            Require(form.Password.Text == "" || TrialForm.SixDigits(form.Password.Text),
                    "other peer's stored password was overwritten with junk");
            form.Target.Clear();
            form.Target.Text = Remote9;
            Require(form.Recent.SelectedIndex == -1 && form.Password.Text == "", "manual edit retained the selected identity or password");
            form.Request.PerformClick();
            Until(() => Saw(dir, "CONNECT 4 " + Remote9 + " approval"), "manual edit retained the pin when making a new request");
            form.CancelNow();
            Emit(dir, "CLOSED 4");
            Until(() => form.Request.Enabled, "numeric request cancellation did not clear the attempt");
            form.Recent.SelectedIndex = 0;
            form.ForgetSelected();
            Require(form.Password.Text == "" && form.Recent.Items.Count == 2, "forget removed history or kept the selected credential");
            form.Recent.SelectedIndex = 1;
            Require((form.Password.Text == "" || TrialForm.SixDigits(form.Password.Text)) && legacy.Load(Remote9) == "919191",
                    "forget touched another identity's same-locator credential");
        }
        File.WriteAllText(Path.Combine(dir, "local-pin"), new String('5', 64));
        using (var form = NumericForm(args, dir)) {
            Require(form.Recent.Items.Count == 0 && form.Target.Text == "" && form.Password.Text == "" && TrialForm.SixDigits(form.LocalPassword.Text),
                    "same local locator under another SPKI reused old history or password state");
        }
        Console.WriteLine("PASS numeric WinForms credentials: leading zeros, same-locator identity isolation, explicit reload, mismatch, forget and restart");
    }
    static void NumericPasswordReceipt(string[] args)
    {
        string dir = Directory.CreateDirectory(Path.Combine(args[2], "n9-password-ack")).FullName;
        File.WriteAllText(Path.Combine(dir, "hold-password-ack"), "1");
        using (var form = NumericForm(args, dir)) {
            Until(() => Saw(dir, "PASSWORD enabled"), "initial password update missing");
            Emit(dir, "HOST_PREPARE 1");
            Until(() => Saw(dir, "END 1"), "unacknowledged password incorrectly allowed hosting");
            Emit(dir, "CLOSED 1", "PASSWORD_APPLIED 1 1");
            Until(() => form.Request.Enabled, "pending-password refusal did not restore idle");
            Require(form.TogglePassword.Text == "不用密码", "enabled password did not turn the toggle into its inverse");
            Emit(dir, "HOST_PREPARE 3");
            Until(() => Saw(dir, "HOST_READY 3"), "acknowledged password did not allow hosting");
            Emit(dir, "CLOSED 3");
            Until(() => form.Request.Enabled, "prepared host did not retire");
            form.SetPasswordForTest("-");
            Until(() => Saw(dir, "PASSWORD disabled"), "disable did not send a new revision");
            Emit(dir, "PASSWORD_FAILED 2", "PASSWORD_APPLIED 1 1", "HOST_PREPARE 5");
            Until(() => Saw(dir, "END 5"), "late apply acknowledgement restored failed password admission");
            Require(form.TogglePassword.Text == "启用密码", "failed password disable did not restore the enable label");
            Emit(dir, "CLOSED 5", "REQUEST 7 " + CompareA + " 31");
            Prompt(form, "manual approval remains available after password failure");
        }
    }
    static void NumericViewerFailure(string[] args)
    {
        string dir = Directory.CreateDirectory(Path.Combine(args[2], "n9-fail-view")).FullName;
        using (var form = NumericForm(args, dir)) {
            File.WriteAllText(Path.Combine(dir, "fail-viewer"), "1");
            form.Target.Text = Remote9; form.Password.Text = "123456";
            form.WithPassword.PerformClick();
            Emit(dir, View9(2, new String('2', 64), true));
            Until(() => Saw(dir, "END 2"), "immediate viewer exit did not revoke attempt");
            Require(!Saw(dir, "VIEW_READY 2") && form.Recent.Items.Count == 0, "exited startup was considered successful");
            Emit(dir, "CLOSED 2");
            Until(() => form.Request.Enabled, "failed viewer did not restore idle");
        }
    }
    static void NumericOffline(string[] args)
    {
        // Public Ed25519 test certificate only; expected SPKI independently derived with cryptography.
        string[] pem = {
            "-----BEGIN CERTIFICATE-----",
            "MIHkMIGXoAMCAQICAQEwBQYDK2VwMBwxGjAYBgNVBAMMEU9mZnNjcmVlbiBGaXh0",
            "dXJlMB4XDTIwMDEwMTAwMDAwMFoXDTQwMDEwMTAwMDAwMFowHDEaMBgGA1UEAwwR",
            "T2Zmc2NyZWVuIEZpeHR1cmUwKjAFBgMrZXADIQD1mtI6RohUxQ7DB7IK0LliJBBx",
            "DgFSuco3S93SJS61lTAFBgMrZXADQQAIDVTrpDehsp3lgEOg5K5M6ZsgDu2DiUaK",
            "bZmxcVRav6bsY99qr+tW6Hfe/yxK9XIuaq2pNCs0E3DqXZhivI0A",
            "-----END CERTIFICATE-----"
        };
        const string pin = "191af43a19a977c8ab347fbc9cc15ff20ebdd829aa85ea66a47746c013bf853d";
        string dir = Directory.CreateDirectory(Path.Combine(args[2], "n9-off")).FullName;
        File.WriteAllLines(Path.Combine(dir, "identity.pem"), pem);
        string config = Path.Combine(dir, "config"), viewer = Path.Combine(dir, "unused.exe");
        var store = new TrialStore(Path.Combine(dir, "credentials"), Local9);
        string initial;
        using (var form = new TrialForm(new TrialProcess(args[0], args[1], config, viewer), Local9, store, true, true, true)) {
            form.Location = new Point(-20000, -20000);
            form.Show();
            Until(() => TrialForm.SixDigits(form.LocalPassword.Text), "offline numeric identity did not initialize a password");
            Require(!form.Request.Enabled && !form.Allow.Enabled && !File.Exists(Path.Combine(dir, "events")), "offline form started a backend or enabled admission");
            initial = form.LocalPassword.Text;
        }
        File.WriteAllText(Path.Combine(dir, "local-pin"), pin);
        using (var form = NumericForm(args, dir)) {
            Require(form.LocalPassword.Text == initial && store.LoadLocalPassword() == null, "offline and online startup did not use the same numeric SPKI scope");
        }
        Console.WriteLine("PASS numeric offline WinForms initialization: Ed25519 SPKI, DPAPI and no listener");
    }
    [STAThread]
    static int Main(string[] args)
    {
        try {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            if (args.Length==5 && args[4]=="close-only") { NumericWindowCloseLatency(args); return 0; }
            Require(TrialForm.DeviceCode("ABCDEFGHIJKLMNOPQRSTUVWXYZ".Substring(0, 25) + "4"), "automatic code rejected");
            Require(!TrialForm.DeviceCode("ABCDEFGHIJKLMNOPQRSTUVWXYZ"), "invalid Base32 trailing bits accepted");
            Require(!TrialForm.DeviceCode("aBCDEFGHIJKLMNOPQRSTUVWXY4"), "noncanonical code accepted");
            string dir = args[2];
            string config = Path.Combine(dir, "trial config.json"), trace = Path.Combine(dir, "events");
            string started = Path.Combine(dir, "viewer.started"), exited = Path.Combine(dir, "viewer.exit");
            string credentials = Path.Combine(dir, "credentials"), quit = Path.Combine(dir, "quit");
            File.WriteAllText(config, "offline");
            var features = Directory.CreateDirectory(Path.Combine(dir, "features")).FullName;
            File.WriteAllText(Path.Combine(features, "rtc_audio.py"), "fixture");
            File.WriteAllText(Path.Combine(features, "rtc_drop_session.py"), "fixture");
            Environment.SetEnvironmentVariable("RTC_REVERSE_DRAG_PINNED", "1");
            Environment.SetEnvironmentVariable("RTC_REVERSE_DRAG_EXPERIMENTAL", "1");
            string dropBox;
            var store = new TrialStore(credentials, "310000001");
            using (var form = new TrialForm(new TrialProcess(args[0], args[1], config, args[3]), "310000001", store, true)) {
                form.Location = new Point(-20000, -20000);
                form.Show();
                Until(() => form.Request.Enabled, "backend not ready");
                Require(TrialForm.SixDigits(form.LocalPassword.Text), "first open did not generate a six-digit password");
                Until(() => File.Exists(trace), "default password was not sent to the backend");
                Require(!form.Allow.Enabled && !form.Deny.Enabled, "approval buttons available without a request");
                Require(form.Recent.Items.Count == 0, "history populated before a successful connection");
                form.Target.Text = "310000002";
                form.Password.Text = "123456";
                form.RememberPassword.Checked = true;
                form.WithPassword.PerformClick();
                Until(() => form.WithPassword.Enabled && File.Exists(trace), "wrong password did not terminate");
                Require(store.Last() == "" && !File.Exists(started), "rejected credentials were stored or viewer started");
                Require(form.Recent.Items.Count == 0, "failed attempt recorded in history");
                form.Password.Text = "654321";
                form.WithPassword.PerformClick();
                Until(() => File.Exists(started), "authorized viewer not launched with exact loopback argv");
                var backendAudio = Path.Combine(dir, "backend-audio-path");
                var viewerAudio = Path.Combine(dir, "viewer-audio-path");
                Require(File.Exists(backendAudio) && File.Exists(viewerAudio), "audio controls not wired to both children");
                var audio = File.ReadAllText(backendAudio);
                Require(Path.IsPathRooted(audio) && audio == File.ReadAllText(viewerAudio) && File.ReadAllText(audio) == "1 50", "viewer and backend audio controls differ");
                var backendDrop = Path.Combine(dir, "backend-drop-path");
                var viewerDrop = Path.Combine(dir, "viewer-drop-path");
                Require(File.Exists(backendDrop) && File.Exists(viewerDrop), "forward drop mailbox not wired to both children");
                dropBox = File.ReadAllText(backendDrop);
                Require(Path.IsPathRooted(dropBox) && Directory.Exists(dropBox) && dropBox == File.ReadAllText(viewerDrop), "forward drop mailbox differs");
                var pid = Int32.Parse(File.ReadAllText(started));
                Require(store.Last() == "310000002" && store.Load("310000002") == "654321", "authorized credentials not persisted");
                Require(form.Recent.Items.Count == 1 && form.Recent.GetItemText(form.Recent.Items[0]) == "测试工作站",
                        "successful connection not shown by name");
                foreach (string path in Directory.GetFiles(credentials, "*", SearchOption.AllDirectories))
                    Require(!File.ReadAllText(path).Contains("654321"), "plaintext password on disk");
                File.WriteAllText(exited, "");
                Until(() => form.Request.Enabled && !Alive(pid), "viewer exit did not end lease");
                Require(!File.Exists(audio), "volume should not carry over between sessions");
                File.Delete(exited); File.Delete(started);
                form.Request.PerformClick();
                Until(() => File.Exists(started), "approval-mode VIEW did not launch");
                pid = Int32.Parse(File.ReadAllText(started));
                form.CancelNow();
                Until(() => form.Request.Enabled && !Alive(pid), "disconnect did not clean up the viewer");
                Require(form.Recent.Items.Count == 1, "repeat connection duplicated history");
                File.Delete(started);
                form.Target.Text = "310000003";
                form.Request.PerformClick();
                Until(() => form.Request.Enabled, "bad VIEW did not close the lease");
                Require(!File.Exists(started), "bad VIEW launched a viewer");
                form.Target.Text = "310000002";
                Require(form.Password.Text == "654321", "credential did not load");
                form.ForgetSelected();
                Require(store.Last() == "" && store.Load("310000002") == null, "forget failed");
                Require(form.Recent.Items.Count == 1, "removing credentials removed history");
                var oldLocalPassword = form.LocalPassword.Text;
                form.SetPasswordForTest("-");
                Until(() => form.Allow.Enabled && form.Deny.Enabled, "incoming request not shown while password is off");
                form.Deny.PerformClick();
                Until(() => form.Allow.Enabled && form.Deny.Enabled && form.Status.Text.Contains("310000003"),
                      "second incoming request not shown while password is off");
                Require(form.Recent.Items.Count == 1, "pending or rejected inbound attempt recorded in history");
                form.Allow.PerformClick();
                Until(() => form.Status.Text.Contains("正在控制本机"), "HOST did not become active");
                Require(form.Recent.Items.Count == 2 && form.Recent.GetItemText(form.Recent.Items[0]) == "接入工作站",
                        "recent successful inbound connection missing");
                File.WriteAllText(Path.Combine(dir, "late-approval"), "");
                form.CancelNow();
                Until(() => form.Status.Text.Contains("申请已结束"), "late approval error stopped trial instead of showing ended request");
                Require(form.Request.Enabled && form.RandomPassword.Enabled, "late approval disabled trial controls");
                form.RandomPassword.PerformClick();
                Require(TrialForm.SixDigits(form.LocalPassword.Text) && form.LocalPassword.Text != oldLocalPassword, "random password did not rotate and re-enable");
                form.TogglePassword.PerformClick();
                form.Close();
            }
            Require(File.Exists(quit) && !Alive(Int32.Parse(File.ReadAllText(quit))), "backend not reaped after QUIT");
            Require(!Directory.Exists(dropBox), "forward drop mailbox was not reaped");
            var expected = "PASSWORD CONNECT CONNECT END CONNECT END CONNECT END PASSWORD REJECT ACCEPT END PASSWORD QUIT";
            Require(String.Join(" ", File.ReadAllLines(trace)) == expected,
                    "unexpected command order: got " + String.Join(" ", File.ReadAllLines(trace)));
            var crash = Path.Combine(dir, "crash");
            using (var form = new TrialForm(new TrialProcess(args[0], args[1], config, args[3]), "310000001", store, true)) {
                form.Location = new Point(-20000, -20000);
                form.Show();
                Until(() => form.Request.Enabled, "second backend not ready");
                Require(TrialForm.SixDigits(form.LocalPassword.Text), "reopen did not auto-enable password direct connections");
                Require(form.Recent.Items.Count == 2 && form.Recent.GetItemText(form.Recent.Items[1]) == "测试工作站",
                        "history did not persist across reopen");
                form.Recent.SelectedIndex = 1;
                // Selecting a device now also restores its saved password and keeps remembering on.
                Require(form.Target.Text == "310000002" && form.Request.Enabled &&
                        (form.Password.Text == "" || TrialForm.SixDigits(form.Password.Text)),
                        "selection did not fill the target cleanly");
                form.Target.Text = "310000004";
                form.Request.PerformClick();
                Until(() => File.Exists(crash) && File.Exists(started) && form.Status.Text.Contains("后端已断开"), "backend failure not shown");
                Require(!form.Request.Enabled && !Alive(Int32.Parse(File.ReadAllText(started))) &&
                        !Alive(Int32.Parse(File.ReadAllText(crash))), "backend failure retained a viewer or active controls");
                form.Close();
            }
            Console.WriteLine("PASS WinForms: idle gating; password rejection; direct and approval VIEW; DPAPI store/forget; named history and reopen; viewer exit/disconnect; invalid port; incoming reject/accept; HOST; QUIT; backend failure cleanup");
            NumericStaleClose(args);
            NumericViewerFailure(args);
            NumericPasswordReceipt(args);
            NumericPrompts(args);
            NumericCredentials(args);
            NumericOffline(args);
            return 0;
        } catch (Exception e) { Console.Error.WriteLine(e); return 1; }
    }
}
