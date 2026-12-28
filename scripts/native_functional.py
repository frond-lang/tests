"""Build and run functional projects with fronc, reporting every failed stage."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib

from native_memory import ENV, EXE, ROOT, STD


def execute(compiler, project, work, std, opt=2):
    name = project.name
    manifest = project / "Root.toml"
    package = tomllib.loads(manifest.read_text(encoding="utf8")).get("package", {})
    source = project / package.get("entry", "src/Main.frond")
    dest = work / "tests" / "functional" / name
    program = dest / source.with_suffix(Path(EXE).suffix).name
    (dest / "out").mkdir(parents=True)
    for stage, command in (
        ("compile", [compiler, "native", f"-O{opt}", "--std", std, source]),
        ("run", [program]),
    ):
        try:
            proc = subprocess.run(command, cwd=dest, env=ENV, capture_output=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as error:
            return dict(name=name, stage=stage, error=str(error))
        out, err = proc.stdout, proc.stderr
        if stage == "compile":
            ok = b"native: linked" in out and program.is_file()
            if ok and not proc.returncode:
                # File and directory tests read project assets by relative
                # path. Run against an isolated copy to preserve the checkout.
                # Embedded libraries must run after their source assets vanish.
                folders = () if name in {"ffi_lib", "llvm_bind", "llvm_smoke"} else ("src", "assets")
                for folder in folders:
                    if (project / folder).is_dir():
                        shutil.copytree(project / folder, dest / folder)
                if (project / "Root.toml").is_file():
                    shutil.copyfile(project / "Root.toml", dest / "Root.toml")
                for fixture in project.glob("enc_fixture_*.txt"):
                    shutil.copyfile(fixture, dest / fixture.name)
                if name == "tls13_handshake":
                    for fixture in ("tlsserv.py", "cert.pem", "key.pem"):
                        shutil.copyfile(project / fixture, dest / fixture)
                if name == "crypto_primitives":
                    arch = ENV.get("RUNNER_ARCH", platform.machine()).lower()
                    arm64 = arch in {"arm64", "aarch64"}
                    os_name = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
                    if os_name == "windows":
                        triple = "aarch64-w64-windows-gnu" if arm64 else "x86_64-pc-windows-msvc"
                    elif os_name == "linux":
                        triple = "aarch64-unknown-linux-gnu" if arm64 else "x86_64-unknown-linux-gnu"
                    elif os_name == "macos":
                        triple = "aarch64-apple-darwin" if arm64 else "x86_64-apple-darwin"
                    else:
                        return dict(name=name, stage="assets", error=f"unsupported host OS {os_name}")
                    archive = ROOT / ".llvm-dist" / f"llvm-static-{triple}.tar.gz"
                    digest = archive.with_name(archive.name + ".sha256")
                    if not digest.is_file() and not arm64:
                        if triple == "x86_64-pc-windows-msvc":
                            digest = project / "expected.sha256"
                    if archive.is_file() and digest.is_file():
                        (work / ".llvm-dist").mkdir(exist_ok=True)
                        shutil.copyfile(archive, work / ".llvm-dist" / archive.name)
                        shutil.copyfile(digest, work / ".llvm-dist" / f"{archive.name}.sha256")
                    else:
                        return dict(name=name, stage="assets",
                                    error=f"missing LLVM archive or digest for {triple}")
        else:
            ok = out.rstrip().endswith(b"RESULT: ALL PASSED") and b"FAIL: " not in out and not err
        if proc.returncode or not ok:
            # fronc prints the linker diagnostics to stdout and its exit
            # summary to stderr. Reserve space for both in the failure report.
            streams = [
                stream.decode("utf-8", "replace").strip()
                for stream in (out, err) if stream.strip()
            ]
            limit = 1500 if len(streams) == 2 else 3000
            diagnostic = "\n".join(stream[-limit:] for stream in streams)
            return dict(name=name, stage=stage, exit_code=proc.returncode, error=diagnostic)
    result = dict(name=name, stage="passed", pass_lines=out.count(b"PASS: "))
    notes = [line.strip() for line in out.decode("utf8", "replace").splitlines() if "SKIP:" in line]
    if notes:
        result["skipped_checks"] = notes
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("names", nargs="*", help="project names, defaults to all functional projects")
    parser.add_argument(
        "--std", type=Path, default=STD,
        help="standard-library root used by the compiler (defaults to the checkout)",
    )
    parser.add_argument("--opt", type=int, choices=range(4), default=2, help="native optimization level")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--json", type=Path, help="write per-project results and diagnostics")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    std = args.std.resolve(strict=True)
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    projects = {p.parent.name: p.parent for p in (ROOT / "tests/functional").glob("*/Root.toml")}
    unknown = set(args.names) - projects.keys()
    if unknown:
        parser.error(f"unknown projects {sorted(unknown)}")
    platform = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
    sources, results = [], []
    selected = sorted(set(args.names) or projects)
    for name in selected:
        source = projects[name]
        platforms = source / "PLATFORMS"
        if platforms.exists() and platform not in platforms.read_text(encoding="utf8").split():
            results.append(dict(name=name, stage="skipped", platform=platform))
        else:
            sources.append(source)
    if not sources:
        parser.error("no runnable projects selected")
    if "ffi_lib" in selected:
        fixture_builder = Path(__file__).with_name("build_ffi_fixture.py")
        subprocess.run([sys.executable, fixture_builder], cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory(prefix="frond-functional-") as tmp:
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for result in pool.map(lambda source: execute(compiler, source, Path(tmp), std, args.opt), sources):
                results.append(result)
                if "error" in result:
                    print(f"{result['name']} [{result['stage']}] {result['error']}", flush=True)
                for note in result.get("skipped_checks", ()):
                    print(f"{result['name']} {note}", flush=True)
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    counts = Counter(row["stage"] for row in results)
    print(f"{counts['passed']} passed, {counts['compile']} compile failures, "
          f"{counts['run']} runtime failures, {counts['assets']} asset failures, "
          f"{counts['skipped']} skipped")
    return int(counts["passed"] + counts["skipped"] != len(selected))


if __name__ == "__main__":
    sys.exit(main())
