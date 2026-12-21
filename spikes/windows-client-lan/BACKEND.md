# Isolated Windows LAN backend

`python -B lan_backend.py CONFIG.json` (Python 3.11+ stdlib). This is a foreground sidecar supervised by the Windows UI. With `channels: null`, the bundled Windows Intel capture and input engine starts only after approval or correct password verification and stops on lease revocation. Explicit port mappings are for isolated fixtures only. Do not use v35 endpoints, configuration or private keys.

## Configuration

Base JSON shape (addresses and ports here are illustrative; replace the pin):

```json
{
  "device_code": "310000001",
  "listen": {"address": "127.0.0.1", "port": 41000},
  "tls": {"ca": "ca.pem", "cert": "device-a.pem", "key": "device-a.key"},
  "channels": {"http": 42000, "input": 42001, "cursor": 42002},
  "peers": {
    "310000002": {
      "address": "127.0.0.1", "port": 41010, "server_name": "device-b.trial",
      "pin": "REPLACE_WITH_64_HEX_CHARACTERS_OF_LEAF_CERT_SHA256"
    }
  }
}
```

- Codes are exactly nine ASCII digits and must match the UI arguments. Configure each side with its own TLS identity and the other side's code, listener address/port, certificate SAN name, and preverified DER leaf SHA-256. Both roles use one identity per device; use certificates valid for `serverAuth` and `clientAuth`. The CA and cert paths are relative to the config directory unless absolute. Use a noninteractive PEM key restricted to the running account. Do not ship the CA signing key, copy a device's private key to its peer, or trust pins supplied by an unauthenticated network peer.
- Listen on an explicit loopback or RFC1918 IPv4 address; wildcard and public addresses are rejected. Port `0` is permitted only for listening (fixture use). Peers are a static, one-to-one code-to-pin map. No discovery, automatic enrollment, or trust-on-first-use. Certificate rotation and removal require reconfiguration and restart.
- Engine ports are fixed, always dialed at `127.0.0.1`, and not started by the sidecar. The engine must itself bind every trial service to loopback and must not expose legacy UDP, alternate HTTP, input, or cursor listeners on the LAN. Disable viewer features that would use channels outside this list. Keep legacy v35 separate; this design cannot protect a bypass listener exposed by another process. Loopback and parent-process pipes assume trusted local software; they are not a boundary against another process on the same Windows host.

In managed mode the Windows trial starts the warm capture pool for the lease, on loopback HTTP without UDP. `/display-tabs` lists the DXGI output indices; `/live?n=<index>` subscribes to a fixed output and starts at a keyframe. The viewer can use `/output` to select the screen followed by the default `/live` subscription: the previous default subscription ends and reconnects, but capture keeps running. A detached HTTP window opens its own fixed `/live?n=<index>` subscription and sends the existing per-output routing preambles on separate input and cursor connections. Managed leases allow up to eight concurrent input and cursor attachments each; a single desktop input owner serializes injection and releases previous held input at handoff. This does not constitute foreground cross-device input acceptance.

The packaged `features` directory supplies the v35 Win32/OLE clipboard implementation. The optional `clipboard` boolean defaults to on when that module is packaged and off in a source-only fixture. The engine-only probe explicitly disables it. Text, supported DIB images and on-demand files share `RTC-CLIP-DATA/3`; a dedicated fourth mutual-TLS attachment is opened by the backend only after the grant, with no additional local proxy. Revoking the remote-control lease cancels sync on both sides. No access to the real clipboard is needed for the automated transport fixture.

`--with-audio --with-drop` includes the endpoint audio capture/Opus encoder, player and per-player Windows volume helper, and the forward-drop Shell resolver. `audio` and `drop` are optional booleans, enabled by default only in packages with the respective modules. The fifth attachment (index 4) streams Opus, and the sixth (index 5) accepts a single forward file transfer using the resumable protocol. Both require the same paired certificate and active grant as video/input; neither uses a v35 listener. The main UI owns a private scratch directory for controls and outbound drop records. A forward drop is staged at the physical screen point resolved by the receiving desktop, not at a default Downloads path. Reverse file drag-out is not enabled. The local protocol tests use synthetic audio and a temporary destination resolver; live playback and interactive Explorer gestures are separate checks.

## UI contract

Send ASCII lines terminated by LF or CRLF, with single spaces between tokens. Drain stdout continuously; never log commands containing passwords. No network frame or session token is surfaced through the pipe.

- `READY` means the TLS listener started. Approval requests are available whether or not a password is set. `PASSWORD <6digits>` enables password admission; `PASSWORD -` disables only that route. The backend keeps the current password in memory and checks it only for new password requests. `END` revokes an existing grant. Quit to stop accepting requests and shut down the listener.
- `CONNECT <devicecode> <6digits|->` starts password admission or requests local approval. Approval emits `REQUEST <devicecode>` at the controlled side. The UI sends `ACCEPT` or `REJECT` only for its current prompt and clears the prompt on `CLOSED`. One inbound or outbound attempt/session is allowed at a time. A pending request expires after 25 seconds; EOF or early control data cancels approval.
- `HOST` confirms the controlled side granted access. `VIEW <httpPort> <inputPort> <cursorPort>` is emitted on the controller after the grant and after all three ephemeral loopback proxies are bound. Start the viewer only then. `CLOSED` follows session cleanup. `END` ends a current or pending lease. `QUIT` or stdin EOF shuts down the child; no `CLOSED` is promised at process exit.
- `ERROR NOT_ADMITTED` (followed by `CLOSED`) intentionally combines remote denial, wrong password, pin mismatch and connection failure. Local errors are `UNKNOWN_DEVICE`, `BUSY`, `NO_REQUEST`, `BAD_COMMAND`, `BAD_CONFIG` and `BACKEND_IO`. Do not treat TLS establishment alone as permission to start the viewer.

