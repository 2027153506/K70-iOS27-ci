package main

import (
	"bytes"
	"os"
	"testing"
)

func reject(t *testing.T, bad func()) {
	t.Helper()
	defer func() {
		if recover() == nil {
			t.Fatal("accepted invalid fixture")
		}
	}()
	bad()
}
func TestHeader(t *testing.T) {
	b, e := os.ReadFile("layout.bin")
	check(e)
	rows := layout(b)
	for i, h := range [][]byte{osHeader, systemHeader} {
		verifyHeader(h, rows[i], rows[i+2])
		for _, at := range []int{0, 16, 40, 91, 127, 153, 160, 543} {
			changed := bytes.Clone(h)
			changed[at] ^= 1
			reject(t, func() { verifyHeader(changed, rows[i], rows[i+2]) })
		}
	}
	reject(t, func() { layout(b[:4095]) })
	b[56] ^= 1
	copy(b[4064:], sum(b[:4064]))
	reject(t, func() { layout(b) })
}
func TestPages(t *testing.T) {
	b := make([]byte, 2*page)
	b[page+7] = 1
	table := append(sum(b[:page]), sum(b[page:])...)
	verifyPages(b, table, 0)
	verifyPages(b[page:], table, 1)
	reject(t, func() { verifyPages(b, table, 1) })
	reject(t, func() { verifyPages(b[:page+1], table, 0) })
	b[page+1] ^= 1
	reject(t, func() { verifyPages(b, table, 0) })
}
func TestBoundary(t *testing.T) {
	dir := t.TempDir()
	m := &medium{stride: 5}
	for _, s := range []string{"ABCDE", "FGHIJ", "KL"} {
		path := dir + "/" + s
		check(os.WriteFile(path, []byte(s), 0400))
		f := regular(path, int64(len(s)))
		defer f.Close()
		m.files = append(m.files, f)
	}
	dst := make([]byte, 9)
	m.read(dst, 3)
	must(string(dst) == "DEFGHIJKL", "incorrect reassembly")
	reject(t, func() { m.read(dst, 4) })
	reject(t, func() { m.read(dst, -1) })
	reject(t, func() { m.read(dst, total-8) })
	check(os.Symlink("KL", dir+"/alias"))
	reject(t, func() { regular(dir+"/alias", 2) })
}
