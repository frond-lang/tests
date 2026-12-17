"""Compare the first and repeated 8 MiB reads within the same process for each language."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile

from common import EXE, HERE, ROOT, build, digest, environment, file_payload, measure, reset_output, source_digest
from compare import LANGS, check, java_bin, parse


def measure_phases(cc, env, work, count):
    source = HERE / "io_phases/Main.frond"
    exe, *_ = build(cc, source, work / "phases", env)
    names = ["open", "stat", "allocate", "read", "eof", "close"]
    rows = []
    for i in range(count):
        for mode in (("existing", "rewrite") if i % 2 == 0 else ("rewrite", "existing")):
            output, _, _, peak = measure([exe, mode], work, env)
            samples = [list(map(int, line.split())) for line in output.splitlines()]
            if [s[0] for s in samples] != list(range(8)) or any(len(s) != 7 for s in samples):
                raise ValueError("incomplete phase samples")
            rows.append(dict(run=i + 1, mode=mode, peak=peak, ns=[s[1:] for s in samples]))
    for mode in ("existing", "rewrite"):
        for reuse in (0, 1):
            group = [s for r in rows if r["mode"] == mode for s in r["ns"][reuse::2]]
            print(mode, "reuse" if reuse else "fresh",
                  dict(zip(names, (round(statistics.median(col) / 1e6, 4) for col in zip(*group)))))
    return dict(source=digest(source), obj=digest(exe.with_suffix(".o")), columns=names, runs=rows)


def build_loop(work, cc, env):
    # Change only the entry points and run the original file workloads nine times.
    for name, original, repeated in [
        ("Main.frond", '    if mode == "source" || mode == "io" { return files(mode).await() ?? 1 }',
         """    var i = 0
    while i < 9 {
        val code = files(mode).await() ?? 1
        if code != 0 { return code }
        i = i + 1
    }"""),
        ("main.go", "\t\tfiles(mode)", "\t\tfor i := 0; i < 9; i++ { files(mode) }"),
    ]:
        source = (HERE / name).read_text(encoding="utf8")
        if source.count(original) != 1:
            raise ValueError("entry changed in " + name)
        (work / name).write_text(source.replace(original, repeated), encoding="utf8")
    frond, *_ = build(cc, work / "Main.frond", work / "bin", env)
    go = work / ("io" + EXE)
    subprocess.run(["go", "build", "-o", go, work / "main.go"], cwd=work, check=True)
    subprocess.run(["javac", "-d", work, HERE / "Bench.java"], cwd=work, check=True)
    return dict(Frond=[frond], Go=[go], Java=[java_bin(), "-cp", work, "Bench"])


def run(args, work):
    cc = args.fronc.resolve(strict=True)
    env = dict(environment(), SURVEY_STD=str(args.std.resolve(strict=True)))
    progs = build_loop(work, cc, env)
    payload = file_payload(work)
    runs = []
    ref = None
    for i in range(args.runs):
        index = i % len(LANGS)
        for lang in LANGS[index:] + LANGS[:index]:
            reset_output(work, payload)
            output, _, elapsed, peak = measure(progs[lang] + ["io", "x", "x", "9"], work, env)
            values, _ = parse(output, "io", 9)
            ref = check(ref, values)
            if (work / "output.bin").read_bytes() != payload:
                raise ValueError("output contents differ")
            lines = output.splitlines(keepends=True)
            times = [parse(b"".join(lines[n:n + 3]), "io", 1)[1] for n in range(0, len(lines), 3)]
            runs.append(dict(run=i + 1, language=lang, ns=times, peak=peak, wall=elapsed))
    for lang in LANGS:
        group = [r for r in runs if r["language"] == lang]
        print(lang, "read ms", [round(statistics.median(r["ns"][n]["read"] for r in group) / 1e6, 3)
                                for n in range(9)])
        if group[0]["peak"] is not None:
            print("peak MiB", round(statistics.median(r["peak"] for r in group) / 2**20, 2))
    phases = measure_phases(cc, env, work, args.runs)
    return dict(compiler=digest(cc), std=source_digest(args.std), obj=digest(progs["Frond"][0].with_suffix(".o")),
                payload=digest(work / "input.bin"), checks=ref, runs=runs, phases=phases)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fronc", type=Path)
    ap.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.runs <= 0:
        ap.error("run count must be positive")
    with tempfile.TemporaryDirectory(prefix="frond-repeated-io-") as tmp:
        data = run(args, Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
