# Windows nine-digit first-contact primitives

Windows Go library (`local/rtc-firstcontact9`); source-only and not wired into the Python sidecar. It consumes an already connected raw `net.Conn`, does its own TLS 1.3 negotiation and admission, and returns the admitted stream backed by that **same** socket. It does not dial, listen, discover peers, persist trust or run an engine. There is no local bridge or legacy fallback.

## Call boundary

| Call | Owner and contract |
| --- | --- |
| `PinForKey(ed25519.PublicKey)` | Use the full SHA-256 of DER SPKI. Do not substitute the old leaf hash, device code, or a discovery pin. Verified continuity survives certificate renewal with the same key. |
| `Register(code, hostPin, password)` | Controlled endpoint only, for a locally provisioned or changed six-ASCII-digit password. `Registration.MarshalBinary` / `ParseRegistration` support restart; the blob is password-equivalent secret material. Seal it in the existing user-protected credential store, clear temporary byte buffers, and do not log or send it. |
| `NewHost(HostConfig)`, `Host.SetPassword`, `Host.Close` | Existing owner supplies the Ed25519 TLS identity, local prompts channel, optional local controller pin policy, attachment permission bitmask and one stable absolute budget path under an existing ACL-protected directory on a local disk. There must be one ledger for the host, not one per locator, peer or listener. Keep the same registration on restart or re-enable of the same password. Pass `nil` to disable password; it does not close an already admitted session. Do not silently fall back to a prior registration if a rotation or storage write fails. |
| `Host.Accept(ctx, raw)` | Dispatch only a successful result: either `*Session` (control) or `*Channel` (attachment), never both. The function owns the raw socket even on denial. `HostConfig.AllowController` is an optional fast, thread-safe trusted policy hook for expected/known controller pins; nil still requires cryptographic proof and the appropriate session admission. |
| `Connect(ctx, raw, ClientConfig)` | One explicit attempt against one selected candidate. Pass `ExpectedHost` for remembered continuity, never a discovery result. Retrieve any saved password only by that prior full pin. Do not try multiple candidates or auto-retry/fall back. `Session.Peer()` is evidence of verified identity for the live session; the caller may persist it only after a successful application open, separate from history and saved passwords. |
| `Prompt.Comparison`, `Confirm`, `Reject`, `Done` | Keep a buffered local-only prompt queue open while calls may post. Display the complete 26-character comparison and require explicit confirmation using the value obtained independently from the other device. Never self-fill, shorten or send the comparison on the candidate connection. A mismatch is a denial; dismiss promptly when `Done` is closed. Approve mode remains available with password off; this version always requires both comparisons, including for a pinned host. |
| `Session.Read`, `Write`, `Done`, `Close`, `Session.Attach(ctx, raw, id)` | Consume the control stream continuously and enforce an application heartbeat/idle deadline. `Done` means revoked; `Close` revokes and closes associated attachments. `Attach` uses a fresh raw connection and requires an active lease, expected host pin and a channel ID allowed by the host. `Channel` exposes `ID`, `Peer`, `Read`, `Write`, `Done`, `Close`. Stop workers on revocation; this API does not replace application teardown. |

Keep pre-admission sockets out of viewer, capture, clipboard, audio, input and file workers. Admission context deadlines cover handshakes only; closing the returned session revokes an admitted session. Stream read-ahead is one 16 KiB buffer, so abandoned unread data can delay observing remote EOF until the application drains it; the application heartbeat remains necessary. No module-level persistent trust or password UI policy is implied by a fingerprint.

## Security behavior and limits

- The nine ASCII digits (leading zero allowed) are a routing selector. TLS requires new ALPN `rtc-device9/1`, TLS 1.3 without resumption, an Ed25519 self-signed current non-CA leaf and possession of its key. Known host pins are compared before application data; no outbound TLS client certificate is configured. The TLS exporter is from the actual connection (RFC 9266). Protocol/mode, locator and both peer roles are separated by exporter-bound transcripts and explicit domain labels.
- Password mode uses RFC 9807 OPAQUE-3DH, the pinned library's Ristretto255/SHA-512 and Argon2id defaults, local-only registration and proof of the initiating endpoint's Ed25519 key. There is no wire path for a raw password. A wrong, disabled or stale password fails without prompting. A shared or disclosed password cannot distinguish two previously unbound endpoints holding it; use an authenticated first binding if that distinction is necessary.
- Approval mode needs both local decisions for one live connection. The 128-bit comparison is exporter-derived and never sent on that connection. A one-time random grant receipt must complete before application streams are returned. Attachments re-check a fresh exporter-bound controller proof, full pins, lease token and permission. No lease/attachment survives control closure or explicit revocation.
- The host permits at most 16 in-flight pre-admission sockets, one pending approval and one active control lease. The Windows ledger uses an exclusive handle and flushed same-volume replacement; a password attempt is reserved before PAKE input parsing/evaluation. The budget is five password starts per rolling minute and ten failed/abandoned exchanges per locally selected registration; admission receipt refunds only its own debit. Approval has a separate eight-starts/minute budget. Crashes conservatively retain debits; restart and ordinary success do not reset the respective burst/failure counts. Bad ledger data and backwards clock steps fail closed. An unauthenticated LAN peer can deny availability by consuming these bounded allowances; no unlimited password retries, even for known devices.

## Reproduce (Windows amd64)

```bash
cd C:/hermes/projects/remote-control/spikes/windows-client-lan/firstcontact9
export CGO_ENABLED=0
export RTC9_FIXTURE_PYTHON=$(python -B -c 'import sys; print(sys.executable)')
go mod verify
go build -trimpath -mod=readonly ./...
go vet ./...
go test -shuffle=on -count=3 -timeout=70s ./...
go test -count=1 github.com/bytemare/opaque/...
govulncheck -test -show verbose ./...
```

The opt-in identity test runs the existing Python identity provisioner only in throwaway profiles, then loads the resulting PEM keys across the Go boundary for a positive first contact and negative pin mismatch. Ordinary tests have no Python dependency. All network tests use ephemeral loopback and synthetic application bytes. The race run used Go with `CGO_ENABLED=1` and Windhawk LLVM 20 (`CC=clang-20.exe`, its `bin` on PATH, `CGO_CFLAGS='-target x86_64-w64-mingw32'`, `CGO_LDFLAGS='-target x86_64-w64-mingw32 -fuse-ld=lld'`); production build requires no C toolchain or Python TLS extension.

Verified with Go 1.26.11, `github.com/bytemare/opaque` v0.18.0 (MIT), `golang.org/x/sys` v0.49.0, `golang.org/x/crypto` v0.58.0 and the checked `go.sum`. The exact packaged Python archive (CPython 3.14.7 / OpenSSL 3.5.7) has no `SSLObject.export_keying_material` in isolation; the development interpreter (3.14.9 / OpenSSL 3.5.9) also lacks it. The Go TLS owner removes that runtime dependency. `govulncheck -test` reported zero reachable or imported-package advisories and one module-only advisory (`GO-2026-5932`, unused OpenPGP). The OPAQUE library says it lacks an independent audit; upstream tests and a reachable-call advisory scan do not replace review. Before deployment the integration must broker only already-admitted streams over inherited anonymous pipes or reviewed authenticated/ACL-protected IPC, bind real worker lifetimes to the lease, disable reachable legacy paths, and pass same-package two-machine consent and teardown checks. Do not treat this source module or the test executable as a signed release artifact.