The automatic WinForms backend adds the local full fingerprint to `READY`. Only the named, versioned OPEN path is accepted when the WinForms-provided local name is configured. After password verification or local approval, the endpoints exchange bounded UTF-8 labels over the authenticated control connection, before issuing the grant token. `HOST` and `VIEW` append `<peer-code> <peer-fingerprint-hex> <peer-name-base64>`. Labels come from the peer, not from UDP discovery, and are not used for authorization. There is no fallback to the unnamed OPEN path. Old pre-enrolled and source-only fixtures retain the short IPC events.

## Transport and verification

The single network listener requires TLS 1.2+ on all connections. Controller verifies the CA chain, hostname and pinned leaf before sending application credentials. The controlled side verifies the client chain and preconfigured leaf before reading a versioned request. Password attempts share rolling in-memory limits of five per paired certificate and twenty total per minute. An admitted control connection carries a heartbeat; EOF, bad frames, timeout, or local cancellation ends the lease. Each channel attachment uses fresh mutual TLS plus the live grant's random 32-byte token and the same owner pin. There are up to eight HTTP streams and one each for input, cursor and clipboard. There is no arbitrary forwarding, UDP, or plaintext network fallback. Authenticated peer data is opaque to the media relay; clipboard is handled directly by the backend and the downstream engine validates its own protocol and releases held input on disconnect. EOF closes the full relay rather than supporting TCP half-close. Handshake deadlines bound idle handshakes; this is not intended as a public or denial-of-service hardened service.

Design references: local `tools/rtc_pairing.py` for explicit pinned admission, and RustDesk `104ef2a` `src/client.rs:875` / `src/server/connection.rs:2680` for secure connection and application login separation. This sidecar uses TLS and does not carry over optional insecure paths.

Run `python -B -W error::ResourceWarning -m unittest -v test_lan_backend` from this directory. Tests launch real Windows sidecar processes and use actual pinned TLS over ephemeral loopback TCP with a temporary CA. The downstream endpoints are synthetic; no desktop capture, cursor movement, Windows input injection, v35 access, or deployment occurs. Cross-device connectivity, actual trial engine/viewer integration, and foreground video/input remain separate acceptance gates.


## Nine-digit WinForms contract (`numeric: true`)

The numeric mode is separate from the legacy ASCII examples above. `READY <local-full-SPKI>` is emitted only after protected startup and broker identity verification. A generation (`g`) is a positive canonical 31-bit decimal: the UI starts at even `2` for outbound and increments by two; the broker provides distinct odd inbound values. Every attempt event and command below uses `g`. A conflicting inbound event while outbound discovery owns the sidecar is retired by its **own** generation; if the broker already reserved that inbound attempt when a dial arrives, the broker returns scoped busy rather than stealing the slot or retrying. When the sidecar already has an inbound owner, a new UI CONNECT gets only its own busy/error and close. Neither outcome restarts the listener.

- `PASSWORD <revision> <6digits|->` is independent of the lease. After DPAPI persistence (or reuse of an existing record) and Go application, `PASSWORD_APPLIED <revision> <0|1>` reports effective state; `PASSWORD_FAILED <revision>` keeps password admission off without stopping manual approval. Old acknowledgments never set current UI state.
- `CONNECT <g> <nineDigits> <6digits|-> [full-pin]`. Only the current `REQUEST <g> <comparison> <prompt-id>` or `VERIFY <g> <comparison> <prompt-id>` can be answered with `CONFIRM <g> <prompt-id> <comparison>`; `REJECT <g> <prompt-id>` is for an inbound prompt. A cancelled/stale answer cannot admit another attempt.
- `HOST_PREPARE <g>` asks the UI to confirm it still owns that incoming attempt and the appropriate local consent or applied password state. The UI sends `HOST_READY <g>`; only then does the sidecar start the authenticated host's engine. `VIEW_PREPARE <g> <http> <input> <cursor> <peer-code> <full-pin> <name-base64>` lets the UI validate the attempt and launch the owned viewer. That process must be alive and its own top-level window responsive before `VIEW_READY <g>`. Its loopback sockets may wait in a bounded queue; they cannot open broker channels during preparation.
- Final `HOST <g> <peer-code> <full-pin> <name-base64>` and `VIEW <g> <http> <input> <cursor> <peer-code> <full-pin> <name-base64>` follow bilateral readiness and local binding. WinForms writes history/selected credentials only after matching final success. Optional workers start only after the final local lease publication. No claim of decoded pictures is made by the viewer-ready acknowledgement.
- `END <g>` revokes only that attempt. `ERROR <g> <reason>` (including `BUSY`, `TRUST_STORE`, `ENGINE_START`, `VIEW_START` and `NOT_ADMITTED`) is followed by that generation's `CLOSED <g>`; stale errors and terminals cannot change the active UI. Protocol corruption or pipe loss is not a scoped attempt error. Global startup/transport failures may emit unscoped `ERROR` and exit. `QUIT` still stops the sidecar.

For local source integration only, compile the broker to a scratch path, then run `python -B probe_numeric_bundle.py . --source-broker <scratch-broker.exe> --scratch <short-scratch-directory>`. This stages source and uses disposable loopback listeners/identities and synthetic workers; it builds no ZIP. The offscreen UI check is separate (`python -B build.py --check`). Do not run the existing cross-machine QA driver against this new contract until that driver has been updated and separately authorized.
