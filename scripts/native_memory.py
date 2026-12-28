"""Native memory regressions. Generated programs and caches stay in a temporary directory."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import ctypes
import os
from pathlib import Path
import re
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures"
RUNTIME = ROOT / "Frond"
LXR = Path("frondc/src/memory/target/lxr/Lxr.frond")
RUNTIME_ABI = ROOT / "Frond/frondc/src/runtime/abi"
ADDRESS = Path("frondc/src/runtime/abi/target/Core/Raw.frond")
SRC = ROOT / "Frond/frondc/src"
STD = ROOT / "Frond/std"
EXE = "Main.exe" if os.name == "nt" else "Main"
PROCESS_TIMEOUT = 300
ENV = dict(os.environ, FRONDC_NO_AST_CACHE="1", FRONDC_NATIVE_OPT="2", FRONDC_RUNTIME="",
           FROND_NATIVE_DUMP_IR="0", FRONDC_GC="",
           FRONDC_TOOLCHAIN=str(Path(os.getenv("FRONDC_TOOLCHAIN", ROOT / ".toolchain")).resolve()))
CASES = ("82_result_escape", "83_gc_graph", "84_gc_library")
CONFIGS = [("", 0), ("", 1), ("", 2), ("stress", 2), ("compact", 2), ("off", 2),
           ("sync", 2), ("trace", 2)]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def peak_bytes(proc):
    if os.name == "nt":
        # PROCESS_MEMORY_COUNTERS starts with two DWORDs and eight SIZE_Ts.
        counters = (ctypes.c_size_t * 10)()
        handle = ctypes.c_void_p(int(proc._handle))
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters),
                                                   ctypes.sizeof(counters)):
            return counters[1]
    else:
        try:
            for line in Path(f"/proc/{proc.pid}/status").read_text().splitlines():
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) * 1024
        except OSError:
            pass
    return 0


def run(work, cmd, env=ENV, measure=False, expected=0, timeout=PROCESS_TIMEOUT):
    work.mkdir(parents=True, exist_ok=True)
    peak = 0
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        start = time.perf_counter()
        with subprocess.Popen(cmd, cwd=work, stdout=output, stderr=errors, env=env) as proc:
            try:
                if measure:
                    while proc.poll() is None:
                        peak = max(peak, peak_bytes(proc))
                        if time.perf_counter() - start > timeout:
                            raise subprocess.TimeoutExpired(cmd, timeout)
                        time.sleep(.002)
                proc.wait(timeout=timeout)
            except BaseException:
                proc.kill()
                raise
        elapsed = time.perf_counter() - start
        output.seek(0)
        errors.seek(0)
        out, err = output.read(), errors.read()
    require(proc.returncode == expected,
            f"{cmd} exited {proc.returncode}, expected {expected}\n{out[-500:]!r}\n{err[:1000]!r}")
    return out, err, peak / 2**20, elapsed


def compile_entry(work, compiler, source, expected=0, check_output=None,
                  program_timeout=PROCESS_TIMEOUT, **options):
    work.mkdir(parents=True)
    cmd = [compiler, "native", "--std", STD, source]
    out, ir, *_ = run(work, cmd, {**ENV, **options})
    require(b"native: linked" in out, (source, out[-500:], ir[:1000]))
    program = work / source.with_suffix(Path(EXE).suffix).name
    for artifact in (program, work / source.with_suffix(".o").name):
        require(artifact.stat().st_size > 0, artifact)
    output, errors, *_ = run(work, [program], expected=expected, timeout=program_timeout)
    if check_output:
        check_output(output, errors)
    return ir


def functional_suite(work, compiler, name, count):
    # A void main can exit successfully before reaching the final check.
    def check_suite(output, errors):
        require(output.count(b"PASS: ") == count and b"FAIL: " not in output
                and output.rstrip().endswith(b"RESULT: ALL PASSED") and not errors, (name, output, errors))

    fixture = ROOT / "tests/functional" / name / "src/Main.frond"
    for mode in ("", "stress"):
        dest = work / (mode or "default")
        compile_entry(dest, compiler, fixture, check_output=check_suite, FRONDC_GC=mode)
        if name == "defer_async":
            require(not list(dest.glob("defer_*.txt")), "deferred file cleanup did not finish")


def local_functions(work, compiler):
    for name, count in (("edge_defer", 32), ("edge_defer_capture", 6), ("closures", 32),
                        ("edge_closures", 67), ("inline_capture", 11), ("edge_async", 32)):
        functional_suite(work / name, compiler, name, count)
    source = FIXTURES / "native_slice4/cases/37_local_functions.frond"
    ir = compile_entry(work / "direct", compiler, source, FROND_NATIVE_DUMP_IR="1")
    require(b"@__frond_task_" not in ir,
            "a synchronous local function pulled in the scheduler")
    require(re.search(rb"call i32 @local\.\d+\.product\(", ir), "missing direct recursive call")
    source = FIXTURES / "native_slice4/cases/38_local_captures.frond"
    ir = compile_entry(work / "cells", compiler, source, FROND_NATIVE_DUMP_IR="1", FRONDC_GC="stress")
    require(b"call void @__frond_gc_write(ptr %var.cell" in ir and b"%i = alloca i32" in ir,
            "expected a write barrier for the captured reference and a stack slot for the loop counter")
    print("local functions, lexical captures, defer and closure calls passed", flush=True)


def defer_async(work, compiler):
    functional_suite(work, compiler, "defer_async", 7)

    def check_early_exit(output, errors):
        require(output.splitlines() == [b"before", b"cleanup"] and not errors, (output, errors))

    for name, signature, call in (
        ("sync", "fun main(): void", "fail()?"),
        ("async", "async fun main(): Async<void>", "fail().await()?"),
    ):
        entry = work / f"{name}.frond"
        result = "Throw<void, str>"
        if name == "async":
            result = f"Async<{result}>"
        entry.write_text(f'''import std.io.Console.{{println}}
{"async " if name == "async" else ""}fun fail(): {result} {{ throw "stop" }}
{signature} {{
    defer println("cleanup")
    println("before")
    {call}
    defer println("unreached")
    println("after")
}}
''', encoding="utf8")
        compile_entry(work / name, compiler, entry, check_output=check_early_exit, FRONDC_GC="stress")

    for name, signature, result, diagnostic in (
        ("plain", "i32", "n", b"'?' requires a Throw or void return type"),
        ("mismatch", "Throw<i32, i32>", "Ok(n)", b"'?' error type does not match the enclosing Throw return type"),
    ):
        dest = work / name
        dest.mkdir()
        entry = dest / "Main.frond"
        entry.write_text(f'''fun fail(): Throw<i32, str> {{ throw "stop" }}
fun invalid(): {signature} {{ val n = fail()? {result} }}
fun main(): void {{ val _ = invalid() }}
''', encoding="utf8")
        out, err, *_ = run(dest, [compiler, "native", "--std", STD, entry], expected=1)
        require(diagnostic in err and b"native: linked" not in out and not (dest / "Main.o").exists(),
                (name, out[-500:], err[:1000]))
    print("defer_async: 7 checks, sync/async void main exits and invalid propagation passed", flush=True)


def regressions(work, compiler):
    for mode, opt in CONFIGS:
        for name in CASES:
            source = FIXTURES / "native_slice6e/cases" / name / "src/Main.frond"
            ir = compile_entry(work / f"{mode}-O{opt}" / name, compiler, source,
                               FRONDC_NATIVE_OPT=str(opt), FRONDC_GC=mode, FROND_NATIVE_DUMP_IR="1")
            if mode == "off":
                require(b"@__frond_gc_" not in ir, name)
                continue
            flags = {"": 0, "stress": 1, "compact": 2, "sync": 8, "trace": 4}[mode]
            require(f"@.gc.mode = private constant i64 {flags}".encode() in ir, name)
            require(b"call void @__frond_gc_poll" in ir and b"gc.frame" in ir, name)
            require(b"@frond.rt.collect" in ir and b"load atomic i64" in ir
                    and b"store atomic i64" in ir and b"cmpxchg" in ir, name)
            require(b"@frond.rt.rt_frond_mem_alloc" not in ir and b"frond.rt.region_refill" not in ir, name)
            if name == "82_result_escape":
                for symbol in (b"some.tmp", b"ok.tmp", b"adt.tmp", b"result.dst"):
                    require(symbol in ir, (name, symbol))
            if name == "83_gc_graph":
                require(b"call void @__frond_gc_write" in ir, name)
                require(b"!invariant.load" not in ir, "managed length can move past heap shutdown")
            if name == "84_gc_library":
                require(b"@__frond_gc_symbol" in ir and b"closed_by_arg" in ir, name)
        print(f"O{opt} {mode or 'default'}: {len(CASES)} programs and IR checks passed", flush=True)
    # Selective imports can call Thread.spawn with a named function and never
    # create a lambda. They must still select the managed native thread runtime.
    thread_source = work / "thread-selective.frond"
    thread_source.write_text("""import std.os.Thread.{spawn as launch}
