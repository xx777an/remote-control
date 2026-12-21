package firstcontact9

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"io"
	"math/big"
	"net"
	"path/filepath"
	"testing"
	"time"
)

const fixtureCode = "000123456"

func identity(t *testing.T) (tls.Certificate, ed25519.PrivateKey, Pin) {
	t.Helper()
	pub, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	cert := &x509.Certificate{SerialNumber: big.NewInt(1), NotBefore: time.Now().Add(-time.Minute), NotAfter: time.Now().Add(time.Hour), KeyUsage: x509.KeyUsageDigitalSignature}
	der, err := x509.CreateCertificate(rand.Reader, cert, cert, pub, key)
	if err != nil {
		t.Fatal(err)
	}
	pin, err := PinForKey(pub)
	if err != nil {
		t.Fatal(err)
	}
	return tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key}, key, pin
}

func link(t *testing.T) (net.Conn, net.Conn) {
	t.Helper()
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	a, err := net.DialTimeout("tcp4", l.Addr().String(), time.Second)
	if err != nil {
		t.Fatal(err)
	}
	b, err := l.Accept()
	if err != nil {
		a.Close()
		t.Fatal(err)
	}
	t.Cleanup(func() { a.Close(); b.Close() })
	return a, b
}

func hostFixture(t *testing.T, withPassword bool, prompts chan<- *Prompt) (*Host, Pin, *Registration) {
	t.Helper()
	cert, _, pin := identity(t)
	var reg *Registration
	if withPassword {
		var err error
		reg, err = Register(fixtureCode, pin, []byte("000009"))
		if err != nil {
			t.Fatal(err)
		}
	}
	h, err := NewHost(HostConfig{Code: fixtureCode, Certificate: cert, BudgetPath: filepath.Join(t.TempDir(), "budget"), Registration: reg, Prompts: prompts, Channels: 1 << 2})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(h.Close)
	return h, pin, reg
}

type admissionResult struct {
	session *Session
	channel *Channel
	err     error
}

func accept(t *testing.T, h *Host, c net.Conn) <-chan admissionResult {
	t.Helper()
	out := make(chan admissionResult, 1)
	go func() { s, a, e := h.Accept(t.Context(), c); out <- admissionResult{s, a, e} }()
	return out
}

func TestPasswordAdmissionUsesSameTLSStream(t *testing.T) {
	h, pin, _ := hostFixture(t, true, nil)
	_, key, own := identity(t)
	a, b := link(t)
	done := accept(t, h, b)
	s, err := Connect(t.Context(), a, ClientConfig{Code: fixtureCode, Mode: Password, Password: []byte("000009"), Key: key, ExpectedHost: &pin})
	result := <-done
	if err != nil || result.err != nil {
		t.Fatalf("controller=%v host=%v", err, result.err)
	}
	defer s.Close()
	if s.Peer() != pin || result.session.Peer() != own || result.channel != nil {
		t.Fatal("wrong authenticated identities")
	}
	if _, err := s.Write([]byte("data")); err != nil {
		t.Fatal(err)
	}
	var buf [4]byte
	if _, err := io.ReadFull(result.session, buf[:]); err != nil || string(buf[:]) != "data" {
		t.Fatalf("same channel: %q, %v", buf, err)
	}
}

func TestApprovalNeedsBothIndependentDecisions(t *testing.T) {
	hp, cp := make(chan *Prompt, 1), make(chan *Prompt, 1)
	h, pin, _ := hostFixture(t, false, hp)
	_, key, _ := identity(t)
	a, b := link(t)
	host := accept(t, h, b)
	client := make(chan admissionResult, 1)
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	go func() {
		s, e := Connect(ctx, a, ClientConfig{Code: fixtureCode, Mode: Approval, Key: key, Prompts: cp})
		client <- admissionResult{session: s, err: e}
	}()
	var x, y *Prompt
	select {
	case x = <-hp:
	case <-ctx.Done():
		t.Fatal("no host prompt")
	}
	select {
	case y = <-cp:
	case <-ctx.Done():
		t.Fatal("no controller prompt")
	}
	if len(x.Comparison()) != 26 || y.Comparison() != x.Comparison() {
		t.Fatal("comparison differs")
	}
	if !x.Confirm(y.Comparison()) || x.Confirm(y.Comparison()) {
		t.Fatal("decision not single use")
	}
	select {
	case <-host:
		t.Fatal("host admitted before controller confirmed")
	default:
	}
	if !y.Confirm(x.Comparison()) {
		t.Fatal("controller confirmation rejected")
	}
	r, z := <-host, <-client
	if r.err != nil || z.err != nil || z.session.Peer() != pin {
		t.Fatalf("approval host=%v controller=%v", r.err, z.err)
	}
	z.session.Close()
}
