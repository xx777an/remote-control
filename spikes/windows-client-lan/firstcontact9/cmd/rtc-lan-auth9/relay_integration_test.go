package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"encoding/hex"
	"fmt"
	"io"
	"net"
	"testing"
	"time"

	fc "local/rtc-firstcontact9"
)

func dialTestTCP(t *testing.T, port any) net.Conn {
	t.Helper()
	raw, err := net.DialTimeout("tcp4", fmt.Sprintf("127.0.0.1:%v", port), testWait)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { raw.Close() })
	return raw
}

func awaitClosed(t *testing.T, raw net.Conn) {
	t.Helper()
	if err := raw.SetReadDeadline(time.Now().Add(testWait)); err != nil {
		t.Fatal(err)
	}
	var b [1]byte
	if n, err := raw.Read(b[:]); n != 0 || err == nil {
		t.Fatal("unexpected application byte instead of TCP closure")
	} else if e, ok := err.(net.Error); ok && e.Timeout() {
		t.Fatal("TCP did not close")
	}
}

func enableAndConnect(t *testing.T, host, view *child, h, v fixtureIdentity, hr, vr record) {
	t.Helper()
	host.send(record{"op": "password", "registration": host.register()})
	view.connect(hr["port"], h.code, "000009", hr["pin"])
	host.peer("host_pending", v, vr)
}

func TestRegisteredPeerCannotAttachBeforeHostReady(t *testing.T) {
	exe := buildBroker(t)
	h, v := testIdentity(t, "001234567", "Host"), testIdentity(t, "765432100", "Probe")
	host := launch(t, exe)
	hr := host.start(h)
	host.send(record{"op": "password", "registration": host.register()})
	identity, err := tls.LoadX509KeyPair(v.cert, v.key)
	if err != nil {
		t.Fatal(err)
	}
	raw := dialTestTCP(t, hr["port"])
	ctx, cancel := context.WithTimeout(t.Context(), testWait)
	defer cancel()
	s, err := fc.Connect(ctx, raw, fc.ClientConfig{Code: h.code, Mode: fc.Password, Password: []byte("000009"), Key: identity.PrivateKey.(ed25519.PrivateKey)})
	if err != nil {
		t.Fatal(err)
	}
	defer s.Close()
	if _, err := s.Write(append([]byte("R9B2"+v.code+"\x05"), "Probe"...)); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() { _, err := io.ReadFull(s, make([]byte, 14+len(h.name))); done <- err }()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-ctx.Done():
		t.Fatal("missing metadata")
	}
	host.next("host_pending")
	if ch, err := s.Attach(ctx, dialTestTCP(t, hr["port"]), 0); err == nil || ch != nil {
		t.Fatal("same authenticated lease attached before host_ready")
	}
	host.quiet()
	host.send(record{"op": "host_ready"})
	// A peer may request an attachment as soon as it observes the wire ACK.
	if err := raw.SetReadDeadline(time.Now().Add(testWait)); err != nil {
		t.Fatal(err)
	}
	var frame [1]byte
	for {
		if _, err := io.ReadFull(s, frame[:]); err != nil {
			t.Fatal("missing readiness ACK", err)
		}
		if frame[0] == 'P' {
			break
		}
		if frame[0] != 'H' {
			t.Fatal("unexpected control frame")
		}
	}
	if ch, err := s.Attach(ctx, dialTestTCP(t, hr["port"]), 0); err == nil || ch != nil {
		t.Fatal("host preparation admitted a stream before viewer readiness")
	}
	if _, err := s.Write([]byte{'V'}); err != nil {
		t.Fatal(err)
	}
	for frame[0] != 'R' {
		if _, err := io.ReadFull(s, frame[:]); err != nil {
			t.Fatal("missing final readiness", err)
		}
	}
	// The host must not publish or open an attachment until the viewer
	// acknowledges the same committed lease.
	host.quiet()
	if ch, err := s.Attach(ctx, dialTestTCP(t, hr["port"]), 0); err == nil || ch != nil {
		t.Fatal("attachment admitted before controller accepted commit")
	}
	if _, err := s.Write([]byte{'A'}); err != nil {
		t.Fatal(err)
	}
	host.next("host_commit")
	host.send(record{"op": "activate"})
	for frame[0] != 'F' {
		if _, err := io.ReadFull(s, frame[:]); err != nil {
			t.Fatal("missing commit acknowledgment", err)
		}
	}
	ch, err := s.Attach(ctx, dialTestTCP(t, hr["port"]), 0)
	if err != nil {
		t.Fatal("ready lease did not accept the same channel", err)
	}
	defer ch.Close()
	host.next("host")
	offer := host.next("offer")
	host.send(record{"op": "refuse", "id": offer["id"]})
	host.next("attach_failed")
	select {
	case <-ch.Done():
	case <-ctx.Done():
		t.Fatal("refused stream did not close")
	}
	host.quiet()
}