fun work(): i32 { 7 }
fun main(): i32 {
    val result = match launch(work) {
        Ok(handle) => match handle.join() { Ok(value) => value, Err(_) => -1 },
        Err(_) => -2,
    }
    if result == 7 { 0 } else { 1 }
}
""", encoding="utf8")
    compile_entry(work / "thread-selective", compiler, thread_source, FRONDC_GC="off")
    print("selective Thread.spawn with a named task passed", flush=True)
    task_join(work / "task-join", compiler)
    socket_tasks(work / "socket-tasks", compiler)
    embed_contract(work / "embed", compiler)
    # The last length is part of the exit value. Inlining heap shutdown
    # used to let the optimizer move this read after the last block free.
    matrix = FIXTURES / "native_slice2/cases/15_matrix.frond"
    for opt in (1, 2):
        compile_entry(work / f"shutdown-O{opt}", compiler, matrix, 96,
                      FRONDC_NATIVE_OPT=str(opt), FRONDC_GC="stress")
    # A stale SSA root per assignment retains all twelve 4 MiB buffers.
    # Allow headroom for process startup and the final live alias.
    dest = work / "overwrite"
    compile_entry(dest, compiler, FIXTURES / "native_memory/overwrite/src/Main.frond",
                  FRONDC_GC="stress")
    _, _, peak, _ = run(dest, [dest / EXE], measure=True)
    if peak:
        require(peak < 40, f"overwritten buffers retained, peak {peak:.2f} MiB")
        print(f"overwrite: {peak:.2f} MiB", flush=True)


def task_join(work, compiler):
    fixtures = (
        (FIXTURES / "native_memory/task_join/src/Main.frond", None, "task-join"),
        (ROOT / "tests/functional/async_shared_waiters/src/Main.frond", 5, "async-shared-waiters"),
        (ROOT / "tests/functional/async_join_cancellation/src/Main.frond", 4, "async-join-cancellation"),
        (ROOT / "tests/functional/async_join_last_handle/src/Main.frond", 2, "async-join-last-handle"),
    )
    for source, count, label in fixtures:
        for mode in ("", "stress", "compact", "sync"):
            dest = work / label / (mode or "default")
            if count is None:
                compile_entry(dest, compiler, source, FRONDC_GC=mode)
            else:
                def check_suite(output, errors, expected=count):
                    require(output.count(b"PASS: ") == expected
                            and b"FAIL: " not in output
                            and output.rstrip().endswith(b"RESULT: ALL PASSED")
                            and not errors, (label, mode, output, errors))

                compile_entry(dest, compiler, source, check_output=check_suite, FRONDC_GC=mode)
            for _ in range(4):
                output, errors, *_ = run(dest, [dest / EXE])
                if count is not None:
                    check_suite(output, errors)
    print("thread join, shared Async waiters, join cancellation and last-handle detach passed in four GC modes",
          flush=True)


def socket_tasks(work, compiler):
    source = FIXTURES / "native_memory/socket_tasks/src/Main.frond"
    for mode in ("", "stress", "compact", "off", "sync"):
        dest = work / (mode or "default")
        compile_entry(dest, compiler, source, FRONDC_GC=mode)
    print("TCP/UDP readiness, timeout, cancellation and close wakeups passed", flush=True)


def embed_contract(work, compiler):
    work.mkdir(parents=True)
    for name, expr, message in (
        ("dynamic", 'val p = "file"\n    val lib = Lib.embed(p)', b"string-literal path"),
        ("missing", 'val lib = Lib.embed("missing.bin")', b"Lib.embed cannot read"),
    ):
        entry = work / (name + ".frond")
        entry.write_text("fun main(): void {\n    " + expr + "\n}\n", encoding="utf8")
        out, err, *_ = run(work, [compiler, "native", "--std", STD, entry], ENV, expected=1)
        require(message in err and not entry.with_suffix(".o").exists(), (name, out, err))
    entry = work / "Main.frond"
    (work / "sub").mkdir()
    (work / "sub/pack.frond").write_text("pub pack Resource\n", encoding="utf8")
    (work / "sub/Resource.frond").write_text(
        'import std.ffi.FfiError\npub fun read(): Throw<Lib, FfiError> { Lib.embed("invalid.bin") }\n', encoding="utf8")
    entry.write_text('''import sub.Resource
import std.ffi.FfiError.{FfiErrorKind}
fun main(): i32 {
    match Resource.read() {
        Ok(lib) => { lib.close(); 1 },
        Error(e) => if e.kind == FfiErrorKind.OpenFailed { 0 } else { 2 },
    }
}
''', encoding="utf8")
    asset = work / "sub/invalid.bin"
    asset.write_bytes(b"bad\x00library\xff")
    dest = work / "run"
    dest.mkdir()
    out, err, *_ = run(dest, [compiler, "native", "--std", STD, entry], ENV)
    require(b"native: linked" in out and asset.read_bytes() in (dest / EXE).read_bytes(), (out, err))
    asset.unlink()
    run(dest, [dest / EXE], dict(ENV, TMP=str(dest), TEMP=str(dest)))
    require(not list(dest.glob("frond-*.dll")), "temporary DLL left after failed load")
    print("Lib.embed literal, missing file, binary capture and load failure passed", flush=True)


def super_diagnostics(work, compiler):
    for name, argument, diagnostic in (
        ("arity", "", b"super.score expects 1 arguments, got 0"),
        ("type", '"bad"', b"cannot pass 'str' where 'i32' is expected"),
    ):
        dest = work / name
        dest.mkdir(parents=True)
        entry = dest / "Main.frond"
        entry.write_text(f'''trait Base {{ fun score(n: i32): i32 {{ n }} }}
trait Child(Base) {{ fun score(n: i32): i32 {{ super.score({argument}) }} }}
type Item: Child = Item(value: i32)
fun main(): i32 {{ Item(2).score(0) }}
''', encoding="utf8")
        out, err, *_ = run(dest, [compiler, "native", "--std", STD, entry], expected=1)
        require(diagnostic in err and b"sema failed" in err and not (dest / "Main.o").exists(),
                (name, out[-500:], err[:1000]))


def generic_argument_diagnostics(work, compiler):
    for name, arguments, diagnostic in (
        ("variable_first", "n, 5", b"ambiguous inference"),
        ("variable_second", "5, n", b"cannot pass a nullable value"),
        ("different_types", '5, "text"', b"cannot pass 'str' where 'i32' is expected"),
    ):
        dest = work / name
        dest.mkdir(parents=True)
        entry = dest / "Main.frond"
        entry.write_text(f'''import std.io.Console.{{println}}
fun pick<T>(a: T, b: T): T {{ a }}
fun main(): void {{
    val n: i32? = null
    val x = pick({arguments})
    println(x)
}}
''', encoding="utf8")
        out, err, *_ = run(dest, [compiler, "native", "--std", STD, entry], expected=1)
        require(diagnostic in err and b"sema failed" in err and not (dest / "Main.o").exists(),
                (name, out[-500:], err[:1000]))


def codec_vectors(work, compiler, host):
    # Compare with an independent encoder. A round trip can hide paired bugs.
    (work / "src").mkdir(parents=True)
    (work / "Root.toml").write_text('[package]\nname = "codec_vectors"\n', encoding="utf8")
    source = work / "src/Main.frond"
    source.write_text("""import std.io.Console.{println}
