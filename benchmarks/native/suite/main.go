package main

import (
	"fmt"
	"math"
	"os"
	"strings"
	"time"
)

func report(name string, start, end time.Time, value int64) {
	fmt.Println(name, value, end.Sub(start).Nanoseconds())
}

func fib(n int) int64 {
	if n < 2 {
		return int64(n)
	}
	return fib(n-1) + fib(n-2)
}

func compute(seed int64) {
	a, b, c := make([]float64, 65536), make([]float64, 65536), make([]float64, 65536)
	for i := range a {
		a[i] = float64((int64(i)*13+seed)%257) / 256
		b[i] = float64((int64(i)*7+seed)%251) / 256
	}
	start := time.Now()
	for i := 0; i < 256; i++ {
		for k := 0; k < 256; k++ {
			v := a[i*256+k]
			for j := 0; j < 256; j++ {
				p := i*256 + j
				c[p] += float64(v * b[k*256+j])
			}
		}
	}
	end := time.Now()
	var sum float64
	for _, v := range c {
		sum += v
	}
	report("matrix", start, end, int64(sum*65536))
	t0 := time.Now()
	var roots, sins float64
	for i := 0; i < 524288; i++ {
		roots += math.Sqrt(a[i&65535] + 0.5)
	}
	t1 := time.Now()
	for i := 0; i < 524288; i++ {
		sins += math.Sin(a[i&65535] * 3)
	}
	t2 := time.Now()
	f := fib(32 + int(seed%2))
	t3 := time.Now()
	report("sqrt", t0, t1, int64(roots*1e6))
	report("sin", t1, t2, int64(sins*1e6))
	report("fib", t2, t3, f)
}

func sorting(seed int64) {
	a, b := make([]uint32, 262144), make([]uint32, 262144)
	x := uint32(seed)
	for i := range a {
		x ^= x << 13
		x ^= x >> 17
		x ^= x << 5
		a[i] = x >> 1
	}
	start := time.Now()
	for width := 1; width < len(a); width *= 2 {
		for left := 0; left < len(a); left += 2 * width {
			mid, end := left+width, left+2*width
			i, j := left, mid
			for k := left; k < end; k++ {
				if j == end || (i < mid && a[i] <= a[j]) {
					b[k] = a[i]
					i++
				} else {
					b[k] = a[j]
					j++
				}
			}
		}
		a, b = b, a
	}
	finish := time.Now()
	var sum int64
	for i, v := range a {
		if i > 0 && v < a[i-1] {
			panic("not sorted")
		}
		sum += int64(v) * int64(i%251+1)
	}
	report("sort", start, finish, sum)
}

type point struct{ x, y int64 }

func containers(seed int64) {
	const n = 524288
	var xs []int64
	t0 := time.Now()
	for i := 0; i < n; i++ {
		xs = append(xs, int64(i)^seed)
	}
	t1 := time.Now()
	var sum int64
	for i := 0; i < n; i++ {
		sum += xs[(i*4099)&524287]
	}
	t2 := time.Now()
	report("push", t0, t1, int64(len(xs)))
	report("list_get", t1, t2, sum)
	points := make([]*point, n)
	t3 := time.Now()
	for i := range points {
		points[i] = &point{int64(i) ^ seed, int64(i) + seed}
	}
	t4 := time.Now()
	sum = 0
	for i := range points {
		p := points[(i*4099)&524287]
		sum += p.x*3 + p.y
	}
	t5 := time.Now()
	report("record_new", t3, t4, int64(len(points)))
	report("record_read", t4, t5, sum)
}

func integers(seed int64) {
	m := make(map[int64]int64)
	t0 := time.Now()
	for i := int64(0); i < 32768; i++ {
		m[i*31+seed] = i
	}
	t1 := time.Now()
	var sum int64
	for i := int64(0); i < 131072; i++ {
		sum += m[((i*4099)&32767)*31+seed]
	}
	t2 := time.Now()
	report("int_set", t0, t1, int64(len(m)))
	report("int_get", t1, t2, sum)
}

