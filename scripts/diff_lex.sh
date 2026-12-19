#!/usr/bin/env bash
# Compare the Rust host's token dump with frondc's output byte for byte.
# With no arguments, scan the standard library, compiler, tests and apps.
set -u
cd "$(dirname "$0")"

FROND="${FROND:-}"
if [ -z "$FROND" ]; then
    FROND="$(cd ../../Frond/core/target/release && pwd)/frond.exe"
fi
if [ ! -f "$FROND" ]; then
    echo "frond binary not found at $FROND (build first or set FROND env var)" >&2
    exit 2
fi
ROOT="$(cd ../.. && pwd)"

if [ "$#" -eq 0 ]; then
    set -- $(cd "$ROOT" && find Frond/std Frond/frondc/src tests apps -name '*.frond' | sed "s|^|$ROOT/|")
fi

tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT

# Batch files to stay within the Windows command-line length limit.
# Append each batch in argument order so the results pair with the inputs.
: > "$tmpdir/all.txt"
_batch=()
for _f in "$@"; do
    _batch+=("$_f")
    if [ ${#_batch[@]} -ge 100 ]; then
        (cd "$ROOT/Frond/frondc" && "$FROND" run -- lexmany "${_batch[@]}" >> "$tmpdir/all.txt" 2>/dev/null)
        _batch=()
    fi
done
[ ${#_batch[@]} -gt 0 ] && (cd "$ROOT/Frond/frondc" && "$FROND" run -- lexmany "${_batch[@]}" >> "$tmpdir/all.txt" 2>/dev/null)
# Preserve carriage returns in embedded C tokens. On Windows, gawk removes
# them when reading input in text mode, which changes the token stream.
n=0
fn=""
while IFS= read -r line; do
    case "$line" in
        "@@FRONDC_SPLIT_9Q7Z@"*"")
            n=$((n+1))
            fn="$(printf '%s/c%05d' "$tmpdir" "$n")"
            printf '%s
' "$line" > "$fn.path"
            ;;
        *)
            if [ -n "$fn" ]; then printf '%s
' "$line" >> "$fn"; fi
            ;;
    esac
done < "$tmpdir/all.txt"

pass=0
fail=0
n=0
for f in "$@"; do
    [ -f "$f" ] || continue
    n=$((n+1))
    chunk="$tmpdir/$(printf 'c%05d' $n)"
    # MSYS rewrites paths passed to native executables. Match by position
    # and use the saved header only to detect read errors.
    if [ ! -f "$chunk" ]; then
        fail=$((fail+1))
        echo "FAIL (missing chunk): $f"
        continue
    fi
    if grep -q ' @READFAIL@$' "$chunk.path" 2>/dev/null; then
        fail=$((fail+1))
        echo "FAIL (frondc read error): $f"
        continue
    fi
    "$FROND" debug --stage tokens "$f" > "$tmpdir/rust.txt" 2>/dev/null
    if diff -q "$tmpdir/rust.txt" "$chunk" > /dev/null; then
        pass=$((pass+1))
    else
        fail=$((fail+1))
        echo "FAIL: $f"
        diff "$tmpdir/rust.txt" "$chunk" | head -8
    fi
done
echo "lex diff: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
