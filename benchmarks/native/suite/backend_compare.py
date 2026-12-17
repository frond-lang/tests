"""Isolate a newer Back.frond, keeping the compiler inputs and benchmark corpus fixed."""
import argparse
import json
from pathlib import Path
import shutil
import statistics
import tempfile

from common import HERE, ROOT, build, digest, environment, measure
from compare import check, parse


def run(args, wd):
    cc = args.fronc.resolve(strict=True)
    env = dict(environment(), SURVEY_STD=str(args.std.resolve(strict=True)))
    sources = sorted(args.src.rglob("*.frond"), key=lambda p: p.relative_to(args.src).as_posix())
    (wd / "source.bin").write_bytes(b"\n".join(p.read_bytes() for p in sources))
    src = wd / "src"
    shutil.copytree(args.src, src)
    back = src / "backend/Back.frond"
    original_hash = digest(back)
    shutil.copyfile(args.backend, back)
    if original_hash == digest(back):
        raise ValueError("supply the original --src and a different --backend")
    candidate, *_ = build(cc, src / "Main.frond", wd / "compiler", env)
    result = {"corpus": digest(wd / "source.bin"), "versions": {}, "runs": []}
    programs = {}
    for name, compiler, sha in (("snapshot", cc, original_hash), ("updated", candidate, digest(back))):
        exe, *_ = build(compiler, HERE / "Main.frond", wd / name, env)
        programs[name] = exe
        result["versions"][name] = dict(backend=sha, compiler=digest(compiler), obj=digest(exe.with_suffix(".o")))
    for mode, repeat in (("integers", 1), ("source", 1), ("maps", 1), ("maps", 8)):
        samples = {name: [] for name in programs}
        for i in range(8):
            reference = None
            for name in (list(programs) if i % 2 == 0 else reversed(programs)):
                stdout, _, _, peak = measure([programs[name], mode, "x" * (i + 1), "x" * repeat], wd, env)
                values, ns = parse(stdout, mode, 1)
                reference = check(reference, values)
                row = dict(version=name, mode=mode, repeat=repeat, run=i + 1, ns=ns, peak=peak, checks=values)
                result["runs"].append(row)
                samples[name].append(row)
        for name, rows in samples.items():
            medians = {k: statistics.median(r["ns"][k] for r in rows) / 1e6 for k in rows[0]["ns"]}
            peak = statistics.median(r["peak"] for r in rows) / 2**20 if rows[0]["peak"] else None
            print(mode, repeat, name, medians, "MiB", peak, flush=True)
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fronc", type=Path)
    ap.add_argument("--src", type=Path, required=True)
    ap.add_argument("--std", type=Path, required=True)
    ap.add_argument("--backend", type=Path, default=ROOT / "Frond/frondc/src/backend/Back.frond")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="frond-backends-") as tmp:
        result = run(args, Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
