package spike

import (
	"crypto/ed25519"
	"crypto/tls"
	"net"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const fixtureCode = "000123456"
const fixturePassword = "018352"

// The data handler is a counter only. Neither real media nor input is linked.
func TestAdmissionLoopback(t *testing.T) {
	for _, tc := range []struct {
		name, code, password                             string
		disabled, stalePin, badCompare, hostDeny, silent bool
		want                                             bool
	}{
		{"first-password", fixtureCode, fixturePassword, false, false, false, false, false, true},
		{"wrong-password", fixtureCode, "000000", false, false, false, false, false, false},
		{"password-disabled", fixtureCode, fixturePassword, true, false, false, false, false, false},
		{"approval-while-password-disabled", fixtureCode, "", true, false, false, false, false, true},
		{"approval-with-password-enabled", fixtureCode, "", false, false, false, false, false, true},
		{"approval-denied", fixtureCode, "", true, false, false, true, false, false},
		{"approval-wrong-comparison", fixtureCode, "", true, false, true, false, false, false},
		{"approval-canceled", fixtureCode, "", true, false, false, false, false, false},
		{"approval-timeout", fixtureCode, "", true, false, false, false, true, false},
		{"wrong-code", "000123457", fixturePassword, false, false, false, false, false, false},
		{"changed-pin", fixtureCode, fixturePassword, false, true, false, false, false, false},
		{"stale-password-after-re-registration", fixtureCode, fixturePassword, false, false, false, false, false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			identity, hostPin, err := newIdentity()
			if err != nil {
				t.Fatal(err)
			}
			_, clientKey, _ := ed25519.GenerateKey(nil)
			var reg *registration
			hostPassword := fixturePassword
			if tc.name == "stale-password-after-re-registration" {
				hostPassword = "099999"
			}
			if !tc.disabled {
				reg, err = register(fixtureCode, hostPin, []byte(hostPassword))
				if err != nil {
					t.Fatal(err)
				}
			}
			l, err := net.Listen("tcp4", "127.0.0.1:0")
			if err != nil {
				t.Fatal(err)
			}
			defer l.Close()
			var opens, prompts atomic.Int32
			serverResult := make(chan error, 1)
			compareController := make(chan string, 1)
			go func() {
				raw, err := l.Accept()
				if err != nil {
					serverResult <- err
					return
				}
				defer raw.Close()
				limit := 4 * time.Second
				if tc.silent {
					limit = 500 * time.Millisecond
				}
				raw.SetDeadline(time.Now().Add(limit))
				serverResult <- serve(tls.Server(raw, hostTLS(identity)), fixtureCode, hostPin, reg, func(value string) bool {
					prompts.Add(1)
					if tc.hostDeny {
						return false
					}
					select {
					case other := <-compareController:
						return value == other
					case <-time.After(limit):
						return false
					}
				}, func() { opens.Add(1) })
			}()
			expected := []byte(nil)
			if tc.stalePin {
				expected = make([]byte, 32)
			}
			raw, err := net.DialTimeout("tcp4", l.Addr().String(), time.Second)
			if err != nil {
				t.Fatal(err)
			}
			raw.SetDeadline(time.Now().Add(4 * time.Second))
			got, clientErr := connect(tls.Client(raw, clientTLS(expected)), tc.code, []byte(tc.password), clientKey, func(value string) bool {
				if !tc.silent {
					if tc.badCompare {
						value = strings.Repeat("X", len(value))
					}
					compareController <- value
				}
				return tc.name != "approval-canceled"
			})
			raw.Close()
			hostErr := <-serverResult
			wantOpens := int32(0)
			if tc.want {
				wantOpens = 1
			}
			if (clientErr == nil) != tc.want || (hostErr == nil) != tc.want || opens.Load() != wantOpens {
				t.Fatalf("client=%v host=%v synthetic-opens=%d wanted success=%v", clientErr, hostErr, opens.Load(), tc.want)
			}
			if tc.want && got != hostPin {
				t.Fatal("wrong admitted peer pin")
			}
			if tc.password != "" && prompts.Load() != 0 {
				t.Fatal("password mode fell back to approval")
			}
			if tc.password == "" && prompts.Load() != 1 {
				t.Fatal("approval did not produce exactly one pending prompt")
			}
		})
	}
}

// Two independent TLS bindings must produce independent SAS values, even with
// the same displayed code and stable identity keys. No network relay is used.
func TestDistinctChannelBindings(t *testing.T) {
	id, pin, err := newIdentity()
	if err != nil {
		t.Fatal(err)
	}
	pub, _, _ := ed25519.GenerateKey(nil)
	var first string
	for i := 0; i < 2; i++ {
		a, b := net.Pipe()
		a.SetDeadline(time.Now().Add(time.Second))
		b.SetDeadline(time.Now().Add(time.Second))
		host, controller := tls.Server(a, hostTLS(id)), tls.Client(b, clientTLS(nil))
		done := make(chan error, 1)
		go func() { done <- host.Handshake() }()
		if err := controller.Handshake(); err != nil {
			t.Fatal(err)
		}
		if err := <-done; err != nil {
			t.Fatal(err)
		}
		ctxH, err := bound(host, 'A', fixtureCode, pin)
		if err != nil {
			t.Fatal(err)
		}
		ctxC, err := bound(controller, 'A', fixtureCode, pin)
		if err != nil {
			t.Fatal(err)
		}
		hv, cv := comparison(ctxH, pub), comparison(ctxC, pub)
		a.Close()
		b.Close()
		if len(hv) != 26 || hv != cv || (i != 0 && first == hv) {
			t.Fatal("comparison not bound to this session")
		}
		first = hv
	}
}

func TestCorrectPasswordDifferentContextRejected(t *testing.T) {
	id, pin, err := newIdentity()
	if err != nil {
		t.Fatal(err)
	}
	reg, err := register(fixtureCode, pin, []byte(fixturePassword))
	if err != nil {
		t.Fatal(err)
	}
	a, b := net.Pipe()
	defer a.Close()
	defer b.Close()
	a.SetDeadline(time.Now().Add(4 * time.Second))
	b.SetDeadline(time.Now().Add(4 * time.Second))
	host, controller := tls.Server(a, hostTLS(id)), tls.Client(b, clientTLS(nil))
	result := make(chan error, 1)
	go func() {
		defer a.Close()
		if e := host.Handshake(); e != nil {
			result <- e
			return
		}
		ctx, e := bound(host, 'P', fixtureCode, pin)
		if e != nil {
			result <- e
			return
		}
		result <- passwordServer(host, ctx, reg)
	}()
	if err := controller.Handshake(); err != nil {
		t.Fatal(err)
	}
	ctx, err := bound(controller, 'P', fixtureCode, pin)
	if err != nil {
		t.Fatal(err)
	}
	ctx[len(ctx)-1] ^= 1 // Deliberately unequal binding input on the controller.
	clientErr := passwordClient(controller, ctx, []byte(fixturePassword), opaqueServerID(fixtureCode, pin))
	b.Close()
	hostErr := <-result
	if clientErr != denied || hostErr == nil {
		t.Fatal("correct password accepted across unequal OPAQUE contexts")
	}
}
