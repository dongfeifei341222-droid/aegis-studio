"""Load only model credentials from the project's private .env file.

No shell, eval, interpolation, arbitrary environment names, or file contents
in diagnostics. Existing process environment always takes precedence.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import MutableMapping
from .runtime_paths import config_path

ROOT = Path(__file__).resolve().parents[1]
MAX_CONFIG_BYTES = 16 * 1024
ALLOWED_KEYS = frozenset({"DEEPSEEK_API_KEY","DEEPSEEK_MODEL","OPENAI_API_KEY","OPENAI_MODEL"})


class LocalConfigError(ValueError):
    """A safe diagnostic containing no config values or source lines."""


def _value(text: str, line_number: int) -> str:
    text = text.strip()
    if not text:
        return ""
    if text.startswith(("'", '"')):
        quote = text[0]
        end = text.find(quote,1)
        if end < 0:
            raise LocalConfigError(f"本地配置第 {line_number} 行引号未闭合。")
        suffix = text[end+1:].strip()
        if suffix and not suffix.startswith("#"):
            raise LocalConfigError(f"本地配置第 {line_number} 行引号后只允许注释。")
        value = text[1:end]
    else:
        # Inline comments begin with whitespace+#, retaining literal # in a
        # token; quoted values may contain spaces or # without interpretation.
        value = re.split(r"\s+#",text,maxsplit=1)[0].rstrip()
    if "\x00" in value or any(ord(char)<32 for char in value):
        raise LocalConfigError(f"本地配置第 {line_number} 行含控制字符。")
    if len(value)>512:
        raise LocalConfigError(f"本地配置第 {line_number} 行的值过长。")
    return value


def parse_local_config(text: str) -> dict[str,str]:
    if not isinstance(text,str) or len(text.encode("utf-8"))>MAX_CONFIG_BYTES:
        raise LocalConfigError("本地配置文件不能超过 16 KiB。")
    values: dict[str,str] = {}
    for line_number,line in enumerate(text.lstrip("\ufeff").splitlines(),1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key,sep,value = stripped.partition("=")
        key = key.strip()
        if not sep or key not in ALLOWED_KEYS:
            # Unknown lines, including shell directives, are inert data.
            continue
        if key in values:
            raise LocalConfigError(f"本地配置第 {line_number} 行重复定义允许的变量。")
        values[key] = _value(value,line_number)
    return values


def load_local_config(path: Path | str | None = None, environ: MutableMapping[str,str] | None = None) -> dict[str,object]:
    """Read at most 16 KiB, then set only absent allowlisted process variables.

    Returned metadata reports presence and variable names, never values.
    Tests may supply an isolated path/environment; production defaults to the
    exact project root .env path, independent of current working directory.
    """
    target = Path(path) if path is not None else config_path()
    environment = os.environ if environ is None else environ
    if not target.exists():
        return {"present":False,"loadedKeys":[],"preservedKeys":[]}
    if target.is_symlink() or (hasattr(target,"is_junction") and target.is_junction()):
        raise LocalConfigError("本地配置文件不能是符号链接或目录联接。")
    if not target.is_file():
        raise LocalConfigError("本地配置路径必须是普通文件。")
    try:
        with target.open("rb") as source:
            data = source.read(MAX_CONFIG_BYTES+1)
    except OSError:
        raise LocalConfigError("本地配置文件无法读取。") from None
    if len(data)>MAX_CONFIG_BYTES:
        raise LocalConfigError("本地配置文件不能超过 16 KiB。")
    try:
        values = parse_local_config(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise LocalConfigError("本地配置文件必须使用 UTF-8 编码。") from None
    loaded,preserved = [],[]
    for key,value in values.items():
        if key in environment:
            preserved.append(key)
        elif value:
            environment[key] = value
            loaded.append(key)
    return {"present":True,"loadedKeys":sorted(loaded),"preservedKeys":sorted(preserved)}
