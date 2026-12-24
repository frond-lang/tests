"""Verify the transition-period Rust host contract for `.fndo` artifacts."""

import argparse
from pathlib import Path
import subprocess
import tempfile


SCHEMA_OFFSET = 4
ABI_OFFSET = 10
EXPECTED_SCHEMA = "Schema:       v8"
EXPECTED_ABI = "ABI:          v1"
EXPECTED_COMPUTE_FNS = "Compute fns:  357"


def run(command, cwd, expected=0):
    result = subprocess.run(
        command, cwd=cwd, capture_output=True, text=True,
        encoding="utf8", errors="replace", timeout=120,
    )
    if result.returncode != expected:
        raise SystemExit(
            f"command exited {result.returncode}, expected {expected}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path, help="Rust frond host executable")
    args = parser.parse_args()
    host = args.host.resolve(strict=True)
    root = Path(__file__).resolve().parents[2]
    fixture = root / "tests/fixtures/fndo_compat"

    with tempfile.TemporaryDirectory(prefix="frond-fndo-compat-") as raw:
        work = Path(raw)
        project = work / "project"
        project.mkdir()
        (project / "Root.toml").write_text(
            '[package]\nname = "fndo_compat"\nentry = "src/Main.frond"\n\n'
            '[build]\noutput_dir = "out"\nopt_level = 2\n',
            encoding="utf8",
        )
        source = fixture / "Main.frond"
        (project / "src").mkdir()
        (project / "src/Main.frond").write_text(source.read_text(encoding="utf8"), encoding="utf8")
        artifact = project / "out/fndo_compat.fndo"

        run([host, "build", "-O2"], project)
        if not artifact.is_file() or artifact.stat().st_size == 0:
            raise SystemExit(f"host did not produce {artifact}")

        inspect = run([host, "inspect", str(artifact)], project).stdout
        for expected in (EXPECTED_SCHEMA, EXPECTED_ABI, EXPECTED_COMPUTE_FNS):
            if expected not in inspect:
                raise SystemExit(f"valid artifact missing {expected!r}\n{inspect}")
        run([host, "run", str(artifact)], project)

        original = artifact.read_bytes()
        old_schema = bytearray(original)
        old_schema[SCHEMA_OFFSET:SCHEMA_OFFSET + 2] = (7).to_bytes(2, "little")
        old_schema_path = work / "old-schema.fndo"
        old_schema_path.write_bytes(old_schema)
        rejected = run([host, "inspect", str(old_schema_path)], work, expected=1)
        if "schema version mismatch" not in rejected.stderr:
            raise SystemExit(f"schema rejection changed\n{rejected.stderr}")

        old_abi = bytearray(original)
        old_abi[ABI_OFFSET:ABI_OFFSET + 2] = (2).to_bytes(2, "little")
        old_abi_path = work / "old-abi.fndo"
        old_abi_path.write_bytes(old_abi)
        rejected = run([host, "inspect", str(old_abi_path)], work, expected=1)
        if "ABI version mismatch" not in rejected.stderr:
            raise SystemExit(f"ABI rejection changed\n{rejected.stderr}")

    print(".fndo compatibility: current artifact runs, old schema and ABI are rejected")


if __name__ == "__main__":
    main()
