from __future__ import annotations

from unittest.mock import patch

from tests.test_model_provider import document


def test_generation_repair_route_returns_replacement(client):
    replacement=document()
    request={"prompt":"修复底板100mm","provider":"deepseek","document":document(),"diagnostics":[{"code":"CUT_NO_EFFECT","featureId":"cut1","operation":"cut","message":"不相交","suggestion":"移入材料"}]}
    with patch("backend.main.repair_with_provider",return_value={"document":replacement,"needsClarification":False,"provider":"deepseek"}) as repair:
        response=client.post("/api/generate/repair",json=request)
    assert response.status_code == 200
    assert response.json()["document"]["outputId"] == "block"
    assert repair.call_args.args[3] == "deepseek"


def test_generation_repair_route_does_not_accept_local_provider(client):
    request={"prompt":"修复底板100mm","provider":"local","document":document(),"diagnostics":[]}
    response=client.post("/api/generate/repair",json=request)
    assert response.status_code == 422


def test_generation_repair_route_rejects_extra_request_fields(client):
    request={"prompt":"修复底板100mm","provider":"deepseek","document":document(),"diagnostics":[],"execute":"rm -rf"}
    response=client.post("/api/generate/repair",json=request)
    assert response.status_code == 422
