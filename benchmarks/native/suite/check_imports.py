"""Audit the optimized IR, COFF references and PE imports of Windows x64 test programs."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from common import HERE, ROOT, build, digest, environment, source_digest


SOURCES = {
    "suite": HERE / "Main.frond",
    "math": ROOT / "tests/fixtures/native_slice6e/cases/71_trig/src/Main.frond",
    "maps": HERE / "stress/Main.frond",
}
# LLVM sqrt is expected to become a hardware instruction. Check the object too.
EXTERNAL = re.compile(
    r"(?:__imp_)?_*(?:(?:sin|cos|tan|sincos|sqrt)(?:f|l)?|memcmp|bcmp)(?:@\d+)?", re.I
)
INTRINSIC = re.compile(r"llvm\.(?:sin|cos|tan|sincos|memcmp|bcmp)\..*")


def dumpbin():
    tool = shutil.which("dumpbin")
    if tool:
        return Path(tool)
    vs = Path("C:/Program Files/Microsoft Visual Studio")
    tools = sorted(vs.glob("*/*/VC/Tools/MSVC/*/bin/Hostx64/x64/dumpbin.exe"))
    if not tools:
        raise RuntimeError("pass --dumpbin with a Visual Studio x64 dumpbin.exe path")
    return tools[-1]


def imports(text):
    dlls = {}
    current = None
    for line in text.splitlines():
        line = line.strip()
        if line.lower().endswith(".dll"):
            current = dlls.setdefault(line, [])
        elif line == "Summary":
            break
        elif current is not None:
            match = re.fullmatch(r"[0-9A-Fa-f]+\s+(\S+)", line)
            if match:
                current.append(match[1])
    if not dlls or not all(dlls.values()):
        raise RuntimeError("incomplete PE imports")
    return dlls


def inspect(tool, exe, ir):
    def dump(flag, path):
        data = subprocess.check_output([tool, "/nologo", flag, path])
        return data.decode("ascii", errors="replace")

    obj = exe.with_suffix(".o")
    decls = sorted(re.findall(r'^declare [^@\n]+@"?([^"(\s]+)"?\(', ir.decode("utf8"), re.M))
    external = sorted(re.findall(r"UNDEF[^\n|]*External\s*\|\s*(\S+)", dump("/symbols", obj)))
    dlls = imports(dump("/imports", exe))
    if not decls or not external or b"define " not in ir:
        raise RuntimeError("incomplete IR or COFF symbol table")
    symbols = set(decls + external + [s for names in dlls.values() for s in names])
    unexpected = sorted(s for s in symbols if EXTERNAL.fullmatch(s) or INTRINSIC.fullmatch(s))
    if unexpected:
        raise RuntimeError(f"external math or comparison found in {exe}: {unexpected}")
    insns = re.findall(r"\bv?sqrt(?:ss|sd|ps|pd)\b", dump("/disasm", obj), re.I)
    if "llvm.sqrt.f64" in decls and not any(s.lower().endswith("sqrtsd") for s in insns):
        raise RuntimeError("missing hardware double-precision square root")
    return dict(obj=digest(obj), ir_external=[s for s in decls if not s.startswith("llvm.")],
                intrinsic=[s for s in decls if s.startswith("llvm.")], undefined=external,
                imports=dlls, sqrt_instructions=sorted(insns))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fronc", type=Path)
    parser.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    parser.add_argument("--dumpbin", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cc = args.fronc.resolve(strict=True)
    tool = args.dumpbin or dumpbin()
    env = dict(environment(), SURVEY_STD=str(args.std.resolve(strict=True)), FROND_NATIVE_DUMP_IR="2")
    result = dict(compiler=digest(cc), std=source_digest(args.std), programs={})
    with tempfile.TemporaryDirectory(prefix="frond-imports-") as tmp:
        for name, source in SOURCES.items():
            exe, _, _, ir = build(cc, source, Path(tmp) / name, env)
            record = inspect(tool, exe, ir)
            if name == "suite" and "llvm.sqrt.f64" not in record["intrinsic"]:
                raise RuntimeError("benchmark did not exercise square root")
            result["programs"][name] = dict(source=digest(source), **record)
            print(name, "passed", record["obj"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
