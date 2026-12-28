"""Verify that a native fronc can rebuild itself to an object-file fixed point."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from native_memory import raw_contracts
from native_imports import check_imports


def check_windows_target(compiler, obj):
    # Windows on ARM can also run x64 programs. A successful launch alone
    # does not establish which architecture the compiler actually emitted.
    arch = os.environ.get("RUNNER_ARCH", platform.machine()).lower()
    arm64 = arch in {"arm64", "aarch64"}
    expected = 0xAA64 if arm64 else 0x8664
    image = compiler.read_bytes()
    offset = int.from_bytes(image[0x3C:0x40], "little")
    if image[offset:offset + 4] != b"PE\0\0":
        raise SystemExit(f"invalid PE signature in {compiler}")
    for path, field in ((compiler, image[offset + 4:offset + 6]), (obj, obj.read_bytes()[:2])):
        machine = int.from_bytes(field, "little")
        if machine != expected:
            raise SystemExit(f"{path} has machine {machine:#06x}, expected {expected:#06x} for {arch}")
    print(f"Windows {arch} compiler and object verified ({expected:#06x})", flush=True)


def check_managed_program(command, work, env, std, exe):
    # The compiler itself uses regions, so the fixed point cannot detect
    # failures in the seed's GC root and dispatch code generation. Keep this
    # seed smoke independent of language features added after the bootstrap
    # release. The final self-hosted generation runs the full pattern suite.
    work.mkdir()
    source = work / "Main.frond"
    source.write_text(
        """import std.io.Console.{println}
