// SPDX-License-Identifier: BSD-3-Clause
// Read-only verification of this specific split SHNGROOT image. No disk devices,
// extraction, mounts or guest code. Public policies are embedded by verify_stage.py.
package main

import (
	"bytes"
	"crypto"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/sha512"
	_ "embed"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"os"
	"runtime"
	"time"
)

//go:embed public.bin
var public []byte

//go:embed OS.header
var osHeader []byte

//go:embed SystemOS.header
var systemHeader []byte

//go:embed index.json
var index []byte

const (
	indexHash = "5c5ef05fd63cc0f8cc8aa91913a4304f8894409ef5a8f6af23a53bce4be37427"
	wholeHash = "b788ed29a7bf5d9659005e9de09ff378b8159406642c89d3b254f4a32d8ef1e8"
	keyHash   = "03241b47256d147a84cc081028a3b613361460f70c88d49f68fa4b44a1924cbf"
	total     = 16633561088
	band      = 128 << 20
	page      = 4096
)

var le = binary.LittleEndian

type row struct {
	name      string
	off, size int64
	checksum  []byte
}
type medium struct {
	files  []*os.File
	stride int64
}

func must(ok bool, msg string) {
	if !ok {
		panic(msg)
	}
}
func check(e error) {
	if e != nil {
		panic(e)
	}
}
func sum(data []byte) []byte { s := sha256.Sum256(data); return s[:] }
func hexstr(b []byte) string { return hex.EncodeToString(b) }
func regular(name string, n int64) *os.File {
	orig, e := os.Lstat(name)
	check(e)
	must(orig.Mode().IsRegular() && orig.Size() == n && orig.Mode().Perm()&0222 == 0, "wrong type, size or permissions: "+name)
	f, e := os.Open(name)
	check(e)
	info, e := f.Stat()
	check(e)
	must(os.SameFile(orig, info) && info.Size() == n, "changed file: "+name)
	return f
}
func open(single bool) *medium {
	must(hexstr(sum(index)) == indexHash, "unrecognized index")
	if single {
		return &medium{[]*os.File{regular("vermeer-readonly.blocks", total)}, total}
	}
	idx := regular("index.json", int64(len(index)))
	defer idx.Close()
	actual, e := io.ReadAll(io.LimitReader(idx, int64(len(index)+1)))
	check(e)
	must(bytes.Equal(actual, index), "wrong index on device")
	m := &medium{stride: band}
	for pos := int64(0); pos < total; pos += band {
		m.files = append(m.files, regular(fmt.Sprintf("media-%03d.bin", pos/band), min(total-pos, band)))
	}
	return m
}
func (m *medium) read(dst []byte, pos int64) {
	must(pos >= 0 && pos <= total && int64(len(dst)) <= total-pos, "out of bounds")
	for len(dst) > 0 {
		off := pos % m.stride
		n := min(int64(len(dst)), m.stride-off)
		k, e := m.files[pos/m.stride].ReadAt(dst[:n], off)
		check(e)
		must(int64(k) == n, "short file")
		pos += n
		dst = dst[n:]
	}
}
func layout(b []byte) []row {
	must(len(b) == page && string(b[:8]) == "SHNGROOT" && le.Uint32(b[8:]) == 2 && le.Uint32(b[12:]) == 4 &&
		le.Uint64(b[16:]) == total && bytes.Equal(sum(b[:4064]), b[4064:]), "bad SHNGROOT")
	var rows []row
	off := int64(1 << 20)
	for i, name := range []string{"OS", "SystemOS", "OS.vroot", "SystemOS.vroot"} {
		p := b[24+i*128 : 24+(i+1)*128]
		unit, flags := uint32(512), uint32(1)
		if i > 1 {
			unit, flags = page, 3
		}
		n := int64(le.Uint64(p[40:]))
		must(string(bytes.TrimRight(p[:32], "\x00")) == name && int64(le.Uint64(p[32:])) == off &&
			n > 0 && n <= total-off && le.Uint32(p[48:]) == unit && le.Uint32(p[52:]) == flags &&
			bytes.Equal(p[88:], make([]byte, 40)), "invalid layout window: "+name)
		rows = append(rows, row{name, off, n, p[56:88]})
		off = (off + n + (1 << 20) - 1) &^ ((1 << 20) - 1)
	}
	must(off == total && bytes.Equal(b[536:4064], make([]byte, 4064-536)), "bad padding")
	return rows
}
func verifyHeader(h []byte, img, table row) {
	must(len(public) == 395 && string(public[:8]) == "VROOTKEY" && bytes.Equal(public[392:], []byte{1, 0, 1}) &&
		hexstr(sum(public)) == keyHash, "wrong VerifiedRoot key")
	must(len(h) == 544 && string(h[:8]) == "VROOT01\x00" && le.Uint32(h[8:]) == 1 &&
		le.Uint32(h[12:]) == 160 && le.Uint32(h[16:]) == page && le.Uint32(h[20:]) == 0 &&
		int64(le.Uint64(h[24:])) == img.size && img.size%page == 0 && int64(le.Uint64(h[32:])) == img.size/page &&
		table.size == img.size/page*32 && bytes.Equal(h[56:88], img.checksum) && bytes.Equal(h[88:120], table.checksum) &&
		bytes.Equal(h[120:152], sum(public)) && le.Uint64(h[152:]) == 1, "wrong manifest: "+img.name)
	key := &rsa.PublicKey{N: new(big.Int).SetBytes(public[8:392]), E: 65537}
	check(rsa.VerifyPKCS1v15(key, crypto.SHA256, sum(h[:160]), h[160:]))
}
func verifyPages(b, table []byte, first int64) {
	must(len(b)%page == 0 && first >= 0 && first+int64(len(b)/page) <= int64(len(table)/32), "block range")
	for len(b) > 0 {
		v := sha256.Sum256(b[:page])
		if !bytes.Equal(v[:], table[first*32:(first+1)*32]) {
			panic(fmt.Sprintf("block %d mismatch", first))
		}
		first++
		b = b[page:]
	}
}
func verify(m *medium) map[string]any {
	start := time.Now()
	header := make([]byte, page)
	m.read(header, 0)
	rows := layout(header)
	whole := sha256.New()
	buf := make([]byte, 2<<20)
	pos := int64(0)
	// Cover every byte exactly once in the combined hash, including alignment gaps.
	consume := func(end int64, visit func([]byte, int64)) {
		for pos < end {
			b := buf[:min(end-pos, int64(len(buf)))]
			m.read(b, pos)
			whole.Write(b)
			if visit != nil {
				visit(b, pos)
			}
			pos += int64(len(b))
		}
	}
	reports := make(map[string]any)
	for i, h := range [][]byte{osHeader, systemHeader} {
		img, tab := rows[i], rows[i+2]
		verifyHeader(h, img, tab)
		table := make([]byte, tab.size)
		m.read(table, tab.off)
		must(bytes.Equal(sum(table), tab.checksum), "unauthenticated hash table")
		consume(img.off, nil)
		d := sha256.New()
		bm := sha512.New384()
		consume(img.off+img.size, func(b []byte, at int64) {
			verifyPages(b, table, (at-img.off)/page)
			d.Write(b)
			bm.Write(b)
		})
		must(bytes.Equal(d.Sum(nil), img.checksum), "bad image digest")
		reports[img.name] = map[string]any{"blocks": img.size / page, "sha256": hexstr(d.Sum(nil)),
			"sha384": hexstr(bm.Sum(nil)), "table_sha256": hexstr(tab.checksum), "signed_header_sha256": hexstr(sum(h)),
			"verified_root_signature": true, "volume_uuid": hexstr(h[40:56])}
	}
	consume(total, nil)
	got := hexstr(whole.Sum(nil))
	must(got == wholeHash, "wrong combined image")
	return map[string]any{"sha256": got, "bytes": pos, "files": len(m.files), "volumes": reports,
		"key_sha256": keyHash, "seconds": time.Since(start).Seconds(), "goos": runtime.GOOS, "arch": runtime.GOARCH}
}
func main() {
	defer func() {
		if e := recover(); e != nil {
			fmt.Fprintln(os.Stderr, "FAIL", e)
			os.Exit(1)
		}
	}()
	single := len(os.Args) == 2 && os.Args[1] == "--single" && runtime.GOOS == "darwin"
	must(single || len(os.Args) == 1, "unsupported arguments")
	m := open(single)
	defer func() {
		for _, f := range m.files {
			f.Close()
		}
	}()
	check(json.NewEncoder(os.Stdout).Encode(verify(m)))
}
