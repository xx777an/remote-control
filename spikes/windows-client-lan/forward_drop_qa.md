# S9.1 跨机正向拖入：最短安全验收

本夹具只用于 **已有授权的独占测试时段**，候选包和日常入口不改。首轮选主控端 xj-f → 被控端 126k-47lp，随后用新标识互换角色；不用 147。若任一端正在使用、锁屏、屏保、不同的输入桌面或候选窗口被遮挡，跳过，不切换桌面、不抢焦点、不注入全局键鼠。可以由测试操作者在只摆放专用窗口的主控端活动桌面亲手拖动、松开；不符合该条件时，不把既有合成消息夹具升级称作真人验收。

## 预备（由双机试验协调者执行，本文件不执行部署）

1. 用新 `lan-<8 hex>` 隔离目录暂存同一明确版本 ZIP，回读两端 ZIP 和实际 WinForms、`ffdec_client.exe`、编码器、后端及 `features/resolve.exe`、`rtc_drop_session.py` 哈希。沿用固定证书双向 TLS 和实际 WinForms 的授权；测试端口规则仅放本次程序、对端 IP 和端口。两端只设 `drop: true`, `clipboard: false`, `audio: false`, `channels: null`；不要改全局防火墙或打开任何日常监听。设置外层总超时和仅按该标识清理的 `finally`。
2. **只在被控端本轮新解压目录**：将原 `lan_backend.py` 改名为 `lan_backend_unguarded.py`，把 `forward_drop_qa_host.py` 复制为 `lan_backend.py`；回读被改名原文件哈希仍与候选 ZIP 相符，记录唯一测试差异。于应用根新建空的 `qa-forward-drop-target`。该 shim 只接受 `%LOCALAPPDATA%/HermesRtcTrial/<tag>/RemoteClientLanTrial` 及其 `device/config.json`，一次启动产生 `qa-forward-drop.guard.log` 中的 `ARMED`；没看到 `ARMED` 不开启拖入。不要复用旧标识。仅在收到原 Shell resolver 所返回的精确目录、且文件清单为唯一同名同长合成文件时才进入生产批次暂存；保持目录链固定，并检查生产使用的确切目录句柄绑定到同一卷路径。**不替换 Shell 结果，不把失败落点改投到试验目录**。只证明安全试验里的目标限制，不是一般的权限边界或松手瞬间 Shell 视图连续性证明。
3. 主控端本轮专属源目录用独占创建方式生成 `qa-forward-drop-<tag>.bin`（`<tag>` 含 `lan-`），正文 `bytes(range(251))*3001`，大小 **753251**，SHA-256 `584980226c3c2ae4adc065fb012aee357c947ae688665b429c9473db46394e3b`。除它之外不选择任何文件。被控端只开本轮唯一 Explorer 靶窗并显示目标目录内容空白处；预查物理屏 `MonitorFromPoint`、`WindowFromPoint` → 该窗内容面以及实际 `resolve.exe x y` → 路径恰等于目标目录。生产会在接收时再次做 DXGI 映射及 Shell 解析。不要用 Explorer 的标题、桌面表面、标签栏或默认目录替代。
4. 主控端真实候选 Viewer 用正常 Explorer 同一会话、同一登录用户和 **中完整性级别**启动。现有 `check_pair_windows.py` 用 `-RunLevel Highest`，对普通 Explorer→Viewer 可能触发 UIPI，不要照抄该运行级别，也不要放宽消息过滤。启用候选根的 `verify-viewer.on`，让 `TrialProcess` 留 `ui-viewer.log`。检查真实画面已经呈现正在显示的 Explorer，非黑边、非工具栏、非游戏鼠标、非切屏中的旧画面。可用 `drop-aim.exe "<绝对 viewer 路径>" <候选 PID> <屏幕物理 X> <屏幕物理 Y>` 在同一活动桌面预核该点：严格命中当前 PID 的主查看器 HWND、客户区、系统拖入样式和中完整性。它只读，不判定点在视频矩形内，也不能证明预查和放手之间窗口未发生变化；动作前必须核对画面与落点仍一致。

## 一次松手后的成功条件

从主控端本轮 Explorer 的合成文件拖到候选实际视频中的被控端该目录空白处，只松手一次；如果目标变化，先在已知安全处取消手势，不向不明窗口松手。若协调器另做自动化，必须有实时源/目标命中、会话和前台验证，拒绝条件绝不能按计划点强行松手；必须在 `finally` 释放**仅由自身按下**的鼠标键，优先在本轮隔离桌面取消。这两份夹具不操作鼠标，不添加全局钩子。

同时要求主控端候选 `file drop: queued`、被控端 `MATCH_RESOLVER`、只在目标目录出现一个指定文件且无 `.part`，两端独立读回上述大小与 SHA-256、源文件仍在。第二次同名拖入可独立验证拒绝：原文件未变且无附加文件；没有 `queued` 的轮次不能算同名拒绝。按需要分别记录“窗口未接到合成/真实事件”“已排队但解析拒绝”“解析通过但没有发布”；不从 `queued` 或 TLS 通推断成功。

结束断开租约并回读邮箱的 `ready/pending` 不在；核对两端本轮窗口、进程、监听、规则、计划任务和临时树移除。只关闭通过本轮标识和路径辨识的靶窗；不结束整个 Explorer、不关闭既有会话。至少一轮真实 Explorer 鼠标手势通过才记这一步通过；同机真实后端、跨机合成 `WM_DROPFILES`、SSH 转发传输均另记，不能代替跨机候选查看器的真实鼠标验收。不修改/使用剪贴板、不向用户桌面写入。

## 本地编译

从 `spikes/windows-client-lan`：

```bash
python -B -c 'from pathlib import Path; p=Path("forward_drop_qa_host.py"); compile(p.read_bytes(), str(p), "exec")'
python -B -m unittest -v test_forward_drop_qa
out=$(mktemp -d /c/Users/Administrator/AppData/Local/hermes/cache/scratch/forward-drop-qa.XXXXXXXX)
"C:/Program Files/Windhawk/Compiler/bin/clang++.exe" -target x86_64-w64-mingw32 -std=c++20 -fuse-ld=lld -Wall -Wextra -Werror -municode -static forward_drop_qa_aim.cpp -luser32 -ladvapi32 -o "$(cygpath -m "$out")/drop-aim.exe"
```

`test_forward_drop_qa` 的 Shell 返回位置由夹具固定，实际调用 Windows 目录句柄与原生暂存/发布：邻目录、异名及不同长度拒绝；指定目录单文件写入、重复同名拒绝、无暂存残留。这只是开场前预检，不算实机松手。约时间时先只确认操作者能到主控端哪一台；回读两端护栏、画面和落点后再给一次动作。不提前启动等待用户接手的会话。

历史对照：`tools/check_rtc_drop_lan.md` 在私有窗口站使用真实 `WndProc`，但呈现就绪、几何由夹具设置，且只用 SSH 回环转发；`probe_unified_drop.py` 在单机调用真实包后端和 Shell resolver。两者都不能替代本轮真实 Viewer 的 Explorer 松手。
