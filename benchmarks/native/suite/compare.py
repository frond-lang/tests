"""Run the three-language survey. Output times are raw nanoseconds, memory in bytes."""
import argparse
import csv
import json
import platform
from pathlib import Path
import statistics
import subprocess
import tempfile

from common import EXE, HERE, ROOT, build, digest, environment, file_payload, measure, reset_output, source_digest

LANGS = ("Frond", "Go", "Java")


def java_bin():
    # Windows javapath may be a shim. Measure the actual JVM's peak working set.
    info = subprocess.check_output(["java", "-XshowSettings:properties", "-version"],
                                   stderr=subprocess.STDOUT, text=True)
    home = next(line.split(" = ", 1)[1] for line in info.splitlines()
                if line.strip().startswith("java.home = "))
    return Path(home) / "bin" / ("java" + EXE)


GROUPS = {
    "base": "mix array str_set str_get",
    "fp": "chain32 chain64 array32 array64",
    "compute": "matrix sqrt sin fib",
    "sort": "sort",
    "containers": "push list_get record_new record_read",
    "integers": "int_set int_get",
    "maps": "has miss get",
    "text": "builder concat",
    "source": "scan symbols",
    "io": "write read hash",
    "noop": "",
}


def compile_all(cc, work, env):
    commands = {}
    java = java_bin()
    for kind, src in (("base", HERE.parent), ("fp", HERE.parent / "fp"), ("suite", HERE)):
        wd = work / kind
        exe, *_ = build(cc, src / "Main.frond", wd, env)
        go = wd / ("gobench" + EXE)
        subprocess.run(["go", "build", "-o", go, src / "main.go"], cwd=wd, check=True)
        subprocess.run(["javac", "-d", wd, src / "Bench.java"], cwd=wd, check=True)
        commands[kind] = dict(Frond=[exe], Go=[go], Java=[java, "-cp", wd, "Bench"])
    return commands


def parse(out, mode, rounds):
    names = GROUPS[mode].split()
    if not names:
        return {}, {}
    lines = out.decode().splitlines()
    values = None
    for i in range(rounds):
        if mode in ("base", "fp"):
            if len(lines) != rounds:
                raise ValueError(lines)
            row = list(map(int, lines[i].split()))
            checks = 3 if mode == "base" else 4
            if len(row) != checks + 4:
                raise ValueError(row)
            current = dict(zip(names if mode == "fp" else ["mix", "array", "str_get"], row[:checks]))
            times = dict(zip(names, row[checks:]))
        else:
            if len(lines) != rounds * len(names):
                raise ValueError(lines)
            current, times = {}, {}
            for line in lines[i * len(names):(i + 1) * len(names)]:
                name, value, ns = line.split()
                current[name] = int(value)
                times[name] = int(ns)
            if list(current) != names:
                raise ValueError(lines)
        if min(times.values()) <= 0 or (values is not None and values != current):
            raise ValueError((mode, lines))
        values = current
    return values, times


def check(reference, values):
    if reference is None:
        return values
    for name, v in values.items():
        # sqrt and sin are different libraries. Compare scaled sums to 2e-6 absolute.
        if abs(reference[name] - v) > (2 if name in ("sqrt", "sin") else 0):
            raise ValueError(f"mismatch on {name}: {reference[name]} vs {v}")
    return reference


