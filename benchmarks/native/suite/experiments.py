"""Run controlled variants in temporary copies, never patch the user's standard library."""
import argparse
import csv
import hashlib
from pathlib import Path
import shutil
import tempfile

from common import HERE, ROOT, build, environment, measure
from compare import check, parse

VARIANTS = {
    "integers": ["base", "mix64", "direct", "both"],
    "maps": ["base", "direct"],
    "source": ["base", "direct"],
    "compute": ["base", "six_steps"],
    "io": ["base", "known_size"],
    "text": ["base", "join"],
}


def replace_once(path, before, after):
    s = path.read_text(encoding="utf8")
    if s.count(before) != 1:
        raise ValueError((path, before))
    path.write_text(s.replace(before, after), encoding="utf8")


def variant(cc, std, work, name, integers_only):
    work.mkdir()
    lib = work / "std"
    shutil.copytree(std, lib)
    source = work / "Main.frond"
    shutil.copyfile(HERE / source.name, source)
    if name in ("mix64", "both"):
        h = lib / "core/hash/Hash.frond"
        sig = "pub fun key<K>(k: K): u64 {"
        replace_once(h, sig, sig + '\n    if k.type_name() == "i64" { return mix_i64(k as i64) }')
    if name in ("direct", "both"):
        p = lib / "collections/Map.frond"
        s = p.read_text(encoding="utf8")
        get = s[s.index("    pub fun get(key: K)"):s.index("    pub fun &set(key: K")]
        direct = get.replace("get(key: K): V?", "get_or(key: K, fallback: V): V").replace(
            "        null\n", "        fallback\n")
        replace_once(p, get, get + direct)
        for key, fallback in [("pos * 31 + seed", "-1i64"), ("keys[pos]", "-1i64"), ("key", "0i64")]:
            replace_once(source, f"m.get({key}) ?? {fallback}", f"m.get_or({key}, {fallback})")
    if name == "six_steps":
        p = lib / "math/Power.frond"
        body = p.read_text(encoding="utf8")
        start = body.index("fun sqrt_f64_impl")
        section = body[start:body.index("fun sqrt_f32_impl")]
        if "while i < 20 {" not in section:
            raise ValueError("sqrt implementation changed")
        replace_once(p, section, section.replace("while i < 20 {", "while i < 6 {"))
    if name == "known_size":
        replace_once(source, "import std.io.Fs", "import std.io.Fs\nimport std.io.File")
        replace_once(source, "val read = Fs.read_file_bytes(dst).await()?", """val fd = File.open(dst, File.read_only()).await()?
        val read = fd.read(data.len()).await()?
        fd.close().await()?""")
    if name == "join":
        replace_once(source, "import std.io.Fs", "import std.io.Fs\nimport std.core.types.Str")
        replace_once(source, "val builder = StringBuilder.new()", 'val builder = ["", ..524288]')
        replace_once(source, "builder.append(parts[pos])", "builder[i] = parts[pos]")
        replace_once(source, "builder.to_str()", 'Str.join(builder, "")')
    if integers_only:
        # Avoid instantiating the experimental integer cast for string keys.
        text = source.read_text(encoding="utf8")
        source.write_text(text[:text.index("async fun main()")] +
                          "fun main(): void { integers(Proc.args()[1].len() as i64) }\n", encoding="utf8")
    return build(cc, source, work / "bin", dict(environment(), SURVEY_STD=str(lib)))[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("fronc", type=Path)
    ap.add_argument("--std", type=Path, default=ROOT / "Frond/std")
    ap.add_argument("--src", type=Path, default=ROOT / "Frond/frondc/src")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    cc = args.fronc.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="frond-controls-") as tmp:
        wd = Path(tmp)
        files = sorted(args.src.rglob("*.frond"), key=lambda p: p.relative_to(args.src).as_posix())
        (wd / "source.bin").write_bytes(b"\n".join(p.read_bytes() for p in files))
        data = hashlib.shake_256(b"fronc-io-benchmark").digest(8388608)
        for path in ("input.bin", "output.bin"):
            (wd / path).write_bytes(data)
        commands = {}
        for mode, variants in VARIANTS.items():
            for name in variants:
                key = ("int_" if mode == "integers" else "") + name
                if key not in commands:
                    commands[key] = variant(cc, args.std.resolve(), wd / key, name, mode == "integers")
        with args.output.open("w", newline="", encoding="utf8") as f:
            log = csv.writer(f, lineterminator="\n")
            log.writerow(["mode", "variant", "run", "test", "ns", "peak_bytes", "check"])
            for mode, names in VARIANTS.items():
                for trial in range(8):
                    ref = None
                    shift = trial % len(names)
                    for name in names[shift:] + names[:shift]:
                        exe = commands[("int_" if mode == "integers" else "") + name]
                        stdout, _, _, peak = measure([exe, mode, "x" * (trial + 1), "x"], wd, environment())
                        values, times = parse(stdout, mode, 1)
                        ref = check(ref, values)
                        for key, ns in times.items():
                            log.writerow([mode, name, trial + 1, key, ns, peak, values[key]])
                print(mode, "ok", flush=True)


if __name__ == "__main__":
    main()
