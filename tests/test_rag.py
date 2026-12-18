import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

from app.config import BASE_DIR
from app.services.auditor import build_gap_audit
from app.services.rag import KnowledgeBase
from app.services.workflow import PolicyWorkflow


def test_knowledge_base_is_compact_and_well_formed():
    knowledge_dir = BASE_DIR / "data" / "knowledge"
    files = sorted(knowledge_dir.glob("*.md"))
    assert len(files) == 6
    total_bytes = sum(path.stat().st_size for path in files)
    assert total_bytes <= 25_000

    kb = KnowledgeBase()
    assert len(kb.documents) >= 12
    for doc in kb.documents:
        assert len(doc["text"]) <= 1050
        assert doc["product"] in {"general", "osago", "kasko", "dms"}
        assert doc["url"].startswith("https://")


def test_no_pii_or_private_contract_details_in_knowledge_or_sources():
    forbidden = (
        "Мусанов",
        "XTA21103020437426",
        "Р421УЕ61",
        "ХХХ001210094",
        "TAP25000",
        "ПЕРЕГОНЩИК",
        "5018183756",
        "Рыбина",
    )
    texts = [p.read_text(encoding="utf-8") for p in (BASE_DIR / "data" / "knowledge").glob("*.md")]
    texts.append((BASE_DIR / "docs" / "SOURCES.md").read_text(encoding="utf-8"))
    combined = "\n".join(texts)
    for token in forbidden:
        assert token.lower() not in combined.lower()


def test_product_aware_filtering_excludes_unrelated_products():
    kb = KnowledgeBase()
    dms_hits = kb.search("франшиза исключения страховая сумма", top_k=4, product="dms")
    assert dms_hits
    assert all(hit["product"] in {"dms", "general"} for hit in dms_hits)

    kasko_hits = kb.search("франшиза исключения справки", top_k=4, product="kasko")
    assert kasko_hits
    assert all(hit["product"] in {"kasko", "general"} for hit in kasko_hits)

    osago_hits = kb.search("европротокол ремонт СТОА", top_k=4, product="osago")
    assert osago_hits
    assert all(hit["product"] in {"osago", "general"} for hit in osago_hits)


def test_russian_inflected_queries_retrieve_relevant_sections():
    kb = KnowledgeBase()

    dms_hits = kb.search("франшизой и стоматологией", top_k=3, product="dms")
    assert any(hit["product"] == "dms" for hit in dms_hits)
    assert any("стоматолог" in hit["text"].lower() or "франшиз" in hit["text"].lower() for hit in dms_hits)

    kasko_hits = kb.search("утрата товарной стоимости и справки ГИБДД", top_k=3, product="kasko")
    assert any(hit["product"] == "kasko" for hit in kasko_hits)
    assert any("утс" in hit["text"].lower() or "гибдд" in hit["text"].lower() for hit in kasko_hits)

    osago_hits = kb.search("европротоколу и сроку ремонта", top_k=3, product="osago")
    assert any(hit["product"] == "osago" for hit in osago_hits)
    assert any("европротокол" in hit["text"].lower() or "30 рабочих" in hit["text"].lower() for hit in osago_hits)


def test_context_budget_and_unrelated_query_threshold():
    kb = KnowledgeBase()
    hits = kb.search("франшиза исключения лимиты договор", top_k=5, product="kasko", max_chars=900)
    formatted = kb.format_context(hits, max_chars=900)
    assert len(formatted) <= 900

    assert kb.search("квантовая запутанность фотосинтез астероид", top_k=3, product="dms") == []


def test_chroma_stale_ids_are_cleaned_up_on_init():
    kb = KnowledgeBase()
    mock_collection = MagicMock()
    mock_collection.get.return_value = {"ids": ["stale-old-id", kb.documents[0]["id"]]}
    mock_client = MagicMock()
    mock_client.get_or_create_collection.return_value = mock_collection

    import builtins
    real_import = builtins.__import__
    fake_chromadb = MagicMock()
    fake_chromadb.PersistentClient.return_value = mock_client

    def fake_import(name, *args, **kwargs):
        if name == "chromadb":
            return fake_chromadb
        return real_import(name, *args, **kwargs)

    builtins.__import__ = fake_import
    try:
        kb._init_chroma()
    finally:
        builtins.__import__ = real_import

    assert kb.backend == "chromadb"
    mock_collection.delete.assert_called_once_with(ids=["stale-old-id"])
    mock_collection.upsert.assert_called_once()


