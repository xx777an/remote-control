# Pinned viewer queue to a real Shell landing (QA only)

**Do not run the pair recipe without current authorization and an exclusive, unlocked `WinSta0/Default` console on both machines.** Scope: xj-f controller (`192.168.6.2`) → 126k-47lp receiver (`192.168.6.146`), output 0. It is not a deployment. Do not substitute AI9, 147, an SSH tunnel for the data path, or the daily installation. The helper will not open, move, activate, or close Explorer. It uses one dedicated operator-prepared Explorer window and shows only its own nonactivating test viewers. No Explorer drag is performed.

Candidate: `out/RemoteClientLanTrial-two-way-audio-drop-rebuild-qa.zip`, SHA-256 `7fc387eed0e4848f6efc197d3e937891c73621533835fdba3a283f5de841e04f`. Shipped viewer SHA-256 `2b2a25153d5b88398e8a45afc71c12dae0cef21cc094314d37bf2a2165f90e8e`.

## Safe local verification (no real peer or visible desktop)

From `C:/hermes/projects/remote-control/spikes/windows-client-lan`:

```bash
python -B -m unittest -v test_probe_forward_drop_pair_auto test_forward_drop_qa test_probe_pair_attachments
```

The loopback test extracts the pinned archive, uses its actual backends and drop modules, and admits a lease over pinned mTLS with two ephemeral identities. The test alone writes a synthetic mailbox record and substitutes the Shell return value. The shipped parser, mailbox watcher, attachment, resumable protocol and Windows staging/publish run as shipped. It proves wrong source/point and stale record rejection, exact `753251` bytes, repeated-name rejection, the unchanged source and destination, and lease/mailbox/proxy/resume-state teardown.

To rerun the native isolation control, from the project root:

```bash
python -B tools/check_lan_viewer_drop_queue.py \
  --archive spikes/windows-client-lan/out/RemoteClientLanTrial-two-way-audio-drop-rebuild-qa.zip \
  --compiler 'C:/Program Files/Windhawk/Compiler/bin/clang++.exe'
```

The isolated control parsed the HDROP; its own Present returned `0x087A0001` (`DXGI_STATUS_OCCLUDED`). The pinned candidate's backbuffer decoded, but the candidate issued no queue verdict and created no `pending`; expected result is `BLOCKED` (exit 1) with scratch removed. Do not weaken the viewer gates or treat the control's Present result as a measured candidate HRESULT. The previous `out/qa-drop-visible-xjf-rebuild.log` proves actual viewer queue creation only; it is not from the same run as the TLS test.

## Later, separately authorized pair run

Use Git Bash on xj-f, from `C:/hermes/projects/remote-control/spikes/windows-client-lan`. Requires the pre-enrolled strict SSH host key/identity for 126k-47lp, rights to stage the isolated pair and its run-specific receiver firewall rule/task, Python with Pillow on xj-f, and OpenSSL. No SSH or peer operation is needed for the local tests above.

```bash
export RTC_TRIAL_PEER_NAME=126k-47lp RTC_TRIAL_PEER_IP=192.168.6.146
run_id=$(date +%Y%m%d-%H%M%S)
receipt="out/qa-forward-auto-$run_id.json"
python -B probe_forward_drop_pair_auto.py --prepare-pair "$receipt"
```

1. Require `FORWARD_AUTO_PREPARED` and record the printed receiver directory ending in `/qa-forward-drop-shell`. Preparation stages and verifies the candidate and disposable TLS identities; it does not start a lease, firewall rule, task or window.
2. On the authorized 126k-47lp test console, open **that parent directory** in one dedicated Explorer window, in an unobscured part of DXGI output 0. Leave `qa-forward-drop-target` visible as a folder item; do not navigate into it. Leave the item in the content area, not under the pointer/tooltips. No source Explorer or mouse gesture is needed. The receiver only reads this existing location and refuses if the exact pinned resolver cannot identify the folder item. Close this manually opened fixture window yourself when done; do not close any pre-existing Explorer window or tab.
3. On xj-f, from the same active console, use a nonmaximized command window with a free work-area corner. Give both consoles at least 15 seconds without input. Launch once:

```bash
set -o pipefail
sleep 16
python -B probe_forward_drop_pair_auto.py --run-visible-pair "$receipt" \
  2>&1 | tee "out/qa-forward-auto-$run_id.log"
```

The workflow is bounded: the receiver accepts only the staged certificate, grants one test lease, and uses its actual DXGI mapping plus `features/resolve.exe` for both attempts. There are **two** owned native `WM_DROPFILES` posts under that lease: initial copy and same-name rejection. The helper never creates, replaces or replays `pending`. It gates the shipped watcher on the exact decoded picture mapping, the candidate's `file drop: queued` verdict, and the single fixture source. The receiver must resolve the actual mapped point to its pinned `qa-forward-drop-target` directory, with exactly the allowed basename and length; there is no output fallback. The viewer input socket terminates on local loopback only. No capture, audio, clipboard, remote input, focus stealing, or production configuration changes.

Require `viewer_queued` then `DROP_COPIED`, a second `viewer_queued` then `DROP_REJECTED`, `FORWARD_AUTO_CLEAN` for both sides, and the final `FORWARD_AUTO_PAIR_PASS` with identical mapped points and SHA-256 `584980226c3c2ae4adc065fb012aee357c947ae688665b429c9473db46394e3b`. Missing proof or occlusion is a failed/blocked probe, not an invitation to repost or relax preconditions. If interrupted or staging is abandoned, after the runner has stopped and with the same scoped environment, use the exact receipt (not an older run):

```bash
python -B clean_pair_trial.py "$receipt"
```

Require both sides to report `stage=False processes=0 listeners=0 rules=0 tasks=0`. The manually opened Explorer window is not included in that resource count. No real-console execution of this pair recipe was performed as part of local verification. It still needs the authorized consoles for current presentation, real Shell hit/landing and direct LAN. Even a pair pass does not prove physical Explorer/OLE drag, WinForms UI routing, live capture, another direction, or daily use.
