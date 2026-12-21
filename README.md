# Hermes 远控

一套自研的跨平台远程控制软件：Windows 电脑端（主控面板 + 无人值守被控服务）和 Android 控制端「远控」，支持局域网直连、公网目录/中继自动寻路、后台服务锁屏连接、文件双向管理、剪贴板/声音、远程更新等。

## 下载

最新版本在 GitHub Releases：

**https://github.com/xx777an/remote-control/releases/latest**

| 平台 | 安装包 | 适用版本 |
| --- | --- | --- |
| Windows 10/11 x64 | `HermesRemote-Setup-2026.12.21.163.exe` | 安装后含主面板、后台服务、手机接入网关和防火墙规则 |
| Android 8.0+ | `HermesRemote-0.79-android.apk` | 应用名「远控」，手机控制端 |

### Windows 安装说明

1. 双击 `HermesRemote-Setup-2026.12.21.163.exe`，按提示完成安装（需要管理员权限）。
2. 默认安装到 `C:\Program Files\HermesRemote`，并创建桌面和开始菜单的「Hermes 远控」快捷方式。
3. 安装程序会同时安装 `HermesRtcSystemService` 系统服务并开机自启，放行必要的 Windows 防火墙规则，安装 Android 接入网关（TCP 9460）。
4. 打开「Hermes 远控」，面板显示本机设备码；可设置 6 位密码。锁屏、注销或停在登录界面时，只要机器开机且服务运行，仍可由已授权的控制端连接。
5. 卸载：通过 Windows「已安装的应用」卸载；默认保留 `C:\ProgramData\HermesRtc` 中的设备身份和当前用户配置，方便以后重装；如需彻底清除，卸载后手动删除该目录及 `%LOCALAPPDATA%\RemoteClientLanTrial*`。

> 说明：当前安装包没有商业代码签名，Windows 可能显示 SmartScreen 提示，请确认文件名和来源后再运行。
>
> 旧测试版曾使用 `C:\rtc-numeric\RemoteClientLanTrial` 运行目录；如果机器上已有旧测试版在运行，建议先停掉旧服务和面板、备份 `C:\ProgramData\HermesRtc` 后再安装正式安装包，避免两个服务同时占用端口。

### Android 安装说明

1. 下载 `HermesRemote-0.79-android.apk`，在手机上允许「安装未知应用」后安装。
2. 应用名显示为「远控」。
3. 使用方式：
   - **密码连接**：输入被控端设备码和 6 位密码直接连接；
   - **申请连接**：只输入设备码，由被控端弹窗确认；
   - 不带端口/IP 输入框；连接历史中在线设备排前、离线排后。
4. 公网连接需要被控端 Windows 上的后台服务和手机接入网关正常运行，并使用同一套目录/中继服务配置（当前默认指向 `hermes.xjann.cn` / 局域网 `192.168.6.2`）。

## 功能

- Windows 主控与被控：远程桌面观看和操作、键盘鼠标、剪贴板文本、电脑声音、全屏/窗口、连接历史、设备码 + 密码连接。
- 无人值守：`HermesRtcSystemService` 以 SYSTEM 运行，托管被控端，支持锁屏、注销、登录界面和重启后无人登录时连接；支持 UAC/安全桌面采集。
- 网络：局域网自动发现、IPv6/IPv4 自动寻路、公网目录、中继、Android 网关；优先低延迟直连/局域网，必要时经中继。
- 文件管理：Windows 双向文件传输、浏览被控端磁盘、多选复制/移动/重命名/删除、进度/速度/暂停/取消/断点续传；Android 端对应文件操作。
- 剪贴板与音频：文本剪贴板双向、目录/文件剪贴板、被控端声音回传、手机端音频通道（按版本支持情况）。
- 远程更新：主控端可检查被控端版本并远程更新正在运行的服务器；更新包含校验和回滚备份。
- 多端同步：Windows 与 Android 的连接历史排序、在线状态判定、菜单项和设置规则保持一致。
- 多显示器、高帧率采集：Intel oneVPL / NVIDIA NVENC / GDI 回退，虚拟显示器支持，光标由主控端本地绘制避免双光标。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `android/HermesRemote/` | Android 控制端 Java 源码、资源、离线构建脚本 `build.py` |
| `spikes/windows-client-lan/` | Windows 主控面板 C# 源码、协议后端、目录/中继/服务源码、`build.py` |
| `spikes/005-video/` | 视频采集/编码实验与 C++ 源码 |
| `tools/` | 中心服务与客户端工具：`headless_host.py`、`service_identity_setup.py`、`install_rtc_service.ps1`、更新发布工具等 |
| `installer/` | 安装包构建脚本（Windows 使用 Inno Setup） |
| `segments/`、`PLAN.md`、`ROADMAP.md` | 阶段设计、施工记录与路线图 |

## 从源码构建

### 环境

- Windows 10/11 x64，.NET Framework 4.x（自带 `csc.exe`）、Python 3.14（构建脚本可用现有 embeddable runtime）、Inno Setup 6（`ISCC.exe`）。
- Android：JDK、Android SDK build-tools、Python；脚本默认使用 `spikes/003-android/.tools` 下的离线工具包（仓库不提交大体积第三方工具）。
- 视频/运行时第三方二进制（`runtime/`、`viewer/`、`features/`、`spikes/003-android/.tools/`）不提交到 Git，需要从本地运行环境提供。

### 构建命令

```powershell
# Windows 主面板
cd spikes\windows-client-lan
python -B build.py

# Windows 安装包（默认读取 C:\rtc-numeric\RemoteClientLanTrial 下的运行时素材）
cd ..\..\..
python -B installer\build_windows.py

# Android APK
cd android\HermesRemote
python -B build.py
```

`installer/build_windows.py` 输出到 `dist/HermesRemote-Setup-<版本>.exe`，并校验内嵌版本号、运行时导入、Android 网关证书指纹。

## 版本

- Windows 面板/安装包：`2026.12.21.163`
- Android 控制端：`0.79`
- 更新记录见 GitHub Releases 页面。

## 安全与已知限制

- 本仓库不提交证书、keystore、`directory-auth.txt`、`relay-auth.txt`、`service.json`、更新签名私钥、日志和截图等敏感或运行期文件；`.gitignore` 已覆盖。
- 当前预览版安装包为了能与配套 Android 客户端直接互通，内置了当前的公网接入配置和共用的手机网关 TLS 材料（与 Android 端固定指纹配套）；正式公开发布前应改成每台主机独立证书、独立中心服务凭据。安装包不包含更新包签名私钥。
- Windows 安装包未签名；只建议在可信来源下载并核对文件名。
- 不包含：仅观看模式、临时密码/一次性授权、双向语音对讲、游戏增强、远程打印、多屏拆窗（这些需求已明确排除或移除）。
- 这是个人项目，当前未附开源许可证；代码公开用于分享和下载安装包。
