package firstcontact9

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/tls"
	"errors"
	"io"
	"net"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func await[T any](t *testing.T, ch <-chan T) T {
	t.Helper()
	select {
	case v := <-ch:
		return v
	case <-time.After(5 * time.Second):
		t.Fatal("fixture did not finish")
	}
	var zero T
	return zero
}

func connectPassword(t *testing.T, h *Host, key ed25519.PrivateKey) (*Session, *Session) {
	t.Helper()
	a, b := link(t)
	out := accept(t, h, b)
	p := h.Pin()
	s, e := Connect(t.Context(), a, ClientConfig{Code: fixtureCode, Mode: Password, Password: []byte("000009"), Key: key, ExpectedHost: &p})
	r := await(t, out)
	if e != nil || r.err != nil || s == nil || r.session == nil {
		t.Fatalf("controller=%v host=%v", e, r.err)
	}
	t.Cleanup(func() { s.Close(); r.session.Close() })
	return s, r.session
}

func noAdmission(t *testing.T, r admissionResult) {
	t.Helper()
	if !errors.Is(r.err, ErrDenied) || r.session != nil || r.channel != nil {
		t.Fatalf("unexpected admission: %+v", r)
	}
}

func TestPasswordDenialsNeverPromptOrOpen(t *testing.T) {
	for _, tc := range []struct {
		name, code, password string
		enabled, wrongPin    bool
	}{
		{"wrong password", fixtureCode, "000008", true, false},
		{"password disabled", fixtureCode, "000009", false, false},
		{"wrong locator", "000123457", "000009", true, false},
		{"unexpected pin", fixtureCode, "000009", true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			p := make(chan *Prompt, 1)
			h, pin, _ := hostFixture(t, tc.enabled, p)
			_, key, wrong := identity(t)
			if tc.wrongPin {
				pin = wrong
			}
			a, b := link(t)
			result := accept(t, h, b)
			s, e := Connect(t.Context(), a, ClientConfig{Code: tc.code, Mode: Password, Password: []byte(tc.password), Key: key, ExpectedHost: &pin, Prompts: p})
			if s != nil || !errors.Is(e, ErrDenied) {
				t.Fatalf("unexpected controller admission: %v", e)
			}
			noAdmission(t, await(t, result))
			select {
			case <-p:
				t.Fatal("password path fell back to prompt")
			default:
			}
			h.mu.Lock()
			defer h.mu.Unlock()
			if h.active != nil {
				t.Fatal("failed path created lease")
			}
		})
	}
}

func TestNoTLSClientCertificateOrApplicationOnPinMismatch(t *testing.T) {
	cert, _, _ := identity(t)
	_, clientKey, pin := identity(t)
	a, b := link(t)
	server := baseTLS()
	server.Certificates = []tls.Certificate{cert}
	server.ClientAuth = tls.RequestClientCert
	exit := make(chan bool, 1)
	go func() {
		c := tls.Server(b, server)
		_ = b.SetDeadline(time.Now().Add(3 * time.Second))
		var one [1]byte
		if c.Handshake() != nil {
			exit <- len(c.ConnectionState().PeerCertificates) == 0
			return
		}
		n, _ := c.Read(one[:])
		exit <- n == 0 && len(c.ConnectionState().PeerCertificates) == 0
	}()
	s, e := Connect(t.Context(), a, ClientConfig{Code: fixtureCode, Mode: Password, Password: []byte("000009"), Key: clientKey, ExpectedHost: &pin})
	if s != nil || !errors.Is(e, ErrDenied) || !await(t, exit) {
		t.Fatal("pin mismatch did not fail closed")
	}
}

func TestRejectsPlaintextAndLegacyALPN(t *testing.T) {
	h, _, _ := hostFixture(t, false, nil)
	for _, legacy := range []bool{false, true} {
		a, b := link(t)
		out := accept(t, h, b)
		_ = a.SetDeadline(time.Now().Add(time.Second))
		if legacy {
			cfg := baseTLS()
			cfg.InsecureSkipVerify = true
			cfg.NextProtos = []string{"rtc-device9-spike/1"}
			if tls.Client(a, cfg).Handshake() == nil {
				t.Fatal("legacy ALPN negotiated")
			}
		} else {
			_, _ = a.Write([]byte("not a TLS session"))
		}
		noAdmission(t, await(t, out))
	}
}

