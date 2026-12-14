package nextlog

import (
	"encoding/json"
	"errors"
	"hash/maphash"
	"net/netip"
	"slices"
	"strings"
	"time"

	"github.com/sagernet/sing-box/adapter"
)

// Only the active socket needs destination matching when recording is off.
// Keep per-router fingerprints, never a second history of plaintext addresses.
type stream struct {
	target string
	sealed []byte
	owner  Owner
	names  []uint64
	ip     uint64
	close  func() error
}

type manualFilter struct {
	Identity
	Kind    string `json:"kind"`
	Process string `json:"process"`
	Value   string `json:"value"`
	Until   int64  `json:"until"`
	digest  uint64
}

var seed = maphash.MakeSeed()
var open = make(map[*stream]struct{})
var manual []manualFilter

func destination(m *adapter.InboundContext) (domain, address string) {
	domain = strings.TrimSuffix(strings.ToLower(m.Domain), ".")
	if len(domain) > 253 || strings.Trim(domain, "abcdefghijklmnopqrstuvwxyz0123456789-_.") != "" {
		domain = ""
	}
	if _, err := netip.ParseAddr(domain); err == nil {
		domain = ""
	}
	if m.Destination.Addr.IsValid() {
		address = m.Destination.Addr.Unmap().String()
	}
	return
}

func newStream(m *adapter.InboundContext, owner Owner, closeConn func() error) *stream {
	s := &stream{owner: owner, close: closeConn}
	host, address := destination(m)
	if address != "" {
		s.ip = maphash.String(seed, address)
	}
	for host != "" {
		s.names = append(s.names, maphash.String(seed, host))
		_, host, _ = strings.Cut(host, ".")
	}
	return s
}

// journal.Lock serializes publication, registration and removal of sockets.
func matchLocked(owner Owner, s *stream, now int64) *manualFilter {
	for i := range manual {
		f := &manual[i]
		if f.Until != 0 && f.Until <= now || f.Process != "" && f.Process != owner.Process {
			continue
		}
		if f.PID != 0 && owner.Identity != f.Identity {
			continue
		}
		switch f.Kind {
		case "pid", "process":
			return f
		case "ip":
			if s != nil && s.ip == f.digest {
				return f
			}
		case "domain":
			if s != nil && len(s.names) > 0 && s.names[0] == f.digest {
				return f
			}
		case "suffix":
			if s != nil && slices.Contains(s.names, f.digest) {
				return f
			}
		}
	}
	return nil
}

func SetManual(data []byte, startup bool) error {
	var filters []manualFilter
	if err := json.Unmarshal(data, &filters); err != nil {
		return err
	}
	for i := range filters {
		f := &filters[i]
		if (f.Kind == "pid" || f.PID != 0) && (f.PID == 0 || f.Started == 0 || (!startup && processStart(f.PID) != f.Started)) {
			return errors.New("stale PID")
		}
		switch f.Kind {
		case "pid":
		case "process":
			if f.Process == "" {
				return errors.New("missing process")
			}
		case "domain", "suffix":
			if f.Value == "" {
				return errors.New("missing domain")
			}
		case "ip":
			if _, err := netip.ParseAddr(f.Value); err != nil {
				return err
			}
		default:
			return errors.New("unknown filter type")
		}
		f.digest = maphash.String(seed, f.Value)
	}
	journal.Lock()
	manual = filters
	now := time.Now().Unix()
	var closing []*stream
	for s := range open {
		if matchLocked(s.owner, s, now) != nil {
			closing = append(closing, s)
		}
	}
	journal.Unlock()
	// Closing a socket may call its unregister callback synchronously.
	for _, s := range closing {
		_ = s.close()
	}
	return nil
}
