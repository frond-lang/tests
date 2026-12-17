"""Run the native fixtures with EXPECT-EXIT assertions in isolated directories."""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from common import ROOT, build, environment


def fixtures(minimum, maximum):
    for source in sorted((ROOT / "tests/fixtures").glob("native_slice*/cases/**/*.frond")):
        case = source.parts[source.parts.index("cases") + 1]
        number = re.match(r"\d+", case)
        assertion = re.search(r"^// EXPECT-EXIT (-?\d+)", source.read_text(encoding="utf8"), re.M)
        if assertion and number and minimum <= int(number[0]) <= maximum:
            yield source, int(assertion[1])


def wrap_host_main(path):
    # The host CLI can exit successfully even when the Frond entry returns a
    # failure code. Print a separate marker and check both process and result.
    text = path.read_text(encoding="utf8")
    console_imports = re.findall(r"^import\s+std\.io\.Console\.\{([^}]*)\}", text, re.M)
    has_println = any(
        symbol.strip().split(" as ", 1)[0].strip() == "println"
        for clause in console_imports
        for symbol in clause.split(",")
    )
    if not has_println:
        text = "import std.io.Console.{println}\n" + text
    entry = re.search(r"^(async )?fun main\(\): (i32|bool|Async<i32>)\s*\{", text, re.M)
    if not entry:
        raise RuntimeError(f"unrecognized fixture main in {path}")
    signature = entry[0].replace("main()", "fixture_entry()")
    call = "fixture_entry()"
    if entry[1]:
        call += ".await()"
    if entry[2] == "bool":
        call = "if fixture_entry() { 1 } else { 0 }"
    wrapper = "async fun main(): Async<i32> {" if entry[1] else "fun main(): i32 {"
    path.write_text(text[:entry.start()] + signature + text[entry.end():] +
                    "\n" + wrapper + "\n    val code = " + call +
                    '\n    println("FIXTURE_EXIT={code}")\n    0\n}\n', encoding="utf8")


def run_one(args, source, expected, work, level):
    env = dict(environment(), SURVEY_STD=str(args.std.resolve()), FRONDC_NATIVE_OPT=level)
    if args.host:
        if source.name == "Main.frond":
            shutil.copytree(source.parent, work / "src")
        else:
            (work / "src").mkdir()
            shutil.copy2(source, work / "src/Main.frond")
        wrap_host_main(work / "src/Main.frond")
        (work / "Root.toml").write_text(
            '[package]\nname = "fixture"\nentry = "src/Main.frond"\n\n[build]\nopt_level = 2\n',
            encoding="utf8")
        cmd = [args.host.resolve(strict=True), "run"]
    else:
        exe, *_ = build(args.fronc.resolve(strict=True), source, work / "build", env)
        cmd = [exe]
    result = subprocess.run(cmd, env=env, cwd=work, capture_output=True, timeout=60)
    if args.host:
        passed = (result.returncode == 0 and b"error:" not in result.stderr
                  and result.stdout.splitlines()[-1:] == [f"FIXTURE_EXIT={expected}".encode()])
    else:
        passed = result.returncode == expected
    if not passed:
        raise RuntimeError((expected, result.returncode, result.stdout[-300:], result.stderr[-700:]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fronc", type=Path, nargs="?")
    parser.add_argument("--host", type=Path, help="use the Rust host with its embedded std")
    parser.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    parser.add_argument("--levels", choices=["0", "1", "2"], nargs="+", default=["2"])
    parser.add_argument("--min", type=int, default=0)
    parser.add_argument("--max", type=int, default=9999)
    args = parser.parse_args()
    if bool(args.fronc) == bool(args.host):
        parser.error("supply either fronc or --host")
    selected = list(fixtures(args.min, args.max))
    if not selected:
        parser.error("no EXPECT-EXIT cases selected")
    failed = 0
    for level in ["2"] if args.host else args.levels:
        passed = 0
        for source, expected in selected:
            with tempfile.TemporaryDirectory(prefix="frond-native-") as tmp:
                try:
                    run_one(args, source, expected, Path(tmp), level)
                    passed += 1
                except (RuntimeError, subprocess.TimeoutExpired) as exc:
                    failed += 1
                    print(f"FAIL {source.relative_to(ROOT)} O{level}", exc, flush=True)
        print("host" if args.host else "O" + level, f"{passed}/{len(selected)} passed", flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
