using System;
using System.Globalization;
using System.IO;
using System.Text;

internal static class TrialHistoryCheck
{
    const string Local = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const string Code = "012345678";
    const string RestartFixture = "restart";
    const string UnicodeName = "工作站 🖥";
    static string root;
    static int passed, failed;

    static int Main(string[] args)
    {
        root = Path.Combine(args[0], "history test data");
        if (args.Length == 2 && args[1] == "--reopen") {
            Run(CheckRestartData, "reopen in a fresh process", RestartFixture);
            return failed == 0 ? 0 : 1;
        }
        Run(RestartPreservesUnicodeAndLeadingZero, RestartFixture);
        Run(UpsertUsesFingerprint, "fingerprint-keyed MRU");
        Run(RemoveUsesFingerprint, "scoped removal");
        Run(KeepsMostRecentFifty, "entry limit");
        Run(InvalidDataCannotWrite, "strict input");
        Run(RecoversValidRowsFromCorruption, "corrupt rows");
        Run(BoundsFileReads, "byte limit");
        Run(BoundsOversuppliedRows, "read entry limit");
        Run(FailedReplacePreservesCommittedData, "atomic replacement");
        Console.WriteLine("{0}: {1} passed, {2} failed", failed == 0 ? "PASS" : "FAIL", passed, failed);
        return failed == 0 ? 0 : 1;
    }

    static void Run(Action<string> test, string name, string fixture = null)
    {
        try {
            test(Path.Combine(root, fixture ?? name));
            passed++;
            Console.WriteLine("PASS: " + name);
        } catch (Exception e) {
            failed++;
            Console.Error.WriteLine("FAIL: " + name + ": " + e.Message);
        }
    }

    static void Check(bool passed, string message)
    {
        if (!passed) throw new InvalidOperationException(message);
    }

    static string Pin(int i) { return i.ToString("x64", CultureInfo.InvariantCulture); }

    static void RestartPreservesUnicodeAndLeadingZero(string dir)
    {
        var history = new TrialHistory(dir, Local);
        Check(history.Load().Count == 0 && !Directory.Exists(dir), "Reading absent history must be empty and must not create files");
        Check(history.RecordSuccess(Pin(1), Code, UnicodeName), "Valid successful connection was not saved");
        CheckRestartData(dir);
    }

    static void CheckRestartData(string dir)
    {
        var entries = new TrialHistory(dir, Local).Load();
        Check(entries.Count == 1, "One successful connection must survive reopening the store");
        Check(entries[0].Fingerprint == Pin(1) && entries[0].DeviceCode == Code && entries[0].DisplayName == UnicodeName,
              "The entry's identity, leading zero and Unicode name must round-trip unchanged");
    }

    static void UpsertUsesFingerprint(string dir)
    {
        var history = new TrialHistory(dir, Local);
        history.RecordSuccess(Pin(1), Code, "Desk");
        history.RecordSuccess(Pin(2), Code, "Desk");
        var sameName = history.Load();
        Check(sameName.Count == 2 && sameName[0].Fingerprint == Pin(2) && sameName[1].Fingerprint == Pin(1),
              "Same name and device code must not merge distinct fingerprints; newest sorts first");
        string autoCode = new string('Q', 26);
        Check(history.RecordSuccess(Pin(1), autoCode, "Renamed"), "Canonical 26-character code was rejected");
        var updated = new TrialHistory(dir, Local).Load();
        Check(updated.Count == 2 && updated[0].Fingerprint == Pin(1) && updated[1].Fingerprint == Pin(2),
              "Reconnecting under the same fingerprint must move the existing peer to the front without duplicating it");
        Check(updated[0].DeviceCode == autoCode && updated[0].DisplayName == "Renamed", "Upsert did not refresh metadata");
    }

    static void RemoveUsesFingerprint(string dir)
    {
        var history = new TrialHistory(dir, Local);
        history.RecordSuccess(Pin(1), Code, "Desk");
        history.RecordSuccess(Pin(2), Code, "Desk");
        var otherProfile = new TrialHistory(dir, Pin(99));
        Check(otherProfile.Load().Count == 0, "History must be scoped to the local fingerprint");
        otherProfile.RecordSuccess(Pin(1), Code, "Other profile");
        Check(history.Remove(Pin(1)) && !history.Remove(Pin(1)), "Removing by fingerprint should only report success once");
        var remaining = new TrialHistory(dir, Local).Load();
        Check(remaining.Count == 1 && remaining[0].Fingerprint == Pin(2), "Removal must survive reopening and leave the same-name peer intact");
        Check(otherProfile.Load().Count == 1, "Removal changed another local profile");
    }

    static void KeepsMostRecentFifty(string dir)
    {
        var history = new TrialHistory(dir, Local);
        for (int i = 1; i <= 51; ++i)
            Check(history.RecordSuccess(Pin(i), Code, "Desk"), "Could not record history entry " + i);
        var entries = new TrialHistory(dir, Local).Load();
        Check(entries.Count == 50 && entries[0].Fingerprint == Pin(51) && entries[49].Fingerprint == Pin(2),
              "History must keep exactly the 50 most recent distinct peers");
        Check(!history.Remove(Pin(1)), "The oldest entry was not evicted");
    }

