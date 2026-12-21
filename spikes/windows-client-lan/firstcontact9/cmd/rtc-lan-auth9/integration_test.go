package main

import (
	"bufio"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"io"
	"math/big"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

const testWait = 8 * time.Second

type record map[string]any

type fixtureIdentity struct{ code, cert, key, budget, name string }

func testIdentity(t *testing.T, code, name string) fixtureIdentity {
	t.Helper()
	dir := t.TempDir()
	id := fixtureIdentity{code, filepath.Join(dir, "cert.pem"), filepath.Join(dir, "key.pem"), filepath.Join(dir, "budget"), name}
	pub, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: name}, NotBefore: time.Now().Add(-time.Minute), NotAfter: time.Now().Add(time.Hour), KeyUsage: x509.KeyUsageDigitalSignature}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, pub, key)
	if err != nil {
		t.Fatal(err)
	}
	pk, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		t.Fatal(err)
	}
	for path, block := range map[string]*pem.Block{id.cert: {Type: "CERTIFICATE", Bytes: der}, id.key: {Type: "PRIVATE KEY", Bytes: pk}} {
		if err := os.WriteFile(path, pem.EncodeToMemory(block), 0600); err != nil {
			t.Fatal(err)
		}
	}
	return id
}

type child struct {
	t          *testing.T
	cmd        *exec.Cmd
	in         io.WriteCloser
	enc        *json.Encoder
	events     chan record
	pidDone    chan struct{}
	err        error
	generation any
	sequence   int
}

func buildBroker(t *testing.T) string {
	t.Helper()
	exe := filepath.Join(t.TempDir(), "rtc-lan-auth9.exe")
	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
	defer cancel()
	out, err := exec.CommandContext(ctx, filepath.Join(runtime.GOROOT(), "bin", "go.exe"), "build", "-mod=readonly", "-trimpath", "-o", exe, ".").CombinedOutput()
	if err != nil {
		t.Fatalf("build broker: %v\n%s", err, out)
	}
	return exe
}

func launch(t *testing.T, exe string) *child {
	t.Helper()
	c := &child{t: t, cmd: exec.Command(exe), events: make(chan record, 64), pidDone: make(chan struct{})}
	var err error
	if c.in, err = c.cmd.StdinPipe(); err != nil {
		t.Fatal(err)
	}
	out, err := c.cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	stderr, err := c.cmd.StderrPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := c.cmd.Start(); err != nil {
		t.Fatal(err)
	}
	c.enc = json.NewEncoder(c.in)
	go func() {
		s := bufio.NewScanner(out)
		for s.Scan() {
			var r record
			if err := json.Unmarshal(s.Bytes(), &r); err != nil {
				t.Error("invalid JSON broker output")
				continue
			}
			c.events <- r
		}
		close(c.events)
		if b, _ := io.ReadAll(stderr); len(b) != 0 {
			t.Error("unexpected broker stderr")
		}
		c.err = c.cmd.Wait()
		close(c.pidDone)
	}()
	t.Cleanup(func() {
		c.in.Close()
		select {
		case <-c.pidDone:
		case <-time.After(testWait):
			c.cmd.Process.Kill()
			<-c.pidDone
			t.Error("broker did not stop on IPC EOF")
		}
	})
	return c
}

func (c *child) send(r record) {
	c.t.Helper()
	switch r["op"] {
	case "end", "confirm", "reject", "host_ready", "view_ready", "activate", "attach", "bridge", "refuse":
		if _, exists := r["generation"]; !exists {
			r["generation"] = c.generation
		}
	case "password":
		r["id"] = 7
	}
	if err := c.enc.Encode(r); err != nil {
		c.t.Fatalf("send %s: %v", r["op"], err)
	}
	if r["op"] == "password" {
		ack := c.next("password_applied")
		if ack["id"] != float64(7) || ack["enabled"] != true {
			c.t.Fatal("password not applied")
		}
	}
}
func (c *child) next(event string) record {
	c.t.Helper()
	select {
	case r, ok := <-c.events:
		if !ok {
			c.t.Fatalf("IPC closed, wanted %s", event)
		}
		if r["event"] != event {
			c.t.Fatalf("got event %v, wanted %s", r["event"], event)
		}
		if event == "host_pending" || event == "prompt" {
			c.generation = r["generation"]
		}
		return r
	case <-time.After(testWait):
		c.t.Fatalf("timeout waiting for %s", event)
		return nil
	}
}
func (c *child) quiet() {
	c.t.Helper()
	select {
	case r := <-c.events:
		c.t.Fatalf("unexpected event %v", r["event"])
	case <-time.After(150 * time.Millisecond):
	}
}
func (c *child) startCommand(id fixtureIdentity) record {
	c.t.Helper()
	b, err := os.ReadFile(id.cert)
	if err != nil {
		c.t.Fatal(err)
	}
	block, _ := pem.Decode(b)
	cert, err := x509.ParseCertificate(block.Bytes)
	if err != nil {
		c.t.Fatal(err)
	}
	pin := sha256.Sum256(cert.RawSubjectPublicKeyInfo)
	return record{"op": "start", "address": "127.0.0.1", "port": 0, "code": id.code, "cert": id.cert, "key": id.key, "budget": id.budget, "name": id.name, "pin": hex.EncodeToString(pin[:]), "channels": []int{0, 1, 2, 3, 4, 5}}
}

