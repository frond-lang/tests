"""Verify guarded UTF-8 borrowing and private loop buffers in native builds."""
import argparse
import ctypes
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile

from common import HERE, ROOT, build, environment


def body(ir, name):
    match = re.search(r"^define [^\n]*@" + name + r"\(.*?^\}", ir.decode(), re.M | re.S)
    if not match:
        raise RuntimeError("missing function " + name)
    return match[0]


def run(compiler, std, work):
    if os.name == "nt":
        ctypes.windll.kernel32.SetErrorMode(0x0002)
    traps = {0xC000001D, 0x80000003} if os.name == "nt" else {-signal.SIGILL, -signal.SIGTRAP}
    env = dict(environment(), SURVEY_STD=str(std))
    cases = ROOT / "tests/fixtures/native_slice6e/cases"
    source = work / "Main.frond"
    tests = [
        'val x = "é".bytes()[2]',
        'val x = at("é", 2)',
        'Mem.copy(dst, 0, "é".bytes(), 1, 2)',
        'Mem.copy(dst, 1, "é".bytes(), 0, 2)',
        'val reversed = dst[2..1] as str',
        'val reversed = dst[2..1]',
    ]
    for opt in ("0", "1", "2"):
        for i, operation in enumerate(tests):
            source.write_text("""import std.core.mem.Mem
fun at(s: str, offset: usize): u8 {
    val b = s.bytes()
    b[offset]
}

fun main(): i32 {
    val dst = [0u8, ..2]
    """ + operation + "\n    0\n}\n", encoding="utf8")
            exe, *_ = build(compiler, source, work / f"bad{opt}_{i}", dict(env, FRONDC_NATIVE_OPT=opt))
            rc = subprocess.run([exe], cwd=work, timeout=10).returncode
            if rc not in traps:
                raise RuntimeError((opt, operation, rc))
        print(f"O{opt} all {len(tests)} invalid operations trapped")

    optimized = dict(env, FROND_NATIVE_DUMP_IR="2")
    _, _, _, ir = build(compiler, cases / "72_bytes/src/Main.frond", work / "bytes", optimized)
    read = body(ir, "frond_read_pair")
    if "llvm.trap" not in read or re.search(r"@(malloc|calloc|frond_alloc)\(", read):
        raise RuntimeError("read_pair must have bounds checks and no allocation")
    if re.search(rb"@(memcmp|bcmp)\(", ir):
        raise RuntimeError("unexpected external byte comparison")
    _, _, _, raw = build(compiler, cases / "76_concat/src/Main.frond", work / "concat",
                         dict(env, FROND_NATIVE_DUMP_IR="1"))
    if "@frond_str_append(" not in body(raw, "frond_repeat_piece"):
        raise RuntimeError("missing private append path")
    if "@frond_str_concat(" not in body(raw, "main"):
        raise RuntimeError("missing immutable fallback")
    _, _, _, raw = build(compiler, cases / "79_slice_string/src/Main.frond", work / "slice",
                         dict(env, FROND_NATIVE_DUMP_IR="1"))
    cut = body(raw, "frond_cut")
    if "@frond_alloc_text_slice(" not in cut or cut.count("@llvm.memcpy.") != 1:
        raise RuntimeError("an immediate byte slice cast must copy exactly once")
    _, _, _, raw = build(compiler, cases / "73_read_write/src/Main.frond", work / "read",
                         dict(env, FROND_NATIVE_DUMP_IR="1"))
    read = body(raw, "frond_u_std_io_File_read_fresh")
    if "@__file_read_into(" not in read or "@llvm.memset." in read:
        raise RuntimeError("expected a fresh read buffer without a redundant fill")
    print("verified guarded byte loads, internal comparison and both concat paths")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fronc", type=Path)
    parser.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="frond-borrow-") as tmp:
        run(args.fronc.resolve(strict=True), args.std.resolve(strict=True), Path(tmp))
