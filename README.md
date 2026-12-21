# Hermes 远控

一套自研的跨平台远程控制工具，由三个独立安装包组成：

| 安装包 | 作用 |
| --- | --- |
| `HermesRemote-Setup-2026.12.22.1.exe` | Windows 10/11 客户端（主控面板 + 无人值守被控服务） |
| `HermesRemote-0.80.apk` | Android 控制端「远控」 |
| `HermesRemoteServer-Setup-2026.12.22.1.exe` | 可选的独立服务端（目录 / 中继 / 账号 / 手机网关证书） |

客户端安装包**不内置任何中心服务器地址、令牌或证书**。不配置服务器时是纯局域网工具；需要跨网络连接时，自己部署服务端，然后在 Windows 和 Android 客户端的「设置 → 自定义服务器」填写服务器地址和访问令牌，客户端会自动从 `/rtc-config` 拉取该服务器的目录、中继、账号地址和网关证书指纹。

## 下载

构建产物位于 `dist/`，发布后也放在 GitHub Releases：

**https://github.com/xx777an/remote-control/releases**

> 仓库目前为私有，Release 为草稿；确认新版本可用后再公开发布。

## 安装与使用

### 1. Windows 客户端

1. 运行 `HermesRemote-Setup-2026.12.22.1.exe`（需要管理员权限），默认安装到 `C:\Program Files\HermesRemote`。
2. 安装程序安装 `HermesRtcSystemService` 系统服务并设置开机自启，放行必要的防火墙规则；卸载默认保留 `C:\ProgramData\HermesRtc` 中的设备身份和连接记录。
3. 打开「Hermes 远控」，面板显示本机设备码；可设置 6 位密码。局域网内无需任何服务器即可互连。
4. 跨网络：先安装服务端，打开客户端「设置 → 自定义服务器」，填写服务器地址和访问令牌后保存。客户端会保存配置并下载该服务器的手机网关证书，然后重启生效。

### 2. Android 客户端

1. 安装 `HermesRemote-0.80.apk`，应用名「远控」。
2. 打开「设置 → 自定义服务器」，填写同一台服务端的地址和访问令牌，点击「保存服务器配置」。
3. 未配置服务器时为局域网模式；配置后可在 Wi-Fi 或蜂窝网络下通过服务端目录/中继连接已配置的 Windows 被控端。
4. 安装未知应用需要手动允许；安装包使用调试签名，未上架应用商店。

### 3. 服务端（可选，跨网络用）

1. 在一台有公网 IP 或端口映射的 Windows 机器上运行 `HermesRemoteServer-Setup-2026.12.22.1.exe`。
2. 安装向导填写客户端访问地址（例如 `https://rtc.example.com:9444`），可留空中继地址（默认 `域名:9450`）。
3. 安装程序会在 `C:\ProgramData\HermesRtcServer` 生成该部署专属的目录/中继密钥、访问令牌和手机网关 TLS 证书，注册 `HermesRtcServer` Windows 服务并放行中继端口 9450（TCP+UDP）。
4. 用 Caddy 或 Nginx 把 HTTPS 入口反代到 `127.0.0.1:9085`（示例见安装目录 `Caddyfile.example`）；把公网 9450 端口（TCP+UDP）指向本机。手机端要求 HTTPS。
5. 在安装目录以管理员运行 `show-access-token.bat` 查看访问令牌；把「服务器地址 + 访问令牌」填入 Windows 和 Android 客户端。
6. 卸载默认保留配置和数据；彻底删除用 `uninstall_server.ps1 -PurgeData`。

## 功能

- Windows 主控与被控：远程桌面、键鼠、剪贴板、电脑声音、文件传输、连接历史、设备码 + 密码连接。
- 无人值守：`HermesRtcSystemService` 以 SYSTEM 运行，支持锁屏、注销、登录界面、重启后无人登录连接，以及 UAC/安全桌面采集。
- 网络：局域网自动发现；配置自定义服务器后使用目录 + 中继跨网连接；Android 通过每台服务器独立的网关证书指纹校验连接。
- 文件管理、剪贴板、音频、多显示器、高帧率采集、远程更新（更新地址由服务器配置提供时可用）。
- 纯工具默认：不配置服务器不会连接任何第三方或作者自建的服务器。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `android/HermesRemote/` | Android 控制端 Java 源码、资源、离线构建脚本 |
| `spikes/windows-client-lan/` | Windows 面板 C# 源码、协议后端、`build.py` |
| `tools/` | 客户端/服务端 Python 组件与运维工具 |
| `server/` | 独立服务端运行器、初始化脚本、Windows 服务脚本、Docker/Caddy 示例 |
| `installer/` | 三个安装包的构建脚本（Inno Setup） |
| `segments/`、`PLAN.md`、`ROADMAP.md` | 阶段设计、施工记录与路线图 |

## 从源码构建

```powershell
# Windows 客户端面板
cd spikes\windows-client-lan
python -B build.py

# Windows 客户端安装包（读取 C:\rtc-numeric\RemoteClientLanTrial 的运行时素材）
python -B installer\build_windows.py

# Android APK
cd android\HermesRemote
python -B build.py

# Windows 服务端安装包
python -B installer\server\build_server.py
```

输出到 `dist/`。仓库不提交安装包、APK、运行时二进制、证书、令牌和运行数据。

## 安全说明

- 客户端不携带任何作者服务器的地址、令牌或私钥；服务端每个部署独立生成密钥、访问令牌和网关证书。
- 仓库不提交 `directory-auth.txt`、`relay-auth.txt`、`cert.pem`、`key.pem`、`server.json` 等敏感文件。
- Windows 安装包和 APK 均未签名；请核对来源和 SHA256。
- 不包含：仅观看模式、临时密码/一次性授权、双向语音对讲、游戏增强、远程打印、多屏拆窗。
