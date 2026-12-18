import asyncio
import json
from unittest.mock import AsyncMock

from app.services.auditor import audit_policy_gaps, build_gap_audit
from app.services.gigachat import GigaChatError
from app.services.workflow import PolicyWorkflow


def test_audit_marks_missing_conditions_as_checkpoints_not_legal_violations():
    fields = {
        'insurance_sum': {'value': '500 000 рублей', 'evidence': 'Лимит 500 000 рублей'},
        'covered_risks': {'value': ['ДТП'], 'evidence': 'Покрывается ДТП'},
    }
    audit = build_gap_audit(fields)
    assert audit['checked'] == 10
    assert audit['found'] == 2
    assert audit['missing'] == 8
    assert any(g['field'] == 'exclusions' for g in audit['gaps'])
    assert 'не доказывает отсутствие условия' in audit['note']
    assert audit['coverage_gaps'] == []
    assert audit['ai_gap_audit'] is False


def test_audit_policy_gaps_validates_sources_and_handles_failures():
    fields = {
        'insurance_type': {'value': 'КАСКО'},
        'covered_risks': {'value': 'Только хищение'},
    }
    sources = [
        {'source': 'КАСКО — типовые правила', 'url': 'https://www.alfastrah.ru/individuals/auto/kasko/', 'text': 'Полное КАСКО включает ущерб и хищение, проверьте УТС.'},
    ]
    client = AsyncMock(configured=True)
    client.complete.return_value = json.dumps({
        'coverage_gaps': [
            {
                'title': 'Отсутствует риск ущерба (ДТП)',
                'severity': 'высокий',
                'why': 'Покрыто только хищение, ремонт после ДТП не оплачивается.',
                'recommendation': 'Уточните, нужно ли полное КАСКО.',
                'source_ref': 1,
                'source_url': 'https://evil.example.com',
            },
            {
                'title': 'Неясна оговорка про УТС',
                'severity': 'неизвестно',
                'why': 'В выдержке не указано возмещение утраты товарной стоимости.',
                'recommendation': 'Проверьте особые условия.',
                'source_ref': 99,
            },
        ]
    })

    gaps = asyncio.run(audit_policy_gaps(fields, sources, client, product='kasko'))
    assert len(gaps) == 2
    assert gaps[0]['source'] == 'КАСКО — типовые правила'
    assert gaps[0]['source_url'] == 'https://www.alfastrah.ru/individuals/auto/kasko/'
    assert gaps[0]['severity'] == 'высокий'
    assert gaps[1]['source'] == ''
    assert gaps[1]['source_url'] == ''
    assert gaps[1]['severity'] == 'средний'

    bad_client = AsyncMock(configured=True)
    bad_client.complete.side_effect = GigaChatError('timeout')
    assert asyncio.run(audit_policy_gaps(fields, sources, bad_client, product='kasko')) == []

    garbage_client = AsyncMock(configured=True)
    garbage_client.complete.return_value = 'Не JSON'
    assert asyncio.run(audit_policy_gaps(fields, sources, garbage_client, product='kasko')) == []


def test_workflow_conditional_routing_empty_vs_has_fields():
    wf = PolicyWorkflow()
    wf.gigachat = AsyncMock(configured=True)
    wf.gigachat.complete.return_value = '{"items":[]}'
    empty_res = asyncio.run(wf.analyze(['Пустой бланк'], 'empty.pdf'))
    assert empty_res['sources'] == []
    assert empty_res['audit']['coverage_gaps'] == []
    assert 'не нашла подтверждённых условий' in empty_res['narrative']
    assert wf.gigachat.complete.await_count == 1

    wf2 = PolicyWorkflow()
    wf2.gigachat = AsyncMock(configured=True)
    wf2.gigachat.complete.side_effect = [
        json.dumps({'items': [{'key': 'insurance_type', 'value': 'КАСКО', 'quote': 'КАСКО'}]}),
        json.dumps({'coverage_gaps': [{'title': 'Нет УТС', 'severity': 'средний', 'why': 'УТС не указана.', 'recommendation': 'Проверьте правила.', 'source_ref': 1}]}),
        'Понятное описание полиса КАСКО.',
        json.dumps({'scenarios': [{'title': 'ДТП', 'event': 'Автомобиль повреждён в ДТП на парковке.'}]}),
    ]
    res = asyncio.run(wf2.analyze(['Полис КАСКО'], 'kasko.pdf'))
    assert res['sources']
    assert res['audit']['ai_gap_audit'] is True
    assert res['audit']['coverage_gaps'][0]['title'] == 'Нет УТС'
