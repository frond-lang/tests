"""Compare native Frond, Go and warmed Java on single-threaded kernels."""

import argparse
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EXE = ".exe" if os.name == "nt" else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fronc", type=Path)
    parser.add_argument("--runs", type=int, default=9)
    parser.add_argument("--float", action="store_true", help="measure f32/f64 arithmetic and array updates")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    compiler = args.fronc.resolve(strict=True)
    sources = HERE / "fp" if args.float else HERE
    checks = 4 if args.float else 3
    env = dict(os.environ, FRONDC_NATIVE_OPT="2", FRONDC_NO_AST_CACHE="1")
    env["FRONDC_TOOLCHAIN"] = str(Path(env.get("FRONDC_TOOLCHAIN", ROOT / ".toolchain")).resolve())
    with tempfile.TemporaryDirectory(prefix="frond-compare-") as tmp:
        work = Path(tmp)
        frond = work / ("Main" + EXE)
        go = work / ("gobench" + EXE)
        subprocess.run([compiler, "native", "--std", ROOT / "Frond/std", sources / "Main.frond"],
                       cwd=work, env=env, check=True)
        if not frond.is_file():
            raise SystemExit("fronc did not create the executable")
        subprocess.run(["go", "build", "-o", go, sources / "main.go"], cwd=work, check=True)
        subprocess.run(["javac", "-d", work, sources / "Bench.java"], cwd=work, check=True)
        commands = {"Frond": [frond], "Go": [go], "Java": ["java", "-cp", work, "Bench"]}
        samples = {name: [] for name in commands}
        order = list(commands)
        for run in range(args.runs):
            seed = "x" * (run % 31 + 1)
            reference = None
            for name in order:
                result = subprocess.check_output([*commands[name], seed], cwd=work,
                                                 text=True, timeout=60)
                # Java prints all rounds to keep warm-up work observable.
                row = list(map(int, result.splitlines()[-1].split()))
                values, timings = row[:checks], row[checks:]
                if len(timings) != 4 or min(timings) <= 0:
                    raise ValueError(f"invalid sample from {name}: {row}")
                if reference is None:
                    reference = values
                if values != reference:
                    raise ValueError(f"{name} checksum mismatch for seed {len(seed)}: {values} != {reference}")
                if not args.float:
                    timings.append(timings[2] + timings[3])
                samples[name].append(timings)
            order = order[1:] + order[:1]
        print(f"median ms ({args.runs} processes per language)")
        if args.float:
            print("language  chain32   chain64   array32   array64")
        else:
            print("language       mix     array    insert    lookup     total-map")
        for name, rows in samples.items():
            print(f"{name:8}", *(f"{median(values) / 1e6:9.3f}" for values in zip(*rows)))


if __name__ == "__main__":
    main()
