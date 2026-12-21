//go:build windows

package firstcontact9

import (
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"time"

	"golang.org/x/sys/windows"
)

// The caller must place this ledger in its existing owner-protected local
// directory (not a share). Hold the exclusive lock for the host's lifetime.
type budget struct {
	path  string
	lock  windows.Handle
	state budgetState
}
type budgetState struct {
	Version            int
	Generation         [16]byte
	Debits             int
	Password, Approval []int64
	Last               int64
}

func openBudget(path string) (*budget, error) {
	if !filepath.IsAbs(path) {
		return nil, ErrConfig
	}
	lockPath, e := windows.UTF16PtrFromString(path + ".lock")
	if e != nil {
		return nil, e
	}
	lock, e := windows.CreateFile(lockPath, windows.GENERIC_READ|windows.GENERIC_WRITE, 0, nil, windows.OPEN_ALWAYS, windows.FILE_ATTRIBUTE_NORMAL, 0)
	if e != nil {
		return nil, e
	}
	b := &budget{path: path, lock: lock}
	if e = b.load(); e != nil {
		b.close()
		return nil, e
	}
	return b, nil
}
func (b *budget) close() { _ = windows.CloseHandle(b.lock) }
func (b *budget) load() error {
	f, e := os.Open(b.path)
	if os.IsNotExist(e) {
		return b.save(budgetState{Version: 1})
	}
	if e != nil {
		return e
	}
	defer f.Close()
	raw, e := io.ReadAll(io.LimitReader(f, 4097))
	if e != nil {
		return e
	}
	var s budgetState
	if len(raw) > 4096 || json.Unmarshal(raw, &s) != nil || s.Version != 1 || s.Debits < 0 || s.Debits > 10 || s.Last < 0 || len(s.Password) > 5 || len(s.Approval) > 8 || (s.Generation == ([16]byte{}) && s.Debits != 0) {
		return ErrConfig
	}
	for _, group := range [][]int64{s.Password, s.Approval} {
		for i, v := range group {
			if v <= 0 || v > s.Last || (i > 0 && v < group[i-1]) {
				return ErrConfig
			}
		}
	}
	b.state = s
	return nil
}
func (b *budget) save(s budgetState) error {
	raw, e := json.Marshal(s)
	if e != nil {
		return e
	}
	f, e := os.CreateTemp(filepath.Dir(b.path), ".device9-budget-*")
	if e != nil {
		return e
	}
	defer os.Remove(f.Name())
	e = send(f, raw)
	if e == nil {
		e = f.Sync()
	}
	closeErr := f.Close()
	if e != nil {
		return e
	}
	if closeErr != nil {
		return closeErr
	}
	from, e := windows.UTF16PtrFromString(f.Name())
	if e != nil {
		return e
	}
	to, e := windows.UTF16PtrFromString(b.path)
	if e != nil {
		return e
	}
	if e = windows.MoveFileEx(from, to, windows.MOVEFILE_REPLACE_EXISTING|windows.MOVEFILE_WRITE_THROUGH); e != nil {
		return e
	}
	b.state = s
	return nil
}
func (b *budget) selectGeneration(gen [16]byte) error {
	if gen == b.state.Generation {
		return nil
	}
	s := b.state
	s.Generation = gen
	s.Debits = 0
	return b.save(s)
}
func (b *budget) reserve(mode Mode, gen [16]byte, now time.Time) error {
	s := b.state
	if now.Unix() < s.Last {
		return ErrDenied
	} // fail closed across a backward clock step
	s.Last = now.Unix()
	prune := func(old []int64) []int64 {
		for i, v := range old {
			if s.Last-v < 60 {
				return append([]int64(nil), old[i:]...)
			}
		}
		return nil
	}
	s.Password = prune(s.Password)
	s.Approval = prune(s.Approval)
	if mode == Password {
		if gen != s.Generation || s.Debits >= 10 || len(s.Password) >= 5 {
			return ErrDenied
		}
		s.Password = append(s.Password, s.Last)
		s.Debits++
	} else {
		if len(s.Approval) >= 8 {
			return ErrDenied
		}
		s.Approval = append(s.Approval, s.Last)
	}
	return b.save(s)
}
func (b *budget) refund(gen [16]byte) error {
	s := b.state
	if gen != s.Generation || s.Debits <= 0 {
		return ErrDenied
	}
	s.Debits--
	return b.save(s)
}