import std.encoding.{Base64, Hex}
import std.time.SystemTime.{now, UNIX_EPOCH}
fun main(): void {
    var data: u8[] = [0, ..256]
    var i: usize = 0
    while i < data.len() {
        data[i] = i as u8
        i = i + 1
    }
    var n: usize = 0
    while n <= data.len() {
        val view = data[0..n]
        val h = Hex.encode(view)
        val b = Base64.encode(view)
        println("{h}|{b}")
        n = n + 1
    }
    val ns = now().duration_since(UNIX_EPOCH).as_nanos()
    println("{ns}")
}
""", encoding="utf8")
    out, err, *_ = run(work, [compiler, "native", "--std", STD, source])
    require(b"native: linked" in out, (out, err))
    commands = [[work / EXE]]
    if host:
        commands.append([host, "run"])
    for cmd in commands:
        start = time.time_ns()
        out, err, *_ = run(work, cmd)
        end = time.time_ns()
        rows = out.splitlines()
        require(len(rows) == 258 and not err, (cmd, len(rows), err))
        for n in range(257):
            data = bytes(range(n))
            require(rows[n] == data.hex().encode() + b"|" + base64.b64encode(data), (cmd, n, rows[n]))
        # GetSystemTimeAsFileTime can lag the high-resolution clock by a tick.
        slack = 20_000_000 if os.name == "nt" else 0
        require(start - slack <= int(rows[-1]) <= end + slack, (cmd, start, rows[-1], end))
    print("514 codec vectors and wall clock passed", flush=True)


def host_loop_receivers(work, host):
    # Reuse the native regression with the graph interpreter. A dead store
    # still exits successfully in some host versions, so check the values too.
    entry = FIXTURES / "native_slice6e/cases/95_loop_receiver/src/Main.frond"
    (work / "src").mkdir(parents=True)
    shutil.copyfile(entry, work / "src/Main.frond")
    (work / "Root.toml").write_text('[package]\nname = "loop_receiver"\n', encoding="utf8")
    for opt in range(4):
        out, err, *_ = run(work, [host, "run", "-O", str(opt)])
        require(out.strip() == b"0 1 2 3 4 4" and not err, (opt, out, err))
    print("host loop array and record stores passed at O0 through O3", flush=True)


def fixture_timeout(source, mode, opt):
    # Each safepoint traces the entire live map in stress mode. This fixture
    # reuses a cleared 4,096-entry table for 20,000 insert/get/remove cycles.
    # Give only its execution extra time. Compilation retains the usual guard.
    if mode == "stress" and opt == 2 and source.parent.parent.name == "74_map_slots":
        return {"darwin": 3600, "win32": 900}.get(sys.platform, PROCESS_TIMEOUT)
    # macOS Intel has exceeded the default execution guard on this 12,291-row
    # record-page stress case. Keep the full fixture and grant its execution
    # the same longer macOS allowance as the adjacent map stress case.
    if mode == "stress" and opt == 2 and source.parent.parent.name == "69_record_pages":
        return {"darwin": 3600}.get(sys.platform, PROCESS_TIMEOUT)
    return PROCESS_TIMEOUT


def full_suite(work, compiler):
    super_diagnostics(work / "super_diagnostics", compiler)
    generic_argument_diagnostics(work / "generic_argument_diagnostics", compiler)
    for name, count in (("list_family", 25), ("inheritance", 19), ("type_shadow", 15),
                        ("records", 43), ("super_delegate", 16), ("traits", 25),
                        ("trait_shadow", 6), ("type_alias", 4), ("patterns", 69),
                        ("hash", 59), ("edge_generics", 39), ("mixed_types", 18), ("ref_write", 30),
                        ("encoding_codecs", 30), ("rand_module", 15), ("time", 33), ("edge_os_proc", 21)):
        functional_suite(work / name, compiler, name, count)
    print("language, codecs, random, clocks and process suites passed", flush=True)
    sources = []
    for source in sorted(FIXTURES.glob("native_slice*/cases/**/*.frond")):
        expected = re.search(rb"// EXPECT-EXIT (\d+)", source.read_bytes())
        if expected and source.parent.parent.name not in CASES:
            sources.append((source, int(expected[1])))
    require(sources, "missing native fixtures")
    for mode, opt in CONFIGS:
        def execute(entry):
            source, expected = entry
            dest = work / f"{mode}-O{opt}" / source.relative_to(FIXTURES).with_suffix("")
            timeout = fixture_timeout(source, mode, opt)
            started = time.perf_counter()
            compile_entry(dest, compiler, source, expected, program_timeout=timeout,
                          FRONDC_NATIVE_OPT=str(opt), FRONDC_GC=mode)
            if timeout != PROCESS_TIMEOUT:
                print(f"{source.parent.parent.name} O{opt} {mode} passed in "
                      f"{time.perf_counter() - started:.1f} s", flush=True)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(execute, sources))
        print(f"O{opt} {mode or 'default'}: {len(sources)} additional programs passed", flush=True)


def compare_reports(command, paths, before, after, baseline_std):
    if command.endswith("many"):
        require(after[0].count(b"@@FRONDC_SPLIT_9Q7Z@@ ") == len(paths), f"incomplete {command} for {paths}")
    if (baseline_std / "builtin/error/Error.frond").is_file():
        from stdlib_migration import compare
        compare(command, paths, before, after)
    else:
        require(before == after, f"{command} changed for {paths}")


def diagnostics(work, compiler, baseline, baseline_std):
    for group, paths in [("self", [SRC / "Main.frond"]),
                         ("functional", sorted((ROOT / "tests/functional").rglob("Main.frond"))),
                         ("negative", sorted((ROOT / "tests/negative").rglob("*.frond")))]:
        require(paths, f"missing {group} fixtures")
        for command in ("loadmany", "checkmany"):
            for index in range(0, len(paths), 8):
                batch_paths = paths[index:index + 8]
                args = [command, "--std", STD, *batch_paths]
                old_args = [command, "--std", baseline_std, *batch_paths]
                before = run(work, [baseline, *old_args])[:2]
                after = run(work, [compiler, *args])[:2]
                compare_reports(command, batch_paths, before, after, baseline_std)
        print(f"{group}: {len(paths)} loadmany and checkmany reports verified", flush=True)


def raw_contracts(dest, compiler, opt=2, std_root=None):
    # Direct ABI assertions must live in a standard library module. Extend
    # a detached copy so the compiler sees the same visibility rules as usual.
    std = dest / "std"
    shutil.copytree(STD if std_root is None else std_root, std)
    with (std / "os/Info.frond").open("a", encoding="utf8") as info:
        info.write("\n" + (FIXTURES / "native_memory/RawContracts.frond").read_text(encoding="utf8"))
    entry = dest / "Main.frond"
    entry.write_text("import std.os.Info\nfun main(): i32 { Info.check_bindings() }\n", encoding="utf8")
    out, err, *_ = run(dest, [compiler, "native", f"-O{opt}", "--std", std, entry])
    require(b"native: linked" in out, (out[-500:], err[:1000]))
    result = run(dest, [dest / EXE, "", "Aé中🎯"])
    require(result[:2] == (b"raw\n", b""), f"O{opt} raw contracts failed")


def stdlib_boundary(work, compiler, host=None):
    if host:
        # Bare global names in two dependencies must resolve to separate
        # slots, including after serialization of the optimized graph.
        project = work / "module_globals"
        shutil.copytree(FIXTURES / "native_slice6e/cases/92_module_globals", project)
        (project / "Root.toml").write_text(
            '[package]\nname = "globals"\nentry = "src/Main.frond"\n', encoding="utf8")
        artifact = project / "globals.fndo"
        run(project, [host, "build", "-O", "2", "-o", artifact])
        out, err, *_ = run(project, [host, "run", artifact])
        require(out == b"isolated\n" and not err, ("module globals", out, err))

    # Exercise prelude names, explicit members and namespace imports.
    # A user definition must never bind to a same-named Raw hook.
    def program(error="Error", layout="Layout", output="println"):
        return f"""import std.core.sort.Sort.{{sort, is_sorted}}
