// SPDX-License-Identifier: BSD-3-Clause
// Targeted, read-only traversal of the two pinned 24A446 APFS images. No mounts,
// snapshot selection, filesystem changes, decompression or execution of files.
// On-disk structures: Apple File System Reference, sections on checkpoints,
// object maps, volumes, directory records and B-trees.
package main

import (
	"bytes"
	"fmt"
	"strings"
)

func u16(b []byte, i int) int    { return int(le.Uint16(b[i:])) }
func u32(b []byte, i int) uint32 { return le.Uint32(b[i:]) }
func u64(b []byte, i int) uint64 { return le.Uint64(b[i:]) }
func fletcher(b []byte) bool {
	if len(b) != page {
		return false
	}
	const m uint64 = 0xffffffff
	var lo, hi uint64
	for i := 8; i < page; i += 4 {
		lo = (lo + uint64(u32(b, i))) % m
		hi = (hi + lo) % m
	}
	a := m - (lo+hi)%m
	return (m-(lo+a)%m)<<32|a == u64(b, 0)
}
func object(b []byte, kind uint32) {
	must(fletcher(b) && u32(b, 24)&0xffff == kind, fmt.Sprintf("unexpected APFS object %x (expected %x)", u32(b, 24), kind))
}

type btree struct {
	b                          []byte
	flags, level, n, base, end int
}

func node(b []byte, omap bool) btree {
	t := btree{b: b, flags: u16(b, 32), level: u16(b, 34), n: int(u32(b, 36)), base: 56 + u16(b, 40) + u16(b, 42), end: page}
	kind := uint32(3)
	if t.flags&1 != 0 {
		t.end -= 40
		kind = 2
	}
	width := 8
	subtype := uint32(14)
	if omap {
		width = 4
		subtype = 11
	}
	must(t.n > 0 && t.level <= 8 && (t.level == 0) == (t.flags&2 != 0) && (t.flags&4 != 0) == omap &&
		u16(b, 40) == 0 && 56+width*t.n <= t.base && t.base < t.end, "B-tree geometry")
	if t.flags&16 == 0 {
		object(b, kind)
		must(u32(b, 28) == subtype, "B-tree subtype")
	} else {
		// Sealed volume headerless nodes are authenticated through the outer
		// VerifiedRoot table. This reader does not claim to validate an Apple seal.
		must(!omap && t.flags&8 != 0 && bytes.Equal(b[:32], make([]byte, 32)), "unsupported headerless node")
	}
	return t
}
func (t btree) pair(i int) ([]byte, []byte) {
	must(i >= 0 && i < t.n, "key index")
	p := 56 + i*8
	var k, v, kn, vn int
	if t.flags&4 != 0 {
		p = 56 + i*4
		k = t.base + u16(t.b, p)
		v = t.end - u16(t.b, p+2)
		kn = 16
		vn = 16
		if t.level > 0 {
			vn = 8
		}
	} else {
		k = t.base + u16(t.b, p)
		v = t.end - u16(t.b, p+4)
		kn = u16(t.b, p+2)
		vn = u16(t.b, p+6)
	}
	must(kn >= 8 && k >= t.base && k+kn <= v && v+vn <= t.end, "invalid B-tree pair")
	return t.b[k : k+kn], t.b[v : v+vn]
}
func (r *reader) omap(addr uint64) uint64 {
	h := r.block(addr)
	object(h, 11)
	must(u64(h, 8) == addr && u32(h, 40) == 0x40000002, "expected physical object map")
	return u64(h, 48)
}
func (r *reader) lookup(tree, id, xid uint64) (uint64, uint32) {
	last := 9
	for {
		t := node(r.block(tree), true)
		must(t.level < last && u64(t.b, 8) == tree, "object map depth")
		last = t.level
		pos := -1
		for i := 0; i < t.n; i++ {
			k, _ := t.pair(i)
			if u64(k, 0) > id || u64(k, 0) == id && u64(k, 8) > xid {
				break
			}
			pos = i
		}
		must(pos >= 0, "no object map predecessor")
		k, v := t.pair(pos)
		if t.level > 0 {
			tree = u64(v, 0)
			continue
		}
		must(u64(k, 0) == id && u64(k, 8) <= xid && u32(v, 0)&5 == 0 && u32(v, 4) == page, "invalid object map value")
		return u64(v, 8), u32(v, 0)
	}
}

const idMask = uint64(0x0fffffffffffffff)

type treeView struct {
	r                  *reader
	mapRoot, root, xid uint64
	visited            int
	records            []record
}

