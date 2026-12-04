"""The workbench must expose the concept, acceptance and assembly surfaces."""
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

PAGE = Path(__file__).resolve().parents[1] / "index.html"


@pytest.fixture(scope="module")
def html() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_concept_entry_posts_to_the_concept_endpoint(html):
    assert 'id="conceptBtn"' in html
    assert "function requestConcept(" in html
    assert "'/api/concept/build'" in html


def test_acceptance_panel_renders_the_three_states(html):
    assert 'id="acceptanceList"' in html
    assert "function renderAcceptance(" in html
    assert "acceptanceWords" in html
    for state in ("pass", "fail", "unverified"):
        assert state in html


def test_assembly_panel_offers_placement_material_and_bom(html):
    assert 'id="assemblySection"' in html
    for control in ("assemblyX", "assemblyY", "assemblyZ", "assemblyMaterial"):
        assert f'id="{control}"' in html
    assert 'id="addAssemblyPartBtn"' in html
    assert 'id="runAssemblyBtn"' in html
    assert "'/api/assembly/build'" in html
    assert "function renderAssemblyResult(" in html
    for material in ("aluminum", "pla", "petg"):
        assert f'value="{material}"' in html


def test_error_codes_carry_a_suggested_action(html):
    assert "diagnosticActions" in html
    assert "EXTENT_LIMIT" in html and "FINAL_MULTI_SOLID" in html


def test_build_timings_and_cache_hits_are_visible(html):
    assert 'id="buildTimings"' in html
    assert "function renderTimings(" in html
    for label in ("特征图", "校验", "自检", "网格", "导出"):
        assert label in html
    assert "缓存命中" in html


def test_explode_controls_are_wired_into_the_assembly_request(html):
    for control in ("explodeMm", "explodeMode"):
        assert f'id="{control}"' in html
    assert "explodeMode:" in html
