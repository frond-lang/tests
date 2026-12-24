#!/usr/bin/env bash
# Each fixture declares the exit status of its native executable.
set -eu

suite="${1:?expected a native fixture directory name}"
cd "$(dirname "$0")"
root="$(cd ../.. && pwd)"
cases="$root/tests/fixtures/$suite/cases"
tc="${FRONDC_TOOLCHAIN:-$root/tests/functional/llvm_probe/assets/toolchain}"
fronc="${FRONC:-}"
frond="${FROND:-$root/Frond/core/target/release/frond}"
std="${FRONDC_STD_ROOT:-$root/Frond/std}"
if [[ -n "$fronc" ]]; then
    [[ -f "$fronc" ]] || { echo "Native compiler not found at $fronc" >&2; exit 2; }
elif [[ ! -f "$frond" && -f "$frond.exe" ]]; then
    frond="$frond.exe"
fi
if [[ ( -z "$fronc" && ! -f "$frond" ) || ! -d "$tc/lib" || ! -d "$std" || ! -d "$cases" ]]; then
    echo "Missing native test inputs. Check FRONC ($fronc), FROND ($frond), FRONDC_TOOLCHAIN ($tc), FRONDC_STD_ROOT ($std) and $cases." >&2
    exit 2
fi

# frondc writes objects, executables and its AST cache in the current directory.
# Project fixtures all compile to Main, regardless of the fixture directory name.
tmp="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
work="$(mktemp -d "$tmp/frond-native.XXXXXXXX")"
[[ "$work" == "$tmp"/frond-native.???????? && -d "$work" ]] || exit 2
trap 'rm -rf -- "$work"' EXIT
cp -R "$root/Frond/frondc/Root.toml" "$root/Frond/frondc/src" "$work/"

pass=0
fail=0
for entry in "$cases"/*.frond "$cases"/*/src/Main.frond; do
    [[ -f "$entry" ]] || continue
    name="${entry##*/}"
    if [[ "$entry" == */src/Main.frond ]]; then
        name="${entry%/src/Main.frond}"
        name="${name##*/}"
    fi
    expected="$(sed -n 's|^// EXPECT-EXIT ||p' "$entry" | head -1)"
    expected="${expected%$'\r'}"
    if [[ ! "$expected" =~ ^-?[0-9]+$ ]]; then
        echo "FAIL $name: missing or invalid EXPECT-EXIT"
        fail=$((fail + 1))
        continue
    fi

    # A successful compilation can run a program with a nonzero exit code.
    # Require the run marker so a compiler error cannot satisfy EXPECT-EXIT.
    status=0
    if [[ -n "$fronc" ]]; then
        out="$(cd "$work" && FRONDC_TOOLCHAIN="$tc" timeout 900 "$fronc" native --run --std "$std" "$entry" 2>&1)" || status=$?
    else
        out="$(cd "$work" && FRONDC_TOOLCHAIN="$tc" timeout 900 "$frond" run -- native --run --std "$std" "$entry" 2>&1)" || status=$?
    fi
    actual="$(printf '%s\n' "$out" | sed -n 's|^native: run .* -> exit ||p' | tail -1)"
    actual="${actual%$'\r'}"
    if [[ "$actual" == "$expected" ]] && (( status == (expected & 255) )); then
        echo "PASS $name (exit $actual)"
        pass=$((pass + 1))
    else
        echo "FAIL $name: expected $expected, got ${actual:-no run result} (process exit $status)"
        printf '%s\n' "$out" | tail -30
        fail=$((fail + 1))
    fi
done
echo "$suite: $pass passed, $fail failed"
[[ "$pass" -gt 0 && "$fail" -eq 0 ]]