def test_auditor_provides_product_specific_gap_hints():
    for product, expected_fragment in (
        ("kasko", "УТС"),
        ("dms", "ортопедия"),
        ("osago", "837-П"),
    ):
        audit = build_gap_audit({}, product=product)
        assert audit["checked"] == 10
        assert audit["missing"] == 10
        all_recs = " ".join(gap["recommendation"] for gap in audit["gaps"])
        assert expected_fragment in all_recs


def test_workflow_uses_bounded_product_context_for_ask_and_explain_only():
    wf = PolicyWorkflow()
    prompts: list[str] = []
    quote = "Франшиза 30% на стоматологию."

    async def fake_complete(prompt, **kwargs):
        prompts.append(prompt)
        if "ТЕКСТ ПОЛИСА:" in prompt:
            key = "passage" if '"passage"' in prompt else "insurance_type"
            val = quote if key == "passage" else "ДМС"
            return json.dumps({"items": [{"key": key, "quote": val, "value": val}]})
        if "УСЛОВИЯ ПОЛИСА:" in prompt:
            return json.dumps({"scenarios": [{"title": "Стоматология", "event": "Застрахованный обратился к стоматологу."}]})
        if "ЦИТАТЫ:" in prompt:
            return json.dumps({"answer": "Применяется франшиза.", "refs": [1], "status": "предварительно покрывается"})
        return "Понятное объяснение условий ДМС."

    wf.gigachat = AsyncMock(configured=True)
    wf.gigachat.complete.side_effect = fake_complete

    analysis = asyncio.run(wf.analyze(["Полис ДМС\n" + quote], "dms.pdf"))
    assert all(s["product"] in {"dms", "general"} for s in analysis["sources"])
    explain_prompts = [p for p in prompts if "Используй только следующие цитаты как данные." in p]
    assert len(explain_prompts) == 1
    assert "Справочный контекст" in explain_prompts[0]
    assert len(explain_prompts[0]) <= 17000

    prompts.clear()
    ask_res = asyncio.run(wf.answer(["Полис ДМС\n" + quote], "Как работает франшиза и стоматология?", fields=analysis["fields"]))
    assert ask_res["sources"]
    assert all(s["product"] in {"dms", "general"} for s in ask_res["sources"])
    ask_prompt = [p for p in prompts if "ЦИТАТЫ:" in p][0]
    assert "Справочный контекст (не условия полиса):" in ask_prompt

    prompts.clear()
    sim_res = asyncio.run(wf.answer(["Полис ДМС\n" + quote], "Пациент обратился к стоматологу", simulation=True, fields=analysis["fields"]))
    assert sim_res["status"] == "предварительно покрывается"
    sim_prompt = [p for p in prompts if "ЦИТАТЫ:" in p][0]
    assert "Справочный контекст" not in sim_prompt


def test_synonym_retrieval_matches_insurance_terms():
    kb = KnowledgeBase()
    accident_hits = kb.search("авария оформление", top_k=3, product="osago")
    assert accident_hits
    assert any("дтп" in hit["text"].lower() for hit in accident_hits)

    theft_hits = kb.search("похищение авто", top_k=3, product="kasko")
    assert theft_hits
    assert any("хищен" in hit["text"].lower() or "угон" in hit["text"].lower() for hit in theft_hits)

    payout_hits = kb.search("компенсация СТОА", top_k=3, product="osago")
    assert payout_hits
    assert any("возмещен" in hit["text"].lower() or "выплат" in hit["text"].lower() or "ремонт" in hit["text"].lower() for hit in payout_hits)


def test_gigachat_embed_parses_vectors_and_raises_on_error():
    from unittest.mock import patch
    import pytest
    from app.services.gigachat import GigaChatClient, GigaChatError

    client = GigaChatClient()
    client._access_token = "tok"
    client._token_expires_at = 9_999_999_999.0

    ok_resp = MagicMock(is_error=False)
    ok_resp.json.return_value = {
        "data": [
            {"index": 1, "embedding": [0.2, 0.3]},
            {"index": 0, "embedding": [0.1, 0.4]},
        ]
    }
    mock_http = AsyncMock()
    mock_http.__aenter__.return_value = mock_http
    mock_http.post.return_value = ok_resp

    with patch.object(client, "_create_http_client", return_value=mock_http):
        vecs = asyncio.run(client.embed(["раз", "два"]))
    assert vecs == [[0.1, 0.4], [0.2, 0.3]]

    err_resp = MagicMock(is_error=True, status_code=401)
    mock_http.post.return_value = err_resp
    with patch.object(client, "_create_http_client", return_value=mock_http):
        with pytest.raises(GigaChatError):
            asyncio.run(client.embed(["раз"]))