type Tree = | Leaf | Node(i32, Tree, Tree)
fun treeSum(t: Tree): i32 {
    match t {
        Leaf => 0
        Node(v, left, right) => v + treeSum(left) + treeSum(right)
    }
}
fun main(): void {
    val result = treeSum(Node(20, Node(22, Leaf, Leaf), Leaf))
    if result == 42 { println("RESULT: ALL PASSED") }
    else { println("RESULT: FAIL {result}") }
}
""",
        encoding="utf-8",
    )
    managed_env = {**env, "FRONDC_GC": "lxr"}
    subprocess.run([*command, "native", "--std", std, source],
                   cwd=work, env=managed_env, check=True)
    result = subprocess.run([work / exe], cwd=work, env=managed_env, check=True,
                            capture_output=True, timeout=60)
    if (not result.stdout.rstrip().endswith(b"RESULT: ALL PASSED")
            or b"FAIL: " in result.stdout or result.stderr):
        raise SystemExit(f"managed program failed: {result.stdout[-600:]!r} {result.stderr[-600:]!r}")
    print("seed compiled and ran a managed LXR smoke", flush=True)


def check_native_startup(compiler, work, env, root, std, exe):
    source = root / "tests/fixtures/native_startup/Main.frond"
    for opt in (0, 2):
        dest = work / f"O{opt}"
        dest.mkdir(parents=True)
        subprocess.run([compiler, "native", f"-O{opt}", "--std", std, source],
                       cwd=dest, env=env, check=True, timeout=300)
        result = subprocess.run([dest / exe, "two words", "", "汉字 🌱", "🌱" * 1024],
                                cwd=dest, env=env, capture_output=True, timeout=60)
        if result.returncode or result.stderr:
            raise SystemExit(f"O{opt} native startup failed, exit={result.returncode}, "
                             f"stderr={result.stderr[-600:]!r}")
        raw_contracts(dest / "raw", compiler, opt, std)
        print(f"O{opt} Unicode arguments, argument buffers and thread-local globals passed", flush=True)


def check_unicode_project(compiler, work, env, std):
    # Use an absolute entry path and build outside the project. This exercises
    # manifest discovery, sibling imports and output names independently of cwd.
    project = work / "项目 🌱"
    entry = project / "src" / "主程序.frond"
    entry.parent.mkdir(parents=True)
    (project / "Root.toml").write_text(
        '[package]\nname = "example"\nentry = "src/主程序.frond"\n\n'
        '[build]\noutput_dir = "out"\nopt_level = 2\n', encoding="utf8",
    )
    entry.with_name("Helper.frond").write_text("pub fun value(): i32 { 42 }\n", encoding="utf8")
    entry.write_text(
        "import Helper\n"
        "type Point = Point(pub x: i32) { pub fun get(): i32 { this.x } }\n"
        "fun main(): i32 { Point(Helper.value()).get() }\n", encoding="utf8",
    )
    for command, markers in (
        ("loaddeps", ("root=yes name=example entry=src/主程序.frond ", "Helper.frond")),
        ("check", ("type src.主程序.Point ", "主程序.frond::main ")),
    ):
        result = subprocess.run([compiler, command, "--std", std, entry], cwd=work,
                                env=env, check=True, capture_output=True, timeout=120)
        report = result.stdout.decode("utf8")
        if "! errors 0" not in report.splitlines() or not all(m in report for m in markers):
            raise SystemExit(f"Unicode project {command} failed: {report[:300]} ... {report[-500:]}")
    subprocess.run([compiler, "native", "--std", std, entry], cwd=work, env=env,
                   check=True, timeout=300)
    output = work / (entry.stem + (".exe" if os.name == "nt" else ""))
    if not output.is_file() or not (work / (entry.stem + ".o")).is_file():
        raise SystemExit(f"Unicode project produced unexpected output filenames in {work}")
    result = subprocess.run([output], cwd=work, env=env, capture_output=True, timeout=60)
    if result.returncode != 42 or result.stderr:
        raise SystemExit(f"Unicode project failed, exit={result.returncode}, stderr={result.stderr!r}")
    print("Unicode project manifest, sibling import and output filenames passed", flush=True)


def check_o0_tail_recursion(compiler, work, env, root, std):
    # The all-project O2 gate alone does not catch missed tail-call
    # elimination. Keep the million-call recursion projects under O0.
    runner = Path(__file__).with_name("native_functional.py")
    work.mkdir(parents=True, exist_ok=True)
    results = work / "o0-tail-recursion.json"
    projects = ("edge_recursion", "mixed_types", "missing_return")
    subprocess.run(
        [sys.executable, os.fspath(runner), os.fspath(compiler), *projects,
         "--opt", "0", "--std", os.fspath(std), "--json", os.fspath(results)],
        cwd=root, env=env, check=True,
    )
    rows = json.loads(results.read_text(encoding="utf8"))
    expected_passes = {"edge_recursion": 109, "mixed_types": 18, "missing_return": 12}
    if len(rows) != len(expected_passes) or any(
        row.get("stage") != "passed" or row.get("pass_lines") != expected_passes.get(row.get("name"))
        for row in rows
    ):
        raise SystemExit(f"O0 tail-recursion regression suite was incomplete: {rows}")
    source = root / "tests/functional/missing_return/src/Main.frond"
    check = subprocess.run([compiler, "check", "--std", std, source], cwd=work,
                           env=env, capture_output=True, timeout=120)
    if (check.returncode != 0
            or b"warning: unreachable code after throw/return/break/continue" not in check.stderr):
        raise SystemExit(f"literal-branch reachability warning was not reported: {check.stderr!r}")
    print("O0 deep tail recursion, cancellation and literal-branch reachability passed", flush=True)


def check_runtime_abi_generation(command, work, env, root):
    # Exercise both Git checkout styles on every host. Embedded string literals
    # must be identical even when the original source files use different EOLs.
    for name, newline in (("lf", b"\n"), ("crlf", b"\r\n")):
        source_root = work / f"runtime-abi-generation-{name}"
        abi_source = source_root / "frondc" / "src" / "runtime" / "abi"
        (source_root / "frondc" / "src" / "module").mkdir(parents=True)
        # Start without either output so an incomplete generator cannot pass
        # by leaving a copied bootstrap manifest in place.
        shutil.copytree(root / "Frond/frondc/src/runtime/abi", abi_source,
                        ignore=shutil.ignore_patterns("manifest.txt"))
        for source in abi_source.rglob("*.frond"):
            text = source.read_bytes().replace(b"\r\n", b"\n")
            source.write_bytes(text.replace(b"\n", newline))
        subprocess.run([*command, "abi-gen", os.fspath(source_root)],
                       cwd=work, env=env, check=True)

        generated = (
            (source_root / "frondc/src/module/RuntimeSources.frond",
             root / "Frond/frondc/src/module/RuntimeSources.frond"),
            (source_root / "frondc/src/runtime/abi/manifest.txt",
             root / "Frond/frondc/src/runtime/abi/manifest.txt"),
        )
        for produced, checked_in in generated:
            if (not produced.is_file()
                    or produced.read_text(encoding="utf-8") != checked_in.read_text(encoding="utf-8")):
                raise SystemExit(f"{name} runtime ABI generated input is stale: {checked_in}")
    print("LF and CRLF ABI manifest outputs match the checked-in Rust bootstrap inputs", flush=True)


def check_compiler_line_endings(compiler, work, env, source, std, expected):
    # Rebuild the same target with the other checkout convention. The ABI
    # provider is only one part of the runtime text embedded in Main.o.
    newline = b"\n" if b"\r\n" in source.read_bytes() else b"\r\n"
    entry = work / "frondc" / "src" / "Main.frond"
    shutil.copytree(source.parent, entry.parent)
    shutil.copytree(std, work / "std")
    for path in work.rglob("*.frond"):
        text = path.read_bytes().replace(b"\r\n", b"\n")
        path.write_bytes(text.replace(b"\n", newline))
    subprocess.run(
        [compiler, "native", "--emit-obj", "--std", work / "std", entry],
        cwd=work, env={**env, "FRONDC_NO_AST_CACHE": "1", "FRONDC_RUNTIME": ""}, check=True,
    )
    digest = hashlib.sha256((work / "Main.o").read_bytes()).hexdigest()
    if digest != expected:
        raise SystemExit(f"compiler object changed with source line endings: {expected} != {digest}")
    print(f"LF and CRLF compiler objects match: {digest}", flush=True)


def bash_executable():
    """Return the POSIX shell used by the test scripts on every host.

    Windows runners also expose a ``bash`` command through the WSL launcher.
    Calling that name from Python can therefore select WSL instead of Git for
    Windows, even though the workflow's ``shell: bash`` steps use Git Bash.
    Resolve Git Bash explicitly for native suites launched by Python.
    """
    if os.name != "nt":
        return "bash"
    candidates = []
    for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        root = os.environ.get(variable)
        if root:
            candidates.append(Path(root) / "Git" / "bin" / "bash.exe")
    for candidate in candidates:
        if candidate.is_file():
            return os.fspath(candidate)
    raise SystemExit("Git for Windows bash.exe is required for the native backend suite")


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
        "--native-only", action="store_true",
        help="skip optional Rust-host arithmetic parity checks",
    )
    parser.add_argument(
        "--negative", action="store_true",
        help="run native negative cases against the final self-hosted compiler",
    )
    parser.add_argument(
        "--functional", action="store_true",
        help="run the native functional projects with the final self-hosted compiler",
    )
    parser.add_argument(
        "--full", action="store_true",
        help="run all native release checks against the final self-hosted compiler",
    )
    parser.add_argument(
        "--native-seed-output", type=Path,
        help="copy generation 3 to this path after the fixed point passes",
    )
    parser.add_argument(
        "--object-sha256-output", type=Path,
        help="write the fixed-point object digest for the package build",
    )
    parser.add_argument(
        "--expected-object-sha256",
        help="require the extracted seed to reproduce the source build's fixed point",
    )
    parser.add_argument(
        "--std", type=Path,
        help="standard-library root used for every generation (defaults to the checkout)",
    )
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    # A Rust host may execute a temporary .fndo bootstrap artifact during the
    # ABI migration. --native-only skips parity checks, not this bootstrap.
    host = args.host_frond.resolve(strict=True) if args.host_frond is not None else None
    command = [compiler]
    if compiler.suffix == ".fndo":
        if host is None:
            parser.error("a .fndo seed requires --host-frond")
        command = [host, "run", compiler, "--"]
    root = Path(__file__).resolve().parents[2]
    source = root / "Frond/frondc/src/Main.frond"
    std = (args.std or root / "Frond/std").resolve(strict=True)
    toolchain = Path(os.environ.get("FRONDC_TOOLCHAIN", root / ".toolchain")).resolve()
    env = {**os.environ, "FRONDC_TOOLCHAIN": str(toolchain)}
    exe = "Main.exe" if os.name == "nt" else "Main"

    with tempfile.TemporaryDirectory(prefix="frond-selfhost-") as tmp:
        # Only the transitional .fndo lacks a bundled runtime. Never augment
        # a native seed's standard library with files from the source tree.
        seed_std = std
        if compiler.suffix == ".fndo":
            staged = Path(tmp) / "bootstrap"
            seed_std = staged / "std"
            shutil.copytree(std, seed_std)
            for relative in ("memory/target", "runtime/abi"):
                shutil.copytree(source.parent / relative, staged / "frondc/src" / relative)
        check_managed_program(command, Path(tmp) / "managed", env, seed_std, exe)
        hashes = []
        for generation in range(1, 4):
            work = Path(tmp) / f"gen{generation}"
            work.mkdir()
            generation_std = seed_std if generation == 1 else std
            subprocess.run([*command, "native", "--std", generation_std, source],
                           cwd=work, env=env, check=True)
            compiler = work / exe
            obj = work / "Main.o"
            for artifact in (compiler, obj):
                if not artifact.is_file() or artifact.stat().st_size == 0:
                    raise SystemExit(f"generation {generation} did not produce {artifact.name}")
            if os.name == "nt":
                check_windows_target(compiler, obj)
            command = [compiler]
            digest = hashlib.sha256(obj.read_bytes()).hexdigest()
            print(f"generation {generation}  {digest}", flush=True)
            hashes.append(digest)
            if generation == 1:
                check_runtime_abi_generation(command, Path(tmp), env, root)
        if hashes[1] != hashes[2]:
            raise SystemExit("the second and third object files differ")
        if args.expected_object_sha256 is not None:
            if hashes[2] != args.expected_object_sha256:
                raise SystemExit(f"native seed fixed point differs from the source build: "
                                 f"{hashes[2]} != {args.expected_object_sha256}")
            print(f"native seed matches the source fixed point: {hashes[2]}", flush=True)
        if args.full:
            check_compiler_line_endings(compiler, Path(tmp) / "alternate-eol",
                                        env, source, std, hashes[2])

        report = subprocess.run(
            [compiler, "check", "--std", std, source], cwd=tmp, env=env,
            check=True, stdout=subprocess.PIPE,
        ).stdout.splitlines()
        if b"! errors 0" not in report or not report[-1].startswith(b"expr_types="):
            raise SystemExit("the compiler did not finish its own semantic report")
        print("generation 3 checked the compiler source: 0 errors")
        check_imports([compiler], std)
        check_unicode_project(compiler, Path(tmp) / "unicode", env, std)
        check_o0_tail_recursion(compiler, Path(tmp) / "o0-tail-recursion",
                                env, root, std)
        if args.object_sha256_output is not None:
            args.object_sha256_output.write_bytes((hashes[2] + "\n").encode("ascii"))
        if args.native_seed_output is not None:
            output = args.native_seed_output.resolve()
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(compiler, output)
            print(f"native seed written to {output}", flush=True)
        if args.negative or args.full:
            negative = root / "Frond/.github/scripts/native-negative.py"
            subprocess.run(
                [sys.executable, negative, compiler, "--std", os.fspath(std)],
                cwd=root, env=env, check=True,
            )
        check_native_startup(compiler, Path(tmp) / "startup", env, root, std, exe)
        arithmetic = Path(__file__).with_name("native_arithmetic.py")
        arithmetic_cmd = [sys.executable, arithmetic, compiler]
        if args.native_only or args.full:
            arithmetic_cmd.append("--native-only")
        if host is not None:
            arithmetic_cmd.extend(["--host-frond", host])
        arithmetic_cmd.extend(["--std", os.fspath(std)])
        subprocess.run(arithmetic_cmd, cwd=root, env=env, check=True)
        if args.functional or args.full:
            runner = Path(__file__).with_name("native_functional.py")
            results = Path(tmp) / "native-functional.json"
            # At O0, dead branches can retain imports for the wrong OS.
            # Exercise the platform bindings before the full optimized suite.
            print("O0 process, network and f128 regressions", flush=True)
            subprocess.run(
                [sys.executable, runner, compiler, "edge_os_proc", "net_basic",
                 "cast_f128", "std_types_ieee", "--opt", "0", "--std", os.fspath(std)],
                cwd=root, env=env, check=True,
            )
            if args.functional and not args.full:
                print("O2 native functional suite", flush=True)
                subprocess.run(
                    [sys.executable, os.fspath(runner),
                     os.fspath(compiler), "--json", os.fspath(results),
                     "--std", os.fspath(std)],
                    cwd=root, env=env, check=True,
                )

        if args.full:
            full_env = {
                **env,
                "FRONC": os.fspath(compiler),
                "FRONDC_STD_ROOT": os.fspath(std),
            }
            subprocess.run(
                [bash_executable(), os.fspath(root / "Frond/.github/scripts/native-backend-suite.sh")],
                cwd=root, env=full_env, check=True,
            )
            memory = Path(__file__).with_name("native_memory.py")
            subprocess.run(
                [sys.executable, memory, compiler, "--full", "--runtime", "--std", os.fspath(std)],
                cwd=root, env=full_env, check=True,
            )
            print("O2 native functional suite", flush=True)
            subprocess.run(
                [sys.executable, os.fspath(runner),
                 os.fspath(compiler), "--json", os.fspath(results),
                 "--std", os.fspath(std)],
                cwd=root, env=env, check=True,
            )


if __name__ == "__main__":
    main()
