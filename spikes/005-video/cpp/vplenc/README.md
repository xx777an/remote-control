# vplenc — S2.3 进程内 oneVPL 编码 spike

把 NV12 D3D11 纹理直接喂给 Intel oneVPL（libvpl 2.15 / mfx-gen 21.x）编码成 H.264 Annex B。
无子进程、无管道、无 CPU 像素搬运。

## 构建

```bash
bash build.sh        # 用 Windhawk 自带的 LLVM 20 + mingw-w64，产物 bin/vplenc.exe
```

本机没有 MSVC / gcc，编译器用的是 `C:\Program Files\Windhawk\Compiler\bin\clang++.exe`
（`-target x86_64-w64-mingw32`，静态链接 libc++）。头文件在 `tools/vendor/libvpl/api`。

## 运行

```bash
./bin/vplenc.exe --enum                            # 列实现 / 表面共享能力（诊断用）
./bin/vplenc.exe --seconds 30                      # 真实桌面抓屏，60 fps 节拍，写 out/s23.h264
./bin/vplenc.exe --seconds 10 --unpaced            # 吞吐天花板
./bin/vplenc.exe --pattern --seconds 9             # 合成图案（桌面静态/息屏也能跑）
./bin/vplenc.exe --output 1 --seconds 10           # 指定 DXGI 输出序号
```

参数：`--seconds N` `--unpaced` `--pattern` `--async N` `--bind rt|rtve|rtvesr|0x..`
`--shared` `--kbps N` `--gop N` `--no-lowpower` `--out FILE` `--debug`（D3D11 调试层）
`--no-allocator`（复现 DEVICE_FAILED）`--import` / `--import-shared`（复现 NOT_INITIALIZED）

## 三条必须遵守的约束

1. **`mfxFrameAllocator::GetHDL` 不能省**。runtime 用它把 memid 换成 `ID3D11Texture2D*`；
   不给就是每帧 `MFX_ERR_DEVICE_FAILED(-17)`，首帧先返 `MORE_DATA`，非常像 bind 标志问题。
2. **`mfxVariant.Version = MFX_VARIANT_VERSION`(0x0101)**，否则过滤器全返 `-3`。
3. **DXGI 先 `CopyResource` 再 `ReleaseFrame`**，反了会编码出全黑帧且不报错。

## 指针（鼠标光标）合成

DXGI Desktop Duplication **从不包含光标**，而且「只移动鼠标」不算桌面 present
（`LastPresentTime == 0`）。两件事都在 `Duplicator::acquire()` + `pointer.hpp` 里处理：

- `Duplicator::acquire()` 现在把 **pointer-only 更新当作一帧返回**。位置/可见性只在
  `LastMouseUpdateTime != 0`（或 `PointerShapeBufferSize != 0`）时读取 —— 其余帧里 DXGI 把
  `PointerPosition` 清零，无条件读取会让光标每帧闪断并产生假的「移动」事件。
- `GetFramePointerShape` 读到的形状被缓存（COLOR / MASKED_COLOR / MONOCHROME）。
  MONOCHROME 用 AND/XOR 掩码还原成「黑描边+白填充」的实心光标（桌面像素在 CPU 上拿不到，
  这是有意的近似）。
- 合成本身是 GPU：`pointer.hpp` 用 `SV_VertexID` 画 4 顶点四边形 + 一个 32×32 精灵纹理 +
  src-alpha 混合，直接画进即将送 `VideoProcessorBlt` 的 BGRA 纹理（单线程路径画进 bounce，
  线程路径画进 `pool[slot]`）。无回读、无 CPU 像素搬运，实测 **0.12–0.25 ms/帧**（p50 0.03 ms）。
- 会话刚开始、用户还没动过鼠标时 DXGI 一个指针字节都不给；此时退回 GDI
  （`GetCursorInfo` + `DrawIconEx`）取位置和形状，等 DXGI 报出第一帧光标后即停止。

线格式、CLI、指标输出都没变；`--out <文件>` 模式同样合成，`--pattern` 模式不涉及。

## 实测（xj-f，i3-N305，1080p60，CBR 15 Mbps，无 B 帧，GOP 120）

| 场景 | 帧率 | 单帧 p50 | CPU |
|---|---|---|---|
| 真实桌面抓屏，60 fps 节拍 30 s | 59.95 fps（1799 帧） | 2.08 ms | 16.25% 单核 |
| 真实桌面抓屏，不限速 | 297.45 fps | 3.12 ms | — |
| 合成图案，60 fps 节拍 | 59.55 fps | 0.81 ms | 3.1% 单核 |

分段（真实桌面）：抓屏 0.51 ms、BGRA→NV12 0.76 ms、`EncodeFrameAsync` 0.16 ms、`SyncOperation` 0.17 ms。

## 不可用的路径（别浪费时间）

- `MFXMemory_GetSurfaceForEncode` → `-8 NOT_INITIALIZED`
- `mfxMemoryInterface::ImportFrameSurface`（flags 0 或 IMPORT_SHARED）→ `-8`
- 只塞 `surface.Data.MemId`、不注册 allocator → `-17`
- NV12 纹理带 `MISC_SHARED` + `RT|DEC|VE`(0x620) → `CreateTexture2D E_INVALIDARG`

同一台机上 ffmpeg 自己 `hwupload` 到 qsv 设备也失败（`Failed to allocate frame to upload to`），
说明这是 mfx-gen 21.x 在本驱动上的内部表面分配问题，不是我们的调用错误。