func TestApprovalDenialMismatchAndCancellation(t *testing.T) {
	for _, tc := range []string{"host reject", "controller mismatch", "disconnect after confirmation", "cancel host"} {
		t.Run(tc, func(t *testing.T) {
			hp, cp := make(chan *Prompt, 1), make(chan *Prompt, 1)
			h, _, _ := hostFixture(t, true, hp)
			_, key, _ := identity(t)
			a, b := link(t)
			client := make(chan admissionResult, 1)
			host := make(chan admissionResult, 1)
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			go func() { s, c, e := h.Accept(ctx, b); host <- admissionResult{s, c, e} }()
			go func() {
				s, e := Connect(t.Context(), a, ClientConfig{Code: fixtureCode, Mode: Approval, Key: key, Prompts: cp})
				client <- admissionResult{session: s, err: e}
			}()
			x, y := await(t, hp), await(t, cp)
			switch tc {
			case "host reject":
				if !x.Reject() {
					t.Fatal("reject failed")
				}
			case "controller mismatch":
				if y.Confirm("AAAAAAAAAAAAAAAAAAAAAAAAAA") {
					t.Fatal("mismatch accepted")
				}
			case "disconnect after confirmation":
				if !y.Confirm(x.Comparison()) {
					t.Fatal("comparison failed")
				}
				await(t, y.Done())
				a.Close()
			case "cancel host":
				cancel()
			}
			noAdmission(t, await(t, host))
			noAdmission(t, await(t, client))
			await(t, x.Done())
			await(t, y.Done())
			if x.Confirm(y.Comparison()) || y.Confirm(x.Comparison()) {
				t.Fatal("stale prompt accepted")
			}
		})
	}
}

func TestApprovalDeadlineCannotAdmitLateDecision(t *testing.T) {
	hp, cp := make(chan *Prompt, 1), make(chan *Prompt, 1)
	h, _, _ := hostFixture(t, false, hp)
	_, key, _ := identity(t)
	a, b := link(t)
	client := make(chan admissionResult, 1)
	host := make(chan admissionResult, 1)
	ctx, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	go func() { s, c, e := h.Accept(ctx, b); host <- admissionResult{s, c, e} }()
	go func() {
		s, e := Connect(t.Context(), a, ClientConfig{Code: fixtureCode, Mode: Approval, Key: key, Prompts: cp})
		client <- admissionResult{session: s, err: e}
	}()
	x, y := await(t, hp), await(t, cp)
	await(t, ctx.Done())
	noAdmission(t, await(t, host))
	noAdmission(t, await(t, client))
	if x.Confirm(y.Comparison()) {
		t.Fatal("late approval accepted")
	}
}

func TestPasswordContextMustMatchTheActualTLSChannel(t *testing.T) {
	h, pin, reg := hostFixture(t, true, nil)
	_, key, _ := identity(t)
	a, b := link(t)
	out := accept(t, h, b)
	_ = a.SetDeadline(time.Now().Add(3 * time.Second))
	var verified Pin
	c := tls.Client(a, clientTLS(&pin, &verified))
	if e := c.Handshake(); e != nil {
		t.Fatal(e)
	}
	hdr := append([]byte{byte(Password)}, fixtureCode...)
	if e := send(c, hdr); e != nil {
		t.Fatal(e)
	}
	// Get a *real* exporter from a separately negotiated TLS connection.
	xa, xb := link(t)
	de := make(chan error, 1)
	sv := tls.Server(xb, h.tls)
	go func() { de <- sv.Handshake() }()
	var other Pin
	cc := tls.Client(xa, clientTLS(&pin, &other))
	if e := cc.Handshake(); e != nil {
		t.Fatal(e)
	}
	if e := await(t, de); e != nil {
		t.Fatal(e)
	}
	wrong, e := bind(cc, hdr, other)
	if e != nil {
		t.Fatal(e)
	}
	actual, e := bind(c, hdr, verified)
	if e != nil || bytes.Equal(wrong, actual) {
		t.Fatal("expected independent exporters")
	}
	if compare(wrong, key.Public().(ed25519.PublicKey)) == compare(actual, key.Public().(ed25519.PublicKey)) {
		t.Fatal("comparison was not session-specific")
	}
	if e = runPasswordClient(c, wrong, []byte("000009"), reg.keys.Identity); e == nil {
		t.Fatal("OPAQUE accepted different channel")
	}
	a.Close()
	noAdmission(t, await(t, out))
}

