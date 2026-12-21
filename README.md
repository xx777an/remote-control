# Hermes 远控

Windows 电脑端（主控面板 / 无人值守被控服务）与 Android 控制端「远控」的源码仓库。

## 目录

- `android/HermesRemote/`：Android 控制端 Java 源码
- `spikes/windows-client-lan/`：Windows 主控面板、被控服务、协议和网关源码
- `spikes/005-video/`：视频采集与编解码源码
- `tools/`：中心服务（目录、中继、账号、更新）与客户端工具
- `segments/`、`PLAN.md`、`ROADMAP.md`：设计、阶段记录与计划

## 不入库的内容

构建产物（`out/`、`bin/`、APK、EXE、ZIP）、SDK/依赖缓存、日志、截图，以及所有运行凭据和密钥（证书、keystore、`relay-auth.txt`、`service.json` 等）。详见 `.gitignore`。

## 开发约定

- `main` 保持可发布
- 小步提交，提交信息说明改了什么
- 发布打 tag，如 `win-2026.12.21.163`、`android-0.79`
