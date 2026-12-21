using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using Vortice.Direct3D;
using Vortice.Direct3D11;
using Vortice.DXGI;
using Vortice.Mathematics;
using SharpGen.Runtime;

internal static class Program
{
    [DllImport("d3d11.dll")]
    private static extern int D3D11CreateDevice(IntPtr adapter, int driverType, IntPtr software,
        uint flags, IntPtr featureLevels, uint featureLevelCount, uint sdkVersion,
        out IntPtr device, out int featureLevel, out IntPtr context);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int CreateOutputViewFn(IntPtr self, IntPtr resource, IntPtr enumerator,
        IntPtr desc, out IntPtr view);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate void SetSourceRectFn(IntPtr self, IntPtr processor, uint stream, int enable,
        IntPtr rect);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int BlitFn(IntPtr self, IntPtr processor, IntPtr outputView, uint count,
        IntPtr streams);

    private static IntPtr Vtbl(IntPtr obj, int slot) =>
        Marshal.ReadIntPtr(Marshal.ReadIntPtr(obj), slot * IntPtr.Size);

    private static ID3D11Texture2D _nv12;
    private static ID3D11DeviceContext _ctx;

    private static double ReadY(out uint pitch)
    {
        using var staging = _ctx.Device.CreateTexture2D(new Texture2DDescription
        {
            Width = 1920, Height = 1080, MipLevels = 1, ArraySize = 1,
            Format = Format.NV12, SampleDescription = new SampleDescription(1, 0),
            Usage = ResourceUsage.Staging, BindFlags = BindFlags.None,
            CPUAccessFlags = CpuAccessFlags.Read, MiscFlags = ResourceOptionFlags.None
        });
        _ctx.CopyResource(staging, _nv12);
        MappedSubresource map = _ctx.Map(staging, 0, MapMode.Read);
        try
        {
            pitch = map.RowPitch;
            long total = 0; int count = 0;
            for (int y = 0; y < 1080; y++)
            {
                IntPtr row = map.DataPointer + y * (int)map.RowPitch;
                for (int x = 0; x < 1920; x += 8) { total += Marshal.ReadByte(row, x); count++; }
            }
            return total / (double)count;
        }
        finally { _ctx.Unmap(staging, 0); }
    }

