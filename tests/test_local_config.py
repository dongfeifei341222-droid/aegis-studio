from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.local_config import LocalConfigError,load_local_config,parse_local_config
from scripts.build_release import _safe_source_path,ROOT as PACKAGE_ROOT
from scripts.serve_frontend import public_path


def test_bom_quoted_and_comment_values(tmp_path):
    config = tmp_path/".env"
    config.write_text('\ufeff# private config\nDEEPSEEK_API_KEY="test-only-secret#value" # note\nDEEPSEEK_MODEL=deepseek-flash # comment\nOPENAI_API_KEY=\'another-secret\'\n',encoding="utf-8")
    environment = {}
    result = load_local_config(config,environment)
    assert environment["DEEPSEEK_API_KEY"] == "test-only-secret#value"
    assert environment["DEEPSEEK_MODEL"] == "deepseek-flash"
    assert environment["OPENAI_API_KEY"] == "another-secret"
    assert "secret" not in json.dumps(result)


def test_process_environment_has_precedence_and_empty_value_preserved(tmp_path):
    config = tmp_path/".env"
    config.write_text('DEEPSEEK_API_KEY=file-secret\nDEEPSEEK_MODEL=file-model\n',encoding="utf-8")
    environment = {"DEEPSEEK_API_KEY":"process-secret","DEEPSEEK_MODEL":""}
    result = load_local_config(config,environment)
    assert environment["DEEPSEEK_API_KEY"] == "process-secret"
    assert environment["DEEPSEEK_MODEL"] == ""
    assert result["loadedKeys"] == []
    assert len(result["preservedKeys"]) == 2


def test_arbitrary_variables_shell_and_interpolation_are_inert():
    parsed = parse_local_config('HOME=unsafe\nPYTHONPATH=unsafe\nexport DEEPSEEK_API_KEY=unsafe\nDEEPSEEK_API_KEY="$(never-execute)${HOME}"\nOPENAI_MODEL=model#literal\n')
    assert set(parsed) == {"DEEPSEEK_API_KEY","OPENAI_MODEL"}
    assert parsed["DEEPSEEK_API_KEY"] == "$(never-execute)${HOME}"
    assert parsed["OPENAI_MODEL"] == "model#literal"


@pytest.mark.parametrize("text", ['DEEPSEEK_API_KEY="private-secret', 'DEEPSEEK_API_KEY=\'private-secret\' garbage', 'DEEPSEEK_API_KEY=private-secret\nDEEPSEEK_API_KEY=another', 'DEEPSEEK_API_KEY=private-secret\x00'])
def test_safe_diagnostics_do_not_echo_secret(text):
    with pytest.raises(LocalConfigError) as error:
        parse_local_config(text)
    assert "private-secret" not in str(error.value)
    assert "another" not in str(error.value)


def test_size_and_encoding_limits_no_partial_environment_mutation(tmp_path):
    environment = {}
    config = tmp_path/".env"
    config.write_bytes(b"DEEPSEEK_API_KEY=secret\n"+b"a"*17000)
    with pytest.raises(LocalConfigError,match="16 KiB"):
        load_local_config(config,environment)
    assert not environment
    config.write_bytes(b"DEEPSEEK_API_KEY=\xff\xfe")
    with pytest.raises(LocalConfigError,match="UTF-8"):
        load_local_config(config,environment)
    assert not environment


def test_missing_and_empty_config_do_not_create_files(tmp_path):
    config = tmp_path/".env"
    assert not load_local_config(config,{})["present"]
    assert not config.exists()
    config.write_text("DEEPSEEK_API_KEY=\n",encoding="utf-8")
    environment = {}
    assert load_local_config(config,environment)["loadedKeys"] == []
    assert environment == {}


def test_private_file_never_public_or_in_source_archive():
    assert public_path("/.env") is None
    assert public_path("/.env.local") is None
    assert public_path("/vendor/../.env") is None
    assert not _safe_source_path(PACKAGE_ROOT/".env")
    assert not _safe_source_path(PACKAGE_ROOT/"backend"/".env")
    assert _safe_source_path(PACKAGE_ROOT/".env.example")
