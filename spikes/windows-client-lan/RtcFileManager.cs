using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

static class RtcFileManager
{
    static string controlAddr = "";

    [STAThread]
    static int Main(string[] args)
    {
        for (int i = 0; i < args.Length; i++) {
            if (args[i] == "--control" && i + 1 < args.Length) controlAddr = args[++i];
            else if (args[i].StartsWith("--control=")) controlAddr = args[i].Substring(10);
        }
        bool selfTest = false;
        string stDir = null, stLocal = null;
        for (int i = 0; i < args.Length; i++) {
            if (args[i] == "--selftest") selfTest = true;
            else if (args[i] == "--dir" && i + 1 < args.Length) stDir = args[++i];
            else if (args[i] == "--local" && i + 1 < args.Length) stLocal = args[++i];
        }
        if (selfTest) return FileForm.SelfTest(stDir, stLocal);
        if (controlAddr == "")
        {
            MessageBox.Show("缺少 --control 参数", "远程文件管理", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 2;
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new FileForm());
        return 0;
    }

    class Entry
    {
        public bool IsDir;
        public bool IsDrive;
        public string Name;
        public long Size;
        public long MTime;
        public string FullPath;
        public int IconIndex;
    }

    class Transfer
    {
        public int Kind; // 0 download, 1 upload
        public string Display;
        public string Name;
        public string RemoteDir;
        public string RemotePath;
        public string LocalPath;
        public long Total;
        public long Done;
        public bool Overwrite;
        public string State = "等待";
        public string Detail = "";
        public volatile bool PauseRequested;
        public volatile bool CancelRequested;
    }

    static string Url(string path)
    {
        return "http://" + controlAddr + path;
    }

    static HttpWebRequest MakeRequest(string url, int timeoutMs)
    {
        HttpWebRequest r = (HttpWebRequest)WebRequest.Create(url);
        r.Proxy = null;
        r.Timeout = timeoutMs;
        r.ReadWriteTimeout = 60000;
        r.KeepAlive = false;
        return r;
    }

    static string GetText(string relative, out int code, int timeoutMs)
    {
        code = 0;
        try
        {
            HttpWebRequest r = MakeRequest(Url(relative), timeoutMs);
            using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse())
            {
                code = (int)resp.StatusCode;
                using (Stream s = resp.GetResponseStream())
                using (StreamReader sr = new StreamReader(s, Encoding.UTF8))
                    return sr.ReadToEnd();
            }
        }
        catch (WebException e)
        {
            HttpWebResponse resp = e.Response as HttpWebResponse;
            if (resp != null)
            {
                code = (int)resp.StatusCode;
                try {
                    using (Stream s = resp.GetResponseStream())
                    using (StreamReader sr = new StreamReader(s, Encoding.UTF8))
                        return sr.ReadToEnd();
                } catch (Exception) { }
            }
            return e.Message;
        }
        catch (Exception e)
        {
            return e.Message;
        }
    }

    static List<Entry> ListRemote(string path)
    {
        int code;
        string text = GetText("/fm/list?path=" + Uri.EscapeDataString(path ?? ""), out code, 10000);
        if (code != 200) throw new Exception(text);
        List<Entry> list = new List<Entry>();
        string[] lines = text.Split(new char[] { '\n' }, StringSplitOptions.RemoveEmptyEntries);
        foreach (string raw in lines)
        {
            string line = raw.TrimEnd('\r');
            string[] p = line.Split('\t');
            if (p.Length < 4) continue;
            Entry e = new Entry();
            e.IsDir = p[0] == "D";
            e.Name = p[1];
            long size, mt;
            long.TryParse(p[2], out size);
            long.TryParse(p[3], out mt);
            e.Size = size;
            e.MTime = mt;
            e.IsDrive = e.IsDir && e.Name.Length == 3 && e.Name[1] == ':' && e.Name[2] == '\\';
            if (e.IsDrive) e.FullPath = e.Name;
            else if (path.EndsWith("\\") || path.EndsWith("/")) e.FullPath = path + e.Name;
            else e.FullPath = path + "\\" + e.Name;
            list.Add(e);
        }
        return list;
    }