    private static void Main()
    {
        using var factory = DXGI.CreateDXGIFactory1<IDXGIFactory1>();
        factory.EnumAdapters1(0, out IDXGIAdapter1 adapter);
        IntPtr lp = Marshal.AllocHGlobal(4);
        Marshal.WriteInt32(lp, 0xb000);
        D3D11CreateDevice(adapter.NativePointer, 0, IntPtr.Zero, 0x800, lp, 1, 7,
            out IntPtr devPtr, out _, out IntPtr ctxPtr);
        Marshal.FreeHGlobal(lp);
        using var device = new ID3D11Device(devPtr);
        using var context = new ID3D11DeviceContext(ctxPtr);
        _ctx = context;
        using ID3D11VideoDevice video = device.QueryInterface<ID3D11VideoDevice>();

        var content = new VideoProcessorContentDescription
        {
            InputFrameFormat = VideoFrameFormat.Progressive,
            InputFrameRate = new Rational(60, 1),
            InputWidth = 1920, InputHeight = 1080,
            OutputFrameRate = new Rational(60, 1),
            OutputWidth = 1920, OutputHeight = 1080,
            Usage = VideoUsage.PlaybackNormal
        };
        video.CreateVideoProcessorEnumerator(content, out ID3D11VideoProcessorEnumerator en).CheckError();
        video.CreateVideoProcessor(en, 0, out ID3D11VideoProcessor proc).CheckError();

        var bgra = device.CreateTexture2D(new Texture2DDescription
        {
            Width = 1920, Height = 1080, MipLevels = 1, ArraySize = 1,
            Format = Format.B8G8R8A8_UNorm, SampleDescription = new SampleDescription(1, 0),
            Usage = ResourceUsage.Default, BindFlags = BindFlags.RenderTarget,
            CPUAccessFlags = CpuAccessFlags.None, MiscFlags = ResourceOptionFlags.None
        });
        using (var rtv = device.CreateRenderTargetView(bgra))
            context.ClearRenderTargetView(rtv, new Color4(0.5f, 0.25f, 0.75f, 1f));

        video.CreateVideoProcessorInputView(bgra, en, new VideoProcessorInputViewDescription
        {
            FourCC = 0,
            ViewDimension = VideoProcessorInputViewDimension.Texture2D,
            Texture2D = new Texture2DVideoProcessorInputView { MipSlice = 0, ArraySlice = 0 }
        }, out ID3D11VideoProcessorInputView inView).CheckError();

        _nv12 = device.CreateTexture2D(new Texture2DDescription
        {
            Width = 1920, Height = 1080, MipLevels = 1, ArraySize = 1,
            Format = Format.NV12, SampleDescription = new SampleDescription(1, 0),
            Usage = ResourceUsage.Default, BindFlags = BindFlags.RenderTarget,
            CPUAccessFlags = CpuAccessFlags.None, MiscFlags = ResourceOptionFlags.None
        });
        IntPtr odesc = Marshal.AllocHGlobal(8);
        Marshal.WriteInt32(odesc, 0, 1);
        Marshal.WriteInt32(odesc, 4, 0);
        var createOutput = Marshal.GetDelegateForFunctionPointer<CreateOutputViewFn>(Vtbl(video.NativePointer, 9));
        createOutput(video.NativePointer, _nv12.NativePointer, en.NativePointer, odesc, out IntPtr outViewPtr).ToString();

        using ID3D11VideoContext vctx = context.QueryInterface<ID3D11VideoContext>();
        IntPtr rect = Marshal.AllocHGlobal(16);
        Marshal.WriteInt32(rect, 0, 0); Marshal.WriteInt32(rect, 4, 0);
        Marshal.WriteInt32(rect, 8, 1920); Marshal.WriteInt32(rect, 12, 1080);
        Marshal.GetDelegateForFunctionPointer<SetSourceRectFn>(Vtbl(vctx.NativePointer, 30))(
            vctx.NativePointer, proc.NativePointer, 0, 1, rect);

        var outputView = new ID3D11VideoProcessorOutputView(outViewPtr);
        var stream = new VideoProcessorStream { Enable = true, InputSurface = inView };

        Result once = vctx.VideoProcessorBlt(proc, outputView, 1, new[] { stream });
        Console.WriteLine($"single blit 0x{(uint)once.Code:X8}");
        double y = ReadY(out uint pitch);
        Console.WriteLine($"nv12 Y mean={y:F2} pitch={pitch}");

        // 8 second throughput / CPU cost of the conversion alone
        var sw = Stopwatch.StartNew();
        TimeSpan cpu0 = Process.GetCurrentProcess().TotalProcessorTime;
        int frames = 0;
        var perFrame = new System.Collections.Generic.List<double>();
        while (sw.Elapsed.TotalSeconds < 8.0)
        {
            long t0 = Stopwatch.GetTimestamp();
            vctx.VideoProcessorBlt(proc, outputView, 1, new[] { stream });
            perFrame.Add((Stopwatch.GetTimestamp() - t0) * 1000.0 / Stopwatch.Frequency);
            // force GPU work completion so the timings mean something
            context.Flush();
            frames++;
        }
        sw.Stop();
        TimeSpan cpu1 = Process.GetCurrentProcess().TotalProcessorTime;
        perFrame.Sort();
        double p50 = perFrame[perFrame.Count / 2];
        double p95 = perFrame[(int)(perFrame.Count * 0.95)];
        double totalMs = (cpu1 - cpu0).TotalMilliseconds;
        Console.WriteLine($"blits={frames} seconds={sw.Elapsed.TotalSeconds:F2} fps={frames / sw.Elapsed.TotalSeconds:F1}");
        Console.WriteLine($"blit cpu: p50={p50:F2}ms p95={p95:F2}ms total_cpu={totalMs:F1}ms ({totalMs / 10 / sw.Elapsed.TotalSeconds:F2}% of one core)");

        // realistic pacing: one blit per 60 Hz frame, no per-frame flush
        var sw2 = Stopwatch.StartNew();
        TimeSpan c0 = Process.GetCurrentProcess().TotalProcessorTime;
        int paced = 0;
        var perFrame2 = new System.Collections.Generic.List<double>();
        while (sw2.Elapsed.TotalSeconds < 8.0)
        {
            long t0 = Stopwatch.GetTimestamp();
            vctx.VideoProcessorBlt(proc, outputView, 1, new[] { stream });
            perFrame2.Add((Stopwatch.GetTimestamp() - t0) * 1000.0 / Stopwatch.Frequency);
            paced++;
            double rest = paced / 60.0 - sw2.Elapsed.TotalSeconds;
            if (rest > 0) System.Threading.Thread.Sleep((int)(rest * 1000));
        }
        sw2.Stop();
        context.Flush();
        TimeSpan c1 = Process.GetCurrentProcess().TotalProcessorTime;
        perFrame2.Sort();
        double cpuTotal2 = (c1 - c0).TotalMilliseconds;
        Console.WriteLine($"paced 60fps: frames={paced} p50_blit={perFrame2[perFrame2.Count / 2]:F2}ms " +
            $"p95_blit={perFrame2[(int)(perFrame2.Count * 0.95)]:F2}ms cpu_total={cpuTotal2:F1}ms " +
            $"({cpuTotal2 / 10 / sw2.Elapsed.TotalSeconds:F2}% of one core)");

        // slot scan at the end (may crash): which vtable slot is VideoProcessorBlt?
        try
        {
            IntPtr streamPtr = Marshal.AllocHGlobal(72);
            for (int i = 0; i < 72; i += 4) Marshal.WriteInt32(streamPtr, i, 0);
            Marshal.WriteInt32(streamPtr, 0, 1);
            Marshal.WriteIntPtr(streamPtr, 32, inView.NativePointer);
            foreach (int slot in new[] { 45, 46, 47, 48, 49, 50, 51 })
            {
                var fn = Marshal.GetDelegateForFunctionPointer<BlitFn>(Vtbl(vctx.NativePointer, slot));
                int h = fn(vctx.NativePointer, proc.NativePointer, outViewPtr, 1, streamPtr);
                Console.WriteLine($"  raw slot{slot} -> 0x{h:X8}");
            }
        }
        catch (Exception ex) { Console.WriteLine("slot scan: " + ex.Message); }
    }
}