fun __stdout_write_raw(s: str): i32 {{ 42 }}
fun message(e: {error}): str {{ e.message }}
fun main(): i32 {{
    val a: i32[] = [4, 1, 3, 2, 1]
    a.sort()
    if !a.is_sorted() || a[0] != 1 || a[1] != 1 || a[2] != 2 || a[3] != 3 || a[4] != 4 {{ return 1 }}
    if {layout}.aligned_size(17u64, 16u64) != 32u64 {{ return 2 }}
    if __stdout_write_raw("wrong") != 42 {{ return 3 }}
    val it = [7].iter()
    if it.next() != 7 {{ return 4 }}
    {output}(message({error}("ok")))
    0
}}
"""
    imports = """import std.io.Console.{println}
import std.core.mem.Layout
"""
    explicit = imports + """import std.core.error.Error.{Error as AppError}
import std.core.iter.Iterator.{Iterator}
"""
    packages = "import std.core\nimport std.io\n"
    for name, source in (
        ("prelude", imports + program()),
        ("explicit", explicit + program(error="AppError")),
        ("packages", packages + program(layout="core.mem.Layout", output="io.Console.println")),
    ):
        dest = work / name
        dest.mkdir(parents=True)
        entry = dest / "Main.frond"
        entry.write_text(source, encoding="utf8")
        out, err, *_ = run(dest, [compiler, "check", "--std", STD, entry])
        require(b"! errors 0" in out and not err, (name, err))
        out, err, *_ = run(dest, [compiler, "native", "--std", STD, entry])
        require(b"native: linked" in out, (name, out[-500:], err[:1000]))
        require(run(dest, [dest / EXE])[:2] == (b"ok\n", b""), name)
        if host:
            (dest / "Root.toml").write_text('[package]\nname = "probe"\nentry = "Main.frond"\n',
                                            encoding="utf8")
            out, err, *_ = run(dest, [host, "debug", entry.name])
            require(out == b"ok\n" and b"Result: 0" in err, (name, out, err[-500:]))

    raw_contracts(work / "raw", compiler)

    def reject(name, text, diagnostic, relative="Main.frond", extra=None, host_diagnostic=None):
        dest = work / name
        for file, contents in {relative: text, **(extra or {})}.items():
            path = dest / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding="utf8")
        for task in ("check", "native"):
            expected = 1
            out, err, *_ = run(dest, [compiler, task, "--std", STD, relative], expected=expected)
            require(diagnostic in err and b"! errors 0" not in out and b"native: linked" not in out
                    and not list(dest.glob("*.o")), (name, task, out[-500:], err[:1000]))
        if host:
            out, err, *_ = run(dest, [host, "debug", "--stage", "check", relative], expected=1)
            require((host_diagnostic or diagnostic) in err, (name, out[-500:], err[:1000]))

    main = "fun main(): i32 { 0 }\n"
    for module in ("runtime.abi.target.Core.Raw", "runtime.abi.host.Platform.Raw", "std.runtime.abi.io.Raw", "std.prelude",
                   "memory.target.lxr.Work", "std.core.mem.internal", "std.core.mem.INTERNAL.Arena",
                   "std.os.internal.process.Process", "std.fake.Missing"):
        reject(module, f"import {module}\n" + main, b"module not found",
               extra={module.replace(".", "/") + ".frond": "pub fun fake(): i32 { 0 }"})
    reject("unimported-console", 'fun main(): void { println("unavailable") }\n', b"println")
    reject("unimported-sort", "fun main(): void { val values: i32[] = [2, 1]; values.sort() }\n", b"sort")
    reject("indirect", "import Helper\n" + main, b"std/core/mem/internal/Bitmap.frond",
           extra={"Helper.frond": "import std.core.mem.internal.Bitmap\npub fun dummy(): i32 { 0 }"})
    reject("raw-call", 'fun main(): i32 { __stdout_write_raw("leak") }', b"'__stdout_write_raw' is @internal")
    private_helper = b"'std.io.Dir.__dir_create' is private or not exported"
    reject("helper", "import std.io.Dir.{__dir_create}\n" + main, private_helper)
    reject("alias", "import std.io.Dir.{__dir_create as bad}\n" + main, private_helper)
    reject("value", "import std.io.Dir\nfun main(): i32 { val f = Dir.__dir_create 0 }",
           b"'__dir_create' is @internal", host_diagnostic=private_helper)
    reject("fake-internal", "@internal\n" + main, b"reserved for compiler-owned ABI",
           "runtime/abi/host/Platform/Raw.frond", host_diagnostic=b"reserved for compiler-owned ABI")
    reject("fake-extern", '@extern("C")\nfun nope(): i32\n' + main,
           b"only allowed in compiler-owned ABI", "runtime/abi/host/Platform/Raw.frond",
           host_diagnostic=b"only allowed in compiler-owned ABI")
    print("prelude, explicit imports, raw contracts, shadowing and private modules passed", flush=True)


def batch(work, compiler):
    good = FIXTURES / "native_slice6e/cases/84_gc_library/src/Main.frond"
    work.mkdir()
    bad = work / "Bad.frond"
    bad.write_text("fun main(: i32 {", encoding="utf8")
    cmd = [compiler, "checkmany", "--std", STD, good, bad, good]
    out, err, *_ = run(work, cmd, expected=1)
    parts = out.split(b"@@FRONDC_SPLIT_9Q7Z@@ ")
    require(len(parts) == 4 and parts[1] == parts[3] and b"! errors 0" in parts[1]
            and b"parsefail" in parts[2], (out[-1000:], err))
    out, err, *_ = run(work, [compiler, "native", "--run", "--std", STD, good, bad, good], expected=1)
    require(out.count(b"native: linked") == 2 and out.count(b"-> exit 0") == 2
            and err.count(b"parsefail") == 1, (out, err))
    # The parser fingerprint is relative to frondc's working directory.
    for file in ("Lex", "Ast", "Parse", "parser/Literal", "parser/Operator", "AstCodec"):
        relative = Path(f"syntax/{file}.frond")
        dest = work / "src" / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SRC / relative, dest)
    cache_env = dict(ENV, FRONDC_NO_AST_CACHE="")
    cold = run(work, cmd, cache_env, expected=1)[:2]
    files = list((work / ".astcache").glob("*.astbin"))
    require(files, "empty AST disk cache")
    for file in files:
        os.utime(file, (1000000000, 1000000000))
    warm = run(work, cmd, cache_env, expected=1)[:2]
    require(cold == warm and cold[0].split(b"@@FRONDC_SPLIT_9Q7Z@@ ") == parts,
            "cold/warm/uncached reports differ")
    require(all(file.stat().st_mtime == 1000000000 for file in files), "cache was rewritten")
    hidden = work / "Private.frond"
    hidden.write_text("import runtime.abi.host.Platform.Raw\nfun main(): i32 { 0 }\n", encoding="utf8")
    mixed = [compiler, "checkmany", "--std", STD, good, hidden, good]
    out, err, *_ = run(work, mixed, cache_env, expected=1)
    chunks = out.split(b"@@FRONDC_SPLIT_9Q7Z@@ ")
    require(len(chunks) == 4 and chunks[1] == chunks[3] == parts[1] and b"! errors 1" in chunks[2]
            and b"runtime/abi/host/Platform/Raw.frond" in err, (out[-500:], err[:1000]))
    print(f"batch and retry passed, {len(files)} disk cache hits")


def process_and_bundle(work, compiler):
    # A release binary and a detached std tree must be sufficient, including
    # process + managed heap in the same module. There is no runtime sibling.
    std = work / "detached std"
    shutil.copytree(STD, std)
    cwd = work / "child directory"
    cwd.mkdir()
    source = FIXTURES / "native_memory/process/src/Main.frond"
    clean = dict(ENV, FRONDC_RUNTIME="", FROND_INHERIT="yes")
    out, err, *_ = run(work, [compiler, "native", "--std", std, source], clean)
    require(b"native: linked" in out, (out, err[:1000]))
    child = r"""import os,sys
