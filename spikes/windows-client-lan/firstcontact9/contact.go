// Package firstcontact9 implements S9.1 admission on the very TLS stream it
// authenticates. It owns no listener, device identity store, UI or engine.
package firstcontact9

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base32"
	"errors"
	"io"
	"net"
	"sync"
	"time"
)

const protocol = "rtc-device9/1"
const handshakeTimeout = 45 * time.Second
const introTimeout = 5 * time.Second

var ErrDenied = errors.New("first contact not admitted")
var ErrConfig = errors.New("invalid first-contact configuration")

type Pin [32]byte
type Mode byte

const (
	Password   Mode = 'P'
	Approval   Mode = 'A'
	attachment byte = 'T'
)

func digits(s string, n int) bool {
	if len(s) != n {
		return false
	}
	for i := 0; i < n; i++ {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return true
}
func PinForKey(pub ed25519.PublicKey) (Pin, error) {
	der, e := x509.MarshalPKIXPublicKey(pub)
	if len(pub) != ed25519.PublicKeySize || e != nil {
		return Pin{}, ErrConfig
	}
	return sha256.Sum256(der), nil
}
func leafPin(leaf *x509.Certificate, now time.Time) (Pin, error) {
	if leaf.SignatureAlgorithm != x509.PureEd25519 || leaf.IsCA || now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) ||
		!bytes.Equal(leaf.RawIssuer, leaf.RawSubject) || leaf.CheckSignature(leaf.SignatureAlgorithm, leaf.RawTBSCertificate, leaf.Signature) != nil ||
		(leaf.KeyUsage != 0 && leaf.KeyUsage&x509.KeyUsageDigitalSignature == 0) {
		return Pin{}, ErrDenied
	}
	pub, ok := leaf.PublicKey.(ed25519.PublicKey)
	if !ok {
		return Pin{}, ErrDenied
	}
	pin, e := PinForKey(pub)
	if e != nil || pin != sha256.Sum256(leaf.RawSubjectPublicKeyInfo) {
		return Pin{}, ErrDenied
	}
	return pin, nil
}
func validKey(k ed25519.PrivateKey) bool {
	if len(k) != ed25519.PrivateKeySize {
		return false
	}
	expanded := ed25519.NewKeyFromSeed(k[:ed25519.SeedSize])
	defer clear(expanded)
	return hmac.Equal(k, expanded)
}
func baseTLS() *tls.Config {
	return &tls.Config{MinVersion: tls.VersionTLS13, MaxVersion: tls.VersionTLS13, NextProtos: []string{protocol}, SessionTicketsDisabled: true}
}
func clientTLS(expected *Pin, pin *Pin) *tls.Config {
	c := baseTLS()
	// A first-contact certificate is only a candidate. Go still verifies
	// CertificateVerify. No client certificate or resumable session is loaded.
	c.InsecureSkipVerify = true
	c.VerifyConnection = func(s tls.ConnectionState) error {
		if !validTLS(s) || len(s.PeerCertificates) != 1 {
			return ErrDenied
		}
		p, e := leafPin(s.PeerCertificates[0], time.Now())
		if e != nil || (expected != nil && !hmac.Equal(p[:], expected[:])) {
			return ErrDenied
		}
		*pin = p
		return nil
	}
	return c
}
func validTLS(s tls.ConnectionState) bool {
	return s.Version == tls.VersionTLS13 && s.NegotiatedProtocol == protocol && !s.DidResume
}
func bind(c *tls.Conn, header []byte, pin Pin) ([]byte, error) {
	s := c.ConnectionState()
	if !validTLS(s) {
		return nil, ErrDenied
	}
	exporter, e := s.ExportKeyingMaterial("EXPORTER-Channel-Binding", nil, 32)
	if e != nil {
		return nil, e
	}
	defer clear(exporter)
	b := append([]byte(protocol), 0)
	b = append(b, header...)
	b = append(b, pin[:]...)
	return append(b, exporter...), nil
}
func domain(label string, binding []byte) []byte {
	return append(append([]byte(protocol+":"+label), 0), binding...)
}
func compare(binding []byte, pub ed25519.PublicKey) string {
	end := len(binding) - 32
	h := hmac.New(sha256.New, binding[end:])
	h.Write(domain("approval", binding[:end]))
	h.Write(pub)
	return base32.StdEncoding.WithPadding(base32.NoPadding).EncodeToString(h.Sum(nil)[:16])
}
func send(w io.Writer, b []byte) error {
	n, e := w.Write(b)
	if e == nil && n != len(b) {
		return io.ErrShortWrite
	}
	return e
}
func readN(r io.Reader, n int) ([]byte, error) {
	b := make([]byte, n)
	_, e := io.ReadFull(r, b)
	return b, e
}
func expect(r io.Reader, want byte) error {
	b, e := readN(r, 1)
	if e != nil || b[0] != want {
		return ErrDenied
	}
	return nil
}
func writeProof(c io.Writer, key ed25519.PrivateKey, binding []byte) error {
	return send(c, append(key.Public().(ed25519.PublicKey), ed25519.Sign(key, domain("controller-proof", binding))...))
}
func readProof(c io.Reader, binding []byte) (ed25519.PublicKey, Pin, error) {
	b, e := readN(c, ed25519.PublicKeySize+ed25519.SignatureSize)
	if e != nil {
		return nil, Pin{}, ErrDenied
	}
	pub := ed25519.PublicKey(b[:ed25519.PublicKeySize])
	if !ed25519.Verify(pub, domain("controller-proof", binding), b[ed25519.PublicKeySize:]) {
		return nil, Pin{}, ErrDenied
	}
	pin, e := PinForKey(pub)
	return pub, pin, e
}