func TestApprovalRejectCancelAndConfirm(t *testing.T) {
	host, view, h, v, hr, vr := testPair(t)
	prompts := func() (record, record) {
		view.connect(hr["port"], h.code, "-", hr["pin"])
		hp, vp := host.next("prompt"), view.next("prompt")
		comparison, ok := hp["comparison"].(string)
		if !ok || len(comparison) != 26 || comparison != vp["comparison"] || hp["role"] != "host" || vp["role"] != "view" {
			t.Fatal("missing complete comparison")
		}
		return hp, vp
	}
	hp, vp := prompts()
	host.send(record{"op": "reject", "id": hp["id"]})
	host.next("closed")
	view.next("denied")
	view.next("closed")
	// Cancel a later attempt, after the controller has already confirmed.
	hp, vp = prompts()
	view.send(record{"op": "confirm", "id": vp["id"], "comparison": hp["comparison"]})
	view.send(record{"op": "end"})
	view.next("closed")
	host.next("closed")
	stale := hp
	hp, vp = prompts()
	view.send(record{"op": "confirm", "id": vp["id"], "comparison": hp["comparison"]})
	host.send(record{"op": "confirm", "id": stale["id"], "generation": stale["generation"], "comparison": vp["comparison"]})
	// A separate unauthenticated LAN probe must not close the pending approval.
	probe := dialTestTCP(t, hr["port"])
	probe.Write([]byte("unrelated"))
	awaitClosed(t, probe)
	host.quiet()
	view.quiet()
	host.send(record{"op": "confirm", "id": hp["id"], "comparison": vp["comparison"]})
	host.peer("host_pending", v, vr)
	host.send(record{"op": "host_ready"})
	commitPair(host, view)
	host.peer("host", v, vr)
	view.peer("view", h, hr)
}

func TestHostReadinessDeadline(t *testing.T) {
	t.Parallel()
	host, view, h, v, hr, vr := testPair(t)
	enableAndConnect(t, host, view, h, v, hr, vr)
	start := time.Now()
	select {
	case r := <-host.events:
		if r["event"] != "closed" || time.Since(start) < 10*time.Second {
			t.Fatal("host closed before the native startup allowance or published without ACK")
		}
	case <-time.After(28 * time.Second):
		t.Fatal("unacknowledged host did not expire")
	}
	view.next("denied")
	view.next("closed")
	host.send(record{"op": "host_ready"})
	host.quiet()
}

type testEndpoint struct {
	l    *net.TCPListener
	a, b [32]byte
}

func makeEndpoint(t *testing.T) *testEndpoint {
	t.Helper()
	l, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { l.Close() })
	e := &testEndpoint{l: l}
	rand.Read(e.a[:])
	rand.Read(e.b[:])
	return e
}

func (e *testEndpoint) command(op string, id any, typ int) record {
	return record{"op": op, "id": id, "type": typ, "port": e.l.Addr().(*net.TCPAddr).Port, "a": hex.EncodeToString(e.a[:]), "b": hex.EncodeToString(e.b[:])}
}

func (e *testEndpoint) accept(t *testing.T) net.Conn {
	t.Helper()
	if err := e.l.SetDeadline(time.Now().Add(testWait)); err != nil {
		t.Fatal(err)
	}
	local, err := e.l.AcceptTCP()
	if err != nil {
		t.Fatal("expected private TCP dial", err)
	}
	t.Cleanup(func() { local.Close() })
	if err := e.l.Close(); err != nil {
		t.Fatal(err)
	}
	var proof [32]byte
	local.SetDeadline(time.Now().Add(testWait))
	if _, err := io.ReadFull(local, proof[:]); err != nil || proof != e.a {
		t.Fatal("local proof A wrong or missing")
	}
	return local
}

func assertNoDial(t *testing.T, e *testEndpoint) {
	t.Helper()
	if err := e.l.SetDeadline(time.Now().Add(150 * time.Millisecond)); err != nil {
		t.Fatal(err)
	}
	c, err := e.l.AcceptTCP()
	if c != nil {
		c.Close()
		t.Fatal("unauthorized local dial")
	}
	if e, ok := err.(net.Error); !ok || !e.Timeout() {
		t.Fatal("invalid no-dial fixture", err)
	}
}

