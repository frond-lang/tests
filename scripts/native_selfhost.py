"""Verify that a native fronc can rebuild itself to an object-file fixed point."""

import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check_managed_program(command, work, env, root, exe):
    # The compiler itself uses regions, so the fixed point cannot detect
    # failures in the seed's GC root and dispatch code generation.
    work.mkdir()
    source = root / "tests/functional/patterns/src/Main.frond"
    managed_env = {**env, "FRONDC_GC": "lxr"}
    subprocess.run([*command, "native", "--std", root / "Frond/std", source],
                   cwd=work, env=managed_env, check=True)
    result = subprocess.run([work / exe], cwd=work, env=managed_env, check=True,
                            capture_output=True, timeout=60)
    if (not result.stdout.rstrip().endswith(b"RESULT: ALL PASSED")
            or b"FAIL: " in result.stdout or result.stderr):
        raise SystemExit(f"managed program failed: {result.stdout[-600:]!r} {result.stderr[-600:]!r}")
    print("seed compiled and ran patterns with LXR", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "compiler", type=Path,
        help="native seed compiler or a .fndo artifact produced by the Rust host",
    )
    parser.add_argument(
        "--host-frond", type=Path,
        help="Rust host for running a .fndo seed and checking arithmetic parity",
    )
    parser.add_argument(
        "--functional", action="store_true",
        help="run the native functional projects with the final self-hosted compiler",
    )
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    host = args.host_frond.resolve(strict=True) if args.host_frond is not None else None
    command = [compiler]
    if compiler.suffix == ".fndo":
        if host is None:
            parser.error("a .fndo seed requires --host-frond")
        command = [host, "run", compiler, "--"]
    root = Path(__file__).resolve().parents[2]
    source = root / "Frond/frondc/src/Main.frond"
    std = root / "Frond/std"
    toolchain = Path(os.environ.get("FRONDC_TOOLCHAIN", root / ".toolchain")).resolve()
    env = {**os.environ, "FRONDC_TOOLCHAIN": str(toolchain)}
    exe = "Main.exe" if os.name == "nt" else "Main"

    with tempfile.TemporaryDirectory(prefix="frond-selfhost-") as tmp:
        check_managed_program(command, Path(tmp) / "managed", env, root, exe)
        hashes = []
        for generation in range(1, 4):
            work = Path(tmp) / f"gen{generation}"
            work.mkdir()
            subprocess.run([*command, "native", "--std", std, source],
                           cwd=work, env=env, check=True)
            compiler = work / exe
            obj = work / "Main.o"
            for artifact in (compiler, obj):
                if not artifact.is_file() or artifact.stat().st_size == 0:
                    raise SystemExit(f"generation {generation} did not produce {artifact.name}")
            command = [compiler]
            digest = hashlib.sha256(obj.read_bytes()).hexdigest()
            print(f"generation {generation}  {digest}", flush=True)
            hashes.append(digest)
        if hashes[1] != hashes[2]:
            raise SystemExit("the second and third object files differ")

        report = subprocess.run(
            [compiler, "check", "--std", std, source], cwd=tmp, env=env,
            check=True, stdout=subprocess.PIPE,
        ).stdout.splitlines()
        if b"! errors 0" not in report or not report[-1].startswith(b"expr_types="):
            raise SystemExit("the compiler did not finish its own semantic report")
        print("generation 3 checked the compiler source: 0 errors")
        arithmetic = Path(__file__).with_name("native_arithmetic.py")
        arithmetic_cmd = [sys.executable, arithmetic, compiler]
        if host is not None:
            arithmetic_cmd.extend(["--host-frond", host])
        subprocess.run(arithmetic_cmd, cwd=root, env=env, check=True)
        if args.functional:
            runner = Path(__file__).with_name("native_functional.py")
            results = Path(tmp) / "native-functional.json"
            # At O0, dead branches can retain imports for the wrong OS.
            # Exercise the platform bindings before the full optimized suite.
            print("O0 process, network and f128 regressions", flush=True)
            subprocess.run(
                [sys.executable, runner, compiler, "edge_os_proc", "net_basic",
                 "cast_f128", "std_types_ieee", "--opt", "0"],
                cwd=root, env=env, check=True,
            )
            print("O2 native functional suite", flush=True)
            subprocess.run(
                [sys.executable, os.fspath(runner),
                 os.fspath(compiler), "--json", os.fspath(results)],
                cwd=root, env=env, check=True,
            )


if __name__ == "__main__":
    main()
