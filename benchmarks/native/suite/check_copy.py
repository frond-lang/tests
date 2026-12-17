"""Compare File.copy_to on identical binary inputs and validate every output."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import tempfile

from common import HERE, ROOT, build, digest, environment, measure, source_digest


def run(args, work):
    source = HERE / "file_copy/Main.frond"
    result = dict(source=digest(source), versions={}, inputs={}, runs=[])
    env = environment()
    programs = {}
    for name, cc, std in [("before", args.before, args.before_std), ("after", args.after, args.after_std)]:
        exe, *_ = build(cc.resolve(strict=True), source, work / name,
                        dict(env, SURVEY_STD=str(std.resolve(strict=True))))
        programs[name] = exe
        result["versions"][name] = dict(compiler=digest(cc), std=source_digest(std),
                                         obj=digest(exe.with_suffix(".o")))
    for size in (4095, 16384, 32768, 49152, 81937, 245760, 1048576, 16777233):
        data = hashlib.shake_256(b"frond-copy").digest(size)
        (work / "input.bin").write_bytes(data)
        result["inputs"][str(size)] = hashlib.sha256(data).hexdigest()
        output = work / "output.bin"
        for i in range(args.runs):
            for name in (programs if i % 2 == 0 else reversed(programs)):
                output.write_bytes(b"x")
                out, _, wall, peak = measure([programs[name]], work, env)
                count, ns = map(int, out.split())
                if count != size or ns <= 0 or output.read_bytes() != data:
                    raise ValueError((size, name, i, count, ns))
                result["runs"].append(dict(version=name, run=i + 1, size=size, ns=ns, peak=peak, wall=wall))
        for name in programs:
            rows = [r for r in result["runs"] if r["version"] == name and r["size"] == size]
            ms = statistics.median(r["ns"] for r in rows) / 1e6
            mb = statistics.median(r["peak"] for r in rows) / 2**20 if rows[0]["peak"] is not None else None
            print(size, name, round(ms, 4), "ms", mb, "MiB", flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--before-std", type=Path, required=True)
    parser.add_argument("--after-std", type=Path, default=ROOT / "Frond/std")
    parser.add_argument("--runs", type=int, default=16)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.runs < 2:
        parser.error("at least two runs required")
    with tempfile.TemporaryDirectory(prefix="frond-copy-") as tmp:
        data = run(args, Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
