package nextlog

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode"

	"github.com/sagernet/sing-box/adapter"
	N "github.com/sagernet/sing/common/network"
)

// App summaries contain no destinations. Only an explicitly enabled journal
// retains endpoint information, and only for the last 128 decisions.
type Identity struct {
	PID     uint32 `json:"pid"`
	Started uint64 `json:"started"`
}

type Owner struct {
	Identity
	Service string `json:"service,omitempty"`
	Process string `json:"process"`
	Network string `json:"network"`
	Route   string `json:"route"`
}

type counters struct {
	up, down atomic.Int64
	active   int
}

type Usage struct {
	Owner
	Blocked bool  `json:"blocked"`
	Up      int64 `json:"up"`
	Down    int64 `json:"down"`
	Active  int   `json:"active"`
}

type Decision struct {
	Revision uint64 `json:"revision"`
	Path     string `json:"path,omitempty"`
	Usage
	Reason  string `json:"reason,omitempty"`
	Until   int64  `json:"until,omitempty"`
	Scoped  bool   `json:"scoped,omitempty"`
	ID      uint64 `json:"id"`
	Time    int64  `json:"time"`
	Domain  string `json:"domain"`
	Address string `json:"address"`
	Port    uint16 `json:"port"`
	Index   int    `json:"index"`
}

type record struct {
	Decision
	bytes *counters
}

var journal struct {
	sync.Mutex
	retention    int64
	timer        *time.Timer
	enabled      bool
	entries      [128]record
	sequence     uint64
	next, length int
}

var started = time.Now()
var meters = make(map[Owner]*counters)

func processStart(pid uint32) uint64 {
	if pid == 0 {
		return 0
	}
	stat, err := os.ReadFile("/proc/" + strconv.FormatUint(uint64(pid), 10) + "/stat")
	if err != nil {
		return 0
	}
	// Field 2 is parenthesized and can contain whitespace and closing parentheses.
	text := string(stat)
	fields := strings.Fields(text[strings.LastIndexByte(text, ')')+1:])
	if len(fields) < 20 {
		return 0
	}
	value, _ := strconv.ParseUint(fields[19], 10, 64)
	return value
}

func SetJournal(enabled bool) {
	journal.Lock()
	defer journal.Unlock()
	journal.enabled = enabled
	clearHistoryLocked()
}

func clearHistoryLocked() {
	if journal.timer != nil {
		journal.timer.Stop()
		journal.timer = nil
	}
	clear(journal.entries[:])
	journal.next, journal.length = 0, 0
}

// Expire the oldest record even when the monitor is closed. Drop its strings,
// not just its index, without touching live traffic counters.
func expireLocked() {
	if journal.timer != nil {
		journal.timer.Stop()
		journal.timer = nil
	}
	if journal.retention == 0 {
		return
	}
	for journal.length > 0 {
		first := (journal.next - journal.length + len(journal.entries)) % len(journal.entries)
		until := time.Until(time.Unix(journal.entries[first].Time+journal.retention, 0))
		if until > 0 {
			journal.timer = time.AfterFunc(until, func() {
				journal.Lock()
				defer journal.Unlock()
				expireLocked()
			})
			break
		}
		journal.entries[first] = record{}
		journal.length--
	}
}

func SetRetention(seconds int64) {
	journal.Lock()
	defer journal.Unlock()
	expireLocked()
	journal.retention = seconds
	expireLocked()
}

func owner(m *adapter.InboundContext, index int, target string) Owner {
	if strings.HasPrefix(target, "server-") {
		target = "server"
	}
	key := Owner{Network: m.Network, Route: target, Service: m.NextService}
	if info := m.ProcessInfo; info != nil {
		key.PID = info.ProcessID
		key.Started = processStart(key.PID)
		if info.ProcessPath != "" {
			key.Process = strings.Map(func(r rune) rune {
				if !unicode.IsPrint(r) {
					return -1
				}
				return r
			}, filepath.Base(info.ProcessPath))
		}
	}
	return key
}

