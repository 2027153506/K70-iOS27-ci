// SPDX-License-Identifier: BSD-3-Clause
// Bounded inspectors for two known files. No executable memory, extraction to
// disk, or launch of guest code. The output consists solely of metadata.
package main

import (
	"bytes"
	"compress/zlib"
	"encoding/binary"
	"encoding/xml"
	"io"
)

type record struct {
	kind uint64
	k, v []byte
}

func (t *treeView) forID(id uint64) []record {
	t.records = nil
	t.entry(t.root, id, "", 9)
	return t.records
}
func selectOne(records []record, kind uint64, attr string) []byte {
	var found []byte
	for _, r := range records {
		if r.kind != kind {
			continue
		}
		if attr != "" {
			must(len(r.k) > 10 && u16(r.k, 8) == len(r.k)-10 && r.k[len(r.k)-1] == 0, "xattr name length")
			if string(r.k[10:len(r.k)-1]) != attr {
				continue
			}
		}
		must(found == nil, "ambiguous record")
		if kind == 8 {
			must(len(r.k) == 16 && u64(r.k, 8) == 0, "expected single extent")
		}
		found = r.v
	}
	must(found != nil, "missing file record "+attr)
	return found
}
func (t *treeView) extent(rows []record, n uint64) []byte {
	v := selectOne(rows, 8, "")
	must(n > 0 && n < 1<<20 && len(v) == 24 && u64(v, 0) == (n+page-1)&^(uint64(page)-1) && u64(v, 16) == 0,
		"expected one plaintext file extent")
	at := u64(v, 8)
	var out []byte
	for i := uint64(0); i < u64(v, 0)/page; i++ {
		out = append(out, t.r.block(at+i)...)
	}
	return out[:n]
}
func inodeLength(b []byte) uint64 {
	must(len(b) >= 96 && u16(b, 80)&0xf000 == 0x8000, "not regular")
	n := u16(b, 92)
	at := 96 + 4*n
	must(n > 0 && at+u16(b, 94) == len(b), "invalid inode extensions")
	for i := 0; i < n; i++ {
		kind := b[96+4*i]
		size := u16(b, 98+4*i)
		must(at+size <= len(b), "short inode field")
		if kind == 8 {
			must(size == 40, "bad data stream")
			return u64(b, at)
		}
		at += (size + 7) &^ 7
	}
	panic("no file length")
}
func inflateFork(fork []byte, n uint64) []byte {
	be := binary.BigEndian
	must(n > 0 && n < 1<<20 && len(fork) > 264 && be.Uint32(fork) == 256 && int(be.Uint32(fork[4:]))+int(be.Uint32(fork[12:])) == len(fork), "bad resource fork")
	end := int(be.Uint32(fork[4:]))
	must(end == 260+int(be.Uint32(fork[256:])) && end <= len(fork), "resource fork bounds")
	body := fork[260:end]
	count := int(u32(body, 0))
	must(count == int((n+65535)/65536) && len(body) >= 4+8*count, "compression table length")
	out := make([]byte, 0, n)
	cursor := 4 + 8*count
	for i := 0; i < count; i++ {
		pos, size := int(u32(body, 4+i*8)), int(u32(body, 8+i*8))
		must(pos == cursor && size > 0 && pos+size <= len(body), "zlib chunk bounds")
		part := body[pos : pos+size]
		var block []byte
		if part[0] == 255 {
			block = part[1:]
		} else {
			zr, e := zlib.NewReader(bytes.NewReader(part))
			check(e)
			block, e = io.ReadAll(io.LimitReader(zr, 65537))
			check(e)
			check(zr.Close())
		}
		must(len(block) == min(65536, int(n)-len(out)), "zlib chunk length")
		out = append(out, block...)
		cursor = pos + size
	}
	must(cursor == len(body) && len(out) == int(n), "resource length")
	return out
}
func (t *treeView) systemFiles(paths map[string]uint64) map[string]any {
	version := t.forID(paths["/System/Library/CoreServices/SystemVersion.plist"])
	plist := t.extent(version, inodeLength(selectOne(version, 3, "")))
	must(hexstr(sum(plist)) == "c81b7b4ec009c2d51879f1151099531679bc9873d8108b59a61a860dc4c9ebc7", "version file digest")
	var parsed struct {
		Keys   []string `xml:"dict>key"`
		Values []string `xml:"dict>string"`
	}
	check(xml.Unmarshal(plist, &parsed))
	must(len(parsed.Keys) == len(parsed.Values), "unexpected plist format")
	fields := map[string]string{}
	for i, k := range parsed.Keys {
		fields[k] = parsed.Values[i]
	}
	must(fields["ProductBuildVersion"] == "24A446" && fields["ProductVersion"] == "27.0.1" && fields["ProductName"] == "iPhone OS", "wrong OS release")
	program := t.forID(paths["/sbin/launchd"])
	inode := selectOne(program, 3, "")
	must(u16(inode, 80) == 0100755, "wrong executable mode")
	compression := selectOne(program, 4, "com.apple.decmpfs")
	fork := selectOne(program, 4, "com.apple.ResourceFork")
	must(len(compression) == 20 && u16(compression, 0) == 2 && u16(compression, 2) == 16 &&
		string(compression[4:8]) == "fpmc" && u32(compression, 8) == 4, "unexpected decmpfs")
	must(len(fork) == 52 && u16(fork, 0) == 1 && u16(fork, 2) == 48, "wrong resource descriptor")
	raw := inflateFork(t.extent(t.forID(u64(fork, 4)), u64(fork, 12)), u64(compression, 12))
	must(len(raw) == 639376 && u32(raw, 0) == 0xfeedfacf && u32(raw, 4) == 0x100000c && u32(raw, 8)&0xffffff == 2 &&
		u32(raw, 12) == 2 && hexstr(sum(raw)) == "c640246d38aaeb2d2372aff1e5aa0de59dec267f53c0dfc155f7837e717af68b", "arm64e file identity")
	return map[string]any{"system_version": fields["ProductVersion"], "build": fields["ProductBuildVersion"],
		"product": fields["ProductName"], "plist_sha256": hexstr(sum(plist)), "launchd_sha256": hexstr(sum(raw)),
		"launchd_bytes": len(raw), "launchd_arch": "arm64e", "launchd_executed": false}
}