func (c *child) start(id fixtureIdentity) record {
	c.t.Helper()
	c.send(c.startCommand(id))
	return c.next("ready")
}

func TestStartRequiresLoadedIdentityPin(t *testing.T) {
	c := launch(t, buildBroker(t))
	identity := testIdentity(t, "100000001", "Local")
	cmd := c.startCommand(identity)
	cmd["pin"] = strings.Repeat("1", 64)
	c.send(cmd)
	if r := c.next("error"); r["op"] != "start" {
		t.Fatal("wrong identity was not rejected at start")
	}
	c.start(identity) // no leftover listener or budget lock
}

func testPair(t *testing.T) (host, view *child, h, v fixtureIdentity, hr, vr record) {
	t.Helper()
	exe := buildBroker(t)
	h, v = testIdentity(t, "012345678", "Host 主机"), testIdentity(t, "987654321", "View 控制")
	host, view = launch(t, exe), launch(t, exe)
	hr, vr = host.start(h), view.start(v)
	return
}
func (c *child) register() any {
	c.t.Helper()
	c.send(record{"op": "register", "id": 4, "password": "000009"})
	r := c.next("registration")
	if r["id"] != float64(4) || r["registration"] == "" {
		c.t.Fatal("missing registration")
	}
	return r["registration"]
}
func (c *child) connect(port any, code, password string, pin any) {
	c.t.Helper()
	c.sequence += 2
	c.generation = c.sequence
	c.send(record{"op": "connect", "generation": c.generation, "address": "127.0.0.1", "port": port, "code": code, "password": password, "pin": pin})
}
func (c *child) peer(event string, id fixtureIdentity, ready record) {
	c.t.Helper()
	r := c.next(event)
	if r["code"] != id.code || r["name"] != id.name || r["pin"] != ready["pin"] {
		c.t.Fatal("wrong admitted peer metadata")
	}
}

func commitPair(host, view *child) {
	host.t.Helper()
	view.next("view_pending")
	view.send(record{"op": "view_ready"})
	view.next("view_commit")
	view.send(record{"op": "activate"})
	host.next("host_commit")
	host.send(record{"op": "activate"})
}

func TestPasswordAdmissionWaitsForHostEngine(t *testing.T) {
	host, view, h, v, hr, vr := testPair(t)
	registration := host.register()
	// Register is preparation only. A separate parent command enables it.
	view.connect(hr["port"], h.code, "000009", "")
	view.next("denied")
	view.next("closed")
	host.quiet()
	host.send(record{"op": "password", "registration": registration})
	view.connect(hr["port"], h.code, "000008", hr["pin"])
	view.next("denied")
	view.next("closed")
	view.connect(hr["port"], h.code, "000009", vr["pin"])
	view.next("denied")
	view.next("closed")
	host.quiet()
	view.connect(hr["port"], h.code, "000009", hr["pin"])
	host.peer("host_pending", v, vr)
	view.quiet()
	host.send(record{"op": "host_ready", "generation": 2147483647})
	host.register() // inherited pipe fence after stale host_ready
	view.quiet()
	host.send(record{"op": "host_ready"})
	view.next("view_pending")
	host.quiet() // host readiness alone must not reach commit
	view.send(record{"op": "view_ready"})
	view.next("view_commit")
	view.send(record{"op": "activate"})
	host.next("host_commit")
	host.send(record{"op": "activate"})
	host.next("host")
	view.peer("view", h, hr)
	view.send(record{"op": "end"})
	view.next("closed")
	host.next("closed")
	view.send(record{"op": "quit"})
	select {
	case <-view.pidDone:
		if view.err != nil {
			t.Fatal(view.err)
		}
	case <-time.After(testWait):
		t.Fatal("quit did not exit")
	}
}

func TestBusyAndStaleEndLeaveCurrentAttempt(t *testing.T) {
	host, view, h, _, hr, _ := testPair(t)
	dial := func(g int) {
		view.send(record{"op": "connect", "generation": g, "address": "127.0.0.1", "port": hr["port"], "code": h.code, "password": "-"})
	}
	dial(2)
	host.next("prompt")
	view.next("prompt")
	view.send(record{"op": "end", "generation": 4})
	dial(4)
	if r := view.next("busy"); r["generation"] != float64(4) {
		t.Fatal("busy generation")
	}
	if r := view.next("closed"); r["generation"] != float64(4) {
		t.Fatal("busy terminal generation")
	}
	view.send(record{"op": "end", "generation": 2})
	if r := view.next("closed"); r["generation"] != float64(2) {
		t.Fatal("current terminal generation")
	}
	host.next("closed")
}
