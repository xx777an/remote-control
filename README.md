# 远控（yuankong）

Windows 客户端、Android 客户端和可选独立服务端组成的一套跨平台远程控制工具，客户端统一叫「远控」。

| 安装包 | 作用 |
| --- | --- |
| `yuankong-desktop-setup-2026.12.23.10.exe` | Windows 10/11 客户端「远控」（主控面板 + 无人值守被控服务） |
| `yuankong-mobile-0.85.apk` | Android 控制端「远控」 |
| `yuankong-server-setup-2026.12.23.10.exe` | 可选独立服务端「远控服务端」（目录 / 中继 / 账号 / HTTPS / 自动端口映射 / 本机管理后台） |

客户端安装包**不内置任何中心服务器地址、令牌或证书**。不配置服务器时是纯局域网工具；需要跨网络连接时，自己安装远控服务端，然后在客户端「设置 → 自定义服务器」粘贴服务端生成的邀请码即可。邀请码包含服务器地址、访问令牌和自签名 HTTPS 证书指纹。

## 下载

构建产物位于 `dist/`，发布后也放在 GitHub Releases：

**https://github.com/xx777an/yuankong/releases**

## 安装与使用

### 1. 远控（Windows）

1. 运行 `yuankong-desktop-setup-2026.12.23.10.exe`（需要管理员权限），默认安装到 `C:\Program Files\yuankong`；开始菜单、桌面快捷方式和应用显示名都是「远控」。
2. 安装程序安装 `yuankong-service` 系统服务（显示名「远控服务」）并设置开机自启，放行必要的防火墙规则；卸载默认保留 `C:\ProgramData\yuankong` 中的设备身份和连接记录。
3. 打开「远控」，面板显示本机设备码；可设置 6 位密码。同一局域网无需服务器即可互连，在「对方设备码」栏输入对方设备码或对方内网 IP 都可以。
4. 跨网络：先安装远控服务端，打开「设置 → 自定义服务器」，粘贴服务端生成的局域网或远程邀请码（也支持手填地址 + 访问令牌），保存后自动重启生效。跨网时只需要填对方设备码，不需要再填 IP。
5. 「设置」里有：最小化到任务栏托盘、开机启动、主题、自定义服务器、查看日志、检查更新。
6. 账号同步是可选项，仅在配置自定义服务器后可用，用于在手机和电脑之间同步连接历史和保存的密码；局域网直连不需要账号。客户端本地登录状态在 `%LOCALAPPDATA%\yuankong\account\account-v1.dat`（DPAPI 加密），服务端数据存在 `C:\ProgramData\yuankong-server\account.db`。

### 2. 远控（Android）

1. 安装 `yuankong-mobile-0.85.apk`，应用名「远控」。
2. 打开「设置 → 自定义服务器」，粘贴服务端生成的局域网 HTTPS 邀请码或远程邀请码，点击「保存服务器配置」。
3. 未配置服务器时为局域网模式；配置后可在 Wi-Fi 或蜂窝网络下通过服务端目录/中继连接已配置的 Windows 被控端。
4. 安装未知应用需要手动允许；安装包使用调试签名，未上架应用商店。账号同步同样只在配置自定义服务器后可用。

### 3. 远控服务端（可选，跨网络用）

1. 在作为服务器的 Windows 电脑上运行 `yuankong-server-setup-2026.12.23.10.exe`，安装过程不需要填地址/域名，也不需要安装 Caddy/Nginx。
2. 安装程序自动检测局域网 IP 和公网 IP，生成该部署专属的访问令牌、目录/中继密钥、手机网关证书和自签名 HTTPS 证书，注册 `yuankong-server` 服务。
3. 防火墙自动放行中继 `9450/tcp+udp`、HTTPS `9443/tcp`（公网/手机）和 `9085/tcp`（仅本地子网）。
4. 如果服务器在支持 UPnP 的路由器后面，安装程序自动映射路由器的 `9443/tcp`、`9450/tcp`、`9450/udp` 并定期续期；如果路由器不支持 UPnP 或没有公网 IP（CGNAT），需要手工端口转发或改用云服务器/公网中继。
5. 服务端提供**仅服务器本机可访问的后台管理界面**：双击安装目录的 `管理后台.bat`（或浏览器打开 `http://127.0.0.1:9096/`）。页面只监听 127.0.0.1，客户端和外网都打不开；里面有详细使用说明、服务器地址、三种邀请码、访问令牌和已有设备列表（设备码、地址、端口、最近登记时间、在线/离线）。
6. 也可以运行 `show-access-token.bat` 或查看数据目录 `connect-info.txt` / `连接信息.txt`。
7. 把对应邀请码粘贴到客户端设置即可；卸载默认保留配置和数据，彻底删除用 `uninstall_server.ps1 -PurgeData`。

