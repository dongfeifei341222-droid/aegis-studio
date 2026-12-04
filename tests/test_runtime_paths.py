from pathlib import Path
import sys
import pytest
from backend import runtime_paths


def test_source_paths_do_not_depend_on_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("AEGIS_DATA_DIR", raising=False)
    monkeypatch.delattr(sys,"frozen", raising=False)
    monkeypatch.delattr(sys,"_MEIPASS", raising=False)
    monkeypatch.chdir(tmp_path)
    root = Path(runtime_paths.__file__).resolve().parents[1]
    assert runtime_paths.asset_root() == root
    assert runtime_paths.data_root() == root/"backend"
    assert runtime_paths.config_path() == root/".env"


def test_frozen_readonly_assets_and_user_data_are_separate(tmp_path, monkeypatch):
    monkeypatch.delenv("AEGIS_DATA_DIR", raising=False)
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    monkeypatch.setattr(sys,"_MEIPASS",str(tmp_path/"assets"),raising=False)
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"profile"))
    assert runtime_paths.asset_root() == tmp_path/"assets"
    assert runtime_paths.data_root() == tmp_path/"profile"/"AegisStudio"
    assert runtime_paths.config_path() == runtime_paths.data_root()/".env"
    assert not runtime_paths.data_root().exists()


def test_explicit_data_directory_must_be_absolute(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_DATA_DIR","relative-dir")
    with pytest.raises(ValueError,match="absolute"):
        runtime_paths.data_root()
    monkeypatch.setenv("AEGIS_DATA_DIR",str(tmp_path))
    assert runtime_paths.data_root() == tmp_path