// Prompt is local-only and belongs to one live attempt. Confirm must receive
// the complete string observed on the other device via an independent trusted
// path, never a self-filled value or one received on this unverified session.
// Reject, a mistyped value, cancellation and expiration are irreversible.
type Prompt struct {
	ctx        context.Context
	comparison string
	peer       Pin
	mu         sync.Mutex
	decided    bool
	decision   chan bool
}

func (p *Prompt) Done() <-chan struct{} { return p.ctx.Done() }
func (p *Prompt) Comparison() string    { return p.comparison }
func (p *Prompt) Candidate() Pin        { return p.peer }
func (p *Prompt) Reject() bool          { return p.decide(false) }

// Confirm returns true only if this was the winning decision and the value matched.
func (p *Prompt) Confirm(other string) bool {
	matches := hmac.Equal([]byte(other), []byte(p.comparison))
	return p.decide(matches) && matches
}
func (p *Prompt) decide(ok bool) bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.decided || p.ctx.Err() != nil {
		return false
	}
	p.decided = true
	p.decision <- ok
	return true
}
func offer(ctx context.Context, to chan<- *Prompt, code string, peer Pin) (*Prompt, error) {
	p := &Prompt{ctx: ctx, comparison: code, peer: peer, decision: make(chan bool, 1)}
	select {
	case <-ctx.Done():
		return nil, ErrDenied
	default:
	}
	select {
	case to <- p:
		return p, nil
	default:
		return nil, ErrDenied
	}
}

type wireRead struct {
	data []byte
	err  error
}

func asyncRead(c io.Reader, n int) <-chan wireRead {
	ch := make(chan wireRead, 1)
	go func() { b, e := readN(c, n); ch <- wireRead{b, e} }()
	return ch
}

// HostConfig uses caller-supplied identity, already generated and stored by
// the application. AllowController is optional local policy (nil allows new
// identities after consent/password); it must be fast and concurrency safe.
// Channels is a permission bitmask of allowed attachment IDs in [0, 63].
type HostConfig struct {
	Code            string
	Certificate     tls.Certificate
	BudgetPath      string
	Registration    *Registration
	Prompts         chan<- *Prompt
	AllowController func(Pin) bool
	Channels        uint64
}
type Host struct {
	cfg             HostConfig
	tls             *tls.Config
	pin             Pin
	limiter         *budget
	mu              sync.Mutex
	pending         map[net.Conn]struct{}
	approvalPending bool
	serial          uint64
	active          *Session
	closed          bool
}

