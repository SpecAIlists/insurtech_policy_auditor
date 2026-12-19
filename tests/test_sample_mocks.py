"""Tests for offline / GigaChat-independent mock data for sample policies."""
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import BASE_DIR
from app.services.simulations import STATUSES

client = TestClient(main.app)
SAMPLES = ("osago-demo", "kasko-demo", "dms-demo")


def _sample_text(sample_id: str) -> str:
    return (BASE_DIR / "data" / "samples" / f"{sample_id}.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("sample_id", SAMPLES)
def test_sample_analysis_works_offline_with_verbatim_citations(sample_id):
    text = _sample_text(sample_id)
    with patch.object(main.workflow, "gigachat", configured=False):
        res = client.post(f"/api/analyze/sample/{sample_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["is_mock"] is True
    assert data["sample_id"] == sample_id
    assert "pages" not in data
    assert data["audit"]["coverage_gaps"]
    assert len(data["scenarios"]) == 5

    for field in data["fields"].values():
        if not field:
            continue
        for cit in field["citations"]:
            assert cit["quote"] in text, f"Quote not found verbatim in {sample_id}.txt: {cit['quote']}"


@pytest.mark.parametrize(
    "sample_ids",
    [
        ("osago-demo", "kasko-demo"),
        ("kasko-demo", "osago-demo"),
        ("kasko-demo", "dms-demo"),
        ("osago-demo", "dms-demo"),
        ("osago-demo", "kasko-demo", "dms-demo"),
        ("dms-demo", "kasko-demo", "osago-demo"),
    ],
)
def test_sample_comparison_all_combinations_offline_and_ordered(sample_ids):
    with patch.object(main.workflow, "gigachat", configured=False):
        analysis_ids = []
        for sid in sample_ids:
            res = client.post(f"/api/analyze/sample/{sid}")
            assert res.status_code == 200
            analysis_ids.append(res.json()["analysis_id"])

        cmp_res = client.post("/api/compare", json={"analysis_ids": analysis_ids})

    assert cmp_res.status_code == 200
    data = cmp_res.json()
    assert data["is_mock"] is True
    assert data["headline"]
    assert data["summary"]
    assert data["check"]
    assert len(data["highlights"]) >= 3
    assert len(data["policies"]) == len(sample_ids)

    for sid, policy in zip(sample_ids, data["policies"]):
        assert policy["sample_id"] == sid
        assert policy["advice"]
        assert policy["strengths"]
        assert policy["watchouts"]
        assert policy["citations"]
        text = _sample_text(sid)
        for cited in policy["citations"]:
            # Format: Стр. 1 · «...»
            quote = cited.split("«", 1)[1].rsplit("»", 1)[0]
            assert quote in text


def test_duplicate_sample_comparison_still_rejected():
    with patch.object(main.workflow, "gigachat", configured=False):
        a1 = client.post("/api/analyze/sample/osago-demo").json()["analysis_id"]
        a2 = client.post("/api/analyze/sample/osago-demo").json()["analysis_id"]
        res = client.post("/api/compare", json={"analysis_ids": [a1, a2]})
    assert res.status_code == 422


def test_mixed_mock_and_custom_comparison_uses_gigachat():
    with patch.object(main.workflow, "gigachat", configured=False):
        sample_aid = client.post("/api/analyze/sample/osago-demo").json()["analysis_id"]

    custom = {
        "pages": ["Полис имущества № 123"],
        "fields": {"covered_risks": {"citations": [{"quote": "Повреждение огнём.", "pages": [1]}]}},
    }
    model = AsyncMock(configured=True)
    model.complete.return_value = json.dumps({
        "summary": "Сравнение с пользовательским полисом.",
        "A": {"advice": "Покрывает ответственность", "refs": ["A1"]},
        "B": {"advice": "Покрывает имущество", "refs": ["B1"]},
        "check": "Сверьте лимиты.",
    })

    with patch.dict(main.ANALYSES, {"custom-1": custom}), patch.object(main.workflow, "gigachat", model):
        res = client.post("/api/compare", json={"analysis_ids": [sample_aid, "custom-1"]})

    assert res.status_code == 200
    assert model.complete.await_count == 1
    assert res.json().get("is_mock") is not True


@pytest.mark.parametrize(
    "sample_id,event,expected_status",
    [
        ("osago-demo", "Водитель задел чужую машину на парковке", STATUSES[0]),
        ("osago-demo", "При столкновении повреждён только свой автомобиль виновника", STATUSES[1]),
        ("kasko-demo", "При столкновении повреждён застрахованный автомобиль", STATUSES[0]),
        ("kasko-demo", "ДТП произошло в состоянии алкогольного опьянения", STATUSES[1]),
        ("dms-demo", "Застрахованный с температурой согласовал приём у терапевта", STATUSES[0]),
        ("dms-demo", "Пациент оплатил обследование без согласования", STATUSES[1]),
        ("kasko-demo", "Необычная пограничная ситуация с буксировкой", STATUSES[2]),
    ],
)
def test_sample_simulate_offline(sample_id, event, expected_status):
    with patch.object(main.workflow, "gigachat", configured=False):
        aid = client.post(f"/api/analyze/sample/{sample_id}").json()["analysis_id"]
        res = client.post("/api/simulate", json={"analysis_id": aid, "event": event})
    assert res.status_code == 200
    data = res.json()
    assert data["is_mock"] is True
    assert data["status"] == expected_status
    assert "Стр. 1" in data["result"]


@pytest.mark.parametrize("sample_id", SAMPLES)
def test_sample_ask_offline(sample_id):
    with patch.object(main.workflow, "gigachat", configured=False):
        aid = client.post(f"/api/analyze/sample/{sample_id}").json()["analysis_id"]
        res = client.post("/api/ask", json={"analysis_id": aid, "question": "Какая франшиза и премия?"})
    assert res.status_code == 200
    data = res.json()
    assert data["is_mock"] is True
    assert "Стр. 1" in data["answer"]
    assert data["sources"]


def test_homepage_contains_quick_demo_compare_buttons():
    page = client.get("/").text
    assert 'data-compare-samples="osago-demo,kasko-demo"' in page
    assert 'data-compare-samples="osago-demo,kasko-demo,dms-demo"' in page
