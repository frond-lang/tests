package main

import (
	"fmt"
	"os"
	"strconv"
	"time"
)

func mix(x uint32) uint32 {
	for i := 0; i < 10000000; i++ {
		x ^= x << 13
		x ^= x >> 17
		x ^= x << 5
	}
	return x
}

func arraySum(seed uint32) int64 {
	a := make([]uint32, 1048576)
	for i := range a {
		a[i] = uint32(i) ^ seed
	}
	var sum int64
	for i := range a {
		sum += int64(a[(i*4099)&1048575])
	}
	return sum
}

func buildTable(keys []string) map[string]int64 {
	m := make(map[string]int64)
	for i, k := range keys {
		m[k] = int64(i)
	}
	return m
}

func lookup(m map[string]int64, keys []string) int64 {
	var sum int64
	for i := 0; i < 524288; i++ {
		sum += m[keys[(i*4099)&65535]]
	}
	return sum
}

func main() {
	seed := uint32(len(os.Args[1]))
	keys := make([]string, 65536)
	for i := range keys {
		keys[i] = "symbol_" + strconv.Itoa(i)
	}
	t0 := time.Now()
	x := mix(seed)
	t1 := time.Now()
	y := arraySum(seed)
	t2 := time.Now()
	m := buildTable(keys)
	t3 := time.Now()
	z := lookup(m, keys)
	t4 := time.Now()
	fmt.Println(x, y, z, t1.Sub(t0).Nanoseconds(), t2.Sub(t1).Nanoseconds(),
		t3.Sub(t2).Nanoseconds(), t4.Sub(t3).Nanoseconds())
}
