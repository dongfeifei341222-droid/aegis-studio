"""Legacy envelopes must never hide stale, suppressed, or reordered actions."""

import copy
from uuid import uuid4

import pytest


def planned(client, template="box", model=None):
    response = client.post("/api/plan", json={"template": template, "model": model or {}})
    assert response.status_code == 200, response.text
    return response.json()


def assert_rejected_before_build(client, monkeypatch, payload):
    from backend import engine

    def forbidden_build(*args, **kwargs):
        pytest.fail("Contradictory legacy input reached the geometry build")

    monkeypatch.setattr(engine, "build", forbidden_build)
    response = client.post("/api/build", json=payload)
    assert response.status_code == 422, response.text
    assert response.json()["status"] == "error"
    assert response.json()["diagnostics"][0]["code"] == "DSL_INVALID"


@pytest.mark.contract
@pytest.mark.parametrize("template", ["bracket", "flange", "gearbox", "box"])
def test_canonical_top_level_legacy_actions_remain_usable(client, template):
    plan = planned(client, template)
    payload = {"template": template, "model": plan["model"], "actions": plan["actions"], "export": ["mesh"]}
    response = client.post("/api/build", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok"
    assert response.json()["stats"]["valid"] is True


@pytest.mark.contract
def test_current_nested_plan_response_remains_usable(client):
    plan = planned(client)
    response = client.post("/api/build", json={"plan": plan, "export": ["mesh"]})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok"
    assert response.json()["document"] == plan["document"]


@pytest.mark.contract
def test_old_prompt_actions_envelope_without_ids_remains_usable(client):
    plan = planned(client, "box", {"width": 80, "depth": 50, "height": 30})
    actions = copy.deepcopy(plan["actions"])
    for action in actions:
        action.pop("id")
        action["state"] = "active"
        action["params"] = {key: str(value) for key, value in action["params"].items()}
    response = client.post("/api/build", json={"plan": {"prompt": "创建一个 80×50×30 的盒子", "actions": actions}, "export": ["mesh"]})
    assert response.status_code == 200, response.text
    assert response.json()["stats"]["bboxMm"] == {"x": 80, "y": 50, "z": 30}


@pytest.mark.contract
def test_consistent_mixed_document_and_legacy_sources_remain_usable(client):
    plan = planned(client)
    response = client.post("/api/build", json={"document": plan["document"], "template": "box", "model": {"width": 120}, "actions": plan["actions"], "plan": plan, "export": ["mesh"]})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ok"


def corrupt_actions(actions, corruption):
    if corruption == "stale-parameter":
        actions[0]["params"]["width"] = 999
    elif corruption == "missing-parameter":
        actions[0]["params"].pop("width")
    elif corruption == "extra-parameter":
        actions[0]["params"]["python"] = "print('ignored')"
    elif corruption == "order":
        actions[0], actions[1] = actions[1], actions[0]
    elif corruption == "missing-action":
        actions.pop()
    elif corruption == "duplicate-action":
        actions.append(copy.deepcopy(actions[0]))
    elif corruption == "unsupported":
        actions[-1] = {"op": "mirror", "params": {"plane": "YZ"}}
    elif corruption == "suppressed":
        actions[0]["state"] = "suppressed"
    elif corruption == "unrecognized-state":
        actions[0]["state"] = "succeeded"
    elif corruption == "wrong-id":
        actions[0]["id"] = str(uuid4())
    elif corruption == "empty":
        actions.clear()
    return actions


@pytest.mark.contract
@pytest.mark.parametrize("location", ["top", "plan"])
@pytest.mark.parametrize("corruption", ["stale-parameter", "missing-parameter", "extra-parameter", "order", "missing-action", "duplicate-action", "unsupported", "suppressed", "unrecognized-state", "wrong-id", "empty"])
def test_corrupted_sequences_are_rejected_before_kernel(client, monkeypatch, location, corruption):
    plan = planned(client, "bracket")
    actions = corrupt_actions(copy.deepcopy(plan["actions"]), corruption)
    payload = {"template": "bracket", "model": plan["model"], "export": ["mesh"]}
    if location == "top":
        payload["actions"] = actions
    else:
        payload["plan"] = {"actions": actions}
    assert_rejected_before_build(client, monkeypatch, payload)


@pytest.mark.contract
@pytest.mark.parametrize("contradiction", [
    {"template": "flange"},
    {"model": {"width": 999}},
    {"prompt": "创建一个 999×50×30 的盒子"},
    {"prompt": "生成法兰传动轴"},
    {"actions": [{"op": "create_box", "state": "suppressed", "params": {"width": 999, "depth": 999, "height": 999}}]},
    {"actions": []},
])
@pytest.mark.parametrize("location", ["top", "plan"])
def test_document_does_not_hide_contradictory_legacy_fields(client, monkeypatch, contradiction, location):
    document = planned(client)["document"]
    payload = {"document": document, "export": ["mesh"]}
    if location == "top":
        payload.update(copy.deepcopy(contradiction))
    else:
        payload["plan"] = copy.deepcopy(contradiction)
    assert_rejected_before_build(client, monkeypatch, payload)


@pytest.mark.contract
def test_document_does_not_hide_a_different_nested_document(client, monkeypatch):
    top = planned(client)["document"]
    nested = planned(client, "box", {"width": 80})["document"]
    assert_rejected_before_build(client, monkeypatch, {"document": top, "plan": {"document": nested}})


@pytest.mark.contract
@pytest.mark.parametrize("plan", [
    {"actions": "not-a-list"},
    {"actions": [None]},
    {"actions": [{"op": "execute_python", "params": {"code": "print('injected')"}}]},
    {"actions": [{"op": "create_box", "params": {}, "suppressed": True}]},
    {"template": ["box"]},
    {"model": None},
    {"python": "ignored"},
    {"actions": [{"op": "create_box", "params": {}}] * 65},
])
def test_malformed_nested_plan_is_422_instead_of_ignored_or_500(client, monkeypatch, plan):
    assert_rejected_before_build(client, monkeypatch, {"template": "box", "plan": plan})


@pytest.mark.contract
@pytest.mark.parametrize("contradiction", [
    {"template": "flange"},
    {"model": {"width": 999}},
    {"prompt": "创建一个 999×80×40 的盒子"},
])
def test_top_and_nested_legacy_assertions_must_agree(client, monkeypatch, contradiction):
    plan = planned(client)
    payload = {"template": "box", "model": plan["model"], "plan": {**plan, **contradiction}}
    assert_rejected_before_build(client, monkeypatch, payload)
