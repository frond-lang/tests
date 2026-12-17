"""Run alternating pre/post builds against the same source corpus and check results."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import tempfile

from common import HERE, ROOT, build, digest, environment, file_payload, measure, reset_output, source_digest
from compare import check, parse


def followup(result, programs, work, env, path):
    """Repeat the two noisy groups with the same objects and the original seed range."""
    versions = {k: dict(compiler=v["compiler"], std=v["std"], obj=v["suite"])
                for k, v in result["versions"].items()}
    runs = []
    for i in range(40):
        for j, mode in enumerate(("containers", "compute")):
            reference = None
            for version in (versions if (i + j) % 2 == 0 else reversed(versions)):
                exe = programs[version, "suite"]
                stdout, _, _, peak = measure([exe, mode, "x" * (1 + i % 24), "x"], work, env)
                values, ns = parse(stdout, mode, 1)
                reference = check(reference, values)
                runs.append(dict(run=i + 1, version=version, mode=mode, ns=ns, peak=peak, checks=values))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(versions=versions, runs=runs), indent=2) + "\n", encoding="utf8")


def compare_compilation(args, versions, work, report):
    env = dict(environment(), SURVEY_STD=str(versions["before"][1]))
    source = args.src.resolve() / "Main.frond"
    result = {"versions": {v: digest(cc) for v, (cc, _) in versions.items()}, "runs": []}
    result.update(std=source_digest(versions["before"][1]), src=source_digest(args.src))
    for i in range(args.build_runs):
        for version in (list(versions) if i % 2 == 0 else reversed(versions)):
            exe, ns, peak, _ = build(versions[version][0], source, work / str(i) / version, env)
            out, _, _, _ = measure([exe, "check", "--std", env["SURVEY_STD"], source], work, env)
            if out != report:
                raise RuntimeError("rebuilt compiler's semantic report differs")
            result["runs"].append(dict(version=version, run=i + 1, ns=ns, peak=peak,
                                        obj=digest(exe.with_suffix(".o")), report=hashlib.sha256(out).hexdigest()))
        print("verified builds", i + 1, flush=True)
    for version in versions:
        if len({r["obj"] for r in result["runs"] if r["version"] == version}) != 1:
            raise RuntimeError(f"unstable output from {version}")
    args.build_output.parent.mkdir(parents=True, exist_ok=True)
    args.build_output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")


def run(args, work):
    versions = {
        "before": (args.before.resolve(strict=True), args.before_std.resolve(strict=True)),
        "after": (args.after.resolve(strict=True), args.after_std.resolve(strict=True)),
    }
    files = sorted(args.src.rglob("*.frond"), key=lambda p: p.relative_to(args.src).as_posix())
    if not files:
        raise ValueError("no source files")
    corpus = work / "source.bin"
    corpus.write_bytes(b"\n".join(p.read_bytes() for p in files))
    payload = file_payload(work)
    programs = {}
    result = {"versions": {}, "corpus": digest(corpus), "runs": [], "check": []}
    result.update(payload=digest(work / "input.bin"), src=source_digest(args.src))
    env = environment()
    for name, (cc, std) in versions.items():
        result["versions"][name] = {"compiler": digest(cc), "map": digest(std / "collections/Map.frond"),
                                    "std": source_digest(std), "str_raw": digest(std / "builtin/str/Raw.frond")}
        for group, folder in (("base", HERE.parent), ("fp", HERE.parent / "fp"), ("suite", HERE),
                              ("copies", HERE / "copies")):
            exe, *_ = build(cc, folder / "Main.frond", work / name / group,
                            dict(env, SURVEY_STD=str(std)))
            programs[name, group] = exe
            result["versions"][name][group] = digest(exe.with_suffix(".o"))
    groups = [("integers", 1), ("base", 1), ("maps", 1), ("maps", 8),
              ("source", 1), ("compute", 1), ("containers", 1), ("fp", 1), ("copies", 1),
              ("text", 1), ("io", 1), ("sort", 1)]
    for trial in range(args.runs):
        seed = "x" * (trial + 1)
        for j, (mode, repeat) in enumerate(groups):
            reference = None
            for version in (list(versions) if (trial + j) % 2 == 0 else reversed(versions)):
                group = mode if mode in ("base", "fp", "copies") else "suite"
                argv = [seed] if group != "suite" else [mode, seed, "x" * repeat]
                if mode == "io":
                    reset_output(work, payload)
                stdout, _, _, peak = measure([programs[version, group], *argv], work, env)
                if mode == "io" and (work / "output.bin").read_bytes() != payload:
                    raise ValueError("file contents differ")
                if mode == "copies":
                    total, elapsed = map(int, stdout.split())
                    if total != (65535 * 32768 + len(seed) * 65536) * 8 or elapsed <= 0:
                        raise ValueError(stdout)
                    values, ns = {"copies": total}, {"copies": elapsed}
                else:
                    values, ns = parse(stdout, mode, 1)
                reference = check(reference, values)
                result["runs"].append(dict(version=version, mode=mode, repeat=repeat,
                                           run=trial + 1, ns=ns, peak=peak, checks=values))
        print("validated round", trial + 1, flush=True)

    # Both compilers analyze exactly the same source and library. A changed
    # semantic report would make a compiler timing comparison misleading.
    report = None
    for i in range(args.check_runs):
        for version in (list(versions) if i % 2 == 0 else reversed(versions)):
            compiler = versions[version][0]
            stdout, _, ns, peak = measure([compiler, "check", "--std", versions["before"][1],
                                            args.src.resolve() / "Main.frond"], work, env)
            if b"! errors 0" not in stdout.splitlines() or not stdout.splitlines()[-1].startswith(b"expr_types="):
                raise RuntimeError("incomplete check")
            if report is not None and stdout != report:
                raise RuntimeError("semantic reports differ")
            report = stdout
            result["check"].append(dict(version=version, run=i + 1, ns=ns, peak=peak))
    result["check_report"] = hashlib.sha256(report).hexdigest()
    if args.build_output:
        compare_compilation(args, versions, work, report)
    if args.followup_output:
        followup(result, programs, work, env, args.followup_output)
    for mode, repeat in groups:
        for name in versions:
            rows = [r for r in result["runs"] if (r["mode"], r["repeat"], r["version"]) == (mode, repeat, name)]
            medians = {k: round(statistics.median(r["ns"][k] for r in rows) / 1e6, 4) for k in rows[0]["ns"]}
            peak = statistics.median(r["peak"] for r in rows) / 2**20 if rows[0]["peak"] else None
            print(mode, repeat, name, medians, "MiB", peak)
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("before", type=Path)
    ap.add_argument("after", type=Path)
    ap.add_argument("--before-std", type=Path, required=True)
    ap.add_argument("--after-std", type=Path, default=ROOT / "Frond/std")
    ap.add_argument("--src", type=Path, default=ROOT / "Frond/frondc/src")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--check-runs", type=int, default=6)
    ap.add_argument("--build-output", type=Path, help="also time full builds of the same compiler source")
    ap.add_argument("--followup-output", type=Path, help="also repeat containers and compute for 40 pairs")
    ap.add_argument("--build-runs", type=int, default=4)
    args = ap.parse_args()
    if min(args.runs, args.check_runs, args.build_runs) < 1:
        ap.error("run counts must be positive")
    with tempfile.TemporaryDirectory(prefix="frond-paired-") as tmp:
        result = run(args, Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
