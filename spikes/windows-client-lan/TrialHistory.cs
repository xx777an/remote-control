using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

public sealed class TrialHistoryEntry
{
    internal TrialHistoryEntry(string fingerprint, string deviceCode, string displayName)
    {
        Fingerprint = fingerprint;
        DeviceCode = deviceCode;
        DisplayName = displayName;
    }

    public string Fingerprint { get; private set; }
    public string DeviceCode { get; private set; }
    public string DisplayName { get; private set; }
}

// Local convenience metadata only. The caller must supply the identity of an
// authenticated peer after a successful session; history is not a trust store.
public sealed class TrialHistory
{
    public const int MaxEntries = 50;
    const int MaxNameLength = 255;
    const int MaxRowBytes = 64 + 26 + 2 + (3 * MaxNameLength);
    const int MaxFileBytes = 64 * 1024;
    static readonly Encoding Utf8 = new UTF8Encoding(false, true);
    // Serialize access within this process. The application owns one writer process per profile.
    static readonly object Gate = new object();
    readonly string folder;
    readonly string path;

    public TrialHistory(string root, string localFingerprint)
    {
        if (!IsFingerprint(localFingerprint))
            throw new ArgumentException("Expected a lowercase SHA-256 fingerprint.", "localFingerprint");
        folder = Path.Combine(Path.GetFullPath(root), localFingerprint);
        path = Path.Combine(folder, "history-v1.tsv");
    }

    internal string Folder { get { return folder; } }

    public IList<TrialHistoryEntry> Load()
    {
        lock (Gate) return Read().AsReadOnly();
    }

    List<TrialHistoryEntry> Read()
    {
        var entries = new List<TrialHistoryEntry>();
        byte[] bytes;
        int used = 0;
        try {
            using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete)) {
                if (file.Length > MaxFileBytes) return entries;
                // Read one extra byte to reject files that grow after the length check.
                bytes = new byte[MaxFileBytes + 1];
                while (used < bytes.Length) {
                    int count = file.Read(bytes, used, bytes.Length - used);
                    if (count == 0) break;
                    used += count;
                }
            }
        } catch (FileNotFoundException) { return entries; }
          catch (DirectoryNotFoundException) { return entries; }
        if (used > MaxFileBytes) return entries;

        var seen = new HashSet<string>(StringComparer.Ordinal);
        int start = 0;
        // Decode rows independently so invalid UTF-8 cannot discard intact neighbors.
        // A row without its final LF may be truncated; do not import it.
        for (int i = 0; i < used && entries.Count < MaxEntries; ++i) {
            if (bytes[i] != 10) continue;
            var entry = ParseRow(bytes, start, i - start);
            start = i + 1;
            if (entry != null && seen.Add(entry.Fingerprint)) entries.Add(entry);
        }
        return entries;
    }

    static TrialHistoryEntry ParseRow(byte[] bytes, int start, int count)
    {
        if (count == 0 || count > MaxRowBytes) return null;
        string row;
        try { row = Utf8.GetString(bytes, start, count); }
        catch (DecoderFallbackException) { return null; }
        var fields = row.Split('\t');
        if (fields.Length != 3 || !IsFingerprint(fields[0]) || !IsDeviceCode(fields[1]) || !IsDisplayName(fields[2]))
            return null;
        return new TrialHistoryEntry(fields[0], fields[1], fields[2]);
    }

    public bool RecordSuccess(string peerFingerprint, string deviceCode, string displayName)
    {
        if (!IsFingerprint(peerFingerprint) || !IsDeviceCode(deviceCode) || !IsDisplayName(displayName)) return false;
        lock (Gate) {
            var entries = Read();
            entries.RemoveAll(entry => entry.Fingerprint == peerFingerprint);
            entries.Insert(0, new TrialHistoryEntry(peerFingerprint, deviceCode, displayName));
            if (entries.Count > MaxEntries) entries.RemoveAt(MaxEntries);
            Save(entries);
            return true;
        }
    }

    public bool Remove(string peerFingerprint)
    {
        if (!IsFingerprint(peerFingerprint)) return false;
        lock (Gate) {
            var entries = Read();
            if (entries.RemoveAll(entry => entry.Fingerprint == peerFingerprint) == 0) return false;
            Save(entries);
            return true;
        }
    }

    // Local alias for one peer. The peer keeps its own reported name; this only changes
    // what this machine calls it in the history list.
    public bool Rename(string peerFingerprint, string displayName)
    {
        if (!IsFingerprint(peerFingerprint) || !IsDisplayName(displayName)) return false;
        lock (Gate) {
            var entries = Read();
            int index = entries.FindIndex(entry => entry.Fingerprint == peerFingerprint);
            if (index < 0) return false;
            var current = entries[index];
            if (current.DisplayName == displayName) return true;
            entries[index] = new TrialHistoryEntry(current.Fingerprint, current.DeviceCode, displayName);
            Save(entries);
            return true;
        }
    }

    internal static bool IsFingerprint(string value)
    {
        if (value == null || value.Length != 64) return false;
        foreach (char c in value)
            if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f')) return false;
        return true;
    }

    static bool IsDeviceCode(string value)
    {
        if (value == null) return false;
        if (value.Length == 9) {
            foreach (char c in value) if (c < '0' || c > '9') return false;
            return true;
        }
        if (value.Length != 26 || "AEIMQUY4".IndexOf(value[25]) < 0) return false;
        foreach (char c in value)
            if (!(c >= 'A' && c <= 'Z') && !(c >= '2' && c <= '7')) return false;
        return true;
    }

    internal static bool IsDisplayName(string value)
    {
        if (value == null || value.Length > MaxNameLength || String.IsNullOrWhiteSpace(value)) return false;
        for (int i = 0; i < value.Length; ++i) {
            char c = value[i];
            if (char.IsControl(c) || c == '\u2028' || c == '\u2029') return false;
            if (char.IsSurrogate(c)) {
                if (!char.IsSurrogatePair(value, i)) return false;
                ++i;
            }
        }
        return true;
    }

    void Save(List<TrialHistoryEntry> entries)
    {
        var text = new StringBuilder();
        foreach (var entry in entries)
            text.Append(entry.Fingerprint).Append('\t').Append(entry.DeviceCode).Append('\t').Append(entry.DisplayName).Append('\n');
        byte[] bytes = Utf8.GetBytes(text.ToString());
        Directory.CreateDirectory(folder);
        var staging = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        bool created = false;
        try {
            using (var file = new FileStream(staging, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                created = true;
                file.Write(bytes, 0, bytes.Length);
                file.Flush(true);
            }
            if (File.Exists(path)) File.Replace(staging, path, null);
            else File.Move(staging, path);
        } catch {
            if (created) {
                try { File.Delete(staging); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
            throw;
        }
    }
}
