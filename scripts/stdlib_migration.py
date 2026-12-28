"""Compatibility oracle for the last pre-prelude compiler and its std tree.

Used only for that source layout. Two current compilers must match byte for byte.
"""
from collections import Counter
import re


MOVED = {
    **{f"builtin.error.{name}": f"std.core.error.{name}" for name in ("Err", "Error", "ParseError", "pack")},
    **{f"builtin.error.{name}Error": f"std.{pkg}.{name}Error" for name, pkg in (
        ("IO", "io"), ("Os", "os"), ("Ffi", "ffi"), ("Json", "json"), ("Fmt", "core.fmt"), ("Time", "time"))},
    **{f"builtin.io.{name}": f"std.io.{name}" for name in ("Console", "Reader", "Writer")},
    **{f"builtin.{name}.Raw": f"runtime.abi.{name}.Raw" for name in (
        "io", "net", "time", "str", "os", "rand", "crypto", "mem", "encoding",
        "address", "atomics", "filesystem", "handles", "process", "socket", "thread")},
    **{f"builtin.{name}": f"std.core.{name}" for name in (
        "iter.Iterator", "iter.pack", "reflect.Reflect", "reflect.pack", "sort.Sort")},
}
FILES = {a.replace(".", "/") + ".frond": b.replace(".", "/") + ".frond" for a, b in MOVED.items()}
SORT_TYPES = "i8 i16 i32 i64 u16 u32 u64 isize usize f32 f64 bool char i128 u128 f16 f128".split()
REMOVED = {
    **{f"builtin/sort/Raw.frond::__sort_{ty}": ("void", "false") for ty in SORT_TYPES},
    "builtin/str/Raw.frond::__str_array_join": ("str", "false,false"),
}
ADDED = {"std/core/mem/Layout.frond::aligned_size": ("u64", "false,false")}
PRIVATE = {
    "internal_extern_call.frond": (6, 14, "__file_open_raw"),
    "internal_std_helper_qualified.frond": (7, 16, "__dir_create"),
}
SEPARATOR = "@@FRONDC_SPLIT_9Q7Z@@ "


def same(left, right, what):
    if left != right:
        if isinstance(left, Counter):
            left, right = left - right, right - left
        raise RuntimeError(f"{what} differs: {str(left)[:350]} vs {str(right)[:350]}")


def section(rows, name):
    start = next(i for i, row in enumerate(rows) if row.startswith(f"! {name} "))
    end = next(i for i in range(start + 1, len(rows)) if rows[i].startswith("! "))
    entries = rows[start + 1:end]
    same(rows[start], f"! {name} {len(entries)}", name + " count")
    del rows[start:end]
    return entries


def loads(old, new):
    deps, actual = (section(rows, "deps") for rows in (old, new))
    # User imports retain their postorder. Std dependencies can move when more
    # than one module imports Str or Mem for the first time.
    library = Counter(row for row in deps if row.startswith("std/"))
    additions = {
        "core/mem": "core/mem/Layout", "core/fmt": "core/fmt/FmtError",
        "core": "core/error core/error/Err core/error/Error core/error/ParseError core/iter "
                "core/iter/Iterator core/reflect core/reflect/Reflect core/sort core/sort/Sort",
        "time": "time/TimeError", "collections": "collections/HashIterator", "json": "json/JsonError",
        "io/Path": "core/types/Str core/mem/Mem", "time/DateTime": "core/types/Str core/mem/Mem",
    }
    for parent, children in additions.items():
        if f"std/{parent}.frond" in library:
            for child in children.split():
                library.setdefault(f"std/{child}.frond", 1)
    same(library, Counter(row for row in actual if row.startswith("std/")), "std dependencies")
    same([row for row in deps if not row.startswith("std/")],
         [row for row in actual if not row.startswith("std/")], "user dependencies")
    modules = [MOVED.get(name, name) for name in section(old, "modules")]
    for name in (
        "builtin.reflect.Raw", "builtin.sort.Raw", "builtin.sort.pack",
        "builtin.encoding.pack", "builtin.io.pack", "builtin.mem.pack", "builtin.net.pack",
        "builtin.os.pack", "builtin.rand.pack", "builtin.str.pack", "builtin.time.pack",
    ):
        modules.remove(name)
    modules.extend(["std.collections.HashIterator", "std.core.mem.Layout", "std.core.sort.pack", "std.ffi.pack"])
    if "std/core.frond" in deps:
        modules.extend(["std.core.error", "std.core.iter", "std.core.reflect", "std.core.sort"])
    same(sorted(modules), section(new, "modules"), "loaded modules")


