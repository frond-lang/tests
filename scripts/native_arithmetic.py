"""Check native and Rust-host integer arithmetic behavior across optimization levels."""

import argparse
import os
from pathlib import Path
import signal
import subprocess
import tempfile

from native_memory import ENV, EXE, STD


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOST = ROOT / "Frond" / "core" / "target" / "debug" / (
    "frond.exe" if os.name == "nt" else "frond"
)


def expect_trap(returncode):
    if os.name == "nt":
        return returncode in {0xC000001D, -1073741795}
    return returncode in {-signal.SIGILL, -signal.SIGTRAP}


def compile_program(compiler, work, source, std, opt):
    work.mkdir(parents=True)
    entry = work / "Main.frond"
    entry.write_text(source, encoding="utf8")
    proc = subprocess.run(
        [os.fspath(compiler), "native", f"-O{opt}", "--std", os.fspath(std),
         os.fspath(entry)],
        cwd=work, env=ENV, capture_output=True, timeout=300,
    )
    if proc.returncode or b"native: linked" not in proc.stdout:
        raise RuntimeError(
            f"compile failed at O{opt}: {proc.stderr.decode('utf8', 'replace')}"
            f"\n{proc.stdout.decode('utf8', 'replace')}"
        )
    program = work / EXE
    if not program.is_file() or program.stat().st_size == 0:
        raise RuntimeError(f"compiler did not create {program}")
    return program


def prepare_host_project(work, source):
    work.mkdir(parents=True)
    (work / "Root.toml").write_text(
        '[package]\nname = "arithmetic_parity"\nentry = "src/Main.frond"\n\n'
        '[build]\noutput_dir = "out"\nopt_level = 0\n',
        encoding="utf8",
    )
    source_dir = work / "src"
    source_dir.mkdir()
    (source_dir / "Main.frond").write_text(source, encoding="utf8")


