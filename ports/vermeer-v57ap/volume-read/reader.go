// SPDX-License-Identifier: BSD-3-Clause
// One-shot, read-only reader. All C calls are synchronous. No raw-device I/O.
package main

/*
#include <stdint.h>
#include <stddef.h>
typedef struct Reader Reader;
Reader *k70Open(uint64_t,uint64_t,uint64_t,const uint8_t*,const uint8_t*,int);
int k70Sectors(Reader*,uint64_t,uint64_t,uint8_t*,uint64_t,int,uint64_t*);
void k70Close(Reader*);
*/
import "C"
import (
	"bytes"
	"crypto"
	"crypto/rsa"
	"crypto/sha256"
	"fmt"
	"math/big"
	"runtime"
	"unsafe"
)

var source *medium

func ptr(b []byte) *C.uint8_t { return (*C.uint8_t)(unsafe.Pointer(&b[0])) }

//export k70Read
func k70Read(off C.uint64_t, n C.uint32_t, dst unsafe.Pointer) (ok C.int) {
	defer func() {
		if recover() != nil {
			ok = 0
		}
	}()
	if n == 0 || n > 81<<20 || off >= total || uint64(n) > total-uint64(off) || dst == nil {
		return 0
	}
	source.read(unsafe.Slice((*byte)(dst), int(n)), int64(off))
	return 1
}

//export k70Hash
func k70Hash(src unsafe.Pointer, n C.size_t, out *C.uint8_t) C.int {
	if src == nil || out == nil || n == 0 || n > 81<<20 {
		return 0
	}
	s := sha256.Sum256(unsafe.Slice((*byte)(src), int(n)))
	copy(unsafe.Slice((*byte)(unsafe.Pointer(out)), 32), s[:])
	return 1
}

//export k70RSA
func k70RSA(k, d, s *C.uint8_t) C.int {
	if k == nil || d == nil || s == nil {
		return 0
	}
	key := C.GoBytes(unsafe.Pointer(k), 395)
	if hexstr(sum(key)) != keyHash {
		return 0
	}
	pub := rsa.PublicKey{N: new(big.Int).SetBytes(key[8:392]), E: 65537}
	if rsa.VerifyPKCS1v15(&pub, crypto.SHA256, C.GoBytes(unsafe.Pointer(d), 32), C.GoBytes(unsafe.Pointer(s), 384)) != nil {
		return 0
	}
	return 1
}

type reader struct {
	handle                                   *C.Reader
	img                                      row
	verified, calls, io, negative, crossings int
}

func (r *reader) read(sector, n uint64, fault, status int) []byte {
	must(n <= 512, "large sector request")
	size := int(n) * 512
	out := bytes.Repeat([]byte{0x5a}, max(size, 1))
	var stats [3]C.uint64_t
	code := C.k70Sectors(r.handle, C.uint64_t(sector), C.uint64_t(n), ptr(out), C.uint64_t(size), C.int(fault), &stats[0])
	must(int(code) == status, fmt.Sprintf("reader status %d / %d at sector %d", code, status, sector))
	if status != 0 {
		must(stats[0] == 0 && bytes.Equal(out, bytes.Repeat([]byte{0x5a}, len(out))), "partial unauthenticated output")
		r.negative++
		return nil
	}
	must(int(stats[0]) == size && int(stats[1]) == int((sector%8+n+7)/8) && stats[2] > 0, "incorrect completion counts")
	r.calls++
	r.verified += int(stats[1])
	r.io += int(stats[2])
	return out
}
func (r *reader) block(p uint64) []byte {
	must(p < uint64(r.img.size/page), "APFS block out of range")
	return r.read(p*8, 8, 0, 0)
}
func (r *reader) compare(first, n uint64) {
	data := r.read(first, n, 0, 0)
	reference := make([]byte, len(data))
	source.read(reference, r.img.off+int64(first)*512)
	must(bytes.Equal(reference, data), "different sector content")
}
func (r *reader) boundaries() {
	sectors := uint64(r.img.size / 512)
	r.compare(0, 1)
	r.compare(sectors-1, 1)
	r.compare(7, 260) // misaligned request spanning both a 4 KiB page and a 128 KiB bounce buffer
	for pos := (r.img.off/band + 1) * band; pos < r.img.off+r.img.size; pos += band {
		first := uint64((pos - r.img.off) / 512)
		r.compare(first-1, 11)
		r.crossings++
	}
	r.read(0, 0, 0, 1)
	r.read(sectors, 1, 0, 1)
	r.read(sectors-1, 2, 0, 1)
	r.read(^uint64(0), 1, 0, 1)
	r.read(7, 3, 1, 3)
	r.read(7, 3, 2, 2)
	r.compare(7, 3) // failure must release the guard
}
func testVolume(img, table row, h []byte) map[string]any {
	verifyHeader(h, img, table)
	start := func(fault int) *C.Reader {
		return C.k70Open(C.uint64_t(img.off), C.uint64_t(img.size), C.uint64_t(table.off), ptr(h), ptr(public), C.int(fault))
	}
	must(start(1) == nil && start(2) == nil, "accepted modified signature or hash table")
	r := reader{handle: start(0), img: img, negative: 2}
	must(r.handle != nil, "VerifiedRoot did not accept "+img.name)
	defer C.k70Close(r.handle)
	r.boundaries()
	root := r.apfs(h)
	return map[string]any{"apfs": root, "verified_pages": r.verified, "sector_requests": r.calls, "transport_reads": r.io,
		"split_boundaries": r.crossings, "negative_cases": r.negative, "volume_sha256": hexstr(img.checksum)}
}
func probe(m *medium) map[string]any {
	source = m
	b := make([]byte, page)
	m.read(b, 0)
	rows := layout(b)
	volumes := map[string]any{}
	for i, h := range [][]byte{osHeader, systemHeader} {
		volumes[rows[i].name] = testVolume(rows[i], rows[i+2], h)
	}
	return map[string]any{"volumes": volumes, "files": len(m.files), "goos": runtime.GOOS, "arch": runtime.GOARCH,
		"index_sha256": hexstr(sum(index)), "key_sha256": keyHash}
}