## 日志与排障

三个安装包安装后都会写本地日志，不需要额外工具：

- 远控（Windows）：打开「设置 → 查看日志」，可查看安装日志、后台服务日志和面板日志，支持刷新、复制、打开日志目录。日志文件在 `C:\ProgramData\yuankong\`（`desktop.log`、`install.log`、`service\*.log`）。
- 远控服务端：安装目录运行 `show-logs.bat`，或直接查看 `C:\ProgramData\yuankong-server\install.log`、`server-stdout.log`；`connect-info.txt` 里也有连接信息。
- 远控（Android）：打开「设置 → 查看日志」，可查看并复制本机运行日志；日志文件位于应用私有目录 `files/yuankong.log`。

反馈问题时请附上对应日志和版本号；日志中不包含访问令牌、密码或私钥。

## 部署场景

| 场景 | 说明 |
| --- | --- |
| 没有服务器，只在本地用 | Windows 客户端直接局域网互连（填设备码或内网 IP）；同一 Wi-Fi 下也可配合服务端使用手机 |
| 服务器直接有公网 IP / 跑在拨号路由前 | 服务端一键安装，自动检测公网 IP、开防火墙、生成邀请码 |
| 服务器在拨号路由/路由器后面 | 路由器支持 UPnP 时自动映射端口；否则手工转发 `9443/tcp`、`9450/tcp+udp` |
| 云服务器 | 后续提供 Linux/Docker 一键脚本；需云安全组放行 `9443/tcp`、`9450/tcp+udp` |
| 双重 NAT / 运营商 CGNAT | 本地局域网仍可用；跨网需要 IPv6、公网中继或云服务器 |

## 功能

- Windows 主控与被控：远程桌面、键鼠、剪贴板、电脑声音、文件传输、连接历史、设备码 + 密码连接。
- 无人值守：`yuankong-service` 以 SYSTEM 运行，支持锁屏、注销、登录界面、重启后无人登录连接，以及 UAC/安全桌面采集。
- 网络：局域网自动发现；配置自定义服务器后使用目录 + 中继跨网连接；桌面端和手机端用自签名 HTTPS + 证书指纹固定连接配置/目录/账号接口。
- 文件管理、剪贴板、音频、多显示器、高帧率采集；设置里提供检查更新（更新地址由服务器配置提供时可用），不提供回滚更新。
- 服务端本机管理后台：`http://127.0.0.1:9096/`，包含使用说明、地址/邀请码/令牌填写指引和已有设备列表。
- 纯工具默认：不配置服务器不会连接任何第三方或作者自建的服务器。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `android/yuankong/` | Android 客户端 Java 源码、资源、离线构建脚本 |
| `spikes/windows-client-lan/` | Windows 客户端 C# 源码、协议后端、`build.py` |
| `tools/` | 客户端/服务端 Python 组件与运维工具 |
| `server/` | 远控服务端运行器、初始化脚本、网络/UPnP 工具、Windows 服务脚本、Docker 示例 |
| `installer/` | 三个安装包的构建脚本（Inno Setup） |
| `segments/`、`PLAN.md`、`ROADMAP.md` | 阶段设计、施工记录与路线图 |

## 从源码构建

```powershell
# Windows 客户端面板
cd spikes\windows-client-lan
python -B build.py

# Windows 客户端安装包（读取 C:\rtc-numeric\RemoteClientLanTrial 的运行时素材）
python -B installer\build_windows.py

# Android 客户端 APK
cd android\yuankong
python -B build.py

# 远控服务端安装包
python -B installer\server\build_server.py
```

输出到 `dist/`。仓库不提交安装包、APK、运行时二进制、证书、令牌和运行数据。

## 安全说明

- 客户端不携带任何作者服务器的地址、令牌或私钥；服务端每个部署独立生成密钥、访问令牌、网关证书和 HTTPS 证书。
- 自签名 HTTPS 证书使用邀请码中的 SHA256 指纹固定校验；局域网桌面端仍可使用 HTTP。
- 仓库不提交 `directory-auth.txt`、`relay-auth.txt`、`cert.pem`、`key.pem`、`server.json` 等敏感文件。
- Windows 安装包和 APK 均未签名；请核对来源和 SHA256。
- 不包含：仅观看模式、临时密码/一次性授权、双向语音对讲、游戏增强、远程打印、多屏拆窗、回滚更新。
