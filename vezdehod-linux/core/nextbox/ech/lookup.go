package dns

import (
	"net/netip"
	"strings"
	"time"

	wire "github.com/miekg/dns"
	"golang.org/x/crypto/cryptobyte"
)

// Read the public_name from each ECHConfig. No changes to DNS or TLS on the wire.
func publicNames(raw []byte) []string {
	data := cryptobyte.String(raw)
	var configs cryptobyte.String
	if !data.ReadUint16LengthPrefixed(&configs) || !data.Empty() {
		return nil
	}
	var names []string
	for !configs.Empty() {
		var version uint16
		var config, key, suites, name, extensions cryptobyte.String
		if !configs.ReadUint16(&version) || !configs.ReadUint16LengthPrefixed(&config) {
			return nil
		}
		if version != 0xfe0d || !config.Skip(3) || !config.ReadUint16LengthPrefixed(&key) || key.Empty() ||
			!config.ReadUint16LengthPrefixed(&suites) || suites.Empty() || len(suites)%4 != 0 || !config.Skip(1) ||
			!config.ReadUint8LengthPrefixed(&name) || name.Empty() || !config.ReadUint16LengthPrefixed(&extensions) || !config.Empty() {
			continue
		}
		names = append(names, string(name))
	}
	return names
}

func (r *Router) rememberECH(host string, record *wire.HTTPS) {
	if record.Hdr.Ttl == 0 || !strings.EqualFold(host, FqdnToDomain(record.Hdr.Name)) {
		return
	}
	for _, value := range record.Value {
		if ech, ok := value.(*wire.SVCBECHConfig); ok {
			if names := publicNames(ech.ECH); len(names) != 0 {
				r.echNames.AddWithLifetime(strings.ToLower(host), &names, time.Duration(record.Hdr.Ttl)*time.Second)
			}
		}
	}
}

func (r *Router) LookupECHDomain(ip netip.Addr, outer string) string {
	if outer == "" || !ip.IsValid() || r.echNames == nil {
		return ""
	}
	host, ok := r.LookupReverseMapping(ip)
	if !ok || strings.EqualFold(host, outer) {
		return ""
	}
	names, ok := r.echNames.Get(strings.ToLower(host))
	if !ok {
		return ""
	}
	for _, name := range *names {
		if strings.EqualFold(outer, name) {
			return host
		}
	}
	return ""
}
