"""Prepare the host-native library embedded by the ffi_lib functional test."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "tests/functional/ffi_lib/src/assets"
OUTPUT = ASSETS / "ffi_fixture.bin"


def main():
    if os.name == "nt":
        # The checked-in x64 DLL and CI-built ARM64 DLL both export AlphaBlend.
        source = ASSETS / "msimg32.dll"
        if not source.is_file():
            raise SystemExit(f"missing Windows FFI fixture: {source}")
        shutil.copyfile(source, OUTPUT)
        return

    configured = os.environ.get("CC")
    compiler = shlex.split(configured) if configured else ["cc"]
    if not compiler:
        raise SystemExit("CC is empty")
    source = ASSETS / "ffi_fixture.c"
    with tempfile.TemporaryDirectory(prefix="frond-ffi-fixture-") as temporary:
        built = Path(temporary) / "ffi_fixture.bin"
        mode = ["-dynamiclib"] if sys.platform == "darwin" else ["-shared", "-fPIC"]
        subprocess.run([*compiler, *mode, "-o", str(built), str(source)], check=True)
        if not built.is_file() or built.stat().st_size == 0:
            raise SystemExit("the host C compiler did not create the FFI fixture")
        shutil.copyfile(built, OUTPUT)


if __name__ == "__main__":
    main()