func relay(t *testing.T, from, to net.Conn, payload []byte) {
	t.Helper()
	done := make(chan error, 1)
	go func() { _, err := from.Write(payload); done <- err }()
	got := make([]byte, len(payload))
	if _, err := io.ReadFull(to, got); err != nil || !bytes.Equal(got, payload) {
		t.Fatal("relay byte mismatch", err)
	}
	if err := <-done; err != nil {
		t.Fatal(err)
	}
}

func TestBridgesRequireBothLocalProofsAndDieOnIPCEOF(t *testing.T) {
	host, view, h, v, hr, vr := testPair(t)
	enableAndConnect(t, host, view, h, v, hr, vr)
	blocked := makeEndpoint(t)
	view.send(blocked.command("attach", 100, 0))
	view.next("attach_failed")
	assertNoDial(t, blocked)
	host.send(record{"op": "host_ready"})
	commitPair(host, view)
	view.peer("view", h, hr)

	// Open two channels of the same app type without waiting for the first to close.
	var peers [2][2]net.Conn
	for i := range peers {
		ve, he := makeEndpoint(t), makeEndpoint(t)
		view.send(ve.command("attach", i+101, 0))
		if i == 0 {
			host.peer("host", v, vr)
		}
		o := host.next("offer")
		if o["type"] != float64(0) {
			t.Fatal("wrong logical channel")
		}
		host.send(he.command("bridge", o["id"], 0))
		vs, hs := ve.accept(t), he.accept(t)
		if _, err := vs.Write(ve.b[:]); err != nil {
			t.Fatal(err)
		}
		if i == 0 {
			// Queue data on the authenticated view side, but the controlled stream
			// must not expose it to the local endpoint before its proof B.
			if _, err := vs.Write([]byte("queued")); err != nil {
				t.Fatal(err)
			}
			hs.SetReadDeadline(time.Now().Add(175 * time.Millisecond))
			var b [1]byte
			if n, err := hs.Read(b[:]); n != 0 {
				t.Fatal("engine received pre-proof data")
			} else if e, ok := err.(net.Error); !ok || !e.Timeout() {
				t.Fatal("expected quiet endpoint", err)
			}
			hs.SetReadDeadline(time.Now().Add(testWait))
		}
		if _, err := hs.Write(he.b[:]); err != nil {
			t.Fatal(err)
		}
		if i == 0 {
			b := make([]byte, 6)
			if _, err := io.ReadFull(hs, b); err != nil || string(b) != "queued" {
				t.Fatal("queued bytes not relayed after proof")
			}
		}
		peers[i] = [2]net.Conn{vs, hs}
	}

	probe := dialTestTCP(t, hr["port"])
	probe.Write([]byte("not authenticated"))
	awaitClosed(t, probe)
	host.quiet()
	view.quiet()
	for i, p := range peers {
		relay(t, p[0], p[1], bytes.Repeat([]byte{byte(i), 0xff, 0x0a}, 24000))
		relay(t, p[1], p[0], []byte{byte(i), 1, 0, 0xff})
	}
	view.in.Close() // abrupt parent departure, not RPC end or quit.
	host.next("closed")
	for _, p := range peers {
		awaitClosed(t, p[0])
		awaitClosed(t, p[1])
	}
	select {
	case <-view.pidDone:
		if view.err != nil {
			t.Fatal(view.err)
		}
	case <-time.After(testWait):
		t.Fatal("IPC EOF did not stop broker")
	}
}

func TestWrongProofDoesNotBridgeOrRevokeControl(t *testing.T) {
	host, view, h, v, hr, vr := testPair(t)
	enableAndConnect(t, host, view, h, v, hr, vr)
	host.send(record{"op": "host_ready"})
	commitPair(host, view)
	host.next("host")
	view.next("view")
	ve, he := makeEndpoint(t), makeEndpoint(t)
	view.send(ve.command("attach", 101, 3))
	o := host.next("offer")
	host.send(he.command("bridge", o["id"], 3))
	vs, hs := ve.accept(t), he.accept(t)
	if _, err := vs.Write(ve.b[:]); err != nil {
		t.Fatal(err)
	}
	if _, err := vs.Write([]byte("do not disclose")); err != nil {
		t.Fatal(err)
	}
	if _, err := hs.Write(he.a[:]); err != nil {
		t.Fatal(err)
	}
	host.next("attach_failed")
	awaitClosed(t, hs)
	awaitClosed(t, vs)
	host.quiet()
	view.quiet()
	host.send(record{"op": "end"})
	host.next("closed")
	view.next("closed")
}