func maps(seed int64, repeats int) {
	keys, missing := make([]string, 65536), make([]string, 65536)
	m := make(map[string]int64)
	for i := range keys {
		keys[i] = fmt.Sprintf("symbol_%d", i)
		missing[i] = fmt.Sprintf("absent_%d", i)
		m[keys[i]] = int64(i) + seed
	}
	var hits, misses, total int64
	t0 := time.Now()
	for i := 0; i < 524288; i++ {
		if _, ok := m[keys[(i*4099)&65535]]; ok {
			hits++
		}
	}
	t1 := time.Now()
	for i := 0; i < 524288; i++ {
		if v, ok := m[missing[(i*4099)&65535]]; ok {
			misses += v
		} else {
			misses--
		}
	}
	t2 := time.Now()
	for i := 0; i < 524288*repeats; i++ {
		if v, ok := m[keys[(i*4099)&65535]]; ok {
			total += v
		} else {
			total--
		}
	}
	t3 := time.Now()
	report("has", t0, t1, hits)
	report("miss", t1, t2, misses)
	report("get", t2, t3, total)
}

func checksum(b []byte) int64 {
	var h int64
	for _, v := range b {
		h = (h*31 + int64(v)) & 2147483647
	}
	return h
}

func textBuild(seed int64) {
	parts := []string{"aB0x", "wire", "frnd", "path"}
	t0 := time.Now()
	var builder strings.Builder
	for i := 0; i < 524288; i++ {
		builder.WriteString(parts[(i+int(seed))&3])
	}
	s := builder.String()
	t1 := time.Now()
	small := ""
	for i := 0; i < 4096; i++ {
		small += parts[(i+int(seed))&3]
	}
	t2 := time.Now()
	report("builder", t0, t1, checksum([]byte(s)))
	report("concat", t1, t2, checksum([]byte(small)))
}

func ident(c byte) bool { return c >= 65 && c <= 90 || c >= 97 && c <= 122 || c == 95 }

func scan(b []byte, count bool) int64 {
	m := make(map[string]int64)
	var total int64
	for i := 0; i < len(b); {
		if !ident(b[i]) {
			i++
			continue
		}
		start := i
		i++
		for i < len(b) && (ident(b[i]) || b[i] >= 48 && b[i] <= 57) {
			i++
		}
		total += int64(i - start + 1)
		if count {
			key := string(b[start:i])
			n := m[key] + 1
			m[key] = n
			total += n
		}
	}
	return total + int64(len(m))
}

func files(mode string) {
	source := "input.bin"
	if mode == "source" {
		source = "source.bin"
	}
	data, err := os.ReadFile(source)
	if err != nil {
		panic(err)
	}
	if mode == "source" {
		a := time.Now()
		words := scan(data, false)
		b := time.Now()
		freq := scan(data, true)
		c := time.Now()
		report("scan", a, b, words)
		report("symbols", b, c, freq)
	} else {
		a := time.Now()
		if err := os.WriteFile("output.bin", data, 0600); err != nil {
			panic(err)
		}
		b := time.Now()
		read, err := os.ReadFile("output.bin")
		if err != nil {
			panic(err)
		}
		c := time.Now()
		hash := checksum(read)
		d := time.Now()
		report("write", a, b, int64(len(data)))
		report("read", b, c, int64(len(read)))
		report("hash", c, d, hash)
	}
}

func main() {
	mode := os.Args[1]
	seed := int64(len(os.Args[2]))
	switch mode {
	case "compute":
		compute(seed)
	case "sort":
		sorting(seed)
	case "containers":
		containers(seed)
	case "integers":
		integers(seed)
	case "maps":
		maps(seed, len(os.Args[3]))
	case "text":
		textBuild(seed)
	case "source", "io":
		files(mode)
	case "noop":
	default:
		panic(mode)
	}
}
