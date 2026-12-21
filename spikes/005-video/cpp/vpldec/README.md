# vpldec — S4.2 原生客户端呈现路径

H.264 访问单元 → 硬件解码（oneVPL / D3D11）→ `ID3D11VideoProcessorBlt` → flip-model 交换链 → 光标 sprite 本地合成。
整条链路没有 canvas、没有浏览器合成器、没有 CPU 像素拷贝。

## 构建

```bash
bash build.sh          # Windhawk LLVM 20 + mingw-w64，静态链接
```

## 用法

```bash
# 本机起流（另一个终端）。--output 0 = 物理屏，1 = VDD
python tools/native_stream.py --output 0 --fps 144 --kbps 15000 --seconds 120
# 客户端
bin/vpldec.exe --url http://127.0.0.1:8777/live --x 1980 --y 40 --w 1280 --h 720 --seconds 60 \
               --json out/s42.json
# 离线码流
bin/vpldec.exe --annexb C:/path/to/x.h264 --seconds 8 --nopresent
# 抓一帧到 BMP（present 之前读回，FLIP_DISCARD 之后 backbuffer 内容已失效）
bin/vpldec.exe --annexb x.h264 --dump out/frame.bmp --dump-after 300 ...
# 撕裂对照：SyncInterval=0 + DXGI_PRESENT_ALLOW_TEARING
bin/vpldec.exe ... --tearing
```

参数：`--x/--y/--w/--h` 窗口矩形，`--borderless` 无边框（覆盖整块屏），`--nopresent` 只解码，
`--os-cursor` 用系统光标（不画 sprite），`--json` 统计落盘。

环境变量（调试用）：`S42_ASYNCD`（AsyncDepth）、`S42_HOLD`（解码表面保留帧数，默认 3）、
`S42_TRACE`、`S42_EXTERNAL=1`（改走外部 mfxFrameAllocator，见下）。

## 关键实现点（踩过的坑）

- **解码表面必须走运行时自己的池**：`MFXVideoCORE_SetFrameAllocator` + 自建 NV12 纹理在本机 mfx-gen 上
  每个 `DecodeFrameAsync` 都返 `-16 MFX_ERR_INVALID_HW_PARAM`。正确做法是
  `MFXMemory_GetSurfaceForDecode()` 取表面，输出后用 `mfxFrameSurfaceInterface::Export(MFX_SURFACE_FLAG_EXPORT_SHARED)`
  拿 `mfxSurfaceD3D11Tex2D::texture2D`。`Export` 返回的 flags=0x100 说明是共享（无拷贝）导出。
- 这批表面的 `Data.MemId` 是**不透明索引**（实测 `0x100003`），直接当 `ID3D11Texture2D*` 用会立刻访问违例。
- `MFXVideoDECODE_DecodeHeader` 前必须先把 `par.mfx.CodecId` 设成 `MFX_CODEC_AVC`，否则返回 `MFX_ERR_UNSUPPORTED`。
- 解码表面要保留几帧再 Release（`S42_HOLD`），因为 `VideoProcessorBlt` 还在队列里时运行时会改写纹理。
- **窗口化 flip-model 交换链在首次 Present 之前 `GetBuffer(1)` 返回 `DXGI_ERROR_INVALID_CALL`**（`GetBuffer(0)` 正常）。
  正确写法是不预取，按 `GetCurrentBackBufferIndex()` 惰性创建 RTV / VideoProcessorOutputView。
- `IDXGISwapChain::GetFrameStatistics` 在窗口化 flip 模式下可用：`PresentRefreshCount` / `PresentCount`
  是"是否 vsync 对齐"的硬件口径。`SyncInterval=1` 时每次 refresh 最多 1 次 present；
  `--tearing` 下实测同一帧数出现 2 次 present / refresh。
- 抓帧要用 `--dump`（present 之前从 backbuffer 读回）。`FLIP_DISCARD` 在 Present 之后 buffer 内容即失效，
  Present 后再读只会得到黑帧。
- 光标 sprite 从 `SV_VertexID` 生成四边形 + 常量缓冲区定位，不需要顶点缓冲和输入布局；
  `WM_MOUSEMOVE` 会触发独立重绘，所以静止画面下光标照样动（实测 402 次 present 没有新视频帧）。
- 屏幕截图里 1080p 细棋盘格缩放到 960×540 会产生摩尔纹，看起来像花屏。**判断画面是否正确要用
  backbuffer 转储并与 `ffmpeg` 解同一码流的帧算 PSNR/相关系数**，不要凭缩小后的截图下结论。

