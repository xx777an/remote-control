# S9.1 跨机音频安全夹具：父代理运行卡

**状态：xj-f 与 AI9H365-880M 的跨机合成音播放会话及单会话音量/静音双向通过。** 两条授权路径均达标（四轮各 76,680 解码帧及真实播放器的 Windows 会话回读），两端没有本轮残留，见 `out/qa-audio-ai9-receives.log`、`out/qa-audio-ai9-sends.log`。不代表硬件试听、实际菜单、主窗/拆窗隔离或默认混音采集。此前 126k-47lp 的活动控制台 `GetDefaultAudioEndpoint(eRender, eMultimedia)` 返回 `0x80070490`；该对端仅有 xj-f → 126k-47lp 合成音传输证据，无播放会话读回（`out/qa-audio-xjf-host-v3.log`、`out/qa-audio-126-render-gate.log`）。候选 `out/RemoteClientLanTrial-two-way-audio-drop-game-1x1.zip` 和日常入口不变。

## 安全边界

**逐窗候选补验**：`out/RemoteClientLanTrial-two-way-audio-drop-window-audio.zip`（SHA-256 `e5b70ac409acff253ada8e74ee825f142ab3fd8c05ec0e2621de9959c6af7909`）用 `--windowed --archive <候选>` 在 xj-f 与 AI9 两个方向各完成两条授权。`out/qa-audio-ai9-window-{receives,sends}.log` 分别有两组 `QA_WINDOW_AUDIO_ISOLATED` 和 `QA_WINDOW_AUDIO_DETACH_CLOSED_MAIN_ALIVE`，每窗实际播放会话分别只读复核，清理全零。此模式用专用合成声源和测试窗标记；真实窗的 WM_COMMAND 及标记退出另由 `tools/check_lan_audio_window_commands.py` 在私有桌面验证。不能替代一次实际观看桌面的默认系统混音播放与菜单操作。

- 仅 `xj-f` 和明确选定的 `ai9h365-880m` 或 `126k-47lp`；SSH 严格检查现有主机密钥并回读主机名，拒绝 147 的地址，不自动改 SSH 信任。SSH 只暂存资产、驱动测试和读取日志，音频实际走两机新分配端口上的固定证书双向 TLS。AI9 选择只用于这套音频夹具，普通联测的暂存函数拒绝部署到 AI9。
- 两端使用同一候选的真实 `lan_backend.py`、`rtc_audio.py`、FFmpeg、ffplay 及 Windows 会话音量助手。一日 CA 与两份测试身份仅服务本轮；每台只获自身叶证书私钥和公共 CA，签发私钥不出本地。随机试验密码留在受 ACL 限制的暂存目录，不进命令行或结果。
- 只有音频附件放行到真实生产处理器。禁用画面采集、输入、剪贴板、拖放和其他附件。包内默认混音采集器仅用于配置完整性检查，从暂存副本移除后才绑定监听；专用 C++ 声源只能读**自身进程树**的 WASAPI 环回，没有 `--endpoint`、麦克风或系统混音回退。两方向使用不同的低响度合成双音，单段最长约 45 秒。样本只在内存中分析，不写音频文件。
- `--run` **才会**在两台已登录的活动控制台音频会话内运行隐藏一次性任务，两端可能听到低响度合成音。不会打开查看器或切焦点，不截图、不注入输入，不改变系统音量或默认设备；音量助手只操作本轮 ffplay PID 的 Windows 播放会话。若待测机器正在用、音频设备不可用或未来运行仍不允许进入音频会话，则不要启动；不得为通过而切设备、改响度、解锁或操作桌面。
- 两端任务先用 `--render-check` 查询自己的活动控制台默认播放端点，不打开音频流。任一端不通过时不建立试验会话，不启动任何采集或播放器，并回收两端隔离任务与规则。不要用 SDL 的空输出模拟来代替音量验收。

## 命令

