"""Verify array updates, short input traps and the optimized LLVM loop bodies."""
import argparse
import ctypes
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path

from common import HERE, ROOT, build, environment


def run(cc, std, work):
    # Suppress the Windows crash dialog for deliberate llvm.trap invocations.
    if os.name == "nt":
        ctypes.windll.kernel32.SetErrorMode(0x0002)
    env = dict(environment(), SURVEY_STD=str(std))
    fixture = ROOT / "tests/fixtures/native_slice6e/cases/68_array_invariants/src/Main.frond"
    short = work / "Main.frond"
    original = fixture.read_text(encoding="utf8")
    if original.count("fun main(): i32 {") != 1:
        raise ValueError("array fixture changed")
    # Only update() may trap. A later access in the positive fixture would
    # otherwise hide a missing bounds check in the loop itself.
    short.write_text(original.split("fun main(): i32 {")[0] + """fun main(): i32 {
    val x = [2.0f32, ..36]
    val y = [4.0f32, ..37]
    update(x, y)
    0
}
""", encoding="utf8")
    for level in ("0", "1", "2"):
        options = dict(env, FRONDC_NATIVE_OPT=level)
        valid, *_ = build(cc, fixture, work / ("valid" + level), options)
        subprocess.run([valid], cwd=work, check=True, timeout=10)
        invalid, *_ = build(cc, short, work / ("short" + level), options)
        rc = subprocess.run([invalid], cwd=work, timeout=10).returncode
        traps = {0xC000001D, 0x80000003} if os.name == "nt" else {-signal.SIGILL, -signal.SIGTRAP}
        if rc not in traps:
            raise RuntimeError(f"O{level} expected a bounds trap, got {rc}")
        print(f"O{level} valid updates passed, shorter input trapped")

    # Verify both collector configurations. Proven numeric array loops keep a
    # poll before entry, then leave their hot loop free for LLVM vectorization.
    for gc in ("lxr", "off"):
        _, _, _, ir = build(cc, HERE.parent / "fp/Main.frond", work / ("fp-" + gc),
                            dict(env, FRONDC_GC=gc, FROND_NATIVE_DUMP_IR="2"))
        for bits, scalar in ((32, "float"), (64, "double")):
            body = re.search(rf"^define [^\n]*@frond_update{bits}\(.*?^}}", ir.decode(), re.M | re.S)
            if not body:
                raise RuntimeError(f"missing update{bits} IR with GC={gc}")
            widths = [set(re.findall(rf"{op} <(\d+) x {scalar}>", body[0])) for op in ("fmul", "fadd")]
            if not widths[0].intersection(widths[1]) or "llvm.trap" not in body[0]:
                raise RuntimeError(f"update{bits} missing vector arithmetic or bounds trap with GC={gc}")
            print(f"GC={gc} update{bits} vector widths {sorted(widths[0] & widths[1])}, bounds trap present")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fronc", type=Path)
    parser.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="frond-array-") as tmp:
        run(args.fronc.resolve(strict=True), args.std.resolve(strict=True), Path(tmp))
