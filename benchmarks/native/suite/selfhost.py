"""Measure fronc on a frozen input. Only instrument a private copy of the compiler."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from common import ROOT, build, digest, environment, measure, source_digest


def instrument(source, dst):
    shutil.copytree(source, dst)
    main = dst / "Main.frond"
    back = dst / "backend/Back.frond"
    for path, anchor, boundaries in [
        (main, "async fun native_entry(", [
            ("val entry = norm_path(entry_raw)", None, "load"),
            ("match run_sema_core(", "load", "sema"),
            ("match Back.lower_entry(", "sema", None),
            ("match link(toolchain_dir()", None, "link"),
            ('println("native: linked', "link", None)]),
        (back, "pub fun lower_entry(", [
            ("var main_body: i64?", None, "lower"),
            ("if !(Llvm.verify_module(", "lower", "verify"),
            ("Llvm.run_passes(", "verify", "passes"),
            ("Llvm.emit_to_file(", "passes", "codegen"),
            ("Llvm.dispose_target_machine(", "codegen", "dispose"),
            ("lib.close()", "dispose", None)])
    ]:
        text = path.read_text(encoding="utf8")
        prefix, body = text.split(anchor, 1)
        for marker, stop, start in boundaries:
            if body.count(marker) != 1:
                raise ValueError(f"source changed near {marker}")
            lines = []
            if stop:
                lines.append('eprintln("phase ' + stop + ' {probe_' + stop + '.elapsed().as_nanos()}")')
            if start:
                lines.append("val probe_" + start + " = Instant.now()")
            body = body.replace(marker, "\n".join(lines + [marker]))
        path.write_text("import std.time.Instant\n" + prefix + anchor + body, encoding="utf8")
    return main


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fronc", type=Path)
    ap.add_argument("--src", type=Path, default=ROOT / "Frond/frondc/src")
    ap.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    ap.add_argument("--target-src", type=Path, help="frozen corpus to compile with the instrumented compiler")
    ap.add_argument("--target-std", type=Path, help="standard library for the frozen corpus")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    env = dict(environment(), SURVEY_STD=str(args.std.resolve()))
    cc = args.fronc.resolve(strict=True)
    src = args.src.resolve(strict=True)
    if args.runs < 1:
        ap.error("run count must be positive")
    target = (args.target_src or src).resolve(strict=True)
    target_std = (args.target_std or args.std).resolve(strict=True)
    entry = target / "Main.frond"
    result = {"compiler": digest(cc), "src": source_digest(src), "std": source_digest(args.std),
              "target_src": source_digest(target), "target_std": source_digest(target_std),
              "check": [], "native": []}
    with tempfile.TemporaryDirectory(prefix="fronc-phases-") as tmp:
        wd = Path(tmp)
        probe = instrument(src, wd / "src")
        instrumented, *_ = build(cc, probe, wd / "instrumented", env)
        env["SURVEY_STD"] = str(target_std)
        reference, ns, peak, _ = build(cc, entry, wd / "reference", env)
        expected = digest(reference.with_suffix(".o"))
        result["reference"] = dict(ns=ns, peak=peak, obj=expected)
        for i in range(args.runs):
            out, err, ns, peak = measure([cc, "check", "--std", env["SURVEY_STD"], entry], wd, env)
            if b"! errors 0" not in out.splitlines() or not out.splitlines()[-1].startswith(b"expr_types="):
                raise RuntimeError(err[-1000:])
            result["check"].append(dict(ns=ns, peak=peak, report=hashlib.sha256(out).hexdigest()))
            exe, ns, peak, err = build(instrumented, entry, wd / str(i), env)
            phases = {k: int(v) for line in err.decode().splitlines() if line.startswith("phase ")
                      for _, k, v in [line.split()]}
            if digest(exe.with_suffix(".o")) != expected or len(phases) != 8:
                raise RuntimeError("instrumentation changed output or missing phases")
            result["native"].append(dict(ns=ns, peak=peak, phases=phases))
            print(i + 1, ns / 1e9, phases, flush=True)
        if len({row["report"] for row in result["check"]}) != 1:
            raise RuntimeError("semantic reports differ")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