def functions(rows, name, legacy):
    signatures = Counter()
    expected = REMOVED if legacy else ADDED
    changed = Counter()
    for i, row in enumerate(section(rows, name)):
        prefix = f"mono {i} " if name == "monomorph" else "func "
        if not row.startswith(prefix):
            raise RuntimeError(f"expected {prefix}, got {row}")
        key, rest = row[len(prefix):].split(" ", 1)
        if key in expected:
            result, refs = expected[key]
            signature = (f"args=[] ret={result} async=false" if name == "monomorph" else
                         f"params=[] ret={result} async=false throws=false refs=[{refs}] retref=false")
            same(rest, signature, name + " signature for " + key)
            changed[key] += 1
            continue
        if legacy:
            module, sep, symbol = key.partition("::")
            if module == "builtin/iter/Iterator.frond" and symbol.startswith("hash_iter"):
                module = "std/collections/HashIterator.frond"
            key = FILES.get(module, module) + sep + symbol
        # The old compiler checked a preloaded std function twice if a user
        # also imported its module. Only those empty-argument copies coalesce.
        signature = key + " " + rest
        if legacy and name == "monomorph" and key.startswith("std/") and rest.startswith("args=[] "):
            signatures.setdefault(signature, 1)
        else:
            signatures[signature] += 1
    same(changed, Counter(expected.keys()), name + " changed symbols")
    return signatures


def checks(old, new, path):
    for name in ("funcs", "monomorph"):
        same(functions(old, name, True), functions(new, name, False), name)
    stats = dict(item.split("=") for item in old.pop().split())
    # These counts include the bodies of the former builtin sort dispatcher.
    resolved, mono = {"sort": (156, 2028), "core_module": (1, 1),
                      "hash": (1, 4), "monomorph_cache": (1, 2)}.get(path.parent.parent.name, (0, 0))
    for field, drop in (("expr_types", 123), ("resolved_types", resolved), ("mono_local_expr_types", mono)):
        stats[field] = int(stats[field]) - drop
    same(" ".join(f"{k}={v}" for k, v in stats.items()), new.pop(), "sema stats")


def compare(command, paths, before, after):
    def reports(out):
        parts = out.decode().split(SEPARATOR)
        if command.endswith("many"):
            same((parts.pop(0), len(parts)), ("", len(paths)), "batch framing")
        return parts

    errors = after[1].decode().splitlines()
    for path, a, b in zip(paths, reports(before[0]), reports(after[0])):
        private_call = command != "loadmany" and path.name in PRIVATE
        if a == b and not private_call:
            continue
        old, new = a.splitlines(), b.splitlines()
        try:
            if command == "loadmany":
                loads(old, new)
            elif private_call:
                line, col, symbol = PRIVATE[path.name]
                errors.remove(f"{path.as_posix()}:{line}:{col}: '{symbol}' is @internal (a stdlib implementation primitive)")
                same(new, old[:1], "private access rejection")
                if "! errors 0" not in old:
                    raise RuntimeError("expected previously accepted private call")
                continue
            else:
                checks(old, new, path)
            same(old, new, "remaining output")
        except (RuntimeError, ValueError, StopIteration) as error:
            raise RuntimeError(f"{command} changed for {path}: {error}") from error
    def normalize(lines):
        return [re.sub(r"TypeVar\d+", "TypeVar", line)
                if "/mixed_types/src/Main.frond:0:0:" in line else line for line in lines]

    same(normalize(before[1].decode().splitlines()), normalize(errors), "diagnostics")