    static List<Entry> ListLocal(string path)
    {
        List<Entry> list = new List<Entry>();
        if (path == "")
        {
            foreach (DriveInfo d in DriveInfo.GetDrives())
            {
                try {
                    if (!d.IsReady) continue;
                } catch (Exception) { continue; }
                Entry e = new Entry();
                e.IsDir = true; e.IsDrive = true;
                e.Name = d.Name; // C:\
                e.FullPath = d.Name;
                e.MTime = 0;
                list.Add(e);
            }
            return list;
        }
        if (!Directory.Exists(path)) throw new Exception("目录不存在");
        DirectoryInfo di = new DirectoryInfo(path);
        List<Entry> dirs = new List<Entry>(), files = new List<Entry>();
        foreach (DirectoryInfo sub in di.GetDirectories())
        {
            Entry e = new Entry();
            e.IsDir = true; e.IsDrive = false; e.Name = sub.Name; e.FullPath = sub.FullName;
            try { e.MTime = (long)(sub.LastWriteTimeUtc - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; } catch (Exception) { }
            dirs.Add(e);
        }
        foreach (FileInfo f in di.GetFiles())
        {
            Entry e = new Entry();
            e.IsDir = false; e.Name = f.Name; e.FullPath = f.FullName; e.Size = f.Length;
            try { e.MTime = (long)(f.LastWriteTimeUtc - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; } catch (Exception) { }
            files.Add(e);
        }
        Comparison<Entry> cmp = delegate(Entry a, Entry b) { return String.Compare(a.Name, b.Name, StringComparison.OrdinalIgnoreCase); };
        dirs.Sort(cmp); files.Sort(cmp);
        list.AddRange(dirs); list.AddRange(files);
        return list;
    }

    static string FormatSize(long n)
    {
        if (n < 1024) return n + " B";
        if (n < 1024 * 1024) return (n / 1024.0).ToString("0.0") + " KB";
        if (n < 1024L * 1024 * 1024) return (n / 1024.0 / 1024.0).ToString("0.0") + " MB";
        return (n / 1024.0 / 1024.0 / 1024.0).ToString("0.00") + " GB";
    }

    static string RemoteJoin(string dir, string name)
    {
        if (dir.EndsWith("\\") || dir.EndsWith("/")) return dir + name;
        return dir + "\\" + name;
    }

    static string Prompt(Form owner, string title, string initial)
    {
        Form f = new Form();
        f.Text = title;
        f.FormBorderStyle = FormBorderStyle.FixedDialog;
        f.StartPosition = FormStartPosition.CenterParent;
        f.ClientSize = new Size(360, 110);
        f.MaximizeBox = false; f.MinimizeBox = false;
        TextBox tb = new TextBox();
        tb.Location = new Point(16, 18); tb.Width = 328; tb.Text = initial ?? "";
        Button ok = new Button(); ok.Text = "确定"; ok.DialogResult = DialogResult.OK;
        ok.Location = new Point(176, 62); ok.Width = 76;
        Button cancel = new Button(); cancel.Text = "取消"; cancel.DialogResult = DialogResult.Cancel;
        cancel.Location = new Point(264, 62); cancel.Width = 76;
        f.Controls.Add(tb); f.Controls.Add(ok); f.Controls.Add(cancel);
        f.AcceptButton = ok; f.CancelButton = cancel;
        return f.ShowDialog(owner) == DialogResult.OK ? tb.Text.Trim() : "";
    }

    static readonly Color UiBg = Color.FromArgb(243, 245, 249);
    static readonly Color UiText = Color.FromArgb(15, 23, 42);
    static readonly Color UiMuted = Color.FromArgb(100, 116, 139);
    static readonly Color UiAccent = Color.FromArgb(37, 99, 235);
    static readonly Color UiBorder = Color.FromArgb(226, 232, 240);

    static Button MakeButton(string text, bool primary, int width, int height)
    {
        Button b = new Button();
        b.Text = text;
        b.Width = width; b.Height = height;
        b.FlatStyle = FlatStyle.Flat;
        b.Font = new Font("Microsoft YaHei UI", 9.5f, primary ? FontStyle.Bold : FontStyle.Regular);
        b.Cursor = Cursors.Hand;
        b.TabStop = false;
        if (primary) {
            b.BackColor = UiAccent;
            b.ForeColor = Color.White;
            b.FlatAppearance.BorderSize = 0;
            b.FlatAppearance.MouseOverBackColor = Color.FromArgb(29, 78, 216);
            b.FlatAppearance.MouseDownBackColor = Color.FromArgb(30, 64, 175);
        } else {
            b.BackColor = Color.FromArgb(241, 245, 249);
            b.ForeColor = Color.FromArgb(51, 65, 85);
            b.FlatAppearance.BorderSize = 1;
            b.FlatAppearance.BorderColor = Color.FromArgb(226, 232, 240);
            b.FlatAppearance.MouseOverBackColor = Color.FromArgb(226, 232, 240);
            b.FlatAppearance.MouseDownBackColor = Color.FromArgb(203, 213, 225);
        }
        return b;
    }

    class RoundedPanel : Panel
    {
        public int Radius = 12;
        public Color BorderColor = Color.FromArgb(226, 232, 240);
        public RoundedPanel()
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint |
                     ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
            BackColor = Color.White;
        }
        static GraphicsPath Round(Rectangle r, int d)
        {
            GraphicsPath path = new GraphicsPath();
            int d2 = d * 2;
            if (d2 <= 0) { path.AddRectangle(r); return path; }
            path.AddArc(r.X, r.Y, d2, d2, 180, 90);
            path.AddArc(r.Right - d2, r.Y, d2, d2, 270, 90);
            path.AddArc(r.Right - d2, r.Bottom - d2, d2, d2, 0, 90);
            path.AddArc(r.X, r.Bottom - d2, d2, d2, 90, 90);
            path.CloseFigure();
            return path;
        }
        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            if (Width > 1 && Height > 1) {
                using (GraphicsPath path = Round(new Rectangle(0, 0, Width, Height), Radius)) Region = new Region(path);
            }
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            Rectangle r = new Rectangle(0, 0, Width - 1, Height - 1);
            using (GraphicsPath path = Round(r, Radius))
            using (SolidBrush brush = new SolidBrush(BackColor))
                e.Graphics.FillPath(brush, path);
            using (GraphicsPath path = Round(r, Radius))
            using (Pen pen = new Pen(BorderColor, 1))
                e.Graphics.DrawPath(pen, path);
        }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct SHFILEINFO
    {
        public IntPtr hIcon;
        public int iIcon;
        public uint dwAttributes;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
        public string szDisplayName;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 80)]
        public string szTypeName;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SHGetFileInfo(string pszPath, uint dwFileAttributes, ref SHFILEINFO psfi, uint cbFileInfo, uint uFlags);
    [DllImport("user32.dll")]
    static extern bool DestroyIcon(IntPtr hIcon);

    const uint SHGFI_ICON = 0x100, SHGFI_LARGEICON = 0x0, SHGFI_USEFILEATTRIBUTES = 0x10;
    const uint FILE_ATTRIBUTE_DIRECTORY = 0x10, FILE_ATTRIBUTE_NORMAL = 0x80;

    static Bitmap MakeSystemIcon(Entry e)
    {
        string path;
        uint attrs = FILE_ATTRIBUTE_NORMAL;
        uint flags = SHGFI_ICON | SHGFI_LARGEICON;
        if (e == null || e.IsDir) {
            if (e != null && e.IsDrive && Directory.Exists(e.Name)) {
                path = e.Name;
            } else {
                path = "folder";
                attrs = FILE_ATTRIBUTE_DIRECTORY;
                flags |= SHGFI_USEFILEATTRIBUTES;
            }
        } else {
            string ext = Path.GetExtension(e.Name ?? "");
            if (String.IsNullOrEmpty(ext)) ext = ".bin";
            path = "file" + ext;
            attrs = FILE_ATTRIBUTE_NORMAL;
            flags |= SHGFI_USEFILEATTRIBUTES;
        }
        SHFILEINFO info = new SHFILEINFO();
        IntPtr res;
        try {
            res = SHGetFileInfo(path, attrs, ref info, (uint)Marshal.SizeOf(typeof(SHFILEINFO)), flags);
        } catch (Exception) { res = IntPtr.Zero; }
        Bitmap result = null;
        if (res != IntPtr.Zero && info.hIcon != IntPtr.Zero) {
            try {
                using (Icon ic = Icon.FromHandle(info.hIcon))
                using (Bitmap full = ic.ToBitmap()) {
                    result = new Bitmap(24, 24);
                    using (Graphics g = Graphics.FromImage(result)) {
                        g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                        g.SmoothingMode = SmoothingMode.AntiAlias;
                        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                        g.DrawImage(full, new Rectangle(0, 0, 24, 24));
                    }
                }
            } catch (Exception) { result = null; }
            finally { DestroyIcon(info.hIcon); }
        }
        if (result == null) {
            result = new Bitmap(24, 24);
            using (Graphics g = Graphics.FromImage(result)) {
                g.Clear(Color.Transparent);
                using (Icon fb = SystemIcons.Application) {
                    g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                    g.DrawIcon(fb, new Rectangle(0, 0, 24, 24));
                }
            }
        }
        return result;
    }

