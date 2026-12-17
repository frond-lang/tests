"""Check bounded argument reads and native allocation paths at the page threshold."""
import argparse
import json
from pathlib import Path
import re
import tempfile

from check_bytes import body
from common import HERE, ROOT, build, digest, environment, measure, source_digest


def run(cc, std, work):
    env = dict(environment(), SURVEY_STD=str(std))
    source = HERE / "args_bounds/Main.frond"
    result = dict(compiler=digest(cc), std=source_digest(std), source=digest(source), args={})
    for level in "012":
        exe, _, _, ir = build(cc, source, work / level,
                              dict(env, FRONDC_NATIVE_OPT=level, FROND_NATIVE_DUMP_IR="2"))
        measure([exe, "abc", "", "x" * 4095, "y" * 4096], work, env)
        if re.search(rb"@(?:strn?len|memchr)\(", ir):
            raise RuntimeError("unexpected external argument scan at O" + level)
        result["args"][level] = digest(exe.with_suffix(".o"))
    print("O0, O1, O2 argument boundaries passed")
    raw = dict(env, FROND_NATIVE_DUMP_IR="1")
    boxes = ROOT / "tests/fixtures/native_slice6e/cases/81_box_pages/src/Main.frond"
    _, _, _, ir = build(cc, boxes, work / "boxes", raw)
    make = body(ir, "frond_make")
    if make.count("@frond_alloc_box(") != 3 or "@frond_alloc_record(" not in body(ir, "frond_alloc_box"):
        raise RuntimeError("literal, Ok and Error must use the shared page allocator")
    result["boxes"] = digest(boxes)
    # The array header is 16 bytes. 126 i64s fill the 1024-byte limit exactly.
    probe = work / "Main.frond"
    probe.write_text("".join(
        f"fun row{n}(): i64[] {{ [" + ", ".join(f"{i}i64" for i in range(n)) + "] }\n"
        for n in (126, 127)) +
        "fun main(): i32 {\n"
        "    val a = row126()\n    val b = row127()\n"
        "    if a[125] != 125 || b[126] != 126 { return 1 }\n    0\n}\n", encoding="utf8")
    exe, _, _, ir = build(cc, probe, work / "sizes", raw)
    measure([exe], work, env)
    if ("@frond_alloc_box(i64 1024)" not in body(ir, "frond_row126") or
            "@frond_alloc(i64 1032)" not in body(ir, "frond_row127")):
        raise RuntimeError("incorrect allocation path at 1024-byte boundary")
    result["threshold"] = digest(exe.with_suffix(".o"))
    print("verified both Throw arms and the 1024 / 1032 byte allocation boundary")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fronc", type=Path)
    parser.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="frond-runtime-") as tmp:
        data = run(args.fronc.resolve(strict=True), args.std.resolve(strict=True), Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