    static void InvalidDataCannotWrite(string dir)
    {
        var history = new TrialHistory(dir, Local);
        Check(!history.RecordSuccess(Code, Code, "Desk"), "A device code was accepted as a fingerprint");
        Check(!history.RecordSuccess(Local.ToUpperInvariant(), Code, "Desk"), "An uppercase fingerprint was accepted");
        Check(!history.RecordSuccess(Pin(1), "１２３４５６７８９", "Desk"), "Non-ASCII digits were accepted");
        Check(!history.RecordSuccess(Pin(1), new string('Q', 25) + "B", "Desk"), "Noncanonical base32 padding bits were accepted");
        foreach (string name in new[] { null, " ", "Bad\tName", "Bad\nName", "Bad\u2028Name", "\uD800", new string('x', 256) })
            Check(!history.RecordSuccess(Pin(1), Code, name), "Malformed display name was accepted");
        Check(!history.Remove(Code) && !Directory.Exists(dir), "Invalid inputs must not create a store");
        bool threw = false;
        try { new TrialHistory(dir, "../bad-path"); }
        catch (ArgumentException) { threw = true; }
        Check(threw, "The local fingerprint must be validated before use as a path component");
    }

    static string StoragePath(string dir) { return Path.Combine(dir, Local, "history-v1.tsv"); }

    static byte[] Row(int pin, string code, string name)
    {
        return Encoding.UTF8.GetBytes(Pin(pin) + "\t" + code + "\t" + name + "\n");
    }

    static void Write(FileStream file, byte[] bytes) { file.Write(bytes, 0, bytes.Length); }

    static FileStream OpenFixture(string path)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        return File.Create(path);
    }

    static void RecoversValidRowsFromCorruption(string dir)
    {
        using (var file = OpenFixture(StoragePath(dir))) {
            Write(file, Row(1, Code, "First valid"));
            Write(file, Row(1, Code, "Stale duplicate"));
            Write(file, Row(2, "123456", "Password-shaped code"));
            Write(file, Row(3, Code, "Bad\u0000Name"));
            Write(file, Encoding.UTF8.GetBytes(Code + "\t" + Code + "\twrong fingerprint\n"));
            Write(file, Encoding.UTF8.GetBytes(Pin(4) + "\t" + Code + "\t"));
            Write(file, new byte[] { 0xff, 10 });
            Write(file, Row(5, Code, "Another valid"));
            Write(file, Row(6, Code, "Unexpected\textra field"));
            Write(file, Encoding.UTF8.GetBytes(Pin(7) + "\t" + Code + "\tunterminated"));
        }
        var history = new TrialHistory(dir, Local);
        var entries = history.Load();
        Check(entries.Count == 2 && entries[0].Fingerprint == Pin(1) && entries[0].DisplayName == "First valid" &&
              entries[1].Fingerprint == Pin(5), "Load must keep intact unique rows while skipping malformed rows");
        Check(history.RecordSuccess(Pin(8), Code, "New"), "Valid write could not repair malformed history");
        Check(File.ReadAllLines(StoragePath(dir)).Length == 3, "Mutation must write back only validated rows");
    }

    static void BoundsFileReads(string dir)
    {
        using (var file = OpenFixture(StoragePath(dir))) {
            Write(file, Row(1, Code, "Valid but oversized file"));
            file.SetLength(64 * 1024 + 1);
        }
        var history = new TrialHistory(dir, Local);
        Check(history.Load().Count == 0, "A file over 64 KiB must be ignored even if its first row is valid");
        Check(history.RecordSuccess(Pin(2), Code, "New") && history.Load().Count == 1,
              "Valid writes should recover from oversized history");
    }

    static void BoundsOversuppliedRows(string dir)
    {
        using (var file = OpenFixture(StoragePath(dir))) {
            for (int i = 1; i <= 51; ++i) Write(file, Row(i, Code, "Valid row"));
        }
        var entries = new TrialHistory(dir, Local).Load();
        Check(entries.Count == 50 && entries[49].Fingerprint == Pin(50), "Load must cap even imported well-formed rows");
    }

    static void FailedReplacePreservesCommittedData(string dir)
    {
        var history = new TrialHistory(dir, Local);
        Check(history.RecordSuccess(Pin(1), Code, "Original"), "Could not seed committed history");
        string path = StoragePath(dir);
        // Permit in-place writes but refuse DELETE access, so Replace must fail on Windows.
        using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)) {
            bool threw = false;
            try { history.RecordSuccess(Pin(2), Code, "Uncommitted"); }
            catch (IOException) { threw = true; }
            Check(threw, "Mutation must fail rather than overwrite a file held without delete sharing");
        }
        var entries = history.Load();
        Check(entries.Count == 1 && entries[0].Fingerprint == Pin(1), "Failed replace changed committed history");
        Check(Directory.GetFiles(Path.GetDirectoryName(path)).Length == 1, "Failed replace left staging files");
        Check(history.RecordSuccess(Pin(2), Code, "Committed") && history.Load().Count == 2,
              "History did not recover after releasing the file");
    }
}
