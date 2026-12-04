from scripts.serve_frontend import public_path
import pytest


@pytest.mark.parametrize("path", ["/.env", "/.env.example", "/backend/main.py", "/backend/runtime/jobs", "/reports/", "/requirements.lock", "/vendor/../backend/main.py", "/vendor/%2e%2e/backend/main.py", "/vendor/..%5cbackend/main.py", "/index.html/.."])
def test_nonpublic_paths_rejected(path):
    assert public_path(path) is None


def test_only_actual_public_files_served():
    assert public_path("/index.html").name == "index.html"
    assert public_path("/").name == "index.html"
    assert public_path("/vendor/three.min.js") is not None
    assert public_path("/vendor/nonexistent.js") is None