从 **xj-f** 的以上目录运行。离线预检依赖本机 Windhawk clang++、Python 3.11+、OpenSSL（含 `-addext`）；联网轮另需现有 SSH/SCP 管理权限、PowerShell 5.1、Task Scheduler、WScript 以及两机正常的活动音频会话。预检只读候选归档、构建/加载专用音源、核对拒绝默认混音参数、从嵌入式 Python 加载音频/mTLS 配置，并用包内 FFmpeg 离线编码和解码已知 WAV；不打开 WASAPI、不播放、不建监听。

```bash
python -B -m unittest -v test_probe_unified_pair_audio
python -B probe_unified_pair_audio.py --preflight
```

本次本机回读：4 项单测通过；原生专用声源编译及加载通过，并拒绝 `--endpoint`；候选内 Python 加载隔离 TLS 配置成功。包内 FFmpeg 严格解码离线合成样本 76,680 帧，15 个 100 ms 双声道匹配窗。候选 SHA-256：`9523c7c1098ee598d4aff8861508f827cf6aa4c4562c8158be19c98af21872b8`。这些不是实机音频证据。

以下由协调者在取得运行授权后执行。把 `PEER_IP` 设成**已核实**的 `ai9h365-880m` 当前 LAN IPv4（不沿用旧 DHCP 地址；代码另外做固定 SSH 密钥和主机名验证）。两方向串行，第一轮确认双端清理后再进第二轮。每轮建议给外层执行 600 秒上限，包含暂存、运行和清理。Git Bash 日志如下：

```bash
set -o pipefail
python -B probe_unified_pair_audio.py --run --peer-name ai9h365-880m --peer-ip "$PEER_IP" --host-side local 2>&1 | tee out/qa-audio-ai9-receives.log
# 上一轮成功并确认清理后：
python -B probe_unified_pair_audio.py --run --peer-name ai9h365-880m --peer-ip "$PEER_IP" --host-side peer 2>&1 | tee out/qa-audio-ai9-sends.log
```

- `local`：被控端 xj-f → 主控端所选对端；`peer`：被控端所选对端 → 主控端 xj-f。每次各验**申请批准**与**密码直连**两轮；申请轮由被控端主动撤权，密码轮由主控端结束。
- `finally` 按唯一 `lan-…` 标记分别清理两端。若外层打断，保留本轮 UTF-8 日志中的 JSON 首行和 `peer_ip`，用下列命令精确回收。若 DHCP 变更，核实新地址再加 `--peer-ip`。不要使用 `review_two_way_run.py` 的默认 CLI 做这轮回读，它另有交互桌面探针；夹具只调用其非桌面 `clean_check()`。

```bash
python -B probe_unified_pair_audio.py --recover out/qa-audio-ai9-receives.log
```

## 判据

| 项目 | 必要证据 |
|---|---|
| 无租约、待批、明确拒绝 | 同一已配对测试身份能建立 TLS，但音频附件无回执或媒体，拒绝申请后两端音频子进程启动次数为 **0**。TCP/TLS 连不通不是拒绝通过。 |
| 申请批准、密码直连 | 实际包的音频附件在租约活跃时有完整 Ogg 页，包内 FFmpeg 严格解码 ≥72,000 帧，按方向核对左右两频及串声阈值，≥10 个匹配的 100 ms 窗口。 |
| 播放与隔离 | 实际包内 ffplay 存活，生产音量助手从该 PID 的 Windows 会话回读 `100 → 25 → 静音保持 25 → 恢复 25`。不声称菜单点选、系统端点设置或扬声器物理输出已验。 |
| 会话绑定 | 错误令牌、同租约重复附件、撤权后重用，以及旧令牌在新租约中均无成功回执；每轮仅一组采集/编码/播放进程。 |
| 生命周期 | 两种结束动作后两端 `CLOSED` 且音频子进程退出；两端 `QA_DONE` 后独立读回 `stage=False processes=0 listeners=0 rules=0 tasks=0`，否则整轮失败。 |

本夹具不覆盖：生产默认系统混音采集、真实主控窗口/菜单、同机双窗的音量隔离、人工试听、物理音频输出、音画同步或未配对证书矩阵。`QA_*` 是分阶段证据，不能代替末行的本轮通过与双端清理。