func TestPasswordChangeBeforeReceiptInvalidatesGrant(t *testing.T) {
	h, pin, reg := hostFixture(t, true, nil)
	_, key, _ := identity(t)
	a, b := link(t)
	out := accept(t, h, b)
	_ = a.SetDeadline(time.Now().Add(3 * time.Second))
	var p Pin
	c := tls.Client(a, clientTLS(&pin, &p))
	if e := c.Handshake(); e != nil {
		t.Fatal(e)
	}
	hdr := append([]byte{byte(Password)}, fixtureCode...)
	if e := send(c, hdr); e != nil {
		t.Fatal(e)
	}
	bindBytes, e := bind(c, hdr, p)
	if e != nil {
		t.Fatal(e)
	}
	if e = runPasswordClient(c, bindBytes, []byte("000009"), reg.keys.Identity); e != nil {
		t.Fatal(e)
	}
	if e = writeProof(c, key, bindBytes); e != nil {
		t.Fatal(e)
	}
	grant, e := readN(c, 33)
	if e != nil || grant[0] != 'G' {
		t.Fatalf("failed to reach grant barrier: %v", e)
	}
	if e = h.SetPassword(nil); e != nil {
		t.Fatal(e)
	}
	if e = h.SetPassword(reg); e != nil {
		t.Fatal(e)
	}
	grant[0] = 'K'
	if e = send(c, grant); e != nil {
		t.Fatal(e)
	}
	noAdmission(t, await(t, out))
	if expect(c, 'R') == nil {
		t.Fatal("in-flight grant survived disable/re-enable")
	}
}

func TestAttachmentPermissionsFullPinAndRevocation(t *testing.T) {
	h, pin, _ := hostFixture(t, true, nil)
	_, key, _ := identity(t)
	s, hs := connectPassword(t, h, key)
	a, b := link(t)
	out := accept(t, h, b)
	ch, e := s.Attach(t.Context(), a, 2)
	r := await(t, out)
	if e != nil || r.err != nil || ch == nil || r.channel == nil || r.session != nil || ch.Peer() != pin || r.channel.ID() != 2 {
		t.Fatalf("attach=%v accept=%v", e, r.err)
	}
	if _, e = ch.Write([]byte("payload")); e != nil {
		t.Fatal(e)
	}
	var data [7]byte
	if _, e = io.ReadFull(r.channel, data[:]); e != nil || string(data[:]) != "payload" {
		t.Fatalf("channel did not carry bytes: %v", e)
	}
	for _, id := range []byte{2, 3, 64} {
		a, b = link(t)
		out = accept(t, h, b)
		ch, e := s.Attach(t.Context(), a, id)
		if ch != nil || !errors.Is(e, ErrDenied) {
			t.Fatalf("unexpected attachment for %d", id)
		}
		noAdmission(t, await(t, out))
	}
	s.Close() // close originating control; remote idle read must notice EOF
	await(t, hs.Done())
	await(t, r.channel.Done())
	await(t, ch.Done())
	if _, err := r.channel.Write([]byte("x")); err == nil {
		t.Fatal("wrote after revocation")
	}
}

func fixtureAttachment(t *testing.T, h *Host, pin Pin, key ed25519.PrivateKey, token [32]byte) {
	t.Helper()
	a, b := link(t)
	out := accept(t, h, b)
	_ = a.SetDeadline(time.Now().Add(3 * time.Second))
	var p Pin
	c := tls.Client(a, clientTLS(&pin, &p))
	if e := c.Handshake(); e != nil {
		t.Fatal(e)
	}
	hdr := append([]byte{attachment}, fixtureCode...)
	hdr = append(append(hdr, 2), token[:]...)
	binding, e := bind(c, hdr, p)
	if e != nil {
		t.Fatal(e)
	}
	if e = send(c, hdr); e != nil {
		t.Fatal(e)
	}
	if e = writeProof(c, key, binding); e != nil {
		t.Fatal(e)
	}
	noAdmission(t, await(t, out))
	if expect(c, 'R') == nil {
		t.Fatal("unauthorized attachment received ready")
	}
}

func TestStaleAndForeignAttachmentCannotOpen(t *testing.T) {
	h, pin, _ := hostFixture(t, true, nil)
	_, key, _ := identity(t)
	_, foreign, _ := identity(t)
	s, first := connectPassword(t, h, key)
	s.mu.Lock()
	old := s.token
	s.mu.Unlock()
	s.Close()
	await(t, first.Done())
	next, _ := connectPassword(t, h, key)
	next.mu.Lock()
	current := next.token
	next.mu.Unlock()
	fixtureAttachment(t, h, pin, key, old)
	fixtureAttachment(t, h, pin, foreign, current)
}

