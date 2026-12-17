"""Compare Frond trig kernels with high-precision references. Requires mpmath."""
import argparse
import json
import math
from pathlib import Path
import random
import re
import struct
import tempfile

import mpmath as mp

from common import ROOT, build, digest, environment, measure


OPS = ("sin", "cos", "tan")
# A runtime import or an LLVM intrinsic may both end up calling the platform libm.
EXTERNAL = re.compile(rb'@\"?_?(?:llvm\.)?(?:sin|cos|tan|sincos)(?:f|l|\.f\d+)?\"?\(')


def check_coefficients(source):
    """Reconstruct all polynomial magnitudes and the base-2^24 reduction digits."""
    with mp.workdps(420):
        interval = (0, (mp.pi / 4) ** 2)
        sine = mp.chebyfit(lambda z: (mp.sin(mp.sqrt(z)) / mp.sqrt(z) - 1) / z, interval, 6)
        cosine = mp.chebyfit(lambda z: (mp.cos(mp.sqrt(z)) - 1 + z / 2) / z**2, interval, 6)
        # Taylor coefficients of (tan(r) - r)/r^3 as a function of r^2.
        series = [(-1)**(n - 1) * 2**(2*n) * (2**(2*n) - 1) *
                  mp.bernoulli(2*n) / mp.factorial(2*n) for n in range(2, 11)]
        p, q = mp.pade(series, 4, 4)
        for name, coeffs in (("sin_small", sine), ("cos_small", cosine), ("trig_result", p + q[1:])):
            body = source.split("fun " + name + "(", 1)[1].split("\n}", 1)[0]
            literals = re.findall(r"0x1\.[0-9a-f]+p[-+]\d+", body)
            if sorted(literals) != sorted(abs(float(x)).hex() for x in coeffs):
                raise RuntimeError(f"coefficient mismatch in {name}")
        body = source.split("fun two_over_pi_digit(", 1)[1].split("\n}", 1)[0]
        actual = re.findall(r"(\d+) => 0x([0-9a-f]+)i64", body)
        expected = []
        fraction = 2 / mp.pi
        for i in range(1, 51):
            fraction *= 1 << 24
            digit = int(fraction)
            expected.append((str(i), f"{digit:06x}"))
            fraction -= digit
        if actual != expected:
            raise RuntimeError("2/pi digit mismatch")
    return dict(polynomial_magnitudes=21, two_over_pi_digits=50)


def generate(width, count, seed):
    rng = random.Random(seed + width)
    mantissa, fmt, suffix = (23, ">f", "f32") if width == 32 else (52, ">d", "")

    def number(bits):
        return struct.unpack(fmt, bits.to_bytes(width // 8, "big"))[0]

    def bits(x):
        return int.from_bytes(struct.pack(fmt, x), "big")

    # Directly round at the target precision, including its subnormal range.
    def reference(value):
        exponent = max(int(mp.floor(mp.log(abs(value), 2))) - mantissa, min_exp)
        return math.ldexp(int(mp.nint(mp.ldexp(value, -exponent))), exponent)

    largest = bits(math.inf) - 1
    min_exp = -149 if width == 32 else -1074
    samples = [number(i) for i in (1, 2, (1 << mantissa) - 1, 1 << mantissa, largest, largest - 1)]
    for x in (math.pi / 2, math.pi / 4, math.pi, 2**19, 1.0, 2.0, 2**20, 1e10, 1e25, 1e36):
        samples.extend(number(bits(x) + i) for i in range(-4, 5))
    for k in (1, 2, 3, 7, 9, 100, 257, 4096, 12345, 65535, 121212, 303031, 333772, 333773,
              400000, 10**9, 10**16, 10**30):
        samples.extend(number(bits(float(k * mp.pi / 2)) + i) for i in (-1, 0, 1))
    samples.extend(number(bits(rng.random() * 2**19)) for _ in range(count // 8))
    samples.extend(number(rng.randrange(1, largest + 1)) for _ in range(count - len(samples)))
    xs = [-x if rng.randrange(2) == 0 else x for x in samples]

    def array(name, vs):
        return "    val " + name + " = [" + ", ".join(x.hex() + suffix for x in vs) + "]\n"

    body = f"fun check{width}(): i32 {{\n" + array("input", xs)
    for op in OPS:
        refs = [reference(getattr(mp, op)(x)) for x in xs]
        units = [number(bits(abs(x)) + 1) - abs(x) for x in refs]
        body += array(op + "Ref", refs) + array(op + "Ulp", units)
        body += f"""    var {op}Max = 0.0{suffix}
    var {op}At: usize = 0
"""
    body += "    var i: usize = 0\n    while i < input.len() {\n"
    for op in OPS:
        body += f"""        val {op}Result = Trig.{op}(input[i])
        val {op}Delta = ({op}Result - {op}Ref[i]) / {op}Ulp[i]
        val {op}Abs = if {op}Delta < 0.0{suffix} {{ -{op}Delta }} else {{ {op}Delta }}
        if !({op}Abs <= 2.0{suffix}) {{
            println("FAIL {op} {width} {{i}}")
            return 1
        }}
        if {op}Abs > {op}Max {{
            {op}Max = {op}Abs
            {op}At = i
        }}
"""
    body += "        i = i + 1\n    }\n"
    for op in OPS:
        body += f"""    val {op}Twice = ({op}Max * 2.0{suffix}) as i64
    println("{op} {width} {{{op}Twice}} {{{op}At}}")
"""
    return body + "    0\n}\n", xs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fronc", type=Path)
    parser.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    parser.add_argument("--samples", type=int, default=4096)
    parser.add_argument("--seed", type=int, default=913260)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.samples < 256:
        parser.error("at least 256 samples per precision are required")
    mp.mp.dps = 110
    compiler = args.fronc.resolve(strict=True)
    std = args.std.resolve(strict=True)
    coefficients = check_coefficients((std / 'math/Trig.frond').read_text(encoding='utf8'))
    inputs = {}
    results = {}
    with tempfile.TemporaryDirectory(prefix="frond-trig-") as tmp:
        work = Path(tmp)
        env = dict(environment(), SURVEY_STD=str(std), FROND_NATIVE_DUMP_IR="2")
        source = work / "Main.frond"
        text = "import std.io.Console.{println}\nimport std.math.Trig\n"
        for width in (32, 64):
            function, inputs[width] = generate(width, args.samples, args.seed)
            text += function
        source.write_text(text + "fun main(): i32 { check32() + check64() }\n", encoding="ascii")
        exe, _, _, ir = build(compiler, source, work / "bin", env)
        if b"define " not in ir or EXTERNAL.search(ir):
            raise RuntimeError("missing optimized IR or found an external trigonometric function")
        out, *_ = measure([exe], work, env)
        for line in out.decode("ascii").splitlines():
            op, width, twice, idx = line.split()
            key = f"{op}{width}"
            results[key] = dict(max_ulp=int(twice) / 2, at=inputs[int(width)][int(idx)].hex())
            print(key, results[key])
        if set(results) != {op + str(w) for op in OPS for w in (32, 64)}:
            raise RuntimeError("incomplete result")
        if args.output:
            data = dict(samples=args.samples, seed=args.seed, compiler=digest(compiler),
                        trig=digest(std / "math/Trig.frond"), mpmath=mp.__version__,
                        coefficients=coefficients, results=results)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
