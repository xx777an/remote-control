// Package spike is a loopback-only authentication experiment, not a product service.
package spike

import (
	"bytes"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base32"
	"encoding/binary"
	"errors"
	"io"
	"math/big"
	"time"

	"github.com/bytemare/opaque"
)

const alpn = "rtc-device9-spike/1"
const opaqueClientID = "rtc-device9-spike/1:password-holder"

var denied = errors.New("not admitted")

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

func newIdentity() (tls.Certificate, [32]byte, error) {
	pub, key, e := ed25519.GenerateKey(rand.Reader)
	if e != nil {
		return tls.Certificate{}, [32]byte{}, e
	}
	tpl := &x509.Certificate{SerialNumber: big.NewInt(1), NotBefore: time.Now().Add(-time.Minute), NotAfter: time.Now().Add(time.Hour), KeyUsage: x509.KeyUsageDigitalSignature}
	der, e := x509.CreateCertificate(rand.Reader, tpl, tpl, pub, key)
	if e != nil {
		return tls.Certificate{}, [32]byte{}, e
	}
	leaf, e := x509.ParseCertificate(der)
	if e != nil {
		return tls.Certificate{}, [32]byte{}, e
	}
	return tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key, Leaf: leaf}, sha256.Sum256(leaf.RawSubjectPublicKeyInfo), nil
}
func baseTLS() *tls.Config {
	return &tls.Config{MinVersion: tls.VersionTLS13, MaxVersion: tls.VersionTLS13, NextProtos: []string{alpn}, SessionTicketsDisabled: true}
}
func hostTLS(id tls.Certificate) *tls.Config {
	c := baseTLS()
	c.Certificates = []tls.Certificate{id}
	return c
}
func clientTLS(expected []byte) *tls.Config {
	c := baseTLS()
	// Unknown first-contact leaves are *candidates*, not trusted identities.
	// Go still verifies CertificateVerify over the TLS handshake. No client TLS
	// certificate is loaded; authentication below is mandatory even if pinned.
	c.InsecureSkipVerify = true
	c.VerifyConnection = func(s tls.ConnectionState) error {
		if s.NegotiatedProtocol != alpn || s.DidResume || len(s.PeerCertificates) != 1 {
			return denied
		}
		leaf := s.PeerCertificates[0]
		now := time.Now()
		if _, ok := leaf.PublicKey.(ed25519.PublicKey); !ok || leaf.IsCA || now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) || !bytes.Equal(leaf.RawIssuer, leaf.RawSubject) || leaf.CheckSignature(leaf.SignatureAlgorithm, leaf.RawTBSCertificate, leaf.Signature) != nil {
			return denied
		}
		pin := sha256.Sum256(leaf.RawSubjectPublicKeyInfo)
		if len(expected) != 0 && !hmac.Equal(expected, pin[:]) {
			return denied
		}
		return nil
	}
	return c
}

func bound(c *tls.Conn, mode byte, code string, pin [32]byte) ([]byte, error) {
	s := c.ConnectionState()
	if s.Version != tls.VersionTLS13 || s.NegotiatedProtocol != alpn || s.DidResume {
		return nil, denied
	}
	ekm, e := s.ExportKeyingMaterial("EXPORTER-Channel-Binding", nil, 32)
	if e != nil {
		return nil, e
	}
	b := append([]byte(alpn+"\x00"), mode)
	b = append(b, code...)
	b = append(b, pin[:]...)
	return append(b, ekm...), nil
}
func comparison(binding []byte, pub ed25519.PublicKey) string {
	// HMAC-SHA256 under the final 32 bytes (the RFC 9266 exporter).
	// Display all 128 bits; shortening this to a few digits needs a separate
	// reviewed SAS protocol, not just a format change.
	end := len(binding) - 32
	h := hmac.New(sha256.New, binding[end:])
	h.Write([]byte("rtc-device9-spike/1:approval-compare\x00"))
	h.Write(binding[:end])
	h.Write(pub)
	return base32.StdEncoding.WithPadding(base32.NoPadding).EncodeToString(h.Sum(nil)[:16])
}
func proofInput(binding []byte) []byte {
	return append([]byte("rtc-device9-spike/1:controller-proof\x00"), binding...)
}