func recordLocked(m *adapter.InboundContext, index int, key Owner, bytes *counters, filter *manualFilter) {
	if !journal.enabled {
		return
	}
	domain, address := destination(m)
	journal.sequence++
	row := Decision{Usage: Usage{Owner: key}, ID: journal.sequence, Time: time.Now().Unix(), Domain: domain,
		Address: address, Port: m.Destination.Port, Index: index, Revision: m.NextRevision}
	if m.ProcessInfo != nil {
		row.Path = m.ProcessInfo.ProcessPath
	}
	if filter != nil {
		row.Reason, row.Until, row.Scoped = filter.Kind, filter.Until, filter.Process != ""
	}
	journal.entries[journal.next] = record{row, bytes}
	journal.next = (journal.next + 1) % len(journal.entries)
	journal.length = min(journal.length+1, len(journal.entries))
	if journal.retention > 0 && journal.timer == nil {
		expireLocked()
	}
}

// Route is called for rejected connections. They do not consume payload bytes.
func Route(m *adapter.InboundContext, index int, target string) {
	journal.Lock()
	defer journal.Unlock()
	recordLocked(m, index, owner(m, index, target), nil, nil)
}

// Counters wrap the inbound connection after sniffed bytes have been put back.
// Reads are uploads from the app. Writes are downloads to the app.
func Track(m *adapter.InboundContext, index int, target string, closeConn func() error) ([]*atomic.Int64, []*atomic.Int64, N.CloseHandlerFunc) {
	key := owner(m, index, target)
	connection := newStream(m, key, closeConn)
	connection.target = target
	connection.sealed = seal(m)
	journal.Lock()
	defer journal.Unlock()
	if filter := matchLocked(key, connection, time.Now().Unix()); filter != nil {
		key.Route = "block"
		recordLocked(m, -1, key, nil, filter)
		return nil, nil, nil
	}
	if g := Current(); g.Revision != m.NextRevision && g.changed(connection) {
		return nil, nil, nil
	}
	open[connection] = struct{}{}
	bucket := key
	if len(meters) >= 1024 && meters[bucket] == nil {
		// Bound memory even on machines that constantly spawn new processes.
		bucket.Process, bucket.Identity, bucket.Service = "", Identity{}, ""
	}
	group := meters[bucket]
	if group == nil {
		group = new(counters)
		meters[bucket] = group
	}
	group.active++
	upload, download := []*atomic.Int64{&group.up}, []*atomic.Int64{&group.down}
	var flow *counters
	if journal.enabled {
		flow = &counters{active: 1}
		recordLocked(m, index, key, flow, nil)
		upload = append(upload, &flow.up)
		download = append(download, &flow.down)
	}
	return upload, download, N.OnceClose(func(error) {
		journal.Lock()
		group.active--
		delete(open, connection)
		if flow != nil {
			flow.active = 0
		}
		journal.Unlock()
	})
}

func Decisions() []Decision {
	journal.Lock()
	defer journal.Unlock()
	if journal.length > 0 && journal.retention > 0 {
		first := (journal.next - journal.length + len(journal.entries)) % len(journal.entries)
		if journal.entries[first].Time+journal.retention <= time.Now().Unix() {
			expireLocked()
		}
	}
	result := make([]Decision, journal.length)
	for i := range result {
		r := journal.entries[(journal.next-1-i+len(journal.entries))%len(journal.entries)]
		result[i] = r.Decision
		if b := r.bytes; b != nil {
			result[i].Down, result[i].Up, result[i].Active = b.down.Load(), b.up.Load(), b.active
		}
	}
	return result
}

func Traffic(reset bool) []Usage {
	journal.Lock()
	defer journal.Unlock()
	if reset {
		clearHistoryLocked()
	}
	now := time.Now().Unix()
	rows := make([]Usage, 0, len(meters))
	for key, b := range meters {
		row := Usage{Owner: key, Blocked: matchLocked(key, nil, now) != nil, Active: b.active}
		if reset {
			// Live connections hold pointers to these atomics. Reset in place
			// so subsequent reads and writes stay attached to the same meter.
			if b.active == 0 && !row.Blocked {
				delete(meters, key)
				continue
			}
			b.up.Store(0)
			b.down.Store(0)
		} else {
			row.Up, row.Down = b.up.Load(), b.down.Load()
		}
		rows = append(rows, row)
	}
	return rows
}

func SampleTime() float64 { return time.Since(started).Seconds() }
