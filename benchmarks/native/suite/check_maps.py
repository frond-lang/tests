"""Alternate compiled Frond map workloads and check every lookup and update."""
import argparse
import json
from pathlib import Path
import statistics
import tempfile

from common import HERE, ROOT, build, digest, environment, measure, source_digest

STRIDES = (1, 2, 16, 31, 37, 257, 4096, 65536, 4294967296, 281474976710656, 0)
CASES = [("int", k) for k in STRIDES] + [("str", k) for k in range(4)]


def parse_output(output):
    lines = output.decode("ascii").splitlines()
    if len(lines) != len(CASES) + 1 or lines[-1] != "ok":
        raise ValueError(lines)
    result = {}
    for line, key in zip(lines, CASES):
        kind, index, put, get = line.split()
        if (kind, int(index)) != key or min(int(put), int(get)) <= 0:
            raise ValueError(line)
        result[f"{kind}_{index}"] = dict(put=int(put), get=int(get))
    return result


def run(args, work):
    env = environment()
    source = HERE / "stress/Main.frond"
    result = dict(source=digest(source), versions={}, runs=[])
    programs = {}
    for version, cc, std in (("before", args.before, args.before_std),
                             ("after", args.after, args.after_std)):
        prog, *_ = build(cc.resolve(strict=True), source, work / version,
                         dict(env, SURVEY_STD=str(std.resolve(strict=True))))
        programs[version] = prog
        result["versions"][version] = dict(compiler=digest(cc), std=source_digest(std),
                                            obj=digest(prog.with_suffix(".o")))
    for i in range(args.runs):
        seed = "x" * (i + 1)
        for version in (programs if i % 2 == 0 else reversed(programs)):
            out, _, elapsed, peak = measure([programs[version], seed], work, env)
            result["runs"].append(dict(run=i + 1, version=version, peak=peak,
                                       elapsed=elapsed, ns=parse_output(out)))
    for version in programs:
        rows = [r for r in result["runs"] if r["version"] == version]
        print(version, "median ms by workload (insert, lookup)")
        for case in rows[0]["ns"]:
            print(case, *(round(statistics.median(r["ns"][case][op] for r in rows) / 1e6, 4)
                          for op in ("put", "get")))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--before-std", type=Path, required=True)
    parser.add_argument("--after-std", type=Path, default=ROOT / "Frond/std")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.runs <= 0:
        parser.error("run count must be positive")
    with tempfile.TemporaryDirectory(prefix="frond-map-check-") as tmp:
        data = run(args, Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
