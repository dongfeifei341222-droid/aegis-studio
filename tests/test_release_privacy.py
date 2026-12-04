"""Distribution must exclude session data even after real CAD use."""
from scripts import build_release


def test_release_discovery_excludes_runtime_and_private_files(tmp_path, monkeypatch):
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    paths = [
        "backend/model_provider.py",
        "backend/runtime/jobs/job/request.json",
        "backend/runtime/jobs/job/result.json",
        "backend/Runtime/jobs/job/state.json",
        "backend/exports/part.step",
        "backend/__pycache__/main.pyc",
        "backend/secrets.json",
        ".env",
        ".env.example",
        "reports/input.png",
    ]
    for name in paths:
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("fixture only", encoding="utf-8")
    included = {file.relative_to(tmp_path).as_posix() for file in build_release._files()}
    assert included == {"backend/model_provider.py", ".env.example"}
    assert not build_release._safe_source_path(tmp_path / "backend/runtime/jobs/job/request.json")