func NewHost(cfg HostConfig) (*Host, error) {
	if !digits(cfg.Code, 9) || len(cfg.Certificate.Certificate) != 1 {
		return nil, ErrConfig
	}
	key, ok := cfg.Certificate.PrivateKey.(ed25519.PrivateKey)
	if !ok || !validKey(key) {
		return nil, ErrConfig
	}
	der := bytes.Clone(cfg.Certificate.Certificate[0])
	leaf, e := x509.ParseCertificate(der)
	if e != nil {
		return nil, ErrConfig
	}
	pin, e := leafPin(leaf, time.Now())
	if e != nil {
		return nil, ErrConfig
	}
	kp, e := PinForKey(key.Public().(ed25519.PublicKey))
	if e != nil || kp != pin {
		return nil, ErrConfig
	}
	if r := cfg.Registration; r != nil && !r.matches(cfg.Code, pin) {
		return nil, ErrConfig
	}
	b, e := openBudget(cfg.BudgetPath)
	if e != nil {
		return nil, e
	}
	if cfg.Registration != nil {
		if e = b.selectGeneration(cfg.Registration.generation); e != nil {
			b.close()
			return nil, e
		}
	}
	tc := baseTLS()
	tc.Certificates = []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: ed25519.PrivateKey(bytes.Clone(key)), Leaf: leaf}}
	cfg.Certificate = tls.Certificate{}
	return &Host{cfg: cfg, tls: tc, pin: pin, limiter: b, pending: make(map[net.Conn]struct{})}, nil
}
func (r *Registration) matches(code string, pin Pin) bool {
	return r.code == code && r.pin == pin && r.keys != nil && r.record != nil && r.generation != ([16]byte{})
}
func (h *Host) Pin() Pin { return h.pin }

// SetPassword invalidates in-flight password grants, including if disabled or
// re-enabled at the same generation. It does not revoke an already active
// session. Rotate only for an explicit local password change; reuse the
// persisted registration after a restart or re-enable of the same password.
func (h *Host) SetPassword(r *Registration) error {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.closed || (r != nil && !r.matches(h.cfg.Code, h.pin)) {
		return ErrConfig
	}
	h.serial++
	h.cfg.Registration = nil
	if r != nil {
		if e := h.limiter.selectGeneration(r.generation); e != nil {
			return e
		}
	}
	h.cfg.Registration = r
	return nil
}
func (h *Host) Close() {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.closed {
		return
	}
	h.closed = true
	for c := range h.pending {
		c.Close()
	}
	if h.active != nil {
		h.active.Close()
	}
	h.limiter.close()
}

// own closes the raw socket on cancellation (including while parked on a
// local prompt). No unbounded TLS close_notify write is attempted.
func own(ctx context.Context, raw net.Conn) (context.Context, func() bool, func(bool)) {
	pending, cancel := context.WithTimeout(ctx, handshakeTimeout)
	stop := context.AfterFunc(pending, func() { raw.Close() })
	claim := func() bool { return pending.Err() == nil && stop() && pending.Err() == nil }
	return pending, claim, func(ok bool) {
		stop()
		cancel()
		if !ok {
			raw.Close()
		}
	}
}