if sys.argv[1] == 'plain':
    sys.exit(0)
if sys.argv[1] == 'inherit':
    assert os.environ['FROND_INHERIT'] == 'yes'
    sys.stdout.write('inherited')
    sys.exit(0)
assert sys.argv[1:] == ['', 'a b', 'trailing\\', 'two\\\\', 'one"quote', 'a\\"b', '\u6c49\u5b57'], sys.argv
assert os.path.basename(os.getcwd()) == 'child directory'
assert os.environ['FROND_TEST'] == 'frond' and 'FROND_INHERIT' not in os.environ
sys.stdout.write('OK ' + 'x' * 131072)
sys.stdout.flush()
sys.stderr.write(' END')
sys.exit(17)"""
    run(work, [work / EXE, sys.executable, child, cwd], clean)
    print("bundled Frond runtime and process ABI passed", flush=True)


def copy_target(sources):
    shutil.copytree(STD, sources / "std")
    # FRONDC_RUNTIME is a Frond checkout root. Runtime ABI declarations are
    # available from the compiler's embedded table first, with this source tree
    # providing development overrides and target-contract mutation fixtures.
    (sources / "frondc/src").mkdir(parents=True, exist_ok=True)
    shutil.copytree(RUNTIME_ABI, sources / "frondc/src/runtime/abi")
    shutil.copytree(SRC / "memory/target", sources / "frondc/src/memory/target")


def install_contracts(sources):
    fixtures = FIXTURES / "native_memory"
    lxr = sources / LXR
    core = lxr.read_text(encoding="utf8")
    require(core.count("fun rt_frond_gc_shutdown()") == 1, "missing production shutdown")
    lxr.write_text(core.replace("fun rt_frond_gc_shutdown()", "fun shutdown_heap()")
                   + "\n" + (fixtures / "Contracts.frond").read_text(encoding="utf8"), encoding="utf8")
    with (sources / ADDRESS).open("a", encoding="utf8") as raw:
        raw.write("fun raw_os_putchar(byte: i32): i32 { 0 }\n")


def region_boundary(work, compiler):
    # A minimal compiler-shaped entry selects the same hooks as self-hosting.
    sources = work / "sources"
    copy_target(sources)
    regions = sources / "frondc/src/memory/target/Regions.frond"
    contract = (FIXTURES / "native_memory/ArenaContracts.frond").read_text(encoding="utf8")
    body = regions.read_text(encoding="utf8")
    hook = "fun rt_frond_mem_task_begin(): void {"
    require(body.count(hook) == 1, "missing task entry")
    regions.write_text(body.replace(hook, hook + "\n    arena_contract()") + "\n" + contract, encoding="utf8")
    for module, definition in (("module/Loader", "new_loader"), ("backend/Back", "lower_entry")):
        path = work / f"src/{module}.frond"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"pub fun {definition}(): void {{}}\n", encoding="utf8")
        path.with_name("pack.frond").write_text(f"pub pack {path.stem}\n", encoding="utf8")
    (work / "src/memory").mkdir()
    (work / "src/memory/pack.frond").write_text("pub pack Region\n", encoding="utf8")
    shutil.copyfile(SRC / "memory/Region.frond", work / "src/memory/Region.frond")
    entry = work / "src/Main.frond"
    entry.write_text("""import memory.Region
