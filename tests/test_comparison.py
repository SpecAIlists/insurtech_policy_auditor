import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.services.gigachat import FragmentFiltered, GigaChatClient
from app.services.simulations import STATUSES, default_scenario_items, normalize_scenarios

api = TestClient(main.app)


def policy(quote, page):
    return {
        "pages": [""] * (page - 1) + [quote],
        "fields": {"covered_risks": {"citations": [{"quote": quote, "pages": [page]}]}},
    }


@pytest.fixture
def pair():
    left = policy("Повреждение автомобиля при ДТП.", 1)
    right = policy("Ответственность перед потерпевшими.", 3)
    with patch.dict(main.ANALYSES, {"left": left, "right": right}), patch.object(
        main.workflow, "gigachat", AsyncMock(configured=True)
    ) as model:
        yield model


def comparison(*ids):
    return api.post("/api/compare", json={"analysis_ids": ids})


def answer(a="A1", b="B1", c=None):
    payload = {
        "summary": "Разные объекты.",
        "A": {"advice": "Для защиты автомобиля", "refs": [a]},
        "B": {"advice": "Для защиты ответственности", "refs": [b]},
        "check": "Проверьте лимиты.",
    }
    if c is not None:
        payload["C"] = {"advice": "Для защиты здоровья", "refs": [c]}
    return json.dumps(payload)


def test_recommendations_have_independent_verified_sources(pair):
    main.ANALYSES["right"]["skipped_pages"] = [2]
    pair.complete.side_effect = [answer("B1"), answer()]
    response = comparison("left", "right")
    assert response.status_code == 200
    data = response.json()
    assert "страницы 2" in data["warnings"][0]
    assert data["policies"][0]["citations"] == ["Стр. 1 · «Повреждение автомобиля при ДТП.»"]
    assert data["policies"][1]["citations"] == ["Стр. 3 · «Ответственность перед потерпевшими.»"]
    assert "Ответственность" in pair.complete.await_args.args[0]
    assert pair.complete.await_count == 2


def test_rejects_bad_pairs_and_unknown_refs(pair):
    assert comparison("left").status_code == 422
    assert comparison("left", "right", "left").status_code == 422
    assert comparison("left", "missing").status_code == 404
    assert comparison("left", "left").status_code == 422
    pair.complete.assert_not_awaited()
    pair.complete.return_value = answer(b="B99")
    assert comparison("left", "right").status_code == 503
    main.ANALYSES["left"]["fields"] = {}
    assert comparison("left", "right").status_code == 503


def test_three_policy_comparison_and_validation(pair):
    third = policy("Медицинская помощь при травме.", 5)
    third["skipped_pages"] = [4]
    with patch.dict(main.ANALYSES, {"third": third}):
        assert comparison("left", "right", "third", "left").status_code == 422
        assert comparison("left", "right", "left").status_code == 422
        pair.complete.assert_not_awaited()

        pair.complete.return_value = answer(c="C99")
        assert comparison("left", "right", "third").status_code == 503

        pair.complete.return_value = answer(c="C1")
        response = comparison("left", "right", "third")
        assert response.status_code == 200
        data = response.json()
        assert len(data["policies"]) == 3
        assert data["policies"][2]["citations"] == ["Стр. 5 · «Медицинская помощь при травме.»"]
        assert any("страницы 4" in w for w in data["warnings"])


@pytest.mark.parametrize("event", [p["event"] for p in default_scenario_items()] + ["ДТП", "угон", "Своя ситуация"])
def test_all_events_are_checked_against_each_document(pair, event):
    for key, page, status in [("left", 1, STATUSES[0]), ("right", 3, STATUSES[1])]:
        pair.complete.side_effect = [
            '{"items":[{"key":"passage","rows":[1]}]}',
            json.dumps({"answer": "Разбор.", "refs": ["1"], "status": status.capitalize() + "."}),
        ]
        response = api.post("/api/simulate", json={"analysis_id": key, "event": event})
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == status
        assert data["event"] == event
        assert f"Стр. {page}" in data["result"]
        other = "right" if key == "left" else "left"
        assert main.ANALYSES[other]["pages"][-1] not in pair.complete.await_args.args[0]


def test_short_suggestions_and_input_boundaries(pair):
    assert [s["event"] for s in normalize_scenarios(["ДТП", "угон"])] == ["ДТП", "угон"]
    for event in ("   ", "a" * 1501):
        assert api.post("/api/simulate", json={"analysis_id": "left", "event": event}).status_code == 422
    pair.complete.assert_not_awaited()


def test_exclusion_survives_incomplete_second_search(pair):
    left = main.ANALYSES["left"]
    exclusion = "Износ не покрывается."
    left["pages"].append(exclusion)
    left["fields"]["exclusions"] = {"citations": [{"quote": exclusion, "pages": [2]}]}
    pair.complete.side_effect = [
        '{"items":[{"key":"passage","rows":[1]}]}',
        json.dumps({"answer": "Износ исключён.", "refs": [2], "status": STATUSES[1]}),
    ]
    reply = api.post("/api/simulate", json={"analysis_id": "left", "event": "Износ"})
    assert exclusion in pair.complete.await_args.args[0]
    assert "Стр. 2" in reply.json()["result"]


def test_bad_row_recovery_and_filtered_fragment(pair):
    payload = {"analysis_id": "right", "event": "ДТП"}
    pair.complete.side_effect = [
        "bad", "bad", json.dumps({"answer": "Нужны подробности.", "refs": [1], "status": STATUSES[2]})
    ]
    assert "Стр. 3" in api.post("/api/simulate", json=payload).json()["result"]
    pair.complete.side_effect = FragmentFiltered("filtered")
    reply = api.post("/api/simulate", json=payload).json()
    assert reply["status"] == STATUSES[2]
    assert "не проверена" in reply["result"]


def test_transient_timeout_retried_once_except_probe():
    client = GigaChatClient()
    with patch.object(client, "_complete_once", side_effect=[httpx.ReadTimeout("timeout"), "ok"]) as call:
        assert asyncio.run(client.complete("ДТП")) == "ok"
        assert call.await_count == 2
    with patch.object(client, "_complete_once", side_effect=httpx.ReadTimeout("timeout")) as call:
        with pytest.raises(httpx.ReadTimeout):
            asyncio.run(client.probe())
        assert call.await_count == 1
