"""Build a verified source distribution and dependency inventory.

This creates a source package for Windows development. It deliberately does
not copy the virtualenv, generated exports, API keys, caches, or user data.
It is not a compiled EXE and does not make a legal determination about third
party license compatibility.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from importlib import metadata
from pathlib import Path
import shutil
import time
import zipfile
from uuid import uuid4

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
VERSION = "0.3.0"
ARCHIVE_NAME = f"aegis-studio-{VERSION}.zip"

# Everything that a source recipient needs to run the local workbench.  Tests
# are useful for verification; golden fixtures and reports are intentionally
# excluded because they may contain generated artifacts and machine paths.
TOP_FILES = {
    "README.md", "SCOPE.md", "ERROR_CODES.md", "COMMERCIAL_READINESS.md",
    "DAY01_30_EXECUTION_PLAN.md", "QA_ACCEPTANCE_DAYS_1_30.md",
    "requirements.txt", "requirements-dev.txt", "requirements-desktop.txt", "pytest.ini", "index.html",
    "start_aegis.cmd", "restart_aegis.cmd", ".env.example",
}
TOP_DIRS = {"backend", "schemas", "vendor", "docs"}
SCRIPT_NAMES = {"start_aegis.ps1", "serve_frontend.py", "check_env.ps1", "baseline.py", "build_release.py", "fetch_license_notices.py", "prune_exports.py", "verify_generated_release.py", "verify_reference_l_part.py", "verify_geometry.py", "verify_phase1.py", "stl_check.py", "desktop_launcher.py", "aegis_desktop.spec", "build_desktop.py", "evaluate_generation.py", "soak_jobs.py"}
PRIVATE_PARTS = {".venv", "__pycache__", ".pytest_cache", ".git", "exports", "downloads", "reports", "runtime"}


def _files() -> list[Path]:
    found: set[Path] = set()
    found.update(ROOT / name for name in TOP_FILES if (ROOT / name).is_file())
    for dirname in TOP_DIRS:
        directory = ROOT / dirname
        if directory.exists():
            found.update(p for p in directory.rglob("*") if p.is_file())
    scripts = ROOT / "scripts"
    found.update(p for p in scripts.glob("*") if p.name in SCRIPT_NAMES and p.is_file())
    # Only tracked-format source and reviewable JSON geometry fixtures.
    tests = ROOT / "tests"
    if tests.exists():
        found.update(p for p in tests.rglob("*") if p.is_file() and p.suffix.lower() in {".py", ".cjs", ".json"})
    return sorted(p for p in found if _safe_source_path(p))


def _safe_source_path(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    if any(part.lower() in PRIVATE_PARTS for part in relative.parts):
        return False
    if relative.parts and relative.parts[0] in {"exports", "reports", "dist", "downloads"}:
        return False
    if path.suffix.lower() in {".key", ".pem", ".p12", ".secret", ".pyc", ".log"}:
        return False
    if path.name.lower() in {".env", ".env.local", "secrets.json"}:
        return False
    return True


def _license(distribution: metadata.Distribution) -> tuple[str, str]:
    expression = distribution.metadata.get("License-Expression")
    declared = expression or distribution.metadata.get("License")
    classifiers = [value.removeprefix("License :: ") for value in distribution.metadata.get_all("Classifier", []) if value.startswith("License ::")]
    if declared and declared.strip() and declared.lower() not in {"unknown", "none"}:
        return declared.strip(), "metadata"
    if classifiers:
        return "; ".join(classifiers), "classifier"
    return "UNKNOWN", "metadata-missing"


def _dependency_closure() -> list[dict[str, str]]:
    """Record all installed distributions needed by direct requirements."""
    installed = {canonicalize_name(d.metadata["Name"]): d for d in metadata.distributions() if d.metadata.get("Name")}
    roots = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        roots.append(canonicalize_name(Requirement(line).name))
    seen: set[str] = set()
    queue = list(roots)
    result = []
    while queue:
        key = queue.pop(0)
        if key in seen:
            continue
        seen.add(key)
        dist = installed.get(key)
        if dist is None:
            result.append({"name": key, "version": "NOT_INSTALLED", "license": "UNKNOWN", "licenseSource": "not-installed"})
            continue
        license_name, source = _license(dist)
        result.append({"name": dist.metadata["Name"], "version": dist.version, "license": license_name, "licenseSource": source})
        for requirement in dist.requires or ():
            parsed = Requirement(requirement)
            if parsed.marker and not parsed.marker.evaluate():
                continue
            dep_name = canonicalize_name(parsed.name)
            if dep_name in installed and dep_name not in seen:
                queue.append(dep_name)
    return sorted(result, key=lambda item: item["name"].lower())


def _write_sbom(target: Path, dependencies: list[dict[str, str]]) -> None:
    components = [{"type": "library", "name": item["name"], "version": item["version"], "licenses": [{"license": {"name": item["license"]}}], "properties": [{"name": "aegis:licenseSource", "value": item["licenseSource"]}]} for item in dependencies]
    components += [{"type":"library","name":"three.js","version":"r160","licenses":[{"license":{"id":"MIT"}}],"properties":[{"name":"aegis:licenseSource","value":"bundled-header-and-upstream-license"}]}, {"type":"library","name":"Open CASCADE Technology","version":"7.9.3","licenses":[{"license":{"name":"LGPL-2.1 with OCCT exception"}}],"properties":[{"name":"aegis:licenseSource","value":"upstream-V7_9_3-license-and-exception"},{"name":"aegis:binaryRedistributionReview","value":"required"}]}]
    target.write_text(json.dumps({
        "bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": f"urn:uuid:{uuid4()}", "version": 1,
        "metadata": {"component": {"type": "application", "name": "aegis-studio", "version": VERSION}},
        "components": components,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy_license_evidence(staging: Path, dependencies: list[dict[str, str]]) -> dict[str, object]:
    evidence: dict[str, object] = {}
    for item in dependencies:
        if item["version"] == "NOT_INSTALLED":
            continue
        distribution = metadata.distribution(item["name"])
        files = distribution.files or []
        matched = [file for file in files if file.name.lower() in {"license", "license.txt", "license.md", "copying", "copying.txt", "notice", "notice.txt"}]
        records = []
        for file in matched:
            source = Path(distribution.locate_file(file))
            if not source.is_file() or source.stat().st_size > 1_000_000:
                continue
            # Distribution record paths can include parent links; never use
            # them as destinations or expose site-package absolute paths.
            destination = staging / "licenses" / canonicalize_name(item["name"]) / f"{len(records)+1:02d}-{source.name}"
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            records.append({"path": destination.relative_to(staging).as_posix(), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
        evidence[item["name"]] = {"license": item["license"], "declaredBy": item["licenseSource"], "licenseFiles": records, "needsUpstreamReview": item["license"] == "UNKNOWN" or not records}
    (staging / "licenses" / "inventory.json").parent.mkdir(parents=True, exist_ok=True)
    (staging / "licenses" / "inventory.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return evidence


def build() -> dict[str, object]:
    if DIST.is_symlink():
        raise ValueError("Release dist path must not be a symbolic link")
    if not DIST.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("Release path must stay inside the workspace")
    DIST.mkdir(parents=True, exist_ok=True)
    staging = DIST / f"aegis-studio-{VERSION}"
    # Only remove this tool's exact staging path; preserve unrelated dist files.
    if staging.is_symlink():
        raise ValueError("Release staging path must not be a symbolic link")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    copied: list[Path] = []
    for source in _files():
        destination = staging / source.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied.append(destination)
    dependencies = _dependency_closure()
    _write_sbom(staging / "SBOM.cdx.json", dependencies)
    license_evidence = _copy_license_evidence(staging, dependencies)
    _write_sbom(DIST / "SBOM.cdx.json", dependencies)
    notice = ROOT / "NOTICE.md"
    if notice.exists():
        shutil.copy2(notice, staging / notice.name)
        copied.append(staging / notice.name)
    manifest = {"name": "aegis-studio", "version": VERSION, "packageType": "portable-source", "generatedUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": []}
    for file in sorted(p for p in staging.rglob("*") if p.is_file() and p.name not in {"release-manifest.json"}):
        manifest["files"].append({"path": file.relative_to(staging).as_posix(), "bytes": file.stat().st_size, "sha256": hashlib.sha256(file.read_bytes()).hexdigest()})
    (staging / "release-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (DIST / "release-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    archive = DIST / ARCHIVE_NAME
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
        for file in sorted(staging.rglob("*")):
            if file.is_file():
                output.write(file, f"aegis-studio-{VERSION}/{file.relative_to(staging).as_posix()}")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (DIST / f"{ARCHIVE_NAME}.sha256").write_text(f"{digest}  {ARCHIVE_NAME}\n", encoding="ascii")
    shutil.rmtree(staging)
    prefix = f"aegis-studio-{VERSION}/"
    with zipfile.ZipFile(archive) as check:
        mismatch = [item["path"] for item in manifest["files"] if hashlib.sha256(check.read(prefix+item["path"])).hexdigest() != item["sha256"]]
        unsafe = [name for name in check.namelist() if any(part.lower() in PRIVATE_PARTS | {".env", ".env.local"} for part in name.split("/"))]
        if mismatch or unsafe or check.testzip():
            raise ValueError(f"Release verification failed: hashMismatch={mismatch}, unsafePaths={unsafe}")
    result = {"archive": str(archive), "sha256": digest, "fileCount": len(manifest["files"]), "dependencyCount": len(dependencies), "unknownLicenses": [item["name"] for item in dependencies if item["license"] == "UNKNOWN"], "licenseFiles": sum(len(item["licenseFiles"]) for item in license_evidence.values()), "upstreamReviewNeeded": [name for name,item in license_evidence.items() if item["needsUpstreamReview"]], "archiveVerified":True, "packageType":"portable-source", "pythonBundled":False, "kernelBundled":False}
    (DIST / "release-summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(build(), ensure_ascii=False, indent=2))
