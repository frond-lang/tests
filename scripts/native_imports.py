"""Check module aliases, constructor resolution and export boundaries in native frondc."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile
from textwrap import dedent


STD = Path(__file__).resolve().parents[2] / "Frond/std"
SEPARATOR = "@@FRONDC_SPLIT_9Q7Z@@ "

# Each marked source line must produce exactly one diagnostic of that kind.
# Put a private declaration before its public namesake to catch first-hit lookup.
SOURCES = {
    "Pkg/pack.frond": """
        pub pack Api
        pack Hidden
    """,
    "Pkg/Hidden/pack.frond": "pub pack Leaf",
    "Pkg/Hidden/Leaf.frond": "pub fun count(): i32 { 1 }",
    "Secret/pack.frond": "pack src",
    "Secret/src/pack.frond": "pub pack Leaf",
    "Secret/src/Leaf.frond": "pub fun value(): i32 { 1 }",
    "Public/pack.frond": "pub pack src",
    "Public/src/pack.frond": "pub pack Leaf",
    "Public/src/Leaf.frond": "pub fun value(): i32 { 2 }",
    "Pkg/Api.frond": """
        pub type Choice = | First | Second(i32)
        pub type Item = Item(pub n: i32)
        pub val COUNT: i32 = 3
        pub fun read(x: i32): i32 { x }
        fun secret(): i32 { 4 }
        trait Private {}
        pub trait Open {}
        type Base = Base(pub n: i32)
        pub type Rec = (secret: i32, pub visible: i32)
        pub fun make(): Rec { Rec(1, 2) }
    """,
    "Mixed.frond": """
        type Hidden = | Coin(pub x: i32, pub y: i32)
        pub type Visible = | Coin(pub x: i32)
        type White = White(pub code: i32)
        pub type Flags = | White | Black
        pub type Number = i32
        type Secrets = | Number(pub pin: i32)
        pub type Ops = | Add | Pair
        pub type Pair = Pair(pub x: i32, pub y: i32)
        pub type One = | Build(pub x: i32)
        pub type Two = | Build(pub x: i32)
    """,
    "Conflict.frond": """
        pub type Coin = Coin(pub n: i32)
        fun Coin(n: i32): i32 { 91 } // error: function 'Coin' conflicts with a constructor
        val Named = 1
        pub type Tag = | Named | Unnamed // error: constructor 'Named' conflicts with a global
        pub fun read(): i32 { 1 }
        async fun read(): Async<i32> { 91 } // error: must have matching visibility
    """,
    # Keep this module small. Replaying a failed receiver once per outer
    # method used to multiply diagnostics with every inference round.
    "Retry.frond": """
        import std.io.File
        import std.io.Path
        fun remove(a: Path): void {
            match std.io.File.remove(a).await() { Ok(_) => {}, Error(e) => {} } // error: module 'std' exists
            match File.remove(a).await() { Ok(_) => {}, Error(e) => {} }
        }
        fun pending(x): void {
            x.first(missingArg).next() // error: undefined variable 'missingArg'
            x.await() // error: await() requires an Async
        }
        fun main(): void {}
    """,
    "Good.frond": """
        import std.io
        import Public.src.Leaf as leaf
        fun readLeaf(): i32 { leaf.value() }
        import Pkg as p
        import Pkg as p // warning: module 'Pkg' imported more than once as 'p'
        import Pkg.Api.{Choice as Option, First as None, Second as Some, COUNT as N, read as echo}
        import std.io.Path as PathModule
        import std.io.{Path as PathModule} // warning: module 'std.io.Path' imported more than once as 'PathModule'
        import Pkg.Api.{Open as Face}
        import Mixed as m
        import Mixed.{Coin as Token, White as W, Number as Num, Pair as P, Build as B}

        trait Child(p.Api.Open) {}
        type Impl: Face = Impl(pub x: i32)
        fun identity<T: Face>(x: T): T { x }
        fun visit(v: Option): i32 { match v { None => 0, Some(n) => n } }
        fun coin(): m.Visible { Token(1) }
        fun flag(): m.Flags { W }
        fun number(n: Num): m.Number { n }
        fun one(): m.One { m.Build(1) }
        fun two(): m.Two { B(1) }
        fun pair(): i32 { m.Pair(1, 2).x + P(3, 4).y }
        fun main(): void {
            val path: io.Path = io.Path.from("example")
            val readFile = io.Fs.read_file
            val n = p.Api.read(echo(visit(Some(N))))
            match p.Api.make() { (_, visible) => {} }
        }
    """,
    "Bad.frond": """
        import Conflict as conflict
        import Conflict.{Coin as Make}
        import std.io as files
        import Secret.src.Leaf as hidden // error: module 'Secret.src.Leaf' is not publicly exported
        import Pkg.Api as api
        import Pkg.Api.{read as api} // error: 'api' already refers to 'Pkg.Api'
        import Pkg.Api.{Choice as C, Item as C} // error: 'C' already refers to 'Pkg.Api.Choice'
        import Pkg.Api.{COUNT as clash} // error: 'clash' conflicts with a declaration
        import Pkg.Api.{secret as exposed} // error: 'Pkg.Api.secret' is private or not exported
        import Pkg.Api.{Rec as R}
        import Pkg.Api.{Rec as R} // error: member 'Pkg.Api.Rec' imported more than once as 'R'
        import Pkg.Api.{Item as Ok} // error: 'Ok' conflicts with an existing binding
        import Mixed as m
        import Mixed.{Coin as Token, White as W, Number as Num, Build as B}
        type Local = | Coin(i32) | Another
        fun wrongOwner(x: Local): void { match x { m.Coin(_) => {}, _ => {} } } // error: 'm.Coin' does not belong
        fun wrongAlias(x: Local): void { match x { Token(_) => {}, _ => {} } } // error: 'Token' does not belong
        import Pkg.Hidden.Leaf as leaf // error: module 'Pkg.Hidden.Leaf' is not publicly exported

        fun clash(): void {}
        fun implicit(v: Path): void {} // error: 'Path' is not imported
        fun wrongPath(v: files.Map<str, str>): void {} // error: 'files.Map' is not imported
        fun oldName(v: Mixed.Flags): void {} // error: 'Mixed.Flags' is not imported
        fun privateCall(): i32 { api.secret() } // error: 'Pkg.Api.secret' is private or not exported
        trait Child(api.Private) {} // error: 'api.Private' is not imported
        type Impl: api.Private = Impl(pub x: i32) // error: 'api.Private' is not imported
        type Derived(api.Base) = Derived(pub x: i32) // error: 'api.Base' is not imported
        fun bound<T: api.Private>(v: T): T { v } // error: 'api.Private' is not imported
        trait Leaked { fun item(): api.Base } // error: 'api.Base' is not imported
        fun privateType(v: m.White): void {} // error: 'm.White' is not imported
        fun privateAlias(v: W): void {} // error: 'W' is not imported
        fun main(): void {
            val a = m.Coin(1, 2) // error: 'Coin' expects 1 argument
            val b = Token(1, 2) // error: 'Token' expects 1 argument
            val c = m.White(1) // error: 'White' expects 0 argument
            val d = W(1) // error: 'W' expects 0 argument
            val e = m.Number(1) // error: 'Mixed.Number' is private or not exported
            val f = Num(1) // error: undefined function 'Num'
            val g = m.Build(1) // error: ambiguous constructor 'Build'
            val h = B(1) // error: ambiguous constructor 'B'
            val i = api.Rec(1, 2) // error: has private fields
            val j = R(1, 2) // error: has private fields
            val k = api.make().secret // error: field 'Pkg.Api.Rec.secret' is private
            match api.make() { (x, _) => {} } // error: field 'Pkg.Api.Rec.secret' is private
            match m.Coin(1) { m.Coin(x, y) => {} } // error: has only 1 field
        }
    """,
}


def check_imports(command, std):
    expected = {}
    with tempfile.TemporaryDirectory(prefix="frond-imports-") as tmp:
        work = Path(tmp)
        for name, text in SOURCES.items():
            source = dedent(text).strip() + "\n"
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf8")
            for line, row in enumerate(source.splitlines(), 1):
                marker = re.search(r"// (error|warning): (.+)$", row)
                if marker:
                    expected[name, line] = marker.groups()

        result = subprocess.run(
            [*command, "checkmany", "--std", Path(std).resolve(strict=True),
             "Bad.frond", "Retry.frond", "Good.frond"],
            cwd=work, env={**os.environ, "FRONDC_NO_AST_CACHE": "1"},
            capture_output=True, text=True, encoding="utf8", timeout=300,
        )

    reports = result.stdout.split(SEPARATOR)[1:]
    if (result.returncode != 1 or len(reports) != 3
            or not reports[0].startswith("Bad.frond\n") or "! errors 0" in reports[0]
            or not reports[1].startswith("Retry.frond\n") or "! errors 0" in reports[1]
            or not reports[2].startswith("Good.frond\n") or "! errors 0\n" not in reports[2]
            or "! warnings 2\n" not in reports[2] or "! fatal" in result.stdout):
        raise RuntimeError(f"unexpected checkmany result ({result.returncode})\n"
                           f"{result.stderr[:1600]}\n{result.stdout[-800:]}")

    for row in result.stderr.splitlines():
        diag = re.fullmatch(r"(.+\.frond):(\d+):\d+: (.+)", row)
        if not diag:
            raise RuntimeError(f"unexpected compiler output: {row}")
        path, line, message = diag.groups()
        key = (Path(path).name, int(line))
        kind = "warning" if message.startswith("warning: ") else "error"
        want = expected.pop(key, None)
        if not want or want[0] != kind or want[1] not in message:
            raise RuntimeError(f"unexpected diagnostic: {row}\nexpected: {want}")
    if expected:
        raise RuntimeError(f"missing import diagnostics: {expected}")
    print("Native import aliases, conflicts and visibility passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--std", type=Path, default=STD)
    args = parser.parse_args()
    check_imports([args.compiler.resolve(strict=True)], args.std)
