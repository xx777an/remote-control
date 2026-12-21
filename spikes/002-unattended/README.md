# Windows 无人值守探针

`powershell.exe -NoProfile -NonInteractive -File ./Test-SessionProbe.ps1` 验证临时 LocalService 服务在 Session 0 启停。`-ObserveSeconds 120` 增加现场锁屏/解锁观测，不主动锁屏或重启；探针不采集画面、不注入输入、不监听网络。

2026-11-25 xj-f：第二次联测中，Session 0 探针收到交互 Session 1 两组配对事件。Windows Security 4800/4801 记录 13:46:32→13:46:41 和 13:46:51→13:47:00；探针退出 0，独立核验服务与临时目录均已删除。此前超时轮次不计入验收。

`-TestAutomaticStart` 预检通过：Windows 服务管理器实际读回 `StartMode=Auto` 和 `NT AUTHORITY\LocalService`，随后手动启动并验证在 Session 0 运行，最后删除服务和临时目录。未重启，因此这不是开机自启实测。

**PARTIAL：锁屏期间后台服务运行和事件检测通过，开机自启配置预检通过。** 实际冷启动后、无人登录前的服务启动仍待验；应以新的开机时间和早于首次交互登录的服务启动记录为准。远程查看或操作锁屏和登录界面仍需单独验收。

重启前检查：xj-f 的 `Hermes_Gateway` 任务使用 `Interactive`，登录触发延迟 `PT30S`，无开机触发；正在运行的网关在 Session 1，`AutoAdminLogon` 未开启。本机网关不能作为登录前的观测端。已从独立 CB1 通过现有 SSH 配置执行 `hostname` 并读回 `xj-f`；xj-f 的 `sshd` 为 `Automatic`。这只证明重启前的管理链路，尚未证明登录前的重连、证据收集或飞书回报。未注册重启后的测试任务，未发出重启指令。
## 本轮重启交接

用户已同意由助手发起 xj-f 重启，并在 Windows 登录界面停留 2 分钟后登录 Administrator。`boot-test.json` 记录旧开机时间和临时探针目录；重启前探针为 Auto/Stopped，日志为空。CB1 独立观察任务 `xjf-boot-observe-k91yEXtP.service` 的结果路径为 `/root/xjf-boot-observe.k91yEXtP/result.json`，日志在该任务的 journal 中。登录恢复后优先读取 CB1 结果并运行 `Read-BootTest.ps1`，核对新开机时间、Session 0 服务启动和首个交互登录时间；结果落盘后运行 `Read-BootTest.ps1 -Cleanup`，核对探针已撤除。CB1 不会自动给当前飞书会话发送结果。

实测（2026-11-25，UTC+08:00）：14:11:22.500 开机，14:11:35.231 探针进程在 Session 0 自动启动，14:11:42.362 Security 4624 记录 Administrator 交互登录（类型 2），14:12:14 Hermes 网关在 Session 1 启动。CB1 重连并读回探针。用户确认没操作就进了桌面，未获得要求的 2 分钟未登录窗口；本轮只确认探针开机自启且进程早于该账户登录，不算通过登录界面远控验收。原采集脚本将 14:11:33.529 的 UMFD 系统账户事件误当成首个用户登录，复核以 4624 的目标账户为准。`AutoAdminLogon=0` 不能排除其他自动登录路径；ARSO 的 LSA 操作日志未启用，具体机制未确认。
验收决策：开机自启子项通过，先推进安卓原生主控；登录界面远控保留待验，不为本子项再重启 xj-f。临时探针和暂存目录已撤除。
