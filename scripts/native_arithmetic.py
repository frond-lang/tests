"""Check native integer boundary operations at low and optimized LLVM levels."""

import argparse
import os
from pathlib import Path
import signal
import subprocess
import tempfile

from native_memory import ENV, EXE, STD


def expect_trap(returncode):
    if os.name == "nt":
        return returncode in {0xC000001D, -1073741795}
    return returncode in {-signal.SIGILL, -signal.SIGTRAP}


def compile_program(compiler, work, source, opt):
    work.mkdir(parents=True)
    entry = work / "Main.frond"
    entry.write_text(source, encoding="utf8")
    proc = subprocess.run(
        [os.fspath(compiler), "native", f"-O{opt}", "--std", os.fspath(STD),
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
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
        for opt in (0, 2):
            for index, (name, (source, should_trap)) in enumerate(cases.items()):
                work = root / f"O{opt}" / f"case{index}"
                program = compile_program(compiler, work, source, opt)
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
                print(f"O{opt} {name}: passed", flush=True)

        throwing = """import std.io.Console.{println}
import std.core.error.Error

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

fun main(): void {
    match divide() {
        ArithmeticError(message) => println(message),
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
        ]
        for opt in (0, 2):
            work = root / f"O{opt}" / "throwing"
            program = compile_program(compiler, work, throwing, opt)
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


if __name__ == "__main__":
    main()
