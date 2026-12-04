"""Bridge Aegis Studio to the text-to-cad (cadgen) toolchain.

Aegis keeps CadQuery/OCCT in-process for the interactive viewport. cadgen runs
in its own pinned, managed Python 3.13 environment and is invoked as a CLI
subprocess, so the two stacks never share an OCCT build and Aegis never
executes model-generated Python inside its own interpreter.

Scope: geometry-side operations only (STEP validation, mesh export). Raster
preview stays in Aegis's own viewer; cadgen's ``snapshot`` path needs a
playwright browser and is intentionally not wrapped here.

Every call is pinned to a project-local state/store under ``data/cadgen`` so
the bridge never touches the user-global caches (``%LOCALAPPDATA%\\cadgen``,
``%LOCALAPPDATA%\\cadgen-state``) and stays reproducible across machines.

Only the standard library is used here.

Usage (CLI):
    python scripts/cadgen_bridge.py validate STEP
    python scripts/cadgen_bridge.py stl STEP OUT.stl
    python scripts/cadgen_bridge.py glb STEP OUT.glb
    python scripts/cadgen_bridge.py 3mf STEP OUT.3mf
    python scripts/cadgen_bridge.py doctor

Usage (library):
    from scripts.cadgen_bridge import validate_step, export_mesh
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

CADGEN_SPEC = "cadgen==0.7.26"
CADGEN_PYTHON = "3.13"
DEFAULT_TIMEOUT = 300.0
MESH_FORMATS = {"stl", "glb", "3mf"}

_REPO_ROOT = Path(__file__).resolve().parents[1]
BRIDGE_ROOT = Path(os.environ.get("CADGEN_BRIDGE_ROOT", _REPO_ROOT / "data" / "cadgen"))


class BridgeError(RuntimeError):
    """cadgen was missing, refused the request, or failed."""

    def __init__(self, message: str, *, code: str = "CADGEN_FAILED", detail: str = ""):
        super().__init__(message)
        self.code = code
        self.detail = detail

    def as_dict(self) -> dict:
        return {"code": self.code, "message": str(self), "detail": self.detail[-2000:]}


def _first_file(candidates: list[str | None]) -> str | None:
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def cadgen_command_prefix() -> list[str]:
    """Resolve the cadgen entry point: explicit exe > project venv > uvx."""
    explicit = _first_file([os.environ.get("CADGEN_CADGEN")])
    if explicit:
        return [explicit]

    venv_exe = _first_file(
        [
            str(BRIDGE_ROOT / "venv" / "Scripts" / "cadgen.exe"),
            str(BRIDGE_ROOT / "venv" / "bin" / "cadgen"),
        ]
    )
    if venv_exe:
        return [venv_exe]

    uvx = _first_file(
        [
            os.environ.get("CADGEN_UVX"),
            str(Path.home() / ".local" / "bin" / "uvx.exe"),
            str(Path.home() / ".local" / "bin" / "uvx"),
        ]
    ) or shutil.which("uvx")
    if not uvx:
        raise BridgeError(
            "cadgen not provisioned: run scripts/setup_cadgen.ps1, or set CADGEN_CADGEN to a cadgen.exe",
            code="CADGEN_UNAVAILABLE",
        )
    return [
        uvx,
        "--no-config",
        "--managed-python",
        "--python",
        CADGEN_PYTHON,
        "--from",
        CADGEN_SPEC,
        "cadgen",
    ]


def bridge_env() -> dict[str, str]:
    """Environment that keeps cadgen state and the store inside the project."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["CADGEN_STATE_DIR"] = str(BRIDGE_ROOT / "state")
    env["CADGEN_CACHE_DIR"] = str(BRIDGE_ROOT / "store")
    env["CADGEN_DAEMON_STATE_DIR"] = str(BRIDGE_ROOT / "daemon")
    # A daemon outlives the request that started it; the bridge is stateless.
    env.setdefault("CADGEN_DAEMON", "0")
    for key in ("CADGEN_STATE_DIR", "CADGEN_CACHE_DIR", "CADGEN_DAEMON_STATE_DIR"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    return env


def run(*args: str, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Run one cadgen subcommand and return its result envelope."""
    argv = [*cadgen_command_prefix(), *args]
    started = time.time()
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=bridge_env(),
            cwd=str(BRIDGE_ROOT),
        )
    except subprocess.TimeoutExpired as exc:
        raise BridgeError(
            f"cadgen timed out after {timeout:g}s: {' '.join(args)}",
            code="CADGEN_TIMEOUT",
            detail=exc.stdout if isinstance(exc.stdout, str) else "",
        ) from exc
    except OSError as exc:
        raise BridgeError(f"cannot start cadgen: {exc}", code="CADGEN_UNAVAILABLE") from exc

    stdout = proc.stdout.strip()
    seconds = round(time.time() - started, 2)
    if proc.returncode != 0:
        raise BridgeError(
            f"cadgen {args[0]} failed (exit {proc.returncode})",
            code="CADGEN_FAILED",
            detail=f"{stdout}\n{proc.stderr.strip()}",
        )
    return {"seconds": seconds, "stdout": stdout, "stderr": proc.stderr.strip()}


def _require(path: str | Path, what: str) -> Path:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise BridgeError(f"{what} not found: {resolved}", code="INPUT_MISSING")
    return resolved


def _prepare_out(path: str | Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def validate_step(step: str | Path, *, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Compile a STEP into the store; a hard failure means OCP cannot read it."""
    source = _require(step, "STEP")
    result = run("step", "compile", str(source), timeout=timeout)
    return {"step": str(source), "ok": True, **result}


def export_mesh(step: str | Path, out: str | Path, *, format: str = "stl", timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Mesh export; format is one of stl, glb, 3mf."""
    fmt = format.lower()
    if fmt not in MESH_FORMATS:
        raise BridgeError(f"unsupported mesh format: {format}", code="BAD_FORMAT")
    source = _require(step, "STEP")
    target = _prepare_out(out)
    result = run(fmt, "build", str(source), str(target), "--force", timeout=timeout)
    return {"output": str(target), "bytes": target.stat().st_size, "format": fmt, **result}


def doctor(*, timeout: float = 180.0) -> dict:
    """Report the cadgen/python/kernel versions the bridge would use."""
    result = run("doctor", timeout=timeout)
    return {"ok": True, **result}


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 0
    command, rest = argv[0], argv[1:]

    try:
        if command == "doctor":
            payload = doctor()
        elif command == "validate":
            if len(rest) != 1:
                raise BridgeError("validate needs a STEP path", code="BAD_ARGS")
            payload = validate_step(rest[0])
        elif command in MESH_FORMATS:
            if len(rest) != 2:
                raise BridgeError(f"{command} needs STEP and OUT", code="BAD_ARGS")
            payload = export_mesh(rest[0], rest[1], format=command)
        else:
            raise BridgeError(f"unknown command: {command}", code="BAD_ARGS")
    except BridgeError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
