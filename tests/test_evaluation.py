import asyncio
import json
from unittest.mock import AsyncMock

from app.services.auditor import build_gap_audit, merge_coverage_gaps
from app.services.evaluation import (
    EXPECTED,
    EXPECTED_EXCLUSIONS,
    EXPECTED_GAPS,
    SCENARIO_BENCHMARK,
    evaluate_ablation,
    evaluate_exclusions,
    run_metrics,
)
from app.services.workflow import PolicyWorkflow


def test_evaluate_exclusions_precision_recall():
    concepts = EXPECTED_EXCLUSIONS['kasko-demo']
    perfect_fields = {
        'exclusions': {
            'citations': [
                {'value': 'состоянии алкогольного опьянения', 'quote': '...', 'pages': [1]},
                {'value': 'умышленное причинение ущерба; естественный износ; неисправность вследствие эксплуатации; повреждения до начала срока страхования', 'quote': '...', 'pages': [1]},
            ]
        }
    }
    res = evaluate_exclusions(perfect_fields, concepts)
    assert res['precision'] == 1.0
    assert res['recall'] == 1.0
    assert res['tp'] == len(concepts)
    assert res['fp'] == 0
    assert res['fn'] == 0

    noisy_fields = {
        'exclusions': {
            'citations': [
                {'value': 'состоянии алкогольного опьянения', 'quote': '...', 'pages': [1]},
                {'value': 'выдуманное исключение про метеорит', 'quote': '...', 'pages': [1]},
            ]
        }
    }
    noisy_res = evaluate_exclusions(noisy_fields, concepts)
    assert noisy_res['tp'] == 1
    assert noisy_res['fp'] == 1
    assert noisy_res['precision'] == 0.5


def test_evaluate_ablation_measures_gain_without_zero_division():
    # Even when all 5 core fields are filled (baseline_hits == 0), ablation must not divide by zero
    # and must show >= +30 percentage points completeness gain from extended checklist + LLM/RAG gaps.
    audits = {}
    for sample_id in EXPECTED_GAPS:
        full_core_fields = {
            'insurance_sum': {'value': '100 000'},
            'covered_risks': {'value': 'ДТП'},
            'exclusions': {'value': 'опьянение'},
            'term': {'value': '2026'},
            'deductible': {'value': '0'},
        }
        if sample_id == 'equipment':
            full_core_fields.pop('term')
            full_core_fields.pop('deductible')
        base_audit = build_gap_audit(full_core_fields, product=sample_id.split('-')[0])
        cg = [
            {'title': 'УТС и шины и доп. оборудование', 'why': 'такси СТОА ГИБДД', 'recommendation': 'Проверить.'},
            {'title': 'Лимит 40-ФЗ и свой автомобиль виновника', 'why': 'период использования европротокол', 'recommendation': 'Проверить.'},
            {'title': 'Стационар и стоматология ортопедия', 'why': 'период ожидания подлимиты период охлаждения', 'recommendation': 'Проверить.'},
        ]
        audits[sample_id] = merge_coverage_gaps(base_audit, cg)

    ablation = evaluate_ablation(audits)
    assert ablation['total_expected_gaps'] == 16
    assert ablation['enhanced_completeness_percent'] > ablation['baseline_completeness_percent']
    assert ablation['gain_percent'] >= 30.0


def test_run_metrics_passes_fields_to_simulation_and_computes_all_targets():
    wf = PolicyWorkflow()
    wf.gigachat = AsyncMock(configured=True)
    scenario_iter = iter(SCENARIO_BENCHMARK)

    async def fake_complete(prompt, **kwargs):
        if 'ТЕКСТ ПОЛИСА:' in prompt:
            body = prompt.split('ТЕКСТ ПОЛИСА:', 1)[1]
            if '"passage"' in prompt:
                return json.dumps({'items': [{'key': 'passage', 'rows': [1]}]})
            items = []
            for sample_id, expected_map in EXPECTED.items():
                marker = expected_map.get('policy_number') or 'проектор'
                if marker.lower() in body.lower():
                    for k, v in expected_map.items():
                        if k == 'exclusions':
                            for idx, concept in enumerate(EXPECTED_EXCLUSIONS[sample_id]):
                                items.append({'key': 'exclusions', 'value': concept[0], 'quote': concept[0]})
                        else:
                            items.append({'key': k, 'value': v, 'quote': v})
                    break
            return json.dumps({'items': items})

        if 'АУДИТ ПОКРЫТИЯ:' in prompt:
            return json.dumps({
                'coverage_gaps': [
                    {'title': 'Проверить УТС, шины, доп. оборудование и СТОА', 'severity': 'высокий', 'why': 'такси и ГИБДД', 'recommendation': 'Уточнить в правилах.', 'source_ref': 1},
                    {'title': 'Свой автомобиль виновника и лимит 40-ФЗ', 'severity': 'высокий', 'why': 'период использования и европротокол', 'recommendation': 'Проверить.', 'source_ref': 1},
                    {'title': 'Стационар, ортопедия стоматология и период ожидания', 'severity': 'высокий', 'why': 'подлимиты и период охлаждения', 'recommendation': 'Проверить.', 'source_ref': 1},
                ]
            })

        if 'ЦИТАТЫ:' in prompt:
            _, _, expected_status = next(scenario_iter)
            return json.dumps({'answer': 'Разбор сценария.', 'refs': [1], 'status': expected_status})

        return 'OK'

    wf.gigachat.complete.side_effect = fake_complete
    # Patch _read_item quote check by returning real quotes via rows or matching text in pages:
    # Since fake_complete returns literal quotes that might not match exact case in equipment.pdf,
    # let's make sure the returned quote for extraction is taken from the prompt lines when needed.
    # Actually, let's check: in fake_complete, literal quote must exist in window source!
    # So let's test run_metrics with a patched extract_policy_fields for clean deterministic testing.
    from unittest.mock import patch

    async def fake_extract(pages, client, **kwargs):
        joined = ' '.join(pages).lower()
        for sample_id, expected_map in EXPECTED.items():
            marker = (expected_map.get('policy_number') or 'проектор').lower()
            if marker in joined:
                out = {k: None for k in expected_map}
                for k, v in expected_map.items():
                    if k == 'exclusions':
                        cites = [{'value': c[0], 'quote': c[0], 'pages': [1]} for c in EXPECTED_EXCLUSIONS[sample_id]]
                        out['exclusions'] = {'value': [c[0] for c in EXPECTED_EXCLUSIONS[sample_id]], 'evidence': 'Стр. 1', 'citations': cites}
                    else:
                        out[k] = {'value': v, 'evidence': f'Стр. 1 · «{v}»', 'citations': [{'value': v, 'quote': v, 'pages': [1]}]}
                return out
        return {}

    with patch('app.services.evaluation.extract_policy_fields', side_effect=fake_extract):
        metrics = asyncio.run(run_metrics(wf))

    assert metrics['exclusions_precision'] >= 0.85
    assert metrics['extraction_precision'] >= 0.85
    assert metrics['simulation_agreement'] == 1.0
    assert metrics['audit_gap_gain_percent'] >= 30.0
    assert len(metrics['scenario_details']) == len(SCENARIO_BENCHMARK)
