#!/usr/bin/env python3
"""Generate Frond/frondc/src/module/StdPaths.frond from StdlibEmbed.rs and std/prelude/modules.frond.

When several modules export the same name, the loader picks the first
match in the manifest. Preserve declaration order within BUILTIN_FILES
and STD_FILES so both compilers resolve imports consistently.

After changing either list, run this from the workspace root:

    python tests/scripts/gen_std_paths.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "Frond" / "core" / "src" / "module" / "StdlibEmbed.rs"
DST = ROOT / "Frond" / "frondc" / "src" / "module" / "StdPaths.frond"


def extract(name: str, text: str) -> list[str]:
    m = re.search(rf"pub const {name}: &\[StdlibFile\] = &\[(.*?)\];", text, re.S)
    if m is None:
        sys.exit(f"error: {name} block not found in {SRC}")
    return re.findall(r'\("([^"]+)",\s*include_str!', m.group(1))


def block(paths: list[str]) -> str:
    return ",\n".join(f'    "{p}"' for p in paths)


def main() -> None:
    text = SRC.read_text(encoding="utf-8")
    builtin = extract("BUILTIN_FILES", text)
    prelude = []
    for line_no, line in enumerate((ROOT / "Frond/std/prelude/modules.frond").read_text(encoding="utf-8").splitlines(), 1):
        declaration = line.strip()
        if not declaration or declaration.startswith("//"):
            continue
        if not declaration.startswith("import std."):
            sys.exit(f"error: modules.frond:{line_no}: expected `import std.module.path`")
        module = declaration.removeprefix("import ")
        if any(re.fullmatch(r"[A-Za-z0-9_]+", part) is None for part in module.split(".")):
            sys.exit(f"error: modules.frond:{line_no}: invalid module path")
        prelude.append(module.replace(".", "/") + ".frond")
    std = extract("STD_FILES", text)
    if not builtin or not std:
        sys.exit("error: empty manifest extracted")

    if len(set(builtin + prelude + std)) != len(builtin + prelude + std):
        sys.exit("duplicate standard-library module")
    def predicate(name, paths):
        return f"pub fun {name}(path: str): bool {{\n    " + " ||\n    ".join(
            f'path == "{p}"' for p in paths) + "\n}\n\n"

    content = (
        "// 由 tests/scripts/gen_std_paths.py 根据 StdlibEmbed.rs 和 std/prelude/modules.frond 自动生成。\n"
        "// 已加载的模块中找不到导入的符号时，加载器先查内建清单，再查标准库清单。\n"
        "// 如果多个候选模块导出同名符号，则采用清单中最先匹配的模块。\n"
        "\n"
        "pub fun builtin_paths(): str[] {\n"
        "    [\n"
        f"{block(builtin)}\n"
        "    ]\n"
        "}\n"
        "\n"
        "pub fun prelude_paths(): str[] {\n"
        "    [\n"
        f"{block(prelude)}\n"
        "    ]\n"
        "}\n\n"
        "pub fun default_paths(): str[] { builtin_paths() ++ prelude_paths() }\n\n"
        + predicate("is_primitive_module", [p for p in builtin if p.endswith("/Raw.frond")])
        + predicate("is_prelude_module", prelude)
        + "pub fun std_paths(): str[] {\n"
        "    [\n"
        f"{block(std)}\n"
        "    ]\n"
        "}\n"
    )

    if DST.exists() and DST.read_text(encoding="utf-8") == content:
        print(f"up to date: {DST.relative_to(ROOT)} ({len(builtin)} builtin + {len(prelude)} prelude + {len(std)} std)")
        return
    DST.write_text(content, encoding="utf-8", newline="\n")
    print(f"wrote: {DST.relative_to(ROOT)} ({len(builtin)} builtin + {len(prelude)} prelude + {len(std)} std)")


if __name__ == "__main__":
    main()
