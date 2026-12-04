import json
from pathlib import Path
import pytest


@pytest.fixture
def plate_document():
    return json.loads((Path(__file__).parent/"fixtures"/"plate-v2.1.json").read_text(encoding="utf-8"))


@pytest.fixture
def branch_document():
    return json.loads((Path(__file__).parent/"fixtures"/"branches-v2.1.json").read_text(encoding="utf-8"))
