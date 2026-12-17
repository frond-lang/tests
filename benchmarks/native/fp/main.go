package main

import (
	"fmt"
	"os"
	"time"
)

// Explicit rounding keeps multiplication and addition separate on FMA targets.
func chain32(x float32) float32 {
	for i := 0; i < 10000000; i++ {
		x = float32(x*(1+0x1p-23)) + 0x1p-23
	}
	return x
}

func chain64(x float64) float64 {
	for i := 0; i < 10000000; i++ {
		x = float64(x*(1+0x1p-23)) + 0x1p-23
	}
	return x
}

func update32(x, y []float32) {
	for pass := 0; pass < 128; pass++ {
		for i := range y {
			y[i] = float32(y[i]*0.99609375) + x[i]
		}
	}
}

func update64(x, y []float64) {
	for pass := 0; pass < 128; pass++ {
		for i := range y {
			y[i] = float64(y[i]*0.99609375) + x[i]
		}
	}
}

func main() {
	seed := float64(len(os.Args[1])) * 0.03125
	x32, y32 := make([]float32, 262144), make([]float32, 262144)
	x64, y64 := make([]float64, 262144), make([]float64, 262144)
	for i := range x64 {
		x64[i] = float64(i&1023) * 0.0009765625
		x32[i] = float32(x64[i])
		y32[i] = float32(seed)
		y64[i] = seed
	}
	t0 := time.Now()
	a := chain32(float32(seed))
	t1 := time.Now()
	b := chain64(seed)
	t2 := time.Now()
	update32(x32, y32)
	t3 := time.Now()
	update64(x64, y64)
	t4 := time.Now()
	var c, d float64
	for i := range y64 {
		c += float64(y32[i])
		d += y64[i]
	}
	fmt.Println(int64(a*0x1p24), int64(b*0x1p52), int64(c*0x1p29), int64(d*0x1p29),
		t1.Sub(t0).Nanoseconds(), t2.Sub(t1).Nanoseconds(),
		t3.Sub(t2).Nanoseconds(), t4.Sub(t3).Nanoseconds())
}
