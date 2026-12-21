# S7.2 isolated two-machine Win32 drop-event check

Run from the logged-in xj-f Windows desktop, with the existing Windhawk compiler, FFmpeg shared build/import libraries and OpenSSL. Under Git Bash from the project root:

```bash
python -X utf8 -B tools/check_rtc_drop_lan.py \
  --peer Administrator@192.168.6.4 \
  --identity "$(cygpath -m "$HOME/.ssh/id_ed25519_remote")" \
  --controller AI9H365-880M --python C:/rtc/s63-trial/runtime/python.exe
```

AI9's existing Python and FFmpeg DLLs are read-only inputs; DLLs are hash-checked before copying into a single-use scratch directory. Requires the peer's known SSH host key and existing authorization for SSH reverse forwarding. The host opens and closes one Explorer window for its uniquely named scratch directory; do not cover it while the test runs. Neither end moves the pointer, touches the user clipboard, uses a daily launcher, installs anything or changes firewall rules.

On AI9, the test allocates an `HDROP` and posts `WM_DROPFILES` to a real HWND using the actual viewer `WndProc`, on a private Windows window station. Presentation geometry and readiness are fixture inputs, not live video. The viewer code writes its own mailbox record. Production mailbox consumption, mutual TLS with exact pins, session lease, drop range transfer, DXGI point mapping, Explorer resolver and no-overwrite publishing run without substitute implementations. The test replaces only clipboard sync with an idle lease connection and allowlists the two fixture destination directories after real Shell resolution. The TLS connection crosses machines through a temporary loopback SSH tunnel, not a production direct LAN listener.

## Result

- AI9H365-880M controller → xj-f controlled host: `S72_CROSS_MACHINE_PASS`.
- Explorer blank area and child-folder icon published to exactly the intended directories. Each Unicode-named file was 753,251 bytes and matched SHA-256 `584980226c3c2ae4adc065fb012aee357c947ae688665b429c9473db46394e3b`. Sources were unchanged.
- Black bar, waiting for a new frame generation, and stale frame made no host offers; file icon and same-name conflict were rejected; no unexpected writes remained.
- Host listener and SSH forward closed. Fixture window and scratch directories cleaned; AI9 daily entrypoint hashes matched before and after. Nine existing `test_rtc_drop*.py` tests also passed.

Subsequent reruns on AI9 and 147 both returned `S72_CROSS_MACHINE_PASS`; both temporary Explorer targets matched the same byte count and SHA-256. On 147 use the installed Python interpreter returned by `py.exe -3 -c "import sys; print(sys.executable)"` rather than AI9's embeddable Python path. The scratch package must include auxiliary modules imported by the production session, including `rtc_drop_reverse.py` even for the forward-only test.

This checks native message delivery, not a human Explorer drag gesture. OLE `DoDragDrop` tracks the real mouse/window and button state, so the test does not use it on a user's input desktop. The live viewer presentation, physical Explorer drag and Windows desktop-background destination over this path are not exercised.
