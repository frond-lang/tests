"""End-to-end builds of equivalent small and large programs, plus output verification."""
import argparse
import csv
from pathlib import Path
import subprocess
import tempfile

from common import EXE, ROOT, build, environment, measure
from compare import LANGS, java_bin


def generate(wd, size, seed):
    # Keep all arithmetic in signed 32-bit range and call every generated function.
    frond = ["import std.io.Console.{println}", "import std.os.Proc"]
    go = ['package main', 'import ("fmt"; "os")']
    java = ['public class Main {']
    for i in range(size):
        a = i * 37 + seed
        b = i * 17 + 11
        frond.append(f"fun step{i}(x: i32): i32 {{ ((x ^ {a}) + {b}) & 1048575 }}")
        go.append(f"func step{i}(x int32) int32 {{ return ((x ^ {a}) + {b}) & 1048575 }}")
        java.append(f"static int step{i}(int x) {{ return ((x ^ {a}) + {b}) & 1048575; }}")
    frond.append("fun main(): void {\n    var x = Proc.args()[0].len() as i32")
    go.append("func main() {\n    x := int32(len(os.Args[1]))")
    java.append("public static void main(String[] args) {\n    int x = args[0].length();")
    result = 3
    for i in range(size):
        line = f"    x = step{i}(x)"
        frond.append(line)
        go.append(line)
        java.append(line + ";")
        result = ((result ^ (i * 37 + seed)) + i * 17 + 11) & 1048575
    frond.append('    println("{x}")\n}')
    go.append("    fmt.Println(x)\n}")
    java.append("    System.out.println(x);\n}}")
    for name, lines in (("Main.frond", frond), ("main.go", go), ("Main.java", java)):
        (wd / name).write_text("\n".join(lines) + "\n", encoding="ascii")
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fronc", type=Path)
    ap.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    cc = args.fronc.resolve(strict=True)
    java = java_bin()
    javac = java.with_name("javac" + EXE)
    env = dict(environment(), SURVEY_STD=str(args.std.resolve()))
    with tempfile.TemporaryDirectory(prefix="frond-builds-") as tmp, args.output.open(
            "w", encoding="utf8", newline="") as f:
        base = Path(tmp)
        log = csv.writer(f, lineterminator="\n")
        log.writerow(["functions", "run", "language", "ns", "check"])
        # One unmeasured build per toolchain. Reuse Go's std cache, vary application code each time.
        for size in (0, 1, 256, 1024):
            for trial in range(6 if size else 1):
                wd = base / f"input-{size}-{trial}"
                wd.mkdir()
                expected = generate(wd, size or 2, trial + 701)
                shift = trial % len(LANGS)
                for lang in LANGS[shift:] + LANGS[:shift]:
                    if lang == "Frond":
                        exe, ns, *_ = build(cc, wd / "Main.frond", wd / "native", env)
                        run = [exe]
                    elif lang == "Go":
                        exe = wd / ("compiled" + EXE)
                        _, _, ns, _ = measure(["go", "build", "-o", exe, wd / "main.go"], wd, env)
                        run = [exe]
                    else:
                        _, _, ns, _ = measure([javac, "-d", wd, wd / "Main.java"], wd, env)
                        run = [java, "-cp", wd, "Main"]
                    value = int(subprocess.check_output([*run, "abc"], cwd=wd, timeout=15).strip())
                    if value != expected:
                        raise ValueError((size, lang, expected, value))
                    if size:
                        log.writerow([size, trial + 1, lang, ns, value])
                f.flush()
            print(size or "warmup", "ok", flush=True)


if __name__ == "__main__":
    main()
