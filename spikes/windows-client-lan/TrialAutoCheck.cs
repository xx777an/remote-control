using System;
using System.IO;
using System.Windows.Forms;

internal static class TrialAutoCheck
{
    [STAThread]
    static int Main(string[] args)
    {
        bool numeric = TrialProgram.StartupNumeric(new string[0]);
        if (numeric != (args.Length == 3 && args[2] == "--numeric")) return 1;
        var a = TrialProgram.Bootstrap(args[0], args[1], "127.0.0.1", numeric);
        var b = TrialProgram.Bootstrap(args[0], args[1], "127.0.0.1", numeric);
        if (a[3] != b[3] || a[2] != b[2] ||
            !(numeric ? TrialForm.NumericDeviceCode(a[3]) : TrialForm.AutoDeviceCode(a[3]))) return 1;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var backend = new TrialProcess(a[0], a[1], a[2], a[4]);
        var store = new TrialStore(Path.Combine(args[1], "test-credentials"), a[3]);
        using (var form = new TrialForm(backend, a[3], store, true, true, numeric)) {
            form.Location = new System.Drawing.Point(-20000, -20000);
            form.Show();
            Application.DoEvents();
            if (form.Target.MaxLength != (numeric ? 9 : 26) || form.WithPassword.Enabled || !form.Status.Text.Contains("设备身份已就绪")) return 2;
            if (!TrialForm.SixDigits(form.LocalPassword.Text) ||
                form.LocalPassword.Text != (numeric ? store.ForNumericIdentity(backend.OfflineHistoryFingerprint(true)) : store).LoadLocalPassword()) return 3;
        }
        Console.WriteLine("EXTRACTED_WINFORMS_FIRST_RUN_OK identity_reused=1 scope=loopback_no_listener");
        return 0;
    }
}
