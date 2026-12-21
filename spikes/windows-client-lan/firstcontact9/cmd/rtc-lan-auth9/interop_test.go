package main

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestBrokerWithProvisionedWindowsIdentity(t *testing.T) {
	py := os.Getenv("RTC9_FIXTURE_PYTHON")
	if py == "" {
		t.Skip("set RTC9_FIXTURE_PYTHON to enable the throwaway Python identity fixture")
	}
	if !filepath.IsAbs(py) {
		t.Fatal("RTC9_FIXTURE_PYTHON must be absolute")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	root := t.TempDir()
	data, err := exec.CommandContext(ctx, py, "-I", "-B", "../../test_identity_fixture.py", root).Output()
	if err != nil {
		t.Fatal("throwaway identity fixture failed", err)
	}
	var identities []struct{ Code, Cert, Key string }
	if err := json.Unmarshal(data, &identities); err != nil || len(identities) != 2 {
		t.Fatal("missing fixture identities")
	}
	var pair [2]fixtureIdentity
	for i, v := range identities {
		pair[i] = fixtureIdentity{v.Code, v.Cert, v.Key, filepath.Join(filepath.Dir(v.Key), "broker-test-budget"), "Local Windows test"}
	}
	exe := buildBroker(t)
	host, view := launch(t, exe), launch(t, exe)
	hr, vr := host.start(pair[0]), view.start(pair[1])
	enableAndConnect(t, host, view, pair[0], pair[1], hr, vr)
	host.send(record{"op": "host_ready"})
	commitPair(host, view)
	host.peer("host", pair[1], vr)
	view.peer("view", pair[0], hr)
}