## 解码器替换：FFmpeg + D3D11VA（`main_ff.cpp` / `build_ff.sh` -> `bin/ffdec_client.exe`）

系统 H.264 MFT 内部排队 ~14 帧且 `CODECAPI_AVLowLatencyMode` 返回 `E_NOTIMPL`，所以画面稳定落后 ~300–420 ms。
`main_ff.cpp` 由 `main_mf.cpp` 逐段替换解码部分生成（`_mkff.py` 做拼接，`main_mf.cpp` 不改）：

- `av_hwdevice_ctx_alloc(AV_HWDEVICE_TYPE_D3D11VA)` -> 把 `AVD3D11VADeviceContext::device` 直接指向我们自己的
  `ID3D11Device`（`AddRef`），再 `av_hwdevice_ctx_init()`；`BindFlags` 保持 0 交给 libavcodec（本机 build 选
  `DECODER|SHADER_RESOURCE`=0x208）。**强制加 `BIND_RENDER_TARGET` 会让 `CreateTexture2D` 返回 0x80070057，随即
  d3d11va 初始化失败、`get_format` 拿不到 `AV_PIX_FMT_D3D11`。**
- `flags|=AV_CODEC_FLAG_LOW_DELAY`、`thread_count=1`、`thread_type=0`、`get_format` 只接受 `AV_PIX_FMT_D3D11`。
- `av_parser_init(H264)` + `parser->flags|=PARSER_FLAG_COMPLETE_FRAMES`：推一个 AU 立刻出一个 packet（否则 parser
  要等下一个 AU 才吐出上一个，又多一帧延迟），`pkt->pts = AU pts`。
- 解码结果 `frame->data[0]`=`ID3D11Texture2D*`、`frame->data[1]`=slice 索引，正好是
  `CreateVideoProcessorInputView` 的 `ArraySlice`；`av_frame_ref` 保留 3 帧防止池子提前复用切片。
- 呈现路径（VideoProcessorBlt + `Present(0, ALLOW_TEARING)` + 光标 sprite + 指标）一行没改。

实测（同一台机、同一 48 fps 码流，`--udp 127.0.0.1:8861 --w 900 --h 506 --seconds 15 --tearing`）：
`picture-age` p50 300–320 ms（MFT）-> 8.8 ms p50 / 17.1 ms p95（FFmpeg），帧率 47.7 -> 48.5 fps，CPU 16.4% -> 18.1%
（单核）。`--dump` 的 backbuffer 与 `ffmpeg -i` 解同一码流的帧相比平均差 0.5–0.7/255，版面 899x506 于 900x506。

## 断流自动重连 + 两种鼠标模式

UDP 头改成 24 字节，magic `0x4F534D32`，多了一个 `epoch`（流端每次启动随机取）：
`u32 magic | u32 epoch | u32 frame_id | u16 frag | u16 cnt | u32 pts | u32 wall_us`。
epoch 变化 = 对端换了一次流，客户端立刻清空分片重组表、"最新帧"顺序保护、首帧 IDR 门，
发 `HELLO+REQIDR`，**不动窗口和交换链**；解码循环看到 `Source::gen` 变化就 `avcodec_flush_buffers`
并重新等关键帧。

- 500 ms 没有完整 AU：每 500 ms 发一次 `HELLO+REQIDR`，日志 `udp: no data for X ms, re-requesting`（3 s 限流）。
- 5 s 仍无数据：`udp: stalled`，继续重试，**永不退出**。
- HTTP 路径：读失败/流结束 → 1 s / 2 s / 5 s 退避重连，重连后请求 `/idr`。

鼠标模式（默认 `local`，F8 运行时切换）：

```bash
bin/ffdec_client.exe --udp host:8861 --input host:8850 \
    --cursor-mode remote --control host:8860 --seconds 60
```

- `local`（主控端鼠标）：显示本机 OS 光标，告诉流端 `/pointer?on=0` 不要合成指针。
- `remote`（被控端鼠标）：`SetCursor(NULL)` 隐藏本机光标，只显示视频里烤进去的指针，告诉流端 `on=1`。
- `--control host:port` 是流端的 HTTP 控制口；不给就只能切本机那一半。
- 输入映射不变：远端模式下 `wm_mousemove` 归一化坐标与视频内指针位置一致（1 px 内）。

流端：`native_stream.py --pointer-file <file>` + `GET /pointer?on=1|0` 写这个文件；
`vplenc --pointer-file <file>` 每 100 ms 轮询一次（`pointer.hpp: PointerSwitch`），
`1` 把主机指针画进画面，`0` 只发指针驱动帧但不画。
