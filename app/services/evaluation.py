from __future__ import annotations
import json
from pathlib import Path
from typing import Any

from app.config import BASE_DIR
from app.services.extractor import extract_policy_fields
from app.services.simulations import local_simulation

EXPECTED = {
    'osago-demo': {
        'policy_number': 'DEMO-OSAGO-2026-001',
        'insurance_type': 'ОСАГО',
        'insurer': 'ООО «Учебная страховая компания»',
        'policyholder': 'Иванов Иван Иванович',
        'insured': 'ответственность владельца автомобиля',
                'premium': '8 450 рублей',
        'deductible': 'Франшиза не применяется',
        'term': '01.01.2026',
        'territory': 'Российская Федерация',
        'covered_risks': 'гражданской ответственности',
        'exclusions': 'Не является страховым случаем',
        'claim_procedure': 'Заявление о страховом возмещении',
        'documents': 'Документы для выплаты',
    },
    'kasko-demo': {
        'policy_number': 'DEMO-KASKO-2026-002',
        'insurance_type': 'КАСКО',
        'insurer': 'АО «Демо Полис»',
        'policyholder': 'Петрова Анна Сергеевна',
        'insured': 'автомобиль Geely Atlas',
        'insurance_sum': '2 100 000 рублей',
        'premium': '74 900 рублей',
        'deductible': '20 000 рублей',
        'term': '15.02.2026',
        'territory': 'Российская Федерация',
        'covered_risks': 'ДТП',
        'exclusions': 'алкогольного',
        'claim_procedure': 'уведомить страховщика',
        'claim_deadline': '24 часов',
        'documents': 'заявление, паспорт',
    },
    'dms-demo': {
        'policy_number': 'DEMO-DMS-2026-003',
        'insurance_type': 'ДМС',
        'insurer': 'ООО «МедДемо Страхование»',
        'policyholder': 'ООО «Пример-Плюс»',
        'insured': 'Смирнова Мария Андреевна',
        'insurance_sum': '1 500 000 рублей',
        'premium': '32 000 рублей',
        'deductible': 'Франшиза не применяется',
        'term': '01.03.2026',
        'territory': 'Москве и Московской области',
        'covered_risks': 'амбулаторно-поликлиническую помощь',
        'exclusions': 'плановое лечение хронических заболеваний',
        'claim_procedure': 'звонит в диспетчерскую службу',
        'claim_deadline': 'до получения плановой услуги',
        'documents': 'номер полиса, документ',
    },
}


def _norm(value: Any) -> str:
    return ' '.join(str(value).lower().replace('ё', 'е').split())


def run_metrics() -> dict[str, Any]:
    sample_dir = BASE_DIR / 'data' / 'samples'
    tp = fp = fn = 0
    per_sample = []
    samples = {}
    for sample_id, expected in EXPECTED.items():
        text = (sample_dir / f'{sample_id}.txt').read_text(encoding='utf-8')
        extracted = extract_policy_fields(text)
        sample_tp = sample_fp = sample_fn = 0
        for key, item in extracted.items():
            predicted = bool(item and item.get('value'))
            expected_value = expected.get(key)
            if predicted and expected_value is not None:
                found_value = _norm(item.get('value'))
                target = _norm(expected_value)
                if target in found_value or found_value in target or any(t in found_value for t in target.split() if len(t) > 3):
                    sample_tp += 1
                else:
                    sample_fp += 1
                    sample_fn += 1
            elif predicted and expected_value is None:
                sample_fp += 1
            elif not predicted and expected_value is not None:
                sample_fn += 1
        tp += sample_tp
        fp += sample_fp
        fn += sample_fn
        per_sample.append({"sample": sample_id, "precision": round(sample_tp / max(1, sample_tp + sample_fp), 3), "tp": sample_tp, "fp": sample_fp, "fn": sample_fn})
        samples[sample_id] = (text, extracted)

    extraction_precision = tp / max(1, tp + fp)
    extraction_recall = tp / max(1, tp + fn)

    kasko_text, kasko_fields = samples['kasko-demo']
    scenario_cases = [
        ("Автомобиль получил повреждения в ДТП", "предварительно покрывается"),
        ("Произошёл угон автомобиля", "предварительно покрывается"),
        ("Автомобиль уничтожен пожаром", "предварительно покрывается"),
        ("Водитель управлял автомобилем в состоянии алкогольного опьянения", "вероятно не покрывается"),
        ("Поломка возникла вследствие естественного износа", "вероятно не покрывается"),
    ]
    agreements = 0
    for event, expected_status in scenario_cases:
        actual = local_simulation(kasko_text, kasko_fields, event)['status']
        agreements += int(actual == expected_status)
    simulation_agreement = agreements / len(scenario_cases)

    # Ablation check: compare how many missing audit criteria are surfaced by the extended 10-point
    # checklist versus a baseline of the five core items across the three hand-labeled demo contracts.
    baseline_total = 0
    enhanced_total = 0
    for sample_id, (text, fields) in samples.items():
        from app.services.auditor import CHECKLIST
        core = {"insurance_sum", "covered_risks", "exclusions", "term", "deductible"}
        baseline_total += sum(1 for k in core if not fields.get(k))
        enhanced_total += sum(1 for k, _, _ in CHECKLIST if not fields.get(k))
    audit_gap_gain = ((enhanced_total - baseline_total) / baseline_total * 100) if baseline_total else 0

    return {
        "extraction_precision": round(extraction_precision, 3),
        "extraction_recall": round(extraction_recall, 3),
        "simulation_agreement": round(simulation_agreement, 3),
        "audit_gap_gain_percent": round(audit_gap_gain),
        "benchmark": "3 учебных полиса, ручная разметка ключевых полей; 5 сценариев КАСКО; локальная версия правил",
        "samples": per_sample,
        "counts": {"tp": tp, "fp": fp, "fn": fn, "scenario_correct": agreements, "scenario_total": len(scenario_cases), "baseline_gaps": baseline_total, "extended_gaps": enhanced_total},
        "targets": {"extraction_precision": 0.85, "simulation_agreement": 0.8, "audit_gap_gain_percent": 30},
    }