def run_host_program(host, work, source, opt, artifact, should_trap, name):
    prepare_host_project(work, source)
    if artifact:
        built = subprocess.run(
            [os.fspath(host), "build", f"-O{opt}"], cwd=work, env=ENV,
            capture_output=True, timeout=300,
        )
        output = work / "out" / "arithmetic_parity.fndo"
        if built.returncode or not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError(
                f"Rust host build failed for {name} at O{opt}: "
                f"{built.stderr.decode('utf8', 'replace')}"
                f"\n{built.stdout.decode('utf8', 'replace')}"
            )
        command = [os.fspath(host), "run", os.fspath(output)]
    else:
        command = [os.fspath(host), "run", f"-O{opt}"]

    result = subprocess.run(
        command, cwd=work, env=ENV, capture_output=True, timeout=60,
    )
    if should_trap and (result.returncode == 0 or result.stderr):
        raise RuntimeError(
            f"Rust host {name} at O{opt} did not trap cleanly, "
            f"exit={result.returncode}, stderr={result.stderr.decode('utf8', 'replace')!r}"
        )
    if not should_trap and result.returncode != 0:
        raise RuntimeError(
            f"Rust host {name} at O{opt} exited {result.returncode}: "
            f"{result.stderr.decode('utf8', 'replace')}"
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path, nargs="?", help="native fronc executable")
    parser.add_argument(
        "--host-frond", type=Path,
        help="Rust host executable used for source and .fndo parity checks",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--native-only", action="store_true",
        help="skip Rust-host parity even when a local host executable exists",
    )
    modes.add_argument(
        "--host-only", action="store_true",
        help="run the Rust source and .fndo checks with --host-frond, without a native toolchain",
    )
    parser.add_argument(
        "--std", type=Path, default=STD,
        help="standard-library root used by native compilation (defaults to the checkout)",
    )
    args = parser.parse_args()
    if args.host_only:
        if args.compiler is not None or args.host_frond is None:
            parser.error("--host-only requires --host-frond and no native compiler")
    elif args.compiler is None:
        parser.error("a native compiler is required unless --host-only is set")
    compiler = args.compiler.resolve(strict=True) if args.compiler else None
    std = args.std.resolve(strict=True) if compiler else None
    native_levels = (0, 2) if compiler else ()
    host = None if args.native_only else (
        args.host_frond.resolve() if args.host_frond is not None else DEFAULT_HOST
    )
    if args.host_frond is not None and host is not None and not host.is_file():
        parser.error(f"Rust host executable not found: {host}")
    if host is not None and not host.is_file():
        host = None
    cases = {
        "division by zero": ("fun main(): i32 { val zero: i32 = 0; 1 / zero }", True),
        "unsigned division by zero": (
            "fun main(): u64 { val zero: u64 = 0u64; 1u64 / zero }", True,
        ),
        "remainder by zero": ("fun main(): i32 { val zero: i32 = 0; 1 % zero }", True),
        "negative shift": ("fun main(): i32 { val amount: i32 = -1; 1 << amount }", True),
        "shift at width": ("fun main(): i32 { val amount: i32 = 32; 1 << amount }", True),
        "right shift at width": ("fun main(): i32 { val amount: i32 = 32; 1 >> amount }", True),
        "wide shift amount": (
            "fun main(): i64 { val amount: i64 = 256; 1 << amount }",
            True,
        ),
        "unused division by zero": (
            "fun main(): i32 { 1 / 0; 0 }",
            True,
        ),
        "unselected division by zero": (
            "fun main(): i32 { if false { 1 / 0 } else { 0 } }",
            False,
        ),
        "incompatible Throw error": (
            """import std.time.TimeError

fun bad(): Throw<i32, TimeError> {
    Ok(10 / 0)
}

fun main(): i32 {
    match bad() {
        Err(_) => 0,
        Ok(_) => 1,
    }
}""",
            True,
        ),
        "wrapping boundaries": (
            """fun main(): i32 {
    val min: i32 = -2147483648
    if min / -1 != min { return 1 }
    if min % -1 != 0 { return 2 }
    val min64: i64 = -9223372036854775808
    if min64 / -1i64 != min64 { return 3 }
    if min64 % -1i64 != 0i64 { return 4 }
    val one128: i128 = 1
    val min128 = -(one128 << 127)
    if min128 / -1i128 != min128 { return 5 }
    if min128 % -1i128 != 0i128 { return 6 }
    var shifted: i32 = 1
    shifted <<= 31
    if shifted != -2147483648 { return 7 }
    val wrapped_amount: i64 = 4294967296
    if (1 << wrapped_amount) != 1 { return 8 }
    0
}""",
            False,
        ),
    }
    with tempfile.TemporaryDirectory(prefix="frond-native-arithmetic-") as tmp:
        root = Path(tmp)
        for opt in native_levels:
            for index, (name, (source, should_trap)) in enumerate(cases.items()):
                work = root / f"O{opt}" / f"case{index}"
                program = compile_program(compiler, work, source, std, opt)
                result = subprocess.run(
                    [program], cwd=work, env=ENV,
                    capture_output=True, timeout=30,
                )
                if should_trap and not expect_trap(result.returncode):
                    raise RuntimeError(
                        f"{name} exited {result.returncode}, expected an LLVM trap"
                    )
                if not should_trap and result.returncode != 0:
                    raise RuntimeError(
                        f"{name} exited {result.returncode}: "
                        f"{result.stderr.decode('utf8', 'replace')}"
                    )
                # Show the Windows exception status in CI for each target architecture.
                status = f" (NTSTATUS {result.returncode & 0xFFFFFFFF:#010x})" if (
                    should_trap and os.name == "nt"
                ) else ""
                print(f"O{opt} {name}: passed{status}", flush=True)

        if host is None:
            print("Rust-host arithmetic parity: skipped (native-only or host not found)", flush=True)
        else:
            for opt in (0, 2):
                for index, (name, (source, should_trap)) in enumerate(cases.items()):
                    for mode, artifact in (("source", False), ("fndo", True)):
                        work = root / "rust-host" / f"O{opt}" / f"case{index}-{mode}"
                        run_host_program(
                            host, work, source, opt, artifact, should_trap, name,
                        )
                print(f"Rust host O{opt} source and .fndo arithmetic boundaries: passed", flush=True)

        throwing = """import std.io.Console.{println}

fun divide(): Throw<i32, Error> {
    defer { println("defer-divide") }
    Ok(10 / 0)
}

fun divide_assign(): Throw<i32, Error> {
    defer { println("defer-divide-assign") }
    var value: i32 = 10
    value /= 0
    Ok(value)
}

fun forwarded(): Throw<i32, Error> {
    defer { println("defer-forward") }
    val value = divide()?
    Ok(value)
}

fun remainder(): Throw<i32, Error> {
    defer { println("defer-remainder") }
    Ok(10 % 0)
}

fun shift(): Throw<i32, Error> {
    defer { println("defer-shift") }
    Ok(1 << 32)
}

async fun async_divide(): Async<Throw<i32, Error>> {
    defer { println("defer-async-divide") }
    Ok(10 / 0)
}

fun closure_divide(): Throw<i32, Error> {
    val operation = fun(): Throw<i32, Error> {
        defer { println("defer-closure-divide") }
        Ok(10 / 0)
    }
    operation()
}

fun explicit_arithmetic_error(): Throw<i32, Error> {
    defer { println("defer-explicit-arithmetic-error") }
    throw ArithmeticError("manual arithmetic error")
}

fun main(): void {
    match divide() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected divide result"),
    }
    match divide_assign() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected compound division result"),
    }
    match forwarded() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected forwarded result"),
    }
    match remainder() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected remainder result"),
    }
    match shift() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected shift result"),
    }
    match async_divide().await() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected async divide result"),
    }
    match closure_divide() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected closure divide result"),
    }
    match explicit_arithmetic_error() {
        Err(ArithmeticError(message)) => println(message),
        Err(Error(message)) => println("wrong error: {message}"),
        Ok(_) => println("unexpected explicit arithmetic error"),
    }
}
"""
        expected = [
            "defer-divide",
            "DivideByZero: integer divide by zero",
            "defer-divide-assign",
            "DivideByZero: integer divide by zero",
            "defer-divide",
            "defer-forward",
            "DivideByZero: integer divide by zero",
            "defer-remainder",
            "DivideByZero: integer modulo by zero",
            "defer-shift",
            "ShiftOutOfRange: shift amount out of range",
            "defer-async-divide",
            "DivideByZero: integer divide by zero",
            "defer-closure-divide",
            "DivideByZero: integer divide by zero",
            "defer-explicit-arithmetic-error",
            "manual arithmetic error",
        ]
        for opt in native_levels:
            work = root / f"O{opt}" / "throwing"
            program = compile_program(compiler, work, throwing, std, opt)
            result = subprocess.run(
                [program], cwd=work, env=ENV,
                capture_output=True, timeout=30,
            )
            actual = result.stdout.decode("utf8", "replace").splitlines()
            if result.returncode or actual != expected or result.stderr:
                raise RuntimeError(
                    f"O{opt} Throw arithmetic mismatch, exit={result.returncode}, "
                    f"stdout={actual!r}, stderr={result.stderr.decode('utf8', 'replace')!r}"
                )
            print(f"O{opt} Throw arithmetic propagation: passed", flush=True)

        if host is not None:
            for opt in (0, 2):
                for mode, artifact in (("source", False), ("fndo", True)):
                    work = root / "rust-host" / f"O{opt}" / f"throwing-{mode}"
                    result = run_host_program(
                        host, work, throwing, opt, artifact, False,
                        "Throw arithmetic propagation",
                    )
                    actual = result.stdout.decode("utf8", "replace").splitlines()
                    if actual != expected or result.stderr:
                        raise RuntimeError(
                            f"Rust host O{opt} {mode} Throw arithmetic mismatch, "
                            f"exit={result.returncode}, stdout={actual!r}, "
                            f"stderr={result.stderr.decode('utf8', 'replace')!r}"
                        )
                print(f"Rust host O{opt} source and .fndo Throw arithmetic: passed", flush=True)


if __name__ == "__main__":
    main()
