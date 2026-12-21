using System;
using System.IO;
using System.Windows.Forms;

internal static class PreviewCheck
{
    static void Check(bool condition, string message)
    {
        if (!condition) throw new Exception(message);
    }

    public static void Run(string folder, string image)
    {
        var store = new DemoStore(folder);
        using (var pair = new DemoPair(store))
        {
            var a = pair.First;
            var b = pair.Second;
            a.PreviewCreate(); b.PreviewCreate();
            Check(a.DeviceCode != b.DeviceCode, "duplicate device codes");
            b.LocalPassword.Text = "012345";
            b.SavePassword.PerformClick();
            a.Target.Text = b.DeviceCode;
            a.Password.Text = "12345";
            a.WithPassword.PerformClick();
            Check(!pair.Connected, "invalid password width");
            a.Password.Text = "654321";
            a.WithPassword.PerformClick();
            Check(!pair.Connected && !b.Allow.Enabled, "wrong password must not request approval");
            a.Password.Text = "012345";
            a.RememberCode.Checked = true;
            a.RememberPassword.Checked = true;
            a.WithPassword.PerformClick();
            Check(pair.Connected && pair.Controller == a, "password not authorized");
            Check(new DemoStore(folder).Load(a.DeviceCode, b.DeviceCode) == "012345", "credential did not survive reload");
            a.End.PerformClick();
            b.RandomPassword.PerformClick();
            Check(b.LocalPassword.Text.Length == 6 && b.LocalPassword.Text != "012345", "random password");
            a.WithPassword.PerformClick();
            Check(!pair.Connected, "old password still accepted");
            a.Forget.PerformClick();
            Check(new DemoStore(folder).Load(a.DeviceCode, b.DeviceCode) == null, "forget did not persist");
            b.Target.Text = a.DeviceCode;
            b.Request.PerformClick();
            Check(!pair.Connected && a.Allow.Enabled, "approval must be pending first");
            a.Deny.PerformClick();
            Check(!pair.Connected && !a.Allow.Enabled, "denial did not clear pending");
            b.Request.PerformClick();
            b.End.PerformClick();
            Check(!pair.Connected && !a.Allow.Enabled, "cancellation did not clear pending");
            b.Request.PerformClick();
            a.Allow.PerformClick();
            Check(pair.Connected && pair.Controller == b, "reverse direction not authorized");
            b.End.PerformClick();
            a.Target.Text = b.DeviceCode;
            a.RememberCode.Checked = true;
            a.RememberPassword.Checked = false;
            a.Password.Text = b.LocalPassword.Text;
            a.WithPassword.PerformClick();
            Check(store.Last(a.DeviceCode) == b.DeviceCode && store.Load(a.DeviceCode, b.DeviceCode) == null, "code-only retention");
            a.End.PerformClick();
            a.Password.Clear();
            if (!String.IsNullOrEmpty(image)) a.ExportImage(image);
        }
        Console.WriteLine("PASS: WinForms password, rotation, remember, forget, approval, deny, cancel, reverse role, code-only");
    }
}