func TestRegistrationRoundTripAndLedgerSurviveRestart(t *testing.T) {
	cert, _, pin := identity(t)
	r, e := Register(fixtureCode, pin, []byte("000009"))
	if e != nil {
		t.Fatal(e)
	}
	encoded, e := r.MarshalBinary()
	if e != nil {
		t.Fatal(e)
	}
	defer clear(encoded)
	if _, e = ParseRegistration(encoded[:len(encoded)-1]); !errors.Is(e, ErrConfig) {
		t.Fatalf("accepted truncated registration: %v", e)
	}
	path := filepath.Join(t.TempDir(), "budget")
	cfg := HostConfig{Code: fixtureCode, Certificate: cert, BudgetPath: path, Registration: r}
	h, e := NewHost(cfg)
	if e != nil {
		t.Fatal(e)
	}
	defer h.Close()
	if other, e := NewHost(cfg); e == nil {
		other.Close()
		t.Fatal("opened same ledger twice")
	}
	// A well-formed intro with a malformed PAKE frame consumes a persisted attempt.
	a, b := link(t)
	out := accept(t, h, b)
	_ = a.SetDeadline(time.Now().Add(3 * time.Second))
	var peer Pin
	c := tls.Client(a, clientTLS(&pin, &peer))
	if e = c.Handshake(); e != nil {
		t.Fatal(e)
	}
	if e = send(c, append(append([]byte{byte(Password)}, fixtureCode...), 0, 0)); e != nil {
		t.Fatal(e)
	}
	noAdmission(t, await(t, out))
	h.Close()
	cfg.Registration, e = ParseRegistration(encoded)
	if e != nil {
		t.Fatal(e)
	}
	clear(encoded)
	h2, e := NewHost(cfg)
	if e != nil {
		t.Fatal(e)
	}
	defer h2.Close()
	if h2.limiter.state.Debits != 1 || len(h2.limiter.state.Password) != 1 {
		t.Fatalf("lost debit on restart: %+v", h2.limiter.state)
	}
	_, key, _ := identity(t)
	s, hs := connectPassword(t, h2, key)
	s.Close()
	await(t, hs.Done())
	h2.mu.Lock()
	n := h2.limiter.state.Debits
	h2.mu.Unlock()
	if n != 1 {
		t.Fatalf("successful unrelated login cleared debit: %d", n)
	}
	h2.Close()
	if e = os.WriteFile(path, []byte("corrupt"), 0600); e != nil {
		t.Fatal(e)
	}
	if h3, e := NewHost(cfg); e == nil {
		h3.Close()
		t.Fatal("corrupt ledger silently reset")
	}
}

func TestBudgetBurstCapDoesNotBlockApprovalOrResetOnRotation(t *testing.T) {
	path := filepath.Join(t.TempDir(), "budget")
	b, e := openBudget(path)
	if e != nil {
		t.Fatal(e)
	}
	gen := [16]byte{1}
	start := time.Now()
	if e = b.selectGeneration(gen); e != nil {
		b.close()
		t.Fatal(e)
	}
	defer func() { b.close() }()
	for i := 0; i < 5; i++ {
		if e = b.reserve(Password, gen, start); e != nil {
			t.Fatal(e)
		}
	}
	if e = b.reserve(Password, gen, start); !errors.Is(e, ErrDenied) {
		t.Fatal("password burst exceeded cap")
	}
	if e = b.reserve(Approval, gen, start); e != nil {
		t.Fatal("password exhausted approval budget")
	}
	b.close()
	b, e = openBudget(path)
	if e != nil {
		t.Fatal(e)
	}
	for i := 0; i < 5; i++ {
		if e = b.reserve(Password, gen, start.Add(time.Minute)); e != nil {
			t.Fatal(e)
		}
	}
	if e = b.reserve(Password, gen, start.Add(2*time.Minute)); !errors.Is(e, ErrDenied) {
		t.Fatal("lifetime cap reset")
	}
	rotated := [16]byte{2}
	if e = b.selectGeneration(rotated); e != nil {
		t.Fatal(e)
	}
	if e = b.reserve(Password, rotated, start.Add(time.Minute)); !errors.Is(e, ErrDenied) {
		t.Fatal("rotation reset host burst limit")
	}
	if e = b.reserve(Password, rotated, start.Add(2*time.Minute)); e != nil {
		t.Fatal(e)
	}
}

type cancelAtHandoff struct {
	net.Conn
	cancel context.CancelFunc
}

func (c *cancelAtHandoff) SetDeadline(deadline time.Time) error {
	if deadline.IsZero() {
		c.cancel()
		// Make the ordering deterministic even if the runtime has not yet
		// dispatched the socket-close callback.
		return nil
	}
	return c.Conn.SetDeadline(deadline)
}

func TestCancellationAtClientHandoffReturnsNoSession(t *testing.T) {
	h, pin, _ := hostFixture(t, true, nil)
	_, key, _ := identity(t)
	a, b := link(t)
	out := accept(t, h, b)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	s, err := Connect(ctx, &cancelAtHandoff{Conn: a, cancel: cancel}, ClientConfig{
		Code: fixtureCode, Mode: Password, Password: []byte("000009"), Key: key, ExpectedHost: &pin,
	})
	if r := await(t, out); r.session != nil {
		t.Cleanup(func() { r.session.Close() })
	}
	if s != nil || !errors.Is(err, ErrDenied) {
		t.Fatalf("returned a canceled session: %v", err)
	}
}