    class FileForm : Form
    {
        TextBox localPathBox, remotePathBox;
        ListView localList, remoteList, queueList;
        Button downloadBtn, uploadBtn;
        Button pauseBtn, resumeBtn, cancelBtn, clearBtn;
        ProgressBar progress;
        Label status;
        string localPath = "", remotePath = "";
        List<Entry> localEntries = new List<Entry>();
        List<Entry> remoteEntries = new List<Entry>();
        List<Transfer> tasks = new List<Transfer>();
        Dictionary<Transfer, ListViewItem> taskItems = new Dictionary<Transfer, ListViewItem>();
        HashSet<string> ensuredDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        ImageList fileIcons;
        Dictionary<string, int> iconCache = new Dictionary<string, int>();
        object tasksLock = new object();
        Thread worker;
        volatile bool closing = false;

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, string lParam);

        public FileForm()
        {
            Text = "远程文件管理";
            Width = 1120; Height = 720;
            MinimumSize = new Size(940, 560);
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = UiBg;
            Font = new Font("Microsoft YaHei UI", 9.5f);
            Padding = new Padding(14);
            fileIcons = new ImageList();
            fileIcons.ImageSize = new Size(24, 24);
            fileIcons.ColorDepth = ColorDepth.Depth32Bit;

            Panel header = new Panel(); header.Dock = DockStyle.Top; header.Height = 58; header.BackColor = UiBg;
            Label title = new Label();
            title.Text = "远程文件管理";
            title.Font = new Font("Microsoft YaHei UI", 14f, FontStyle.Bold);
            title.ForeColor = UiText; title.AutoSize = true; title.Location = new Point(4, 2);
            Label subtitle = new Label();
            subtitle.Text = "本地电脑与远程被控端双向对拷 · 支持文件夹、队列与断点续传";
            subtitle.Font = new Font("Microsoft YaHei UI", 9f);
            subtitle.ForeColor = UiMuted; subtitle.AutoSize = true; subtitle.Location = new Point(6, 33);
            header.Controls.Add(title); header.Controls.Add(subtitle);

            TableLayoutPanel grid = new TableLayoutPanel();
            grid.Dock = DockStyle.Fill;
            grid.BackColor = UiBg;
            grid.ColumnCount = 3; grid.RowCount = 1;
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 116f));
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 50f));
            grid.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));

            RoundedPanel left = BuildSide(true);
            left.Margin = new Padding(0, 0, 6, 0);
            RoundedPanel right = BuildSide(false);
            right.Margin = new Padding(6, 0, 0, 0);

            Panel mid = new Panel(); mid.Dock = DockStyle.Fill; mid.BackColor = UiBg;
            Label midHint = new Label();
            midHint.Text = "双向对拷"; midHint.AutoSize = false; midHint.Width = 100; midHint.Height = 20;
            midHint.TextAlign = ContentAlignment.MiddleCenter; midHint.ForeColor = UiMuted;
            midHint.Font = new Font("Microsoft YaHei UI", 9f);
            midHint.Location = new Point(8, 95);
            uploadBtn = MakeButton("上传 →", true, 96, 40);
            uploadBtn.Location = new Point(10, 130);
            uploadBtn.Click += delegate { UploadFromLocal(); };
            downloadBtn = MakeButton("← 下载", false, 96, 40);
            downloadBtn.ForeColor = UiAccent;
            downloadBtn.Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Bold);
            downloadBtn.FlatAppearance.BorderColor = Color.FromArgb(147, 197, 253);
            downloadBtn.FlatAppearance.MouseOverBackColor = Color.FromArgb(239, 246, 255);
            downloadBtn.Location = new Point(10, 182);
            downloadBtn.Click += delegate { DownloadFromRemote(); };
            mid.Controls.Add(midHint); mid.Controls.Add(uploadBtn); mid.Controls.Add(downloadBtn);
            mid.Resize += delegate {
                int top = Math.Max(16, (mid.ClientSize.Height - 170) / 2);
                midHint.Top = top;
                uploadBtn.Top = top + 36;
                downloadBtn.Top = top + 86;
            };

            grid.Controls.Add(left, 0, 0);
            grid.Controls.Add(mid, 1, 0);
            grid.Controls.Add(right, 2, 0);

            Panel bottomWrap = new Panel(); bottomWrap.Dock = DockStyle.Bottom; bottomWrap.Height = 216;
            bottomWrap.BackColor = UiBg; bottomWrap.Padding = new Padding(0, 10, 0, 0);
            RoundedPanel queueCard = new RoundedPanel(); queueCard.Dock = DockStyle.Fill;
            Panel qhead = new Panel(); qhead.Dock = DockStyle.Top; qhead.Height = 46; qhead.BackColor = Color.White;
            Label qtitle = new Label();
            qtitle.Text = "传输队列"; qtitle.Font = new Font("Microsoft YaHei UI", 10f, FontStyle.Bold);
            qtitle.ForeColor = UiText; qtitle.AutoSize = true; qtitle.Location = new Point(14, 12);
            pauseBtn = MakeButton("暂停", false, 58, 28); pauseBtn.Location = new Point(110, 8);
            pauseBtn.Click += delegate { PauseSelected(); };
            resumeBtn = MakeButton("继续", false, 58, 28); resumeBtn.Location = new Point(174, 8);
            resumeBtn.Click += delegate { ResumeSelected(); };
            cancelBtn = MakeButton("取消", false, 58, 28); cancelBtn.Location = new Point(238, 8);
            cancelBtn.Click += delegate { CancelSelected(); };
            clearBtn = MakeButton("清空已完成", false, 92, 28); clearBtn.Location = new Point(302, 8);
            clearBtn.Click += delegate { ClearFinished(); };
            progress = new ProgressBar(); progress.Location = new Point(414, 12); progress.Width = 210; progress.Height = 18;
            progress.Style = ProgressBarStyle.Continuous;
            status = new Label(); status.Text = "就绪"; status.Location = new Point(640, 13); status.AutoSize = true;
            status.ForeColor = UiMuted;
            qhead.Controls.Add(qtitle); qhead.Controls.Add(pauseBtn); qhead.Controls.Add(resumeBtn); qhead.Controls.Add(cancelBtn);
            qhead.Controls.Add(clearBtn); qhead.Controls.Add(progress); qhead.Controls.Add(status);

            queueList = new ListView();
            queueList.Dock = DockStyle.Fill;
            queueList.BorderStyle = BorderStyle.None;
            queueList.BackColor = Color.White;
            queueList.ForeColor = UiText;
            queueList.View = View.Details; queueList.FullRowSelect = true; queueList.HideSelection = false; queueList.MultiSelect = false;
            queueList.Columns.Add("状态", 86);
            queueList.Columns.Add("方向", 58);
            queueList.Columns.Add("名称", 280);
            queueList.Columns.Add("进度", 190);
            queueList.Columns.Add("说明", 280);
            queueCard.Controls.Add(queueList);
            queueCard.Controls.Add(qhead);
            bottomWrap.Controls.Add(queueCard);

            Controls.Add(grid);
            Controls.Add(header);
            Controls.Add(bottomWrap);

            Load += delegate {
                string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                if (String.IsNullOrEmpty(home) || !Directory.Exists(home)) home = "C:\\";
                NavigateLocal(home);
                NavigateRemote("");
                worker = new Thread(WorkerLoop);
                worker.IsBackground = true;
                worker.Start();
            };
            FormClosing += delegate {
                closing = true;
                lock (tasksLock) {
                    foreach (Transfer t in tasks) {
                        if (t.State == "传输中" || t.State == "等待") t.CancelRequested = true;
                    }
                }
            };
        }

        RoundedPanel BuildSide(bool localSide)
        {
            RoundedPanel side = new RoundedPanel();
            side.Dock = DockStyle.Fill;
            side.Padding = new Padding(1);
            Panel head = new Panel(); head.Dock = DockStyle.Top; head.Height = 108; head.BackColor = Color.White;
            Label lbl = new Label();
            lbl.Text = localSide ? "本地电脑" : "远程被控端";
            lbl.Location = new Point(14, 12); lbl.AutoSize = true;
            lbl.Font = new Font("Microsoft YaHei UI", 10.5f, FontStyle.Bold);
            lbl.ForeColor = localSide ? UiAccent : Color.FromArgb(13, 148, 136);
            Label sub = new Label();
            sub.Text = localSide ? "本机文件" : "当前会话连接的设备";
            sub.Location = new Point(86, 16); sub.AutoSize = true;
            sub.Font = new Font("Microsoft YaHei UI", 8.5f);
            sub.ForeColor = Color.FromArgb(148, 163, 184);
            TextBox pathBox = new TextBox();
            pathBox.Location = new Point(14, 40); pathBox.Width = 380; pathBox.Height = 26;
            pathBox.Font = new Font("Microsoft YaHei UI", 9.5f);
            pathBox.BackColor = Color.FromArgb(248, 250, 252);
            pathBox.ForeColor = UiText;
            pathBox.BorderStyle = BorderStyle.FixedSingle;
            pathBox.HandleCreated += delegate { try { SendMessage(pathBox.Handle, 0x1501, (IntPtr)1, localSide ? "输入本地路径后回车" : "输入远程路径后回车，留空显示磁盘"); } catch (Exception) { } };
            if (localSide) localPathBox = pathBox; else remotePathBox = pathBox;
            pathBox.KeyDown += delegate(object s, KeyEventArgs e) {
                if (e.KeyCode == Keys.Enter) { e.SuppressKeyPress = true; if (localSide) NavigateLocal(pathBox.Text.Trim()); else NavigateRemote(pathBox.Text.Trim()); }
            };
            side.Resize += delegate { try { pathBox.Width = Math.Max(100, side.ClientSize.Width - 28); } catch (Exception) { } };
            Button go = MakeButton("转到", false, 56, 28); go.Location = new Point(14, 72);
            go.Click += delegate { if (localSide) NavigateLocal(pathBox.Text.Trim()); else NavigateRemote(pathBox.Text.Trim()); };
            Button up = MakeButton("上级", false, 56, 28); up.Location = new Point(76, 72);
            up.Click += delegate { if (localSide) GoUpLocal(); else GoUpRemote(); };
            Button refr = MakeButton("刷新", false, 56, 28); refr.Location = new Point(138, 72);
            refr.Click += delegate { if (localSide) NavigateLocal(localPath); else NavigateRemote(remotePath); };
            Button mkd = MakeButton("新建文件夹", false, 98, 28); mkd.Location = new Point(200, 72);
            mkd.Click += delegate { if (localSide) MakeDirLocal(); else MakeDirRemote(); };
            head.Controls.Add(lbl); head.Controls.Add(sub); head.Controls.Add(pathBox); head.Controls.Add(go); head.Controls.Add(up); head.Controls.Add(refr); head.Controls.Add(mkd);

            ListView list = new ListView();
            list.Dock = DockStyle.Fill;
            list.BorderStyle = BorderStyle.None;
            list.BackColor = Color.White;
            list.ForeColor = UiText;
            list.Font = new Font("Microsoft YaHei UI", 9.5f);
            list.View = View.Details; list.FullRowSelect = true; list.MultiSelect = true; list.HideSelection = false;
            list.OwnerDraw = true;
            list.SmallImageList = fileIcons;
            list.Columns.Add("名称", 240); list.Columns.Add("大小", 90, HorizontalAlignment.Right); list.Columns.Add("修改时间", 150);
            int hoverRow = -1;
            list.Resize += delegate {
                try { int w = list.ClientSize.Width - 264; if (w > 120) list.Columns[0].Width = w; } catch (Exception) { }
            };
            list.DrawColumnHeader += delegate(object s, DrawListViewColumnHeaderEventArgs e) {
                using (SolidBrush b = new SolidBrush(Color.FromArgb(248, 250, 252))) e.Graphics.FillRectangle(b, e.Bounds);
                using (Pen p = new Pen(Color.FromArgb(226, 232, 240))) e.Graphics.DrawLine(p, e.Bounds.Left, e.Bounds.Bottom - 1, e.Bounds.Right, e.Bounds.Bottom - 1);
                using (Font f = new Font("Microsoft YaHei UI", 9f, FontStyle.Bold)) {
                    Rectangle r = new Rectangle(e.Bounds.Left + 42, e.Bounds.Top, e.Bounds.Width - 52, e.Bounds.Height);
                    if (e.ColumnIndex == 0) r.X = e.Bounds.Left + 42;
                    else if (e.ColumnIndex == 1) { r.X = e.Bounds.Left; r.Width = e.Bounds.Width - 12; }
                    else { r.X = e.Bounds.Left + 12; r.Width = e.Bounds.Width - 24; }
                    TextFormatFlags flags = TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix;
                    if (e.ColumnIndex == 1) flags |= TextFormatFlags.Right;
                    else flags |= TextFormatFlags.Left;
                    TextRenderer.DrawText(e.Graphics, e.Header.Text, f, r, Color.FromArgb(100, 116, 139), flags);
                }
            };
            list.DrawItem += delegate(object s, DrawListViewItemEventArgs e) {
                e.DrawDefault = false;
                bool selected = e.Item.Selected;
                bool hovered = e.Item.Index == hoverRow;
                Color bg = selected ? Color.FromArgb(219, 234, 254) : (hovered ? Color.FromArgb(243, 244, 246) : Color.White);
                using (SolidBrush b = new SolidBrush(bg)) e.Graphics.FillRectangle(b, e.Bounds);
            };
            list.DrawSubItem += delegate(object s, DrawListViewSubItemEventArgs e) {
                Entry en = e.Item.Tag as Entry;
                Rectangle r = e.Bounds;
                Color ink = Color.FromArgb(30, 41, 59);
                using (Font f = list.Font) {
                    if (e.ColumnIndex == 0) {
                        if (en != null) {
                            try { fileIcons.Draw(e.Graphics, r.Left + 10, r.Top + Math.Max(0, (r.Height - 24) / 2), en.IconIndex); } catch (Exception) { }
                        }
                        r.X += 44; r.Width = Math.Max(0, r.Width - 48);
                        TextRenderer.DrawText(e.Graphics, e.Item.Text, f, r, ink,
                            TextFormatFlags.VerticalCenter | TextFormatFlags.Left | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
                    } else if (e.ColumnIndex == 1) {
                        string text = e.Item.SubItems.Count > 1 ? e.Item.SubItems[1].Text : "";
                        r.Width = Math.Max(0, r.Width - 12);
                        TextRenderer.DrawText(e.Graphics, text, f, r, Color.FromArgb(100, 116, 139),
                            TextFormatFlags.VerticalCenter | TextFormatFlags.Right | TextFormatFlags.SingleLine | TextFormatFlags.NoPrefix);
                    } else if (e.ColumnIndex == 2) {
                        string text = e.Item.SubItems.Count > 2 ? e.Item.SubItems[2].Text : "";
                        r.X += 8; r.Width = Math.Max(0, r.Width - 16);
                        TextRenderer.DrawText(e.Graphics, text, f, r, Color.FromArgb(100, 116, 139),
                            TextFormatFlags.VerticalCenter | TextFormatFlags.Left | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
                    }
                }
            };
            list.MouseMove += delegate(object s, MouseEventArgs e) {
                ListViewItem hit = list.GetItemAt(e.X, e.Y);
                int idx = hit == null ? -1 : hit.Index;
                if (idx != hoverRow) {
                    int old = hoverRow; hoverRow = idx;
                    if (old >= 0 && old < list.Items.Count) list.Invalidate(new Rectangle(0, list.Items[old].Bounds.Top, list.ClientSize.Width, list.Items[old].Bounds.Height));
                    if (hit != null) list.Invalidate(new Rectangle(0, hit.Bounds.Top, list.ClientSize.Width, hit.Bounds.Height));
                }
            };
            list.MouseLeave += delegate { if (hoverRow != -1) { int old = hoverRow; hoverRow = -1; if (old >= 0 && old < list.Items.Count) list.Invalidate(new Rectangle(0, list.Items[old].Bounds.Top, list.ClientSize.Width, list.Items[old].Bounds.Height)); } };
            list.DoubleClick += delegate { if (localSide) OpenLocalSelected(); else OpenRemoteSelected(); };
            list.KeyDown += delegate(object s, KeyEventArgs e) {
                if (e.KeyCode == Keys.Enter) { e.SuppressKeyPress = true; if (localSide) OpenLocalSelected(); else OpenRemoteSelected(); }
            };
            SetDoubleBuffered(list);
            if (localSide) localList = list; else remoteList = list;
            side.Controls.Add(list);
            side.Controls.Add(head);
            return side;
        }

        static void SetDoubleBuffered(Control c)
        {
            try { typeof(Control).GetProperty("DoubleBuffered", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(c, true, null); } catch (Exception) { }
        }

        int IconIndexFor(Entry e)
        {
            string key;
            if (e.IsDir) key = e.IsDrive ? "drive:" + e.Name : "dir";
            else key = "ext:" + Path.GetExtension(e.Name ?? "").ToLowerInvariant();
            int idx;
            if (iconCache.TryGetValue(key, out idx)) return idx;
            idx = fileIcons.Images.Count;
            fileIcons.Images.Add(MakeSystemIcon(e));
            iconCache[key] = idx;
            return idx;
        }

        void SetStatus(string text)
        {
            if (InvokeRequired) { try { BeginInvoke(new Action<string>(SetStatus), text); } catch (Exception) { } return; }
            status.Text = text;
        }

        void SetProgress(int val)
        {
            if (InvokeRequired) { try { BeginInvoke(new Action<int>(SetProgress), val); } catch (Exception) { } return; }
            progress.Value = Math.Max(0, Math.Min(100, val));
        }

        void Populate(ListView view, List<Entry> entries)
        {
            view.BeginUpdate();
            view.Items.Clear();
            foreach (Entry e in entries)
            {
                ListViewItem it = new ListViewItem(e.Name.Length == 3 && e.IsDrive ? e.Name : e.Name);
                if (e.IsDir) { it.SubItems.Add(""); it.SubItems.Add(""); it.Tag = e; }
                else {
                    it.SubItems.Add(FormatSize(e.Size));
                    DateTime dt = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(e.MTime).ToLocalTime();
                    it.SubItems.Add(dt.ToString("yyyy-MM-dd HH:mm"));
                    it.Tag = e;
                }
                int iconIndex = IconIndexFor(e);
                e.IconIndex = iconIndex;
                it.ImageIndex = iconIndex;
                view.Items.Add(it);
            }
            view.EndUpdate();
        }

        void NavigateLocal(string path)
        {
            try
            {
                List<Entry> fresh = ListLocal(path);
                localPath = (path == "" || path == "::drives") ? "" : ((path.EndsWith("\\") || path.EndsWith("/")) ? path : path + "\\");
                localPathBox.Text = localPath;
                localEntries = fresh;
                Populate(localList, localEntries);
                status.Text = localPath == "" ? "选择本地磁盘" : "本地：" + localEntries.Count.ToString() + " 项";
            }
            catch (Exception ex) { status.Text = "打开本地目录失败：" + ex.Message; }
        }

        void NavigateRemote(string path)
        {
            try
            {
                List<Entry> fresh = ListRemote(path);
                remotePath = (path == "" || path == "::drives") ? "" : ((path.EndsWith("\\") || path.EndsWith("/")) ? path : path + "\\");
                remotePathBox.Text = remotePath;
                remoteEntries = fresh;
                Populate(remoteList, remoteEntries);
                status.Text = remotePath == "" ? "选择远程磁盘" : "远程：" + remoteEntries.Count.ToString() + " 项";
            }
            catch (Exception ex) { status.Text = "打开远程目录失败：" + ex.Message; }
        }

        void GoUpLocal()
        {
            if (localPath == "") return;
            string p = localPath.TrimEnd('\\');
            if (p.Length <= 2 || p.EndsWith(":")) { NavigateLocal(""); return; }
            int idx = p.LastIndexOf('\\');
            if (idx <= 2) NavigateLocal(p.Substring(0, 3)); else NavigateLocal(p.Substring(0, idx));
        }

        void GoUpRemote()
        {
            if (remotePath == "") return;
            string p = remotePath.TrimEnd('\\');
            if (p.Length <= 2 || p.EndsWith(":")) { NavigateRemote(""); return; }
            int idx = p.LastIndexOf('\\');
            if (idx <= 2) NavigateRemote(p.Substring(0, 3)); else NavigateRemote(p.Substring(0, idx));
        }

        void OpenLocalSelected()
        {
            if (localList.SelectedItems.Count == 0) return;
            Entry e = localList.SelectedItems[0].Tag as Entry;
            if (e != null && e.IsDir) NavigateLocal(e.FullPath);
        }

        void OpenRemoteSelected()
        {
            if (remoteList.SelectedItems.Count == 0) return;
            Entry e = remoteList.SelectedItems[0].Tag as Entry;
            if (e != null && e.IsDir) NavigateRemote(e.FullPath);
        }

        void MakeDirLocal()
        {
            if (localPath == "") { MessageBox.Show(this, "请先进入本地磁盘目录"); return; }
            string name = Prompt(this, "本地新建文件夹", "新建文件夹");
            if (name == "") return;
            if (name.IndexOfAny(new char[] { '\\', '/', ':', '*', '?', '"', '<', '>', '|' }) >= 0) { MessageBox.Show(this, "名称含非法字符"); return; }
            try { Directory.CreateDirectory(Path.Combine(localPath, name)); NavigateLocal(localPath); }
            catch (Exception e) { MessageBox.Show(this, "新建失败：" + e.Message); }
        }

        void MakeDirRemote()
        {
            if (remotePath == "") { MessageBox.Show(this, "请先进入远程磁盘目录"); return; }
            string name = Prompt(this, "远程新建文件夹", "新建文件夹");
            if (name == "") return;
            if (name.IndexOfAny(new char[] { '\\', '/', ':', '*', '?', '"', '<', '>', '|' }) >= 0) { MessageBox.Show(this, "名称含非法字符"); return; }
            int code;
            string body = GetText("/fm/mkdir?path=" + Uri.EscapeDataString(RemoteJoin(remotePath, name)), out code, 10000);
            if (code != 200) { MessageBox.Show(this, "新建失败：" + body); return; }
            NavigateRemote(remotePath);
        }

        List<Entry> SelectedEntries(ListView view)
        {
            List<Entry> list = new List<Entry>();
            foreach (ListViewItem it in view.SelectedItems) {
                Entry e = it.Tag as Entry;
                if (e != null) list.Add(e);
            }
            return list;
        }

        // ---------- transfer queue ----------

        void AddTask(Transfer t)
        {
            lock (tasksLock) {
                tasks.Add(t);
                ListViewItem it = new ListViewItem(new string[] { t.State, t.Kind == 0 ? "下载" : "上传", t.Display, "", "" });
                it.Tag = t;
                taskItems[t] = it;
                queueList.Items.Add(it);
            }
            RefreshTask(t);
        }

        void RefreshTask(Transfer t)
        {
            if (InvokeRequired) { try { BeginInvoke(new Action<Transfer>(RefreshTask), t); } catch (Exception) { } return; }
            ListViewItem it;
            if (!taskItems.TryGetValue(t, out it)) return;
            string state, detail;
            lock (tasksLock) { state = t.State; detail = t.Detail; }
            string prog = "";
            if (t.Total > 0) {
                int pct = (int)(t.Done * 100 / t.Total);
                if (pct > 100) pct = 100;
                prog = pct + "%  " + FormatSize(t.Done) + " / " + FormatSize(t.Total);
            } else if (t.Done > 0) prog = FormatSize(t.Done);
            it.SubItems[0].Text = state;
            it.SubItems[3].Text = prog;
            it.SubItems[4].Text = detail;
            if (t.State == "传输中") {
                SetProgress(t.Total > 0 ? (int)(t.Done * 100 / t.Total) : 0);
                SetStatus((t.Kind == 0 ? "正在下载 " : "正在上传 ") + t.Display + "  " + prog);
            }
            queueList.Invalidate();
        }

        void DownloadFromRemote()
        {
            List<Entry> sel = SelectedEntries(remoteList);
            if (sel.Count == 0) { MessageBox.Show(this, "请先在右侧选择要下载的远程文件或文件夹"); return; }
            if (localPath == "") { MessageBox.Show(this, "请先在左侧进入本地目标目录"); return; }
            List<Transfer> found = new List<Transfer>();
            bool clash = false;
            foreach (Entry e in sel) {
                if (!e.IsDir) {
                    string local = Path.Combine(localPath, e.Name);
                    found.Add(MakeDownload(e.FullPath, local, e.Name, e.Size));
                    if (File.Exists(local) || Directory.Exists(local)) clash = true;
                } else {
                    if (e.IsDrive) continue;
                    string dest = Path.Combine(localPath, e.Name);
                    if (File.Exists(dest) || Directory.Exists(dest)) clash = true;
                    GatherRemote(e.FullPath, e.Name, dest, found, 0);
                }
            }
            if (found.Count == 0) { MessageBox.Show(this, "没有可下载的文件"); return; }
            bool overwrite = false;
            if (clash) {
                if (MessageBox.Show(this, "本地目标目录已有同名文件，是否覆盖？", "双向对拷", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
                overwrite = true;
            }
            foreach (Transfer t in found) { t.Overwrite = overwrite; AddTask(t); }
        }

        Transfer MakeDownload(string remoteFile, string localFile, string display, long size)
        {
            Transfer t = new Transfer();
            t.Kind = 0; t.Display = display; t.Name = Path.GetFileName(localFile);
            t.RemotePath = remoteFile; t.LocalPath = localFile; t.Total = size;
            return t;
        }

        void GatherRemote(string remoteDir, string rel, string localDir, List<Transfer> found, int depth)
        {
            if (depth > 12) return;
            List<Entry> entries;
            try { entries = ListRemote(remoteDir); }
            catch (Exception ex) { throw new Exception("读取远程目录失败：" + ex.Message); }
            foreach (Entry e in entries) {
                string relName = rel + "\\" + e.Name;
                string local = Path.Combine(localDir, e.Name);
                if (e.IsDir) GatherRemote(e.FullPath, relName, local, found, depth + 1);
                else found.Add(MakeDownload(e.FullPath, local, relName, e.Size));
            }
        }

        void UploadFromLocal()
        {
            List<Entry> sel = SelectedEntries(localList);
            if (sel.Count == 0) { MessageBox.Show(this, "请先在左侧选择要上传的本地文件或文件夹"); return; }
            if (remotePath == "") { MessageBox.Show(this, "请先在右侧进入远程目标目录"); return; }
            List<Transfer> found = new List<Transfer>();
            bool clash = false;
            foreach (Entry e in sel) {
                if (!e.IsDir) {
                    found.Add(MakeUpload(e.FullPath, remotePath, e.Name, e.Name, e.Size));
                    foreach (Entry r in remoteEntries) if (!r.IsDir && string.Equals(r.Name, e.Name, StringComparison.OrdinalIgnoreCase)) { clash = true; break; }
                } else {
                    string dest = RemoteJoin(remotePath, e.Name);
                    foreach (Entry r in remoteEntries) if (string.Equals(r.Name, e.Name, StringComparison.OrdinalIgnoreCase)) { clash = true; break; }
                    GatherLocal(e.FullPath, e.Name, remotePath, found, 0);
                }
            }
            if (found.Count == 0) { MessageBox.Show(this, "没有可上传的文件"); return; }
            bool overwrite = false;
            if (clash) {
                if (MessageBox.Show(this, "远程目标目录已有同名文件，是否覆盖？", "双向对拷", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
                overwrite = true;
            }
            foreach (Transfer t in found) { t.Overwrite = overwrite; AddTask(t); }
        }

        Transfer MakeUpload(string localFile, string remoteDir, string leafName, string display, long size)
        {
            Transfer t = new Transfer();
            t.Kind = 1; t.Display = display; t.Name = leafName; t.RemoteDir = remoteDir; t.LocalPath = localFile; t.Total = size;
            return t;
        }

        void GatherLocal(string localDir, string rel, string remoteParentDir, List<Transfer> found, int depth)
        {
            if (depth > 12) return;
            DirectoryInfo di = new DirectoryInfo(localDir);
            string remoteSub = RemoteJoin(remoteParentDir, di.Name);
            foreach (FileInfo f in di.GetFiles()) {
                found.Add(MakeUpload(f.FullName, remoteSub, f.Name, rel + "\\" + f.Name, f.Length));
            }
            foreach (DirectoryInfo sub in di.GetDirectories()) {
                GatherLocal(sub.FullName, rel + "\\" + sub.Name, remoteSub, found, depth + 1);
            }
        }

        Transfer SelectedTask()
        {
            if (queueList.SelectedItems.Count == 0) return null;
            return queueList.SelectedItems[0].Tag as Transfer;
        }

        void PauseSelected()
        {
            Transfer t = SelectedTask();
            if (t == null) return;
            lock (tasksLock) {
                if (t.State == "等待") { t.State = "已暂停"; }
                else if (t.State == "传输中") { t.PauseRequested = true; t.Detail = "正在暂停…"; }
                else return;
            }
            RefreshTask(t);
        }

        void ResumeSelected()
        {
            Transfer t = SelectedTask();
            if (t == null) return;
            lock (tasksLock) {
                if (t.State != "已暂停") return;
                t.PauseRequested = false; t.CancelRequested = false; t.State = "等待"; t.Detail = "";
            }
            RefreshTask(t);
        }

        void CancelSelected()
        {
            Transfer t = SelectedTask();
            if (t == null) return;
            lock (tasksLock) {
                if (t.State == "等待" || t.State == "已暂停") { t.State = "已取消"; t.Detail = ""; }
                else if (t.State == "传输中") { t.CancelRequested = true; t.Detail = "正在取消…"; }
                else return;
            }
            RefreshTask(t);
        }

        void ClearFinished()
        {
            lock (tasksLock) {
                for (int i = tasks.Count - 1; i >= 0; i--) {
                    Transfer t = tasks[i];
                    if (t.State == "完成" || t.State == "失败" || t.State == "已取消") {
                        ListViewItem it;
                        if (taskItems.TryGetValue(t, out it)) { queueList.Items.Remove(it); taskItems.Remove(t); }
                        tasks.RemoveAt(i);
                    }
                }
            }
        }

        void WorkerLoop()
        {
            while (!closing)
            {
                Transfer next = null;
                lock (tasksLock) {
                    foreach (Transfer t in tasks)
                        if (t.State == "等待") { next = t; break; }
                    if (next != null) {
                        next.State = "传输中"; next.PauseRequested = false; next.Detail = "";
                    }
                }
                if (next == null) { Thread.Sleep(120); continue; }
                RefreshTask(next);
                bool failed = false;
                try {
                    if (next.Kind == 0) RunDownload(next); else RunUpload(next);
                } catch (Exception ex) {
                    failed = true;
                    lock (tasksLock) { next.Detail = ex.Message; }
                }
                lock (tasksLock) {
                    if (next.CancelRequested || closing) {
                        next.State = "已取消";
                        if (next.Kind == 0) { try { string p = next.LocalPath + ".rtcpart"; if (File.Exists(p)) File.Delete(p); } catch (Exception) { } }
                    }
                    else if (next.PauseRequested) next.State = "已暂停";
                    else if (failed) next.State = "失败";
                    else { next.State = "完成"; next.Done = next.Total; }
                    next.PauseRequested = false; next.CancelRequested = false;
                }
                RefreshTask(next);
                SetProgress(0);
                SetStatus("队列空闲");
            }
        }

        void RunDownload(Transfer t)
        {
            string dir = Path.GetDirectoryName(t.LocalPath);
            if (!String.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            string part = t.LocalPath + ".rtcpart";
            long existing = File.Exists(part) ? new FileInfo(part).Length : 0;
            if (existing > 0 && (t.Total <= 0 || existing < t.Total)) t.Done = existing;
            else { t.Done = 0; try { if (File.Exists(part)) File.Delete(part); } catch (Exception) { } }
            while (true)
            {
                if (t.PauseRequested || t.CancelRequested || closing) return;
                HttpWebRequest req = MakeRequest(Url("/fm/download?path=" + Uri.EscapeDataString(t.RemotePath)), 15000);
                if (t.Done > 0) req.AddRange(t.Done);
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                using (Stream rs = resp.GetResponseStream())
                {
                    if (t.Done > 0 && (int)resp.StatusCode != 206)
                    {
                        t.Done = 0;
                        try { if (File.Exists(part)) File.Delete(part); } catch (Exception) { }
                    }
                    FileMode fm = t.Done > 0 ? FileMode.Append : FileMode.Create;
                    using (FileStream fs = new FileStream(part, fm, FileAccess.Write, FileShare.None))
                    {
                        byte[] buf = new byte[262144];
                        int n;
                        while ((n = rs.Read(buf, 0, buf.Length)) > 0)
                        {
                            fs.Write(buf, 0, n);
                            t.Done += n;
                            RefreshTask(t);
                            if (t.PauseRequested || t.CancelRequested || closing) return;
                        }
                    }
                }
                if (t.Total > 0 && t.Done < t.Total)
                    throw new Exception("下载未完整结束");
                if (File.Exists(t.LocalPath)) File.Delete(t.LocalPath);
                File.Move(part, t.LocalPath);
                if (t.Total <= 0) t.Total = t.Done;
                return;
            }
        }

        void RunUpload(Transfer t)
        {
            if (!ensuredDirs.Contains(t.RemoteDir))
            {
                int code;
                GetText("/fm/mkdir?path=" + Uri.EscapeDataString(t.RemoteDir), out code, 10000);
                if (code != 200 && code != 409) throw new Exception("创建远程目录失败");
                ensuredDirs.Add(t.RemoteDir);
            }
            long total = new FileInfo(t.LocalPath).Length;
            t.Total = total;
            if (t.Done > total) t.Done = 0;
            bool first = true;
            while (t.Done < total || (total == 0 && first))
            {
                if (t.PauseRequested || t.CancelRequested || closing) return;
                first = false;
                int want = (int)Math.Min(524288, total - t.Done);
                byte[] buf = new byte[want];
                int got = 0;
                using (FileStream fs = new FileStream(t.LocalPath, FileMode.Open, FileAccess.Read, FileShare.Read)) {
                    fs.Seek(t.Done, SeekOrigin.Begin);
                    while (got < want) {
                        int n = fs.Read(buf, got, want - got);
                        if (n <= 0) break;
                        got += n;
                    }
                }
                string rel = "/fm/upload?dir=" + Uri.EscapeDataString(t.RemoteDir) +
                    "&name=" + Uri.EscapeDataString(t.Name) +
                    "&offset=" + t.Done + "&total=" + total +
                    "&overwrite=" + (t.Overwrite ? "1" : "0");
                HttpWebRequest r = MakeRequest(Url(rel), 15000);
                r.Method = "POST";
                r.ContentType = "application/octet-stream";
                r.ContentLength = got;
                r.AllowWriteStreamBuffering = false;
                r.SendChunked = false;
                r.ServicePoint.Expect100Continue = false;
                using (Stream rs = r.GetRequestStream()) rs.Write(buf, 0, got);
                using (HttpWebResponse resp = (HttpWebResponse)r.GetResponse()) { }
                t.Done += got;
                RefreshTask(t);
            }
        }

        public static int SelfTest(string dir, string localDir)
        {
            StringBuilder sb = new StringBuilder();
            try
            {
                Directory.CreateDirectory(localDir);
                List<Entry> drives = ListRemote("");
                sb.AppendLine("drives=" + drives.Count);
                int code;
                string body = GetText("/fm/mkdir?path=" + Uri.EscapeDataString(dir), out code, 10000);
                sb.AppendLine("mkdir=" + code);
                byte[] data = new byte[1024 * 1024 + 123];
                new Random(42).NextBytes(data);
                long offset = 0;
                int chunks = 0;
                while (offset < data.Length) {
                    int n = (int)Math.Min(300000, data.Length - offset);
                    string upUrl = "/fm/upload?dir=" + Uri.EscapeDataString(dir) + "&name=" + Uri.EscapeDataString("st-upload.bin") +
                        "&offset=" + offset + "&total=" + data.Length + "&overwrite=1";
                    HttpWebRequest req = MakeRequest(Url(upUrl), 15000);
                    req.Method = "POST"; req.ContentType = "application/octet-stream"; req.ContentLength = n;
                    req.AllowWriteStreamBuffering = false; req.SendChunked = false; req.ServicePoint.Expect100Continue = false;
                    using (Stream s = req.GetRequestStream()) s.Write(data, (int)offset, n);
                    using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse()) { }
                    offset += n; chunks++;
                }
                sb.AppendLine("upload_chunks=" + chunks);
                List<Entry> entries = ListRemote(dir);
                bool found = false;
                foreach (Entry e in entries) if (e.Name == "st-upload.bin" && e.Size == data.Length) found = true;
                sb.AppendLine("list_found=" + found);
                string dl = Path.Combine(localDir, "st-download.bin");
                string part = dl + ".rtcpart";
                if (File.Exists(part)) File.Delete(part);
                HttpWebRequest dreq = MakeRequest(Url("/fm/download?path=" + Uri.EscapeDataString(dir + "\\st-upload.bin")), 15000);
                dreq.AddRange(400000);
                using (HttpWebResponse resp = (HttpWebResponse)dreq.GetResponse())
                using (Stream rs = resp.GetResponseStream())
                using (FileStream fs = new FileStream(part, FileMode.Create, FileAccess.Write)) {
                    byte[] buf = new byte[262144]; int n;
                    while ((n = rs.Read(buf, 0, buf.Length)) > 0) fs.Write(buf, 0, n);
                }
                byte[] tail = File.ReadAllBytes(part);
                bool resumed = tail.Length == data.Length - 400000;
                if (resumed) for (int i = 0; i < tail.Length; i++) if (tail[i] != data[400000 + i]) { resumed = false; break; }
                sb.AppendLine("download_range_same=" + resumed + " len=" + tail.Length);
                // local listing sanity (files and dirs)
                List<Entry> local = ListLocal(localDir);
                sb.AppendLine("local_entries=" + local.Count);
                File.WriteAllText(Path.Combine(localDir, "selftest.txt"), sb.ToString());
                return (drives.Count > 0 && code == 200 && found && resumed && local.Count > 0) ? 0 : 1;
            }
            catch (Exception ex)
            {
                sb.AppendLine("selftest_error=" + ex);
                try { File.WriteAllText(Path.Combine(localDir, "selftest.txt"), sb.ToString()); } catch (Exception) { }
                return 3;
            }
        }
    }
}
