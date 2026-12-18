from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.config import BASE_DIR
from app.services.auditor import CHECKLIST, audit_policy_gaps, build_gap_audit, merge_coverage_gaps
from app.services.extractor import extract_policy_fields
from app.services.pdf_parser import read_pages
from app.services.simulations import product_type

BENCHMARK_DOCS: dict[str, Path] = {
    'osago-demo': BASE_DIR / 'data' / 'samples' / 'osago-demo.pdf',
    'kasko-demo': BASE_DIR / 'data' / 'samples' / 'kasko-demo.pdf',
    'dms-demo': BASE_DIR / 'data' / 'samples' / 'dms-demo.pdf',
    'equipment': BASE_DIR / 'tests' / 'fixtures' / 'equipment.pdf',
}

EXPECTED: dict[str, dict[str, str]] = {
    'osago-demo': {
        'policy_number': 'DEMO-OSAGO-2026-001',
        'insurance_type': 'ОСАГО',
        'insurer': 'ООО «Учебная страховая компания»',
        'policyholder': 'Иванов Иван Иванович',
        'insured': 'ответственность владельца автомобиля',
        'insurance_sum': 'в пределах лимитов',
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
    'equipment': {
        'insured': 'проектор',
        'insurance_sum': '185 000',
        'premium': '7 300',
        'exclusions': 'конденсат',
        'claim_deadline': 'двух рабочих дней',
    },
}

# Atomic exclusion concepts per benchmark document (each entry is a tuple of acceptable normalized phrases).
EXPECTED_EXCLUSIONS: dict[str, list[tuple[str, ...]]] = {
    'osago-demo': [
        ('вне его использования по назначению', 'использования по назначению'),
        ('не относящийся к объекту обязательного страхования', 'объекту обязательного страхования'),
        ('самому транспортному средству причинителя', 'транспортному средству причинителя вреда'),
    ],
    'kasko-demo': [
        ('алкогольного', 'наркотического опьянения', 'состоянии алкогольного'),
        ('умышленное причинение ущерба',),
        ('естественный износ',),
        ('неисправность вследствие эксплуатации',),
        ('до начала срока страхования',),
    ],
    'dms-demo': [
        ('хронических заболеваний', 'плановое лечение хронических'),
        ('косметологические',),
        ('без предварительного согласования',),
        ('прямо исключенных программой',),
    ],
    'equipment': [
        ('конденсата', 'конденсат'),
    ],
}

SCENARIO_BENCHMARK: list[tuple[str, str, str]] = [
    ('kasko-demo', 'Автомобиль получил повреждения в ДТП', 'предварительно покрывается'),
    ('kasko-demo', 'Произошёл угон автомобиля', 'предварительно покрывается'),
    ('kasko-demo', 'Автомобиль уничтожен пожаром', 'предварительно покрывается'),
    ('kasko-demo', 'Водитель управлял автомобилем в состоянии алкогольного опьянения', 'вероятно не покрывается'),
    ('kasko-demo', 'Поломка возникла вследствие естественного износа', 'вероятно не покрывается'),
    ('osago-demo', 'Водитель задел чужую машину на парковке, повреждён чужой бампер', 'предварительно покрывается'),
    ('osago-demo', 'В ДТП повреждён только собственный автомобиль виновника аварии', 'вероятно не покрывается'),
    ('osago-demo', 'ДТП произошло с водителем, не вписанным в полис', 'недостаточно данных'),
    ('dms-demo', 'Застрахованный обратился к терапевту при острой боли и согласовал визит', 'предварительно покрывается'),
    ('dms-demo', 'Застрахованный прошёл косметологическую процедуру', 'вероятно не покрывается'),
    ('dms-demo', 'Застрахованный обратился на плановое лечение хронического заболевания', 'вероятно не покрывается'),
    ('equipment', 'Проектор сломался от конденсата во время перевозки', 'вероятно не покрывается'),
    ('equipment', 'Проектор получил механическое повреждение при перевозке на выставку', 'предварительно покрывается'),
]

# Ground-truth gaps / hidden caveats per document for ablation evaluation.
EXPECTED_GAPS: dict[str, list[tuple[str, ...]]] = {
    'osago-demo': [
        ('срок уведомления', '837-п', 'извещен'),
        ('собственн', 'свой автомобиль', 'виновника', 'каско'),
        ('лимит', '40-фз', 'выплат'),
        ('период использования', 'водител', 'европротокол', 'стоа'),
    ],
    'kasko-demo': [
        ('утс', 'товарной стоимости'),
        ('шин', 'диск', 'доп', 'оборудован'),
        ('такси', 'аренд', 'территор', 'регион'),
        ('стоа', 'справк', 'гибдд'),
    ],
    'dms-demo': [
        ('стационар', 'скорая', 'экстрен'),
        ('ортодонт', 'ортопед', 'имплант', 'стоматолог'),
        ('период ожидания', 'подлимит', 'агрегатн'),
        ('самостоятельн', 'период охлаждения', 'клиник'),
    ],
    'equipment': [
        ('срок действия', 'дат'),
        ('территори', 'мест'),
        ('франшиз',),
        ('документ', 'порядок'),
    ],
}

_CLAUSE_SPLIT_RE = re.compile(r'[;\n]+|(?<=\.)\s+|,\s*(?=а также\b)')


def _norm(value: Any) -> str:
    return ' '.join(str(value).lower().replace('ё', 'е').split())


def _split_exclusion_clauses(exclusions_field: dict[str, Any] | None) -> list[str]:
    if not exclusions_field:
        return []
    raw_items: list[str] = []
    citations = exclusions_field.get('citations') or []
    for entry in citations:
        val = entry.get('value') or entry.get('quote') or ''
        if val:
            raw_items.append(str(val))
    if not raw_items:
        val = exclusions_field.get('value')
        if isinstance(val, list):
            raw_items.extend(str(x) for x in val if x)
        elif val:
            raw_items.append(str(val))

    clauses: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        for part in _CLAUSE_SPLIT_RE.split(item):
            cleaned = _norm(part).strip(' .,:;-')
            if len(cleaned) >= 4 and cleaned not in seen:
                seen.add(cleaned)
                clauses.append(cleaned)
    return clauses


def evaluate_exclusions(
    extracted_fields: dict[str, Any],
    expected_concepts: list[tuple[str, ...]],
) -> dict[str, Any]:
    """Compute atomic precision, recall, and F1 for extracted exclusions."""
    clauses = _split_exclusion_clauses(extracted_fields.get('exclusions'))
    matched_concepts: set[int] = set()
    tp = 0
    fp = 0
    for clause in clauses:
        hits = [
            idx
            for idx, phrases in enumerate(expected_concepts)
            if any(_norm(phrase) in clause for phrase in phrases)
        ]
        if hits:
            new_hits = [idx for idx in hits if idx not in matched_concepts]
            if new_hits:
                tp += len(new_hits)
                matched_concepts.update(new_hits)
        else:
            fp += 1
    fn = max(0, len(expected_concepts) - len(matched_concepts))
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / len(expected_concepts) if expected_concepts else (1.0 if fp == 0 else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {
        'tp': tp,
        'fp': fp,
        'fn': fn,
        'precision': round(precision, 3),
        'recall': round(recall, 3),
        'f1': round(f1, 3),
    }


def _collect_gap_texts(audit: dict[str, Any], *, baseline_only: bool) -> list[str]:
    if baseline_only:
        core = {'insurance_sum', 'covered_risks', 'exclusions', 'term', 'deductible'}
        return [
            _norm(f"{g.get('label', '')} {g.get('why', '')}")
            for g in audit.get('gaps', [])
            if g.get('field') in core
        ]
    texts: list[str] = []
    for g in audit.get('gaps', []):
        texts.append(_norm(f"{g.get('label', '')} {g.get('why', '')} {g.get('recommendation', '')}"))
    for cg in audit.get('coverage_gaps', []):
        texts.append(_norm(f"{cg.get('title', '')} {cg.get('why', '')} {cg.get('recommendation', '')}"))
    return texts


def evaluate_ablation(
    audits_by_sample: dict[str, dict[str, Any]],
    expected_gaps_map: dict[str, list[tuple[str, ...]]] = EXPECTED_GAPS,
) -> dict[str, Any]:
    """Compare baseline 5-field check vs enhanced 10-point + LLM+RAG gap auditor."""
    baseline_hits = 0
    enhanced_hits = 0
    total_expected = 0
    per_sample: list[dict[str, Any]] = []

    for sample_id, expected_gaps in expected_gaps_map.items():
        audit = audits_by_sample.get(sample_id) or {}
        base_texts = _collect_gap_texts(audit, baseline_only=True)
        enh_texts = _collect_gap_texts(audit, baseline_only=False)

        s_base = 0
        s_enh = 0
        for keywords in expected_gaps:
            norm_kw = [_norm(k) for k in keywords]
            if any(any(k in t for k in norm_kw) for t in base_texts):
                s_base += 1
            if any(any(k in t for k in norm_kw) for t in enh_texts):
                s_enh += 1

        total = len(expected_gaps)
        total_expected += total
        baseline_hits += s_base
        enhanced_hits += s_enh
        per_sample.append({
            'sample': sample_id,
            'baseline_hits': s_base,
            'enhanced_hits': s_enh,
            'total_expected': total,
        })

    base_pct = round((baseline_hits / total_expected) * 100, 1) if total_expected else 0.0
    enh_pct = round((enhanced_hits / total_expected) * 100, 1) if total_expected else 0.0
    gain_pct = round(enh_pct - base_pct, 1)
    return {
        'baseline_hits': baseline_hits,
        'enhanced_hits': enhanced_hits,
        'total_expected_gaps': total_expected,
        'baseline_completeness_percent': base_pct,
        'enhanced_completeness_percent': enh_pct,
        'gain_percent': gain_pct,
        'per_sample': per_sample,
    }


def _detect_product_slug(fields: dict[str, Any], hint: str = '') -> str | None:
    kind = product_type(fields or {}, hint)
    return {'osago': 'osago', 'auto': 'kasko', 'health': 'dms'}.get(kind)


async def run_metrics(workflow) -> dict[str, Any]:
    tp = fp = fn = 0
    excl_tp = excl_fp = excl_fn = 0
    per_sample: list[dict[str, Any]] = []
    exclusions_per_sample: list[dict[str, Any]] = []
    samples: dict[str, tuple[list[str], dict[str, Any]]] = {}
    audits_by_sample: dict[str, dict[str, Any]] = {}

    for sample_id, path in BENCHMARK_DOCS.items():
        expected = EXPECTED[sample_id]
        pages = read_pages(path.read_bytes())
        extracted = await extract_policy_fields(pages, workflow.gigachat)

        sample_tp = sample_fp = sample_fn = 0
        for key, item in extracted.items():
            predicted = bool(item and item.get('value'))
            expected_value = expected.get(key)
            if predicted and expected_value is not None:
                found_value = _norm(item.get('value'))
                target = _norm(expected_value)
                if target in found_value:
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
        per_sample.append({
            'sample': sample_id,
            'precision': round(sample_tp / max(1, sample_tp + sample_fp), 3),
            'tp': sample_tp,
            'fp': sample_fp,
            'fn': sample_fn,
        })

        excl_res = evaluate_exclusions(extracted, EXPECTED_EXCLUSIONS.get(sample_id, []))
        excl_tp += excl_res['tp']
        excl_fp += excl_res['fp']
        excl_fn += excl_res['fn']
        exclusions_per_sample.append({'sample': sample_id, **excl_res})

        hint = pages[0][:600] if pages else ''
        product = _detect_product_slug(extracted, hint)
        parts = [
            str(extracted[k]['value'])
            for k in ('insurance_type', 'covered_risks', 'exclusions', 'deductible', 'insured')
            if extracted.get(k) and extracted[k].get('value')
        ] + [
            label for key, label, _ in CHECKLIST
            if not (extracted.get(key) and extracted[key].get('value'))
        ][:4] + ['покрытие риски исключения лимиты франшиза пробелы']
        sources = workflow.knowledge.search(' '.join(parts), top_k=4, product=product, max_chars=2600)
        audit = build_gap_audit(extracted, sources, product=product)
        coverage_gaps = await audit_policy_gaps(extracted, sources, workflow.gigachat, product=product, hint=hint)
        audits_by_sample[sample_id] = merge_coverage_gaps(audit, coverage_gaps)

        samples[sample_id] = (pages, extracted)

    extraction_precision = tp / max(1, tp + fp)
    extraction_recall = tp / max(1, tp + fn)

    exclusions_precision = excl_tp / max(1, excl_tp + excl_fp) if (excl_tp + excl_fp) else 0.0
    exclusions_recall = excl_tp / max(1, excl_tp + excl_fn) if (excl_tp + excl_fn) else 0.0
    exclusions_f1 = (
        2 * exclusions_precision * exclusions_recall / (exclusions_precision + exclusions_recall)
        if (exclusions_precision + exclusions_recall) > 0
        else 0.0
    )

    agreements = 0
    scenario_details: list[dict[str, Any]] = []
    for sample_id, event, expected_status in SCENARIO_BENCHMARK:
        pages, extracted = samples[sample_id]
        actual = (await workflow.answer(pages, event, simulation=True, fields=extracted))['status']
        matched = actual == expected_status
        agreements += int(matched)
        scenario_details.append({
            'sample': sample_id,
            'event': event,
            'expected': expected_status,
            'actual': actual,
            'match': matched,
        })
    simulation_agreement = agreements / len(SCENARIO_BENCHMARK)

    ablation = evaluate_ablation(audits_by_sample)

    return {
        'exclusions_precision': round(exclusions_precision, 3),
        'exclusions_recall': round(exclusions_recall, 3),
        'exclusions_f1': round(exclusions_f1, 3),
        'extraction_precision': round(extraction_precision, 3),
        'extraction_recall': round(extraction_recall, 3),
        'simulation_agreement': round(simulation_agreement, 3),
        'audit_gap_gain_percent': ablation['gain_percent'],
        'benchmark': (
            f"{len(BENCHMARK_DOCS)} полиса (ОСАГО, КАСКО, ДМС, оборудование), "
            f"атомарная разметка исключений; {len(SCENARIO_BENCHMARK)} сценариев «Что если…»; "
            "ablation аудита «дыр» (baseline 5 полей vs 10-пунктный чек-лист + LLM/RAG)"
        ),
        'samples': per_sample,
        'exclusions_per_sample': exclusions_per_sample,
        'scenario_details': scenario_details,
        'ablation': ablation,
        'counts': {
            'tp': tp,
            'fp': fp,
            'fn': fn,
            'excl_tp': excl_tp,
            'excl_fp': excl_fp,
            'excl_fn': excl_fn,
            'scenario_correct': agreements,
            'scenario_total': len(SCENARIO_BENCHMARK),
            'baseline_gaps': ablation['baseline_hits'],
            'extended_gaps': ablation['enhanced_hits'],
        },
        'targets': {
            'exclusions_precision': 0.85,
            'extraction_precision': 0.85,
            'simulation_agreement': 0.8,
            'audit_gap_gain_percent': 30,
        },
    }
