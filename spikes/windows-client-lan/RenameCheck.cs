using System;
using System.IO;

static class RenameCheck
{
    static int Main(string[] args)
    {
        string root = Path.Combine(Path.GetTempPath(), "rename-check-" + Guid.NewGuid().ToString("N"));
        string pin = new String('a', 64);
        try {
            var history = new TrialHistory(root, pin);
            if (!history.RecordSuccess(new String('b', 64), "123456789", "工作站")) throw new Exception("record failed");
            if (!history.Rename(new String('b', 64), "会议室电脑")) throw new Exception("rename failed");
            var entries = history.Load();
            if (entries.Count != 1 || entries[0].DisplayName != "会议室电脑") throw new Exception("rename not persisted: " + entries[0].DisplayName);
            if (entries[0].DeviceCode != "123456789") throw new Exception("rename lost the device code");
            if (history.Rename(new String('b', 64), "  ")) throw new Exception("blank name was accepted");
            if (history.Rename(new String('c', 64), "unknown")) throw new Exception("unknown fingerprint was accepted");
            var again = new TrialHistory(root, pin);
            if (again.Load()[0].DisplayName != "会议室电脑") throw new Exception("rename lost on reopen");
            Console.WriteLine("PASS rename: persisted across reopen, code preserved, blank/unknown rejected");
            return 0;
        } finally {
            try { Directory.Delete(root, true); } catch (IOException) { }
        }
    }
}