// Only the controlled endpoint performs trusted local registration for a
// single logical password-holder role. No remote registration endpoint exists.
type registration struct {
	keys   *opaque.ServerKeyMaterial
	record *opaque.ClientRecord
}

func opaqueServerID(code string, pin [32]byte) []byte {
	return append([]byte(alpn+":target:"+code), pin[:]...)
}
func register(code string, pin [32]byte, pwd []byte) (*registration, error) {
	if !digits(code, 9) || !digits(string(pwd), 6) {
		return nil, denied
	}
	cfg := opaque.DefaultConfiguration()
	pk, pub := cfg.KeyGen()
	id := opaqueServerID(code, pin)
	keys := &opaque.ServerKeyMaterial{Identity: id, PrivateKey: pk, PublicKeyBytes: pub.Encode(), OPRFGlobalSeed: cfg.GenerateOPRFSeed()}
	s, e := cfg.Server()
	if e != nil {
		return nil, e
	}
	if e = s.SetKeyMaterial(keys); e != nil {
		return nil, e
	}
	c, e := cfg.Client()
	if e != nil {
		return nil, e
	}
	defer c.ClearState()
	msg, e := c.RegistrationInit(pwd)
	if e != nil {
		return nil, e
	}
	cred := opaque.RandomBytes(64)
	response, e := s.RegistrationResponse(msg, cred, nil)
	if e != nil {
		return nil, e
	}
	record, export, e := c.RegistrationFinalize(response, []byte(opaqueClientID), id)
	clear(export)
	if e != nil {
		return nil, e
	}
	return &registration{keys, &opaque.ClientRecord{CredentialIdentifier: cred, ClientIdentity: []byte(opaqueClientID), RegistrationRecord: record}}, nil
}
func read(r io.Reader, n int) ([]byte, error) {
	p := make([]byte, n)
	_, e := io.ReadFull(r, p)
	return p, e
}
func send(w io.Writer, p []byte) error {
	n, e := w.Write(p)
	if e == nil && n != len(p) {
		return io.ErrShortWrite
	}
	return e
}
func expect(r io.Reader, x byte) error {
	p, e := read(r, 1)
	if e != nil || p[0] != x {
		return denied
	}
	return nil
}
func readMsg(r io.Reader) ([]byte, error) {
	p, e := read(r, 2)
	if e != nil {
		return nil, e
	}
	n := int(binary.BigEndian.Uint16(p))
	if n == 0 || n > 512 {
		return nil, denied
	}
	return read(r, n)
}
func sendMsg(w io.Writer, p []byte) error {
	if len(p) == 0 || len(p) > 512 {
		return denied
	}
	return send(w, append(binary.BigEndian.AppendUint16(nil, uint16(len(p))), p...))
}

func passwordServer(conn *tls.Conn, binding []byte, reg *registration) error {
	cfg := opaque.DefaultConfiguration()
	cfg.Context = binding
	s, e := cfg.Server()
	if e != nil {
		return e
	}
	if e = s.SetKeyMaterial(reg.keys); e != nil {
		return e
	}
	raw, e := readMsg(conn)
	if e != nil {
		return e
	}
	ke1, e := s.Deserialize.KE1(raw)
	if e != nil {
		return denied
	}
	ke2, out, e := s.GenerateKE2(ke1, reg.record)
	if e != nil {
		return denied
	}
	defer clear(out.SessionSecret)
	if e = sendMsg(conn, ke2.Serialize()); e != nil {
		return e
	}
	raw, e = readMsg(conn)
	if e != nil {
		return e
	}
	ke3, e := s.Deserialize.KE3(raw)
	if e != nil || s.LoginFinish(ke3, out.ClientMAC) != nil {
		return denied
	}
	return nil
}
func passwordClient(conn *tls.Conn, binding, pwd, sid []byte) error {
	cfg := opaque.DefaultConfiguration()
	cfg.Context = binding
	c, e := cfg.Client()
	if e != nil {
		return e
	}
	defer c.ClearState()
	ke1, e := c.GenerateKE1(pwd)
	if e != nil {
		return e
	}
	if e = sendMsg(conn, ke1.Serialize()); e != nil {
		return e
	}
	raw, e := readMsg(conn)
	if e != nil {
		return e
	}
	ke2, e := c.Deserialize.KE2(raw)
	if e != nil {
		return denied
	}
	ke3, session, export, e := c.GenerateKE3(ke2, []byte(opaqueClientID), sid)
	clear(session)
	clear(export)
	if e != nil {
		return denied
	}
	return sendMsg(conn, ke3.Serialize())
}