def run(args, wd):
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    env = dict(environment(), SURVEY_STD=str(args.std.resolve()))
    cc = args.fronc.resolve(strict=True)
    commands = compile_all(cc, wd, env)
    sources = sorted(args.src.rglob("*.frond"), key=lambda p: p.relative_to(args.src).as_posix())
    data = b"\n".join(p.read_bytes() for p in sources)
    if not data:
        raise RuntimeError("no compiler source")
    (wd / "source.bin").write_bytes(data)
    # Seeded random bytes prevent the checksum from being periodic.
    payload = file_payload(wd)
    manifest = dict(runs=args.runs, system=platform.platform(), compiler=digest(cc),
                    std_sha256=source_digest(args.std), source_sha256=source_digest(args.src),
                    go=subprocess.check_output(["go", "version"], text=True).strip(),
                    java=subprocess.check_output(["java", "-version"], stderr=subprocess.STDOUT, text=True).strip(),
                    files=len(sources), corpus_bytes=len(data), corpus_sha256=digest(wd / "source.bin"),
                    payload_sha256=digest(wd / "input.bin"), executable_bytes={
                        file.name: file.stat().st_size for file in (wd / "suite").iterdir()
                        if file.suffix in {EXE, ".class"}})
    (out / "machine.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    with (out / "runs.csv").open("w", newline="", encoding="utf8") as raw:
        writer = csv.writer(raw, lineterminator="\n")
        writer.writerow(["run", "language", "mode", "repeat", "rounds", "wall_ns", "peak_bytes", "checks", "timings_ns"])
        for trial in range(args.runs):
            groups = [(key, 1, 9) for key in GROUPS if key != "noop"] + [("noop", 1, 1)]
            if trial < 5:
                groups += [("maps", k, 1) for k in (1, 4, 8)]
            shift = trial % len(groups)
            for mode, repeat, jvm_rounds in groups[shift:] + groups[:shift]:
                seed = "x" * (trial % 31 + 1)
                take = (list(GROUPS).index(mode) + trial + repeat) % 3
                ref = None
                for lang in LANGS[take:] + LANGS[:take]:
                    kind = mode if mode in ("base", "fp") else "suite"
                    cmd = commands[kind][lang]
                    rounds = jvm_rounds if lang == "Java" else 1
                    argv = [seed] if kind != "suite" else [mode, seed, "x" * repeat, str(rounds)]
                    if mode == "io":
                        reset_output(wd, payload)
                    stdout, _, wall, peak = measure(cmd + argv, wd, env)
                    values, times = parse(stdout, mode, rounds)
                    if mode == "io" and (wd / "output.bin").read_bytes() != payload:
                        raise ValueError("file contents differ")
                    ref = check(ref, values)
                    group = "scale" if mode == "maps" and jvm_rounds == 1 else mode
                    writer.writerow([trial + 1, lang, group, repeat, rounds, wall, peak,
                                     json.dumps(values), json.dumps(times)])
                raw.flush()
            print(f"validated round {trial + 1}/{args.runs}", flush=True)


def summarize(out):
    samples = {}
    with (out / "runs.csv").open(encoding="utf8") as f:
        for row in csv.DictReader(f):
            lang, mode = row["language"], row["mode"]
            if mode == "scale":
                continue
            times = json.loads(row["timings_ns"])
            if mode == "noop":
                times["startup"] = int(row["wall_ns"])
            for key, ns in times.items():
                samples.setdefault(key, {}).setdefault(lang, []).append(ns / 1e6)
    with (out / "summary.csv").open("w", newline="", encoding="utf8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["test", *[lang + "_ms" for lang in LANGS], "vs_go", "vs_java",
                         *[lang + "_q" + q for lang in LANGS for q in ("25", "75")]])
        for k in [key for names in GROUPS.values() for key in names.split()] + ["startup"]:
            values = [samples[k][lang] for lang in LANGS]
            a, b, c = map(statistics.median, values)
            quartiles = [q for v in values for q in statistics.quantiles(v, n=4, method="inclusive")[::2]]
            writer.writerow([k, *[round(x, 6) for x in [a, b, c, a / b, a / c, *quartiles]]])
            print(f"{k:14} {a:9.3f} {b:9.3f} {c:9.3f}  {a/b:6.2f} {a/c:6.2f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fronc", type=Path)
    ap.add_argument("--src", type=Path, default=ROOT / "Frond/frondc/src")
    ap.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    ap.add_argument("--runs", type=int, default=9)
    ap.add_argument("--output", type=Path, required=True)
    options = ap.parse_args()
    if options.runs < 2:
        ap.error("at least two runs required")
    with tempfile.TemporaryDirectory(prefix="frond-survey-") as tmp:
        run(options, Path(tmp))
    summarize(options.output)
