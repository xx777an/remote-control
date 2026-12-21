# Secure LAN trial — native WinForms frontend

From this directory on Windows, using .NET Framework `csc.exe` and Python:

```text
python -B build.py --check
```

This compiles the GUI to `out/RemoteClientLanTrial.exe` and checks the actual WinForms controls with off-screen windows, real redirected pipes, a scripted backend, a stand-in viewer and a temporary DPAPI store. `python -B build.py` builds without the check. No installation or daily-launcher changes are made.

`python -B package_trial.py --with-auto-identity` assembles the portable engineering ZIP. The no-argument entry finds the bundled runtime, backend and viewer relative to the executable and generates an independent identity in the current Windows account, without pre-enrolling each device. The archive contains no device credentials. The variant without `--with-auto-identity` is a pre-enrolled fixture, not a second deliverable. On an interactive test machine, `--engine-check` exercises both grant modes against the bundled engine and decoder over loopback TLS without sending input or opening the viewer.

For a rebuilt candidate, use a new `--output-name RemoteClientLanTrial-<version>.zip` in `out/`, `--with-audio --with-drop`, and point `RTC_TRIAL_VIEWER_DIR` / `RTC_TRIAL_COMBINED_ENCODER` at the verified viewer directory and matching Intel/NVIDIA encoder artifacts. Keep the source build's FFmpeg DLLs next to the combined encoder for comparison. The volume helper and Shell drop resolver are compiled from source. Only the viewer and named FFmpeg libraries are staged from the viewer folder. All extraction checks run before the final filename is published, and a build never overwrites a previous archive.

Explicit trial invocation (quote paths containing spaces):

```text
out\RemoteClientLanTrial.exe <python.exe> <lan_backend.py> <config.json> <local-device-code> <trial-ffdec_client.exe>
```

The local code must exactly match `device_code` in the supplied configuration. Pre-enrolled fixtures use nine digits; the existing auto-identity transport still uses a 26-character public identity code until numeric first-contact verification is integrated. The supplied viewer must have its matching DLLs. Use `channels: null` for the managed engine. Legacy explicit port mappings are only for development fixtures; the package does not use v35 services.

The same window can initiate either password admission or a consent request. On first run it generates a random six-digit local password and stores it with Windows DPAPI CurrentUser. The operator can set a different password, regenerate it, or disable password admission; the setting stays in effect after restart. A correct password permits direct connection only when enabled. An application for approval still requires local acceptance when the password is either enabled or disabled; rejecting it grants nothing. Closing the window stops receiving connections. The backend remains responsible for peer verification, admission and lease revocation.

The GUI talks to the backend only via child stdio. A `VIEW` for a pending request is needed before the viewer starts, and the viewer receives only validated `127.0.0.1` endpoints. Closing the viewer ends the lease. The window only closes the viewer it started. Passwords go through redirected stdin, not argv or logs. On admitted connections only, the user may opt to remember the peer code and, for password admission, the peer password. The password is encrypted with Windows DPAPI CurrentUser under `%LOCALAPPDATA%\RemoteClientLanTrial\credentials\<local-device-code>`. Forget removes that peer's stored password and its last-device entry if applicable.

The left connection history lists device names reported by authenticated peers after successful inbound or outbound sessions. It persists separately by local identity and deduplicates by the full peer fingerprint, not by name or device code. Selecting a row fills the target code only; it does not connect, remember or expose a password. Clearing manually saved credentials does not remove history. Device names are labels, not proof of identity.

The UI fixture validates handoff and lifecycle, not TLS, the real viewer's rendering, remote input, or cross-machine operation.