func serve(c *tls.Conn, code string, pin [32]byte, reg *registration, approve func(string) bool, open func()) error {
	if e := c.Handshake(); e != nil {
		return e
	}
	hdr, e := read(c, 10)
	if e != nil || string(hdr[1:]) != code {
		return denied
	}
	mode := hdr[0]
	b, e := bound(c, mode, code, pin)
	if e != nil {
		return e
	}
	switch mode {
	case 'P':
		if reg == nil {
			return denied
		}
		if e = passwordServer(c, b, reg); e != nil {
			return e
		}
	case 'A':
	default:
		return denied
	}
	p, e := read(c, ed25519.PublicKeySize+ed25519.SignatureSize)
	if e != nil {
		return e
	}
	pub := ed25519.PublicKey(p[:ed25519.PublicKeySize])
	if !ed25519.Verify(pub, proofInput(b), p[ed25519.PublicKeySize:]) {
		return denied
	}
	if mode == 'A' {
		if e = send(c, []byte{'P'}); e != nil {
			return e
		}
		// Both decisions belong to this exact connection. No approvals are reusable.
		if !approve(comparison(b, pub)) || expect(c, 'C') != nil {
			return denied
		}
	}
	if e = send(c, []byte{'G'}); e != nil {
		return e
	}
	if e = expect(c, 'K'); e != nil {
		return e
	}
	open()
	return send(c, []byte{'K'})
}
func connect(c *tls.Conn, code string, pwd []byte, key ed25519.PrivateKey, compare func(string) bool) ([32]byte, error) {
	var zero [32]byte
	if !digits(code, 9) || (len(pwd) != 0 && !digits(string(pwd), 6)) {
		return zero, denied
	}
	if e := c.Handshake(); e != nil {
		return zero, e
	}
	pin := sha256.Sum256(c.ConnectionState().PeerCertificates[0].RawSubjectPublicKeyInfo)
	pub := key.Public().(ed25519.PublicKey)
	mode := byte('A')
	if len(pwd) != 0 {
		mode = 'P'
	}
	b, e := bound(c, mode, code, pin)
	if e != nil {
		return zero, e
	}
	if e = send(c, append([]byte{mode}, code...)); e != nil {
		return zero, e
	}
	if mode == 'P' {
		if e = passwordClient(c, b, pwd, opaqueServerID(code, pin)); e != nil {
			return zero, e
		}
	}
	proof := make([]byte, 0, ed25519.PublicKeySize+ed25519.SignatureSize)
	proof = append(proof, pub...)
	proof = append(proof, ed25519.Sign(key, proofInput(b))...)
	if e = send(c, proof); e != nil {
		return zero, e
	}
	if mode == 'A' {
		if expect(c, 'P') != nil || !compare(comparison(b, pub)) {
			return zero, denied
		}
		if e = send(c, []byte{'C'}); e != nil {
			return zero, e
		}
	}
	if e = expect(c, 'G'); e != nil {
		return zero, e
	}
	if e = send(c, []byte{'K'}); e != nil {
		return zero, e
	}
	if e = expect(c, 'K'); e != nil {
		return zero, e
	}
	return pin, nil
}
