# 视频竖切第一段：采集 + H.264 编码

## 文件

- `pipeline_spike.py`：DXGI Desktop Duplication 采集器（`Duplicator`，自动挑选可复制的输出）+ GDI 兜底（`GdiCapturer`），整帧 BGRA 管道喂 `h264_qsv`，输出 `out/spike.h264`
- `vdd_ctl.py`：直接对已装的 Parsec VDD 驱动发 IOCTL，`add` / `remove <idx>` / `version` / `list`，用来按需创建虚拟显示器
- `console_task.py`：把命令投进活动交互会话执行（Hermes 进程可能待在断开的会话里）
- `gpu_capture.py`（S2.1）：`DuplicateOutput1` 取纹理，`CopyResource` 进自建纹理，全程不 `Map`；报告 fps / GPU 拷贝 / 每帧 CPU，末尾只回读一次 320×180 样本证明非黑
- `probe_dup1.py`：`DuplicateOutput1` 格式 × Flags 矩阵探针（定性驱动是否支持）
- `wake_probe.py`：判据 + 唤醒（SendInput 相对移动 + `SC_MONITORPOWER(-1)` + `ES_DISPLAY_REQUIRED`），其它脚本 `from wake_probe import wake_display`
- `vp_convert.py`（S2.2，阻塞）：BGRA→NV12 走 `VideoProcessorBlt`；链路（设备/枚举器/处理器/caps）已通，建视图恒返 `0x80070057`
- 探针：`probe_dup1.py`（DuplicateOutput1 格式矩阵）、`probe_nv12.py`（NV12 bind 组合）、`probe_vp3/4/5.py`（视频设备链路 / 格式支持 / 调试层）、`probe_slot.py <slot>`（逐槽试探 ID3D11VideoDevice）
- `test_window.ps1`：在被采集的屏幕上制造持续刷新（16 ms 定时器），用于测连续帧
- 运行：`python -u pipeline_spike.py --seconds 8 --capture auto|dxgi|gdi --fps 60`

## 虚拟显示器（无需装驱动、无需测试签名）

机器上本来就装了 Parsec VDD 0.41（`C:\Program Files\Parsec Virtual Display Driver`，三个虚拟显示适配器里唯一带驱动文件的那个）。用 `vdd_ctl.py` 直接走它的设备接口 IOCTL：

```
python vdd_ctl.py version     # -> driver 0.41
python vdd_ctl.py add         # -> add ok=True index=0   新增 \\.\DISPLAY17 1920x1080 @ (1920,0)
python vdd_ctl.py remove 0    # 用完删掉
```

- 设备接口 GUID `{00b41627-04c4-429e-a26e-0265cf50c8fa}`，IOCTL：ADD `0x22E004`、REMOVE `0x22A008`、UPDATE `0x22A00C`、VERSION `0x22E010`
- 必须在 `DeviceIoControl` 里恒定传 32 字节输入缓冲，且用 OVERLAPPED + `GetOverlappedResult` 取结果（驱动会先返回 `FALSE/ERROR_IO_PENDING` 再把真实结果放进 OVERLAPPED）
- 加出来的虚拟屏 DXGI 输出 `attached=True`，熄屏、无物理显示器时仍然存在

## 2026-11-28 实测（xj-f，1920×1080，真实桌面 + 持续刷新窗口）

| 指标 | 数值 |
|---|---|
| 连续帧 | **248 帧 / 8.01 s = 31.0 fps**，idle 0 |
| `AcquireNextFrame` 等待 | p50 **9.0 ms**，p95 10.8 ms |
| GPU→CPU 读回（1080p BGRA） | p50 **3.93 ms**，p95 8.0 ms，max 18.7 ms |
| 管道写 | p50 **3.1 ms**，p95 6.2 ms（有一次 3.7 s 卡顿） |
| 编码输出 | 7.37 Mbps（请求 15M） |
| ffmpeg 单独 1080p BGRA→NV12 + h264_qsv | **46 fps** |
| GDI 兜底：`BitBlt` / `GetDIBits` | 42.7 ms / 2.7 ms（天花板约 20 fps） |

产物：`out/spike_dxgi.mp4`（1080p、30 fps、真实桌面）。

## 两个此前的误判（已纠正）

1. **`attached=False` 是假的。** 早期 `DXGI_OUTPUT_DESC` 结构体字段错位（把 RECT 当成 `attached`），修正后两个输出都 `attached=True`。
2. **`DuplicateOutput` 的 `E_ACCESSDENIED` 不是“无头”。** 真正原因是桌面当时处于**息屏**状态（`GetLastInputInfo` 空闲 32561 s，整屏 GDI 抓到 mean 0.0 / max 0）。`SendInput` 相对移动 + `SC_MONITORPOWER(-1)` 广播在这台机器上把屏幕唤醒了（与 147 当年的结论相反，属机器差异，必须逐机验证）。

## 结论 / 下一步

- DXGI 采集本身很便宜（读回 3.9 ms），31 fps 的上限来自「整帧 BGRA 过管道 + ffmpeg 软件 BGRA→NV12」
- 要到 60 fps 必须走 GPU 侧：D3D11 纹理 → GPU 转 NV12 → 进程内 QSV/oneVPL 编码，完全不落 CPU 内存、不过管道
- 虚拟显示器是产品必备能力：无头/熄屏主机上，DXGI 只有虚拟屏这一条稳定路径；息屏时物理输出连帧都不产生
