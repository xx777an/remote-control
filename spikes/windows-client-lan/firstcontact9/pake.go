package firstcontact9

import (
	"bytes"
	"crypto/rand"
	"encoding/binary"
	"io"

	"github.com/bytemare/opaque"
)

const passwordRole = protocol + ":password-holder"

// Registration is immutable and contains password-equivalent secrets. Persist
// its binary form only in the existing user-protected credential store.
type Registration struct {
	code       string
	pin        Pin
	generation [16]byte
	keys       *opaque.ServerKeyMaterial
	record     *opaque.ClientRecord
}

func serverID(code string, pin Pin) []byte { return append([]byte(protocol+":host:"+code), pin[:]...) }

func Register(code string, pin Pin, password []byte) (*Registration, error) {
	if !digits(code, 9) || pin == (Pin{}) || !digits(string(password), 6) {
		return nil, ErrConfig
	}
	cfg := opaque.DefaultConfiguration()
	sk, pk := cfg.KeyGen()
	r := &Registration{code: code, pin: pin, keys: &opaque.ServerKeyMaterial{Identity: serverID(code, pin), PrivateKey: sk, PublicKeyBytes: pk.Encode(), OPRFGlobalSeed: cfg.GenerateOPRFSeed()}}
	rand.Read(r.generation[:])
	srv, err := cfg.Server()
	if err != nil {
		return nil, err
	}
	if err = srv.SetKeyMaterial(r.keys); err != nil {
		return nil, err
	}
	cl, err := cfg.Client()
	if err != nil {
		return nil, err
	}
	defer cl.ClearState()
	pwd := bytes.Clone(password)
	defer clear(pwd)
	req, err := cl.RegistrationInit(pwd)
	if err != nil {
		return nil, err
	}
	cred := opaque.RandomBytes(64)
	res, err := srv.RegistrationResponse(req, cred, nil)
	if err != nil {
		return nil, err
	}
	rec, ex, err := cl.RegistrationFinalize(res, []byte(passwordRole), r.keys.Identity)
	clear(ex)
	if err != nil {
		return nil, err
	}
	r.record = &opaque.ClientRecord{CredentialIdentifier: cred, ClientIdentity: []byte(passwordRole), RegistrationRecord: rec}
	return r, nil
}

func (r *Registration) MarshalBinary() ([]byte, error) {
	if r == nil || r.keys == nil || r.record == nil {
		return nil, ErrConfig
	}
	keys := r.keys.Encode()
	defer clear(keys)
	b := append([]byte("D9R1"+r.code), r.pin[:]...)
	b = append(b, r.generation[:]...)
	b = append(b, r.record.CredentialIdentifier...)
	b = binary.BigEndian.AppendUint16(b, uint16(len(keys)))
	return append(append(b, keys...), r.record.RegistrationRecord.Serialize()...), nil
}

func ParseRegistration(encoded []byte) (*Registration, error) {
	const header = 4 + 9 + 32 + 16 + 64 + 2
	if len(encoded) <= header || len(encoded) > 1024 || string(encoded[:4]) != "D9R1" || !digits(string(encoded[4:13]), 9) {
		return nil, ErrConfig
	}
	n := int(binary.BigEndian.Uint16(encoded[header-2 : header]))
	if n == 0 || n >= len(encoded)-header {
		return nil, ErrConfig
	}
	r := &Registration{code: string(encoded[4:13]), pin: Pin(encoded[13:45]), generation: [16]byte(encoded[45:61])}
	cfg := opaque.DefaultConfiguration()
	// OPAQUE retains slices of key material; don't alias caller storage.
	keys, err := cfg.DecodeServerKeyMaterial(bytes.Clone(encoded[header : header+n]))
	if err != nil {
		return nil, ErrConfig
	}
	if r.pin == (Pin{}) || r.generation == ([16]byte{}) || !bytes.Equal(keys.Identity, serverID(r.code, r.pin)) {
		return nil, ErrConfig
	}
	srv, err := cfg.Server()
	if err != nil {
		return nil, err
	}
	if srv.SetKeyMaterial(keys) != nil {
		return nil, ErrConfig
	}
	rec, err := srv.Deserialize.RegistrationRecord(bytes.Clone(encoded[header+n:]))
	if err != nil {
		return nil, ErrConfig
	}
	r.keys = keys
	r.record = &opaque.ClientRecord{CredentialIdentifier: bytes.Clone(encoded[61:125]), ClientIdentity: []byte(passwordRole), RegistrationRecord: rec}
	return r, nil
}

func readFrame(r io.Reader) ([]byte, error) {
	var h [2]byte
	if _, err := io.ReadFull(r, h[:]); err != nil {
		return nil, err
	}
	n := int(binary.BigEndian.Uint16(h[:]))
	if n == 0 || n > 512 {
		return nil, ErrDenied
	}
	return readN(r, n)
}
func writeFrame(w io.Writer, b []byte) error {
	if len(b) == 0 || len(b) > 512 {
		return ErrDenied
	}
	return send(w, append(binary.BigEndian.AppendUint16(nil, uint16(len(b))), b...))
}

func runPasswordHost(c io.ReadWriter, binding []byte, r *Registration) error {
	cfg := opaque.DefaultConfiguration()
	cfg.Context = binding
	s, err := cfg.Server()
	if err != nil {
		return err
	}
	if err = s.SetKeyMaterial(r.keys); err != nil {
		return err
	}
	raw, err := readFrame(c)
	if err != nil {
		return err
	}
	k1, err := s.Deserialize.KE1(raw)
	if err != nil {
		return ErrDenied
	}
	k2, out, err := s.GenerateKE2(k1, r.record)
	if err != nil {
		return ErrDenied
	}
	defer clear(out.SessionSecret)
	defer clear(out.ClientMAC)
	if err = writeFrame(c, k2.Serialize()); err != nil {
		return err
	}
	raw, err = readFrame(c)
	if err != nil {
		return err
	}
	k3, err := s.Deserialize.KE3(raw)
	if err != nil || s.LoginFinish(k3, out.ClientMAC) != nil {
		return ErrDenied
	}
	return nil
}

func runPasswordClient(c io.ReadWriter, binding []byte, password []byte, identity []byte) error {
	cfg := opaque.DefaultConfiguration()
	cfg.Context = binding
	cl, err := cfg.Client()
	if err != nil {
		return err
	}
	defer cl.ClearState()
	pwd := bytes.Clone(password)
	defer clear(pwd)
	k1, err := cl.GenerateKE1(pwd)
	if err != nil {
		return err
	}
	if err = writeFrame(c, k1.Serialize()); err != nil {
		return err
	}
	raw, err := readFrame(c)
	if err != nil {
		return err
	}
	k2, err := cl.Deserialize.KE2(raw)
	if err != nil {
		return ErrDenied
	}
	k3, session, export, err := cl.GenerateKE3(k2, []byte(passwordRole), identity)
	clear(session)
	clear(export)
	if err != nil {
		return ErrDenied
	}
	return writeFrame(c, k3.Serialize())
}