import module.Loader
import backend.Back
fun native_entry(): void {
    Region.task_begin()
    Region.tokens_begin()
    Region.tokens_ready()
    Region.tokens_end()
    Region.persistent_begin()
    Region.persistent_end()
    Region.task_end()
}
fun main(): i32 {
    native_entry()
    native_entry()
    0
}
""", encoding="utf8")
    ir = compile_entry(work / "out", compiler, entry, FRONDC_RUNTIME=sources.as_posix(), FROND_NATIVE_DUMP_IR="1")
    require(b"call void @frond.rt.arena_contract(" in ir and b"@__frond_gc_" not in ir,
            "region contracts were not selected")
    print("arena refill, reset, reuse and compiler region hooks passed", flush=True)


def runtime_boundary(work, compiler):
    source = FIXTURES / "native_memory/isolation/src/Main.frond"
    # Check the shipped copy, not just the explicit development override.
    builtin = compile_entry(work / "bundled", compiler, source, FROND_NATIVE_DUMP_IR="1")
    checkout = compile_entry(work / "checkout", compiler, source, FROND_NATIVE_DUMP_IR="1",
                             FRONDC_RUNTIME=RUNTIME.as_posix())
    require(builtin == checkout, "runtime bundle differs from checkout, rebuild frondc")
    sources = work / "runtime"
    copy_target(sources)
    lxr = sources / LXR
    entry = "fun rt_frond_gc_shutdown(): void {"
    original = lxr.read_text(encoding="utf8")
    require(original.count(entry) == 1, "missing production shutdown")
    # Private runtime functions cannot use the managed defer stack. Check
    # both a returning branch and a registration that reaches the merge.
    globals_ = """var runtime_sentinel: u64 = 0x2a
