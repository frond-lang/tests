"""Small subprocess helpers shared by the benchmark drivers."""
import ctypes
import hashlib
import os
from pathlib import Path
import subprocess
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
EXE = ".exe" if os.name == "nt" else ""


def environment():
    toolchain = Path(os.environ.get("FRONDC_TOOLCHAIN", ROOT / ".toolchain")).resolve()
    return dict(os.environ, FRONDC_TOOLCHAIN=str(toolchain), FRONDC_NO_AST_CACHE="1",
                FRONDC_NATIVE_OPT="2", FROND_NATIVE_DUMP_IR="0")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest(root):
    result = hashlib.sha256()
    for path in sorted(root.rglob("*.frond"), key=lambda p: p.relative_to(root).as_posix()):
        result.update(path.relative_to(root).as_posix().encode("utf8") + b"\0")
        result.update(hashlib.sha256(path.read_bytes()).digest())
    return result.hexdigest()


def file_payload(work):
    payload = hashlib.shake_256(b"fronc-io-benchmark").digest(8388608)
    (work / "input.bin").write_bytes(payload)
    return payload


def reset_output(work, payload):
    # Keep the file length fixed and change the last byte to detect an omitted write.
    (work / "output.bin").write_bytes(payload[:-1] + bytes([payload[-1] ^ 255]))


def measure(cmd, work, env, timeout=120):
    start = time.perf_counter_ns()
    with subprocess.Popen(cmd, cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            out, err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise
        elapsed = time.perf_counter_ns() - start
        peak = None
        if os.name == "nt":
            # PROCESS_MEMORY_COUNTERS on Windows x64 begins with two DWORDs and PeakWorkingSetSize.
            counters = (ctypes.c_size_t * 10)()
            if ctypes.sizeof(ctypes.c_void_p) != 8 or not ctypes.windll.psapi.GetProcessMemoryInfo(
                    ctypes.c_void_p(int(p._handle)), counters, ctypes.sizeof(counters)):
                raise RuntimeError("64-bit Windows process memory counters unavailable")
            peak = counters[1]
        if p.returncode:
            raise RuntimeError((cmd, p.returncode, out[-1000:], err[-1000:]))
    return out, err, elapsed, peak


def build(cc, source, work, env):
    work.mkdir(parents=True)
    out, err, ns, peak = measure([cc, "native", "--std", env["SURVEY_STD"], source], work, env)
    exe = work / (source.stem + EXE)
    if not exe.is_file() or b"native: linked" not in out:
        raise RuntimeError((source, out[-500:], err[-1200:]))
    return exe, ns, peak, err
