# 安卓原生主控探针

**已验证（真机）：三星 SM-G9550（Android 9），原生 App 画面与输入在局域网直连和移动数据 TCP TURN 回退两条路径上都通过。** APK：`out/remote-probe-debug.apk`（0.2），包名 `cn.xjann.remoteprobe`，Android 8.0+，arm64-v8a、x86_64。无 WebView，使用原生 WebRTC 解码和渲染，复用 001 探针的 WSS 配对及按 offer 标记切换到 TCP TURN。唯一远程操作是固定命令 `fixture:click`，目标为 Windows 专用测试窗体；不开放任意键鼠。

Windows 上运行 `python build.py`。项目内 `.tools/` 使用 Microsoft JDK 17、Google Android 35 platform / Build Tools 35.0.0、`io.github.webrtc-sdk:android:144.7559.15`、`com.neovisionaries:nv-websocket-client:2.14`。构建验证 APK v2/v3 签名及 ZIP 对齐；额外校验 ARM64 ELF LOAD 段 16 KiB 对齐。001 信令回归 3/3。

## 真机结果（2026-11-25）

| 轮次 | 手机网络 | 选路 | 画面 | 输入 | 证据 |
|---|---|---|---|---|---|
| 局域网 | Wi‑Fi 192.168.6.157 | `host → host` | 蓝→绿 | 点击回执 | `evidence/lan-blue.png`、`evidence/lan-green.png` |
| 移动数据 | 电信蜂窝（关 Wi‑Fi） | 首次直连失败 → 自动回退 → `relay → relay` | 蓝→绿 | 点击回执 | `evidence/cellular-blue.png`、`evidence/cellular-green.png` |

蜂窝轮次服务端日志顺序：viewer 入会 → `直连未成功，自动改用 TCP TURN` → `本端 ICE 候选：relay` → `connected` → `ICE: relay → relay` → `WAN_NATIVE_CLICK_RECEIVED`。画面判定用像素采样（蓝 `(0,0,255)`、绿 `(8,255,0)`），不依赖目视截图。

## 0.1 闪退

0.1 在 WSS 入会后不到 1 秒崩溃退出；服务端只看到 `viewer accepted` 后立即 `closed`。0.2 唯一改动是清单加 `android.permission.ACCESS_NETWORK_STATE`（WebRTC 的 `NetworkMonitorAutoDetect` 调用 `ConnectivityManager`，缺该权限会抛 `SecurityException`），改后同一路径不再崩溃。这是单变量对照，不是从手机取到的崩溃堆栈——`logcat -b crash` 该时段没有本 App 记录。

## 用法与工具链

```
python build.py                                     # 构建并打印 SHA256
adb install -r out/remote-probe-debug.apk           # 覆盖安装，无需卸载
```

测试窗口：局域网用 `001-webrtc/lan_probe.sh`（`LAN_CLIENT=<手机IP>`，只对该 IP 开 18765/18766/中继端口，不动路由器）；跨运营商用 `001-webrtc/wan_probe.sh`，再单独起 `WAN_PROBE_HOST=1 WAN_NATIVE_HOST=1 WAN_NATIVE_FALLBACK=1 python -u probe_edge.py`。

无 root 设备上的自动化要点：`svc wifi disable` 可用，但 `svc wifi enable` 和 `cmd wifi set-wifi-enabled` 都被拒（需 root），恢复 Wi‑Fi 要走 `am start -a android.settings.WIFI_SETTINGS` 再点开关；`svc data enable` 可用。坐标取 `uiautomator dump` 的 `bounds`（此机 `wm size` 覆盖值为 720×1480）。

