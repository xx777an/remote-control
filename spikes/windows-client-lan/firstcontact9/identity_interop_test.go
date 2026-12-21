package firstcontact9

import (
	"context"
	"crypto/ed25519"
	"crypto/tls"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestExistingWindowsIdentityPEMInterop(t *testing.T) {
	py := os.Getenv("RTC9_FIXTURE_PYTHON")
	if py == "" {
		t.Skip("set RTC9_FIXTURE_PYTHON to an absolute path to enable the existing identity interoperability fixture")
	}
	if !filepath.IsAbs(py) {
		t.Fatal("RTC9_FIXTURE_PYTHON must be absolute")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	root := t.TempDir()
	data, e := exec.CommandContext(ctx, py, "-I", "-B", "test_identity_fixture.py", root).Output()
	if e != nil {
		t.Fatal(e)
	}
	var rows []struct{ Code, Cert, Key string }
	if e = json.Unmarshal(data, &rows); e != nil || len(rows) != 2 {
		t.Fatal("missing disposable identities", e)
	}
	hostCert, e := tls.LoadX509KeyPair(rows[0].Cert, rows[0].Key)
	if e != nil {
		t.Fatal(e)
	}
	clientCert, e := tls.LoadX509KeyPair(rows[1].Cert, rows[1].Key)
	if e != nil {
		t.Fatal(e)
	}
	hostKey := hostCert.PrivateKey.(ed25519.PrivateKey)
	clientKey := clientCert.PrivateKey.(ed25519.PrivateKey)
	hp, e := PinForKey(hostKey.Public().(ed25519.PublicKey))
	if e != nil {
		t.Fatal(e)
	}
	cp, e := PinForKey(clientKey.Public().(ed25519.PublicKey))
	if e != nil || cp == hp {
		t.Fatal("identity pins must differ", e)
	}
	r, e := Register(rows[0].Code, hp, []byte("000009"))
	if e != nil {
		t.Fatal(e)
	}
	h, e := NewHost(HostConfig{Code: rows[0].Code, Certificate: hostCert, Registration: r, BudgetPath: filepath.Join(filepath.Dir(rows[0].Key), "budget9"), AllowController: func(p Pin) bool { return p == cp }})
	if e != nil {
		t.Fatal(e)
	}
	defer h.Close()
	for _, wrong := range []bool{false, true} {
		cfg := ClientConfig{Code: rows[0].Code, Mode: Password, Key: clientKey, Password: []byte("000009")}
		if wrong {
			cfg.ExpectedHost = &cp
		} // this candidate does not match the stored full pin
		a, b := link(t)
		out := accept(t, h, b)
		s, e := Connect(ctx, a, cfg)
		server := await(t, out)
		if wrong {
			noAdmission(t, server)
			if s != nil || !errors.Is(e, ErrDenied) {
				t.Fatal("changed full pin admitted")
			}
			continue
		}
		if e != nil || server.err != nil || s.Peer() != hp || server.session.Peer() != cp {
			t.Fatalf("controller=%v host=%v", e, server.err)
		}
		s.Close()
		await(t, server.session.Done())
	}
}
