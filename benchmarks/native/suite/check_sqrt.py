"""Check native Power.sqrt against deterministic finite f32 and f64 reference values."""
import argparse
import math
from pathlib import Path
import random
import struct
import subprocess
import tempfile

from common import ROOT, build, environment


def make_case(rng, width, size):
    fmt, exponent_bits = ("f", 8) if width == 32 else ("d", 11)
    mantissa = width - exponent_bits - 1
    infinity = ((1 << exponent_bits) - 1) << mantissa
    # Include the subnormal/normal transition and largest finite numbers.
    patterns = [1, 2, 3, (1 << mantissa) - 1, 1 << mantissa, (1 << mantissa) + 1,
                infinity - 1, infinity - 2]
    patterns.extend(rng.randrange(1, infinity) for _ in range(size - len(patterns)))
    inputs = [struct.unpack(">" + fmt, n.to_bytes(width // 8, "big"))[0] for n in patterns]
    expected = [struct.unpack(">" + fmt, struct.pack(">" + fmt, math.sqrt(x)))[0] for x in inputs]

    def literals(xs):
        return ", ".join(x.hex() + ("f32" if width == 32 else "") for x in xs)

    return f"""fun test{width}(): i32 {{
    val xs = [{literals(inputs)}]
    val expected = [{literals(expected)}]
    var i: usize = 0
    while i < xs.len() {{
        if Power.sqrt(xs[i]) != expected[i] {{
            println("f{width} mismatch at {{i}}")
            return 1
        }}
        i = i + 1
    }}
    0
}}"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fronc", type=Path)
    ap.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    args = ap.parse_args()
    rng = random.Random(156482)
    size = 1024
    with tempfile.TemporaryDirectory(prefix="frond-sqrt-") as tmp:
        work = Path(tmp)
        source = work / "Main.frond"
        source.write_text("\n".join(["import std.io.Console.{println}", "import std.math.Power", make_case(rng, 32, size),
                                     make_case(rng, 64, size), "fun main(): i32 { test32() + test64() }"]),
                          encoding="ascii")
        env = dict(environment(), SURVEY_STD=str(args.std.resolve()))
        exe, *_ = build(args.fronc.resolve(strict=True), source, work / "bin", env)
        subprocess.run([exe], cwd=work, check=True, timeout=15)
        print(f"checked {size} positive finite samples per precision")


if __name__ == "__main__":
    main()