// Accept takes ownership of an accepted, unwrapped connection. Exactly one of
// session and channel is returned on success. Only returned objects may be
// handed to application code. Run one accept goroutine per accepted socket;
// Host bounds admitted handshake work to 16 sockets with no waiting queue.
func (h *Host) Accept(ctx context.Context, raw net.Conn) (session *Session, channel *Channel, err error) {
	if raw == nil {
		return nil, nil, ErrConfig
	}
	h.mu.Lock()
	if h.closed || len(h.pending) >= 16 {
		h.mu.Unlock()
		raw.Close()
		return nil, nil, ErrDenied
	}
	h.pending[raw] = struct{}{}
	h.mu.Unlock()
	defer func() { h.mu.Lock(); delete(h.pending, raw); h.mu.Unlock() }()
	ctx, claim, cleanup := own(ctx, raw)
	defer func() {
		cleanup(err == nil)
		if err != nil {
			err = ErrDenied
		}
	}()
	if e := raw.SetDeadline(time.Now().Add(introTimeout)); e != nil {
		return nil, nil, e
	}
	c := tls.Server(raw, h.tls)
	if e := c.HandshakeContext(ctx); e != nil || !validTLS(c.ConnectionState()) {
		return nil, nil, ErrDenied
	}
	hdr, e := readN(c, 10)
	if e != nil || string(hdr[1:]) != h.cfg.Code {
		return nil, nil, ErrDenied
	}
	if hdr[0] == attachment {
		a, e := h.acceptAttachment(ctx, c, raw, hdr, claim)
		return nil, a, e
	}
	mode := Mode(hdr[0])
	if mode != Password && mode != Approval {
		return nil, nil, ErrDenied
	}
	h.mu.Lock()
	r, serial := h.cfg.Registration, h.serial
	if h.closed || (h.active != nil && !h.active.closed()) || (mode == Approval && (h.approvalPending || h.cfg.Prompts == nil)) || (mode == Password && r == nil) {
		h.mu.Unlock()
		return nil, nil, ErrDenied
	}
	var gen [16]byte
	if r != nil {
		gen = r.generation
	}
	if e = h.limiter.reserve(mode, gen, time.Now()); e != nil {
		h.mu.Unlock()
		return nil, nil, e
	}
	if mode == Approval {
		h.approvalPending = true
		defer func() { h.mu.Lock(); h.approvalPending = false; h.mu.Unlock() }()
	}
	h.mu.Unlock()
	b, e := bind(c, hdr, h.pin)
	if e != nil {
		return nil, nil, e
	}
	defer clear(b)
	if mode == Password {
		if e = runPasswordHost(c, b, r); e != nil {
			return nil, nil, e
		}
	}
	pub, pin, e := readProof(c, b)
	if e != nil || (h.cfg.AllowController != nil && !h.cfg.AllowController(pin)) {
		return nil, nil, ErrDenied
	}
	var token [32]byte
	rand.Read(token[:])
	defer clear(token[:])
	if mode == Approval {
		deadline, _ := ctx.Deadline()
		if e = raw.SetDeadline(deadline); e != nil {
			return nil, nil, e
		}
		if e = hostApproval(ctx, c, h.cfg.Prompts, compare(b, pub), pin, token); e != nil {
			return nil, nil, e
		}
	} else if e = grant(c, token); e != nil {
		return nil, nil, e
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.closed || ctx.Err() != nil || (h.active != nil && !h.active.closed()) || (mode == Password && h.serial != serial) {
		return nil, nil, ErrDenied
	}
	if mode == Password {
		if e = h.limiter.refund(gen); e != nil {
			return nil, nil, e
		}
	}
	if e = send(c, []byte{'R'}); e != nil {
		return nil, nil, e
	}
	if e = raw.SetDeadline(time.Time{}); e != nil {
		return nil, nil, e
	}
	if !claim() {
		return nil, nil, ErrDenied
	}
	s := newSession(c, raw, h.cfg.Code, pin, token, h.cfg.Channels, nil)
	h.active = s
	return s, nil, nil
}

func hostApproval(ctx context.Context, c *tls.Conn, to chan<- *Prompt, comparison string, pin Pin, token [32]byte) error {
	pctx, cancel := context.WithCancel(ctx)
	defer cancel()
	if e := send(c, []byte{'P'}); e != nil {
		return e
	}
	p, e := offer(pctx, to, comparison, pin)
	if e != nil {
		return e
	}
	confirmation := asyncRead(c, 1)
	var receipt <-chan wireRead
	decision := p.decision
	for confirmation != nil || decision != nil {
		select {
		case <-ctx.Done():
			return ErrDenied
		case x := <-confirmation:
			if x.err != nil || x.data[0] != 'C' {
				return ErrDenied
			}
			confirmation = nil
			receipt = asyncRead(c, 33)
		case ok := <-decision:
			if !ok {
				return ErrDenied
			}
			decision = nil
		case <-receipt:
			return ErrDenied // EOF or premature receipt while waiting for the local decision
		}
	}
	if ctx.Err() != nil {
		return ErrDenied
	}
	if e = send(c, append([]byte{'G'}, token[:]...)); e != nil {
		return e
	}
	select {
	case <-ctx.Done():
		return ErrDenied
	case x := <-receipt:
		return checkReceipt(x.data, x.err, token)
	}
}
func checkReceipt(data []byte, e error, token [32]byte) error {
	if e != nil || len(data) != 33 || data[0] != 'K' || !hmac.Equal(data[1:], token[:]) {
		return ErrDenied
	}
	return nil
}
func grant(c *tls.Conn, token [32]byte) error {
	if e := send(c, append([]byte{'G'}, token[:]...)); e != nil {
		return e
	}
	b, e := readN(c, 33)
	return checkReceipt(b, e, token)
}

// ClientConfig specifies one explicit attempt against one candidate. A saved
// password must only be loaded for ExpectedHost, a previously verified full
// pin. No retries or fallback are performed. A is always an explicit prompt.
type ClientConfig struct {
	Code         string
	Mode         Mode
	Password     []byte
	Key          ed25519.PrivateKey
	ExpectedHost *Pin
	Prompts      chan<- *Prompt
}

func Connect(ctx context.Context, raw net.Conn, cfg ClientConfig) (session *Session, err error) {
	if raw == nil {
		return nil, ErrConfig
	}
	if !digits(cfg.Code, 9) || !validKey(cfg.Key) || (cfg.ExpectedHost != nil && *cfg.ExpectedHost == (Pin{})) ||
		(cfg.Mode == Password && !digits(string(cfg.Password), 6)) || (cfg.Mode == Approval && (len(cfg.Password) != 0 || cfg.Prompts == nil)) || (cfg.Mode != Password && cfg.Mode != Approval) {
		raw.Close()
		return nil, ErrConfig
	}
	key := ed25519.PrivateKey(bytes.Clone(cfg.Key))
	defer clear(key)
	ctx, claim, cleanup := own(ctx, raw)
	defer func() {
		cleanup(err == nil)
		if err != nil {
			err = ErrDenied
		}
	}()
	if e := raw.SetDeadline(time.Now().Add(introTimeout)); e != nil {
		return nil, e
	}
	var pin Pin
	c := tls.Client(raw, clientTLS(cfg.ExpectedHost, &pin))
	if e := c.HandshakeContext(ctx); e != nil {
		return nil, e
	}
	hdr := append([]byte{byte(cfg.Mode)}, cfg.Code...)
	b, e := bind(c, hdr, pin)
	if e != nil {
		return nil, e
	}
	defer clear(b)
	if e = send(c, hdr); e != nil {
		return nil, e
	}
	if cfg.Mode == Password {
		if e = runPasswordClient(c, b, cfg.Password, serverID(cfg.Code, pin)); e != nil {
			return nil, e
		}
	}
	if e = writeProof(c, key, b); e != nil {
		return nil, e
	}
	var g []byte
	if cfg.Mode == Approval {
		if e = expect(c, 'P'); e != nil {
			return nil, e
		}
		deadline, _ := ctx.Deadline()
		if e = raw.SetDeadline(deadline); e != nil {
			return nil, e
		}
		pctx, cancel := context.WithCancel(ctx)
		defer cancel()
		p, e := offer(pctx, cfg.Prompts, compare(b, key.Public().(ed25519.PublicKey)), pin)
		if e != nil {
			return nil, e
		}
		incoming := asyncRead(c, 1)
		select {
		case <-ctx.Done():
			return nil, ErrDenied
		case <-incoming:
			return nil, ErrDenied
		case ok := <-p.decision:
			if !ok {
				return nil, ErrDenied
			}
		}
		cancel()
		if e = send(c, []byte{'C'}); e != nil {
			return nil, e
		}
		select {
		case <-ctx.Done():
			return nil, ErrDenied
		case x := <-incoming:
			if x.err != nil || x.data[0] != 'G' {
				return nil, ErrDenied
			}
		}
		data, e := readN(c, 32)
		if e != nil {
			return nil, e
		}
		g = append([]byte{'G'}, data...)
		clear(data)
	} else {
		g, e = readN(c, 33)
		if e != nil {
			return nil, e
		}
	}
	defer clear(g)
	if g[0] != 'G' || ctx.Err() != nil {
		return nil, ErrDenied
	}
	token := [32]byte(g[1:])
	defer clear(token[:])
	g[0] = 'K'
	if e = send(c, g); e != nil {
		return nil, e
	}
	if e = expect(c, 'R'); e != nil || ctx.Err() != nil {
		return nil, ErrDenied
	}
	if e = raw.SetDeadline(time.Time{}); e != nil {
		return nil, e
	}
	if !claim() {
		return nil, ErrDenied
	}
	return newSession(c, raw, cfg.Code, pin, token, 0, key), nil
}