func (f *treeView) entry(oid, parent uint64, name string, prev int) (uint64, int) {
	f.visited++
	must(f.visited <= 384, "lookup budget")
	phys, oflags := f.r.lookup(f.mapRoot, oid, f.xid)
	t := node(f.r.block(phys), false)
	must(t.level < prev && (t.flags&1 != 0) == (oid == f.root), "unexpected filesystem tree level")
	if t.flags&16 == 0 {
		must(u64(t.b, 8) == oid && u64(t.b, 16) <= f.xid, "wrong filesystem node")
	} else {
		must(oflags&8 != 0, "missing no-header flag")
	}
	for i := 0; i < t.n; i++ {
		k, v := t.pair(i)
		id := u64(k, 0) & idMask
		if id > parent {
			break
		}
		if t.level > 0 {
			if i+1 < t.n {
				next, _ := t.pair(i + 1)
				if u64(next, 0)&idMask < parent {
					continue
				}
			}
			must(len(v) >= 8, "short child")
			child := u64(v, 0)
			if t.flags&8 != 0 {
				must(child < idMask-f.root, "relative child")
				child += f.root
			}
			if x, typ := f.entry(child, parent, name, t.level); x != 0 {
				return x, typ
			}
		} else if id == parent && name == "" {
			must(len(f.records) < 16, "unexpected file record count")
			f.records = append(f.records, record{u64(k, 0) >> 60, k, v})
		} else if id == parent && u64(k, 0)>>60 == 9 {
			must(len(k) >= 13 && int(u32(k, 8)&0x3ff) == len(k)-12 && k[len(k)-1] == 0 && len(v) >= 18, "bad directory entry")
			if string(k[12:len(k)-1]) == name {
				return u64(v, 0), u16(v, 16) & 15
			}
		}
	}
	return 0, 0
}
func (f *treeView) resolve(path string, want int) uint64 {
	id := uint64(2)
	typ := 4
	for _, component := range strings.Split(strings.TrimPrefix(path, "/"), "/") {
		must(typ == 4, "expected directory in "+path)
		id, typ = f.entry(f.root, id, component, 9)
		must(id != 0, "missing directory record: "+path)
	}
	must(typ == want, fmt.Sprintf("unexpected type %d for %s", typ, path))
	return id
}
func (r *reader) apfs(h []byte) map[string]any {
	nx := r.block(0)
	object(nx, 1)
	must(string(nx[32:36]) == "NXSB" && u32(nx, 36) == page && u64(nx, 40) == uint64(r.img.size/page), "APFS container geometry")
	xid := u64(nx, 16)
	base, num := u64(nx, 112), uint64(u32(nx, 104))
	index, count := uint64(u32(nx, 136)), uint64(u32(nx, 140))
	must(num > 1 && num < 1024 && index < num && count == 2 && base < uint64(r.img.size/page)-num, "unsupported checkpoint geometry")
	cm := r.block(base + index)
	object(cm, 12)
	at := base + (index+1)%num
	cp := r.block(at)
	object(cp, 1)
	must(u64(cm, 16) == xid && u32(cm, 32)&1 == 1 && u64(cp, 16) == xid && bytes.Equal(cp[32:184], nx[32:184]) &&
		u64(nx, 184) == u64(cp, 184) && u64(cp, 184) != 0, "invalid checkpoint")
	volID := u64(cp, 184)
	addr, _ := r.lookup(r.omap(u64(cp, 160)), volID, xid)
	vol := r.block(addr)
	object(vol, 13)
	must(string(vol[32:36]) == "APSB" && u64(vol, 8) == volID && u64(vol, 16) <= xid &&
		bytes.Equal(h[40:56], vol[240:256]), "APFS volume UUID mismatch")
	name := string(bytes.SplitN(vol[704:960], []byte{0}, 2)[0])
	f := treeView{r: r, mapRoot: r.omap(u64(vol, 128)), root: u64(vol, 136), xid: xid}
	paths := map[string]uint64{}
	var content map[string]any
	switch r.img.name {
	case "OS":
		must(name == "Rave24A446.V57OS" && u16(vol, 964) == 1, "wrong system volume")
		paths["/sbin/launchd"] = f.resolve("/sbin/launchd", 8)
		paths["/System/Library/CoreServices/SystemVersion.plist"] = f.resolve("/System/Library/CoreServices/SystemVersion.plist", 8)
		content = f.systemFiles(paths)
	case "SystemOS":
		must(name == "Rave24A446.V57SystemCryptex", "wrong cryptex")
		paths["/System/Library"] = f.resolve("/System/Library", 4)
		paths["/usr/lib"] = f.resolve("/usr/lib", 4)
	default:
		panic("unrecognized volume")
	}
	must(u64(vol, 16) == xid, "checkpoint transaction mismatch")
	return map[string]any{"name": name, "uuid": hexstr(vol[240:256]), "xid": xid, "checkpoint_block": at,
		"volume_block": addr, "root_tree_oid": f.root, "directory_records": paths, "fs_nodes_visited": f.visited,
		"role": u16(vol, 964), "sealed_tree_format": u64(vol, 56)&0x20 != 0, "inspected_files": content}
}