var runtime_enabled: bool = true
fun branch_cleanup(early: bool, record: bool): void {
    defer runtime_sentinel = runtime_sentinel + 1
    if early {
        defer runtime_sentinel = runtime_sentinel * 2
        return
    }
    if record { defer runtime_sentinel = runtime_sentinel + 10 }
}
"""
    check = """
    if runtime_sentinel != 42 || !runtime_enabled { raw_trap() }
    branch_cleanup(false, false)
    if runtime_sentinel != 43 { raw_trap() }
    branch_cleanup(false, true)
    if runtime_sentinel != 54 { raw_trap() }
    branch_cleanup(true, true)
    if runtime_sentinel != 109 { raw_trap() }
"""
    lxr.write_text(original.replace(entry, globals_ + entry + check), encoding="utf8")
    env = dict(FRONDC_RUNTIME=sources.as_posix(), FROND_NATIVE_DUMP_IR="1")
    dest = work / "good"
    compile_entry(work / "unoptimized", compiler, source, FRONDC_NATIVE_OPT="0", **env)
    ir = compile_entry(dest, compiler, source, **env)
    require([p.name for p in dest.glob("*.o")] == ["Main.o"], "unexpected additional object")
    require(ir.count(b"; ModuleID = ") == 1 and b"define i64 @frond_raw_load(" in ir
            and b"define private i64 @frond.rt.raw_load(" in ir
            and b"define private void @__frond_gc_poll(" in ir, "runtime symbol isolation failed")
    bodies = re.findall(rb"^define private [^\n]*@frond\.rt\.[^\n]*\{(.*?)^\}", ir, re.M | re.S)
    require(bodies and all(b"@__frond_gc_" not in body and b"gc.frame" not in body for body in bodies),
            "collector recursively instrumented")
    lxr.write_text(original, encoding="utf8")

    def reject(name, path, before, after, diagnostic):
        content = path.read_text(encoding="utf8")
        require(content.count(before) == 1, f"ambiguous runtime fixture: {name}")
        path.write_text(content.replace(before, after), encoding="utf8")
        target = work / name
        try:
            out, err, *_ = run(target, [compiler, "native", "--std", STD, source], {**ENV, **env}, expected=1)
            require(diagnostic.encode() in err and b"native: linked" not in out
                    and not (target / "Main.o").exists(), (name, out[-500:], err[:1000]))
        finally:
            path.write_text(content, encoding="utf8")

    reject("primitive", sources / ADDRESS, "fun raw_trap(): void {}", "fun raw_trap(): u64 { 0u64 }",
           "runtime signature mismatch for raw_trap")
    reject("missing", lxr, "fun rt_frond_gc_pop(", "fun renamed_entry(",
           "missing runtime definition for __frond_gc_pop")
    reject("abi", lxr, "fun rt_frond_gc_poll(mode: u64)", "fun rt_frond_gc_poll(mode: u64, unused: u64)",
           "invalid runtime ABI for rt_frond_gc_poll")
    reject("heap", lxr, entry, entry + "\n    val implicit = [1u64, 2u64]",
           "implicit heap allocation in the private runtime")
    reject("indirect-heap", sources / "std/core/mem/internal/Storage.frond",
           "fun zeroed(bytes: u64): u64 {", "fun zeroed(bytes: u64): u64 { val hidden = [0u64, 1u64]",
           "implicit heap allocation in the private runtime")
    reject("untrusted", lxr, entry, "fun raw_fake(): void {}\n" + entry,
           "misplaced target primitive")
    reject("global", lxr, entry, "var invalid_init: u64 = zeroed(8)\n" + entry,
           "runtime global 'invalid_init'")
    reject("implicit-call", lxr, entry, entry + "\n    channel(1)", "unbound target call channel")
    reject("generic", lxr, entry, entry + "\n    zeroed<u64>(8)", "generic target call")
    reject("reverse", sources / "std/core/mem/internal/Storage.frond", "fun zeroed(bytes: u64): u64 {",
           "import memory.target.lxr.Lxr.{worker}\nfun zeroed(bytes: u64): u64 {",
           "invalid target dependency memory/target/lxr/Lxr.frond")
    reject("core-os", sources / "std/core/mem/internal/Storage.frond", "fun zeroed(bytes: u64): u64 {",
           "import std.os.internal.thread.Platform.{thread_start}\nfun zeroed(bytes: u64): u64 {",
           "invalid target dependency std/os/internal/thread/Platform.frond")
    line = original[:original.index(entry)].count("\n") + 2
    reject("type", lxr, entry, entry + "\n    runtime_unknown_function()",
           f"memory/target/lxr/Lxr.frond:{line}:")
    print("single module, private runtime, allocator and ABI diagnostics passed", flush=True)


def runtime(work, compiler, rounds):
    fixtures = FIXTURES / "native_memory"
    for name in ("worker", "fallback"):
        dest = work / name
        sources = dest / "runtime"
        copy_target(sources)
        install_contracts(sources)
        if name == "fallback":
            platform = "Windows" if os.name == "nt" else "Posix"
            shutil.copyfile(fixtures / "Fallback.frond", sources / f"std/os/internal/thread/{platform}.frond")
        cmd = [compiler, "native", "--std", STD, fixtures / "probe/src/Main.frond"]
        out, err, *_ = run(dest, cmd, dict(ENV, FRONDC_RUNTIME=sources.as_posix()))
        require(b"native: linked" in out, (out, err[:1000]))
        for _ in range(rounds):
            out, _, peak, _ = run(dest, [dest / EXE], measure=True)
            workers, epochs, traces, elapsed, alloc_ns, free_ns, *samples = map(int, out.split())
            require((workers > 0) == (name == "worker"), (name, workers))
            require(alloc_ns > 0 and free_ns > 0, "missing chain timings")
            samples.sort()
            require(len(samples) > 10 and 0 < traces < epochs, "insufficient collection samples")
            p50, p99 = (samples[len(samples) * p // 100] / 1e6 for p in (50, 99))
            print(f"{name} passed, peak {peak:.2f} MiB, 8M writes {elapsed / 1e9:.3f} s, "
                  f"{len(samples)} pauses, P50 {p50:.4f} ms, P99 {p99:.4f} ms, "
                  f"max {samples[-1] / 1e6:.4f} ms, {8e9 / elapsed:.2f} M writes/s, "
                  f"chain {1e8 / alloc_ns:.2f} M alloc/s, release {free_ns / 1e6:.4f} ms", flush=True)

    # Several OS threads keep independent heaps active while sharing channels
    # and atomics. Their asynchronous collection jobs use the bounded pool.
    dest = work / "multiheap"
    sources = dest / "runtime"
    copy_target(sources)
    source = fixtures / "multiheap/src/Main.frond"
    out, err, *_ = run(dest, [compiler, "native", "--std", STD, source],
                       {**ENV, "FRONDC_RUNTIME": sources.as_posix()})
    require(b"native: linked" in out, (out[-500:], err[:1000]))
    out, err, *_ = run(dest, [dest / EXE])
    require(out == b"sum = 287976000\n" and not err, (out, err))
    print("multiheap worker pool, Channel and Atomic passed", flush=True)


def benchmarks(work, compiler, baseline, rounds, baseline_std, baseline_runtime=None):
    compilers = [("candidate", compiler, STD, ENV)]
    if baseline:
        env = dict(ENV, FRONDC_RUNTIME=baseline_runtime.as_posix()) if baseline_runtime else ENV
        compilers.insert(0, ("baseline", baseline, baseline_std, env))
    samples = {}
    programs = ("point", "ring")
    for label, binary, std, env in compilers:
        for program in programs:
            dest = work / label / program
            source = FIXTURES / "native_memory" / program / "src/Main.frond"
            out, err, *_ = run(dest, [binary, "native", "--std", std, source], env)
            require(b"native: linked" in out, (out, err[:1000]))
            for _ in range(2):
                run(dest, [dest / EXE])
    tasks = [("check", 1), ("checkmany", 8), ("native", 1)] + [(name, 1) for name in programs]
    for i in range(rounds):
        for task, count in tasks:
            reports = {}
            for label, binary, std, env in compilers[::(-1 if i % 2 else 1)]:
                dest = work / label / f"{task}-{i}"
                cmd = ([work / label / task / EXE] if task in programs else
                       [binary, task, "--std", std] + [SRC / "Main.frond"] * count)
                out, err, peak, elapsed = run(dest, cmd, env, measure=True)
                if task == "native":
                    require(b"native: linked" in out and (dest / EXE).stat().st_size, (out, err))
                elif task not in programs:
                    require(out.count(b"! errors 0") == count, (out[-500:], err))
                    reports[label] = out, err
                samples.setdefault((task, label), []).append((peak, elapsed))
            if "baseline" in reports:
                compare_reports(task, [SRC / "Main.frond"] * count, reports["baseline"], reports["candidate"],
                                baseline_std)
    for (task, label), values in samples.items():
        peaks, times = zip(*values)
        memory = f"{median(peaks):.2f} MiB" if all(peaks) else "peak unavailable"
        print(f"{label:10} {task:10} {memory:18} {median(times):.4f} s (median, n={rounds})")


def main():
    global STD
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path, help="native frondc executable")
    parser.add_argument(
        "--std", type=Path,
        help="standard-library root used by the candidate compiler (defaults to the checkout)",
    )
    parser.add_argument("--host-frond", type=Path, help="also check std visibility and loop stores with the Rust seed")
    parser.add_argument("--runtime", action="store_true", help="run Frond collector contracts and pause benchmarks")
    parser.add_argument("--full", action="store_true", help="include all native programs and, with --baseline, diagnostics")
    parser.add_argument("--benchmark", action="store_true", help="also measure peak memory and time")
    parser.add_argument("--baseline", type=Path, help="alternate with an earlier compiler in benchmarks")
    parser.add_argument("--baseline-std", type=Path, help="standard library required by an older baseline")
    parser.add_argument("--baseline-runtime", type=Path, help="FRONDC_RUNTIME source root for the baseline")
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.std is not None:
        STD = args.std.resolve(strict=True)
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    compiler = args.compiler.resolve(strict=True)
    baseline = args.baseline.resolve(strict=True) if args.baseline else None
    baseline_std = args.baseline_std.resolve(strict=True) if args.baseline_std else STD
    baseline_runtime = args.baseline_runtime.resolve(strict=True) if args.baseline_runtime else None
    if not baseline and (baseline_runtime or args.baseline_std):
        parser.error("--baseline-runtime and --baseline-std require --baseline")
    with tempfile.TemporaryDirectory(prefix="frond-memory-") as tmp:
        work = Path(tmp)
        regressions(work, compiler)
        defer_async(work / "defer_async", compiler)
        local_functions(work / "local_functions", compiler)
        host = args.host_frond.resolve(strict=True) if args.host_frond else None
        stdlib_boundary(work / "stdlib", compiler, host)
        if host:
            host_loop_receivers(work / "host_loop", host)
        batch(work / "batch", compiler)
        process_and_bundle(work / "process", compiler)
        region_boundary(work / "regions", compiler)
        runtime_boundary(work / "boundary", compiler)
        if args.full:
            codec_vectors(work / "vectors", compiler, host)
            full_suite(work / "suite", compiler)
            if baseline:
                diagnostics(work / "diagnostics", compiler, baseline, baseline_std)
        if args.runtime:
            runtime(work, compiler, args.rounds)
        if args.benchmark or baseline:
            benchmarks(work, compiler, baseline, args.rounds, baseline_std, baseline_runtime)


if __name__ == "__main__":
    main()
