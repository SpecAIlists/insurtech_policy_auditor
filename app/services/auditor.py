from __future__ import annotations
from typing import Any

CHECKLIST = [
    ("insurance_sum", "Страховая сумма / лимиты по отдельным рискам", "Без лимита трудно оценить максимальную выплату."),
    ("covered_risks", "Перечень покрываемых рисков", "Нужна проверка, входит ли конкретное событие в покрытие."),
    ("exclusions", "Исключения и основания отказа", "Именно здесь часто находятся ограничения, влияющие на выплату."),
    ("deductible", "Франшиза и порядок её применения", "Франшиза уменьшает выплату или задаёт порог участия клиента."),
    ("term", "Срок действия и периоды/условия покрытия", "Важно проверить, действовал ли договор на дату события."),
    ("territory", "Территория действия", "Покрытие может зависеть от места наступления события."),
    ("claim_procedure", "Порядок уведомления и подачи заявления", "Нарушение договорного порядка может осложнить урегулирование."),
    ("claim_deadline", "Срок уведомления о событии", "Нужно сверить срок и допустимый способ уведомления."),
    ("documents", "Список документов для выплаты", "Неполный пакет документов может задержать рассмотрение."),
    ("premium", "Размер и порядок оплаты премии", "Следует проверить оплату и последствия просрочки."),
]


def build_gap_audit(fields: dict[str, dict[str, Any] | None], retrieved_sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    gaps = []
    complete = []
    for field, label, why in CHECKLIST:
        found = fields.get(field)
        if found and found.get("value"):
            complete.append({"field": field, "label": label, "evidence": found.get("evidence", "")[:260]})
        else:
            gaps.append({
                "field": field,
                "label": label,
                "severity": "высокий" if field in {"insurance_sum", "covered_risks", "exclusions", "term"} else "средний",
                "why": why,
                "recommendation": "Проверьте полный текст правил, приложения и ключевой информационный документ (если он предусмотрен для данного продукта).",
            })
    total = len(CHECKLIST)
    enhanced_score = len(complete) / total if total else 0
    # Baseline intentionally limits itself to five core terms; enhanced audit checks the full checklist.
    baseline_fields = {"insurance_sum", "covered_risks", "exclusions", "term", "deductible"}
    baseline_found = sum(1 for key in baseline_fields if fields.get(key) and fields[key].get("value"))
    baseline_total = len(baseline_fields)
    baseline_score = baseline_found / baseline_total
    return {
        "checked": total,
        "found": len(complete),
        "missing": len(gaps),
        "completeness": round(enhanced_score * 100),
        "baseline_completeness": round(baseline_score * 100),
        "enhanced_completeness": round(enhanced_score * 100),
        "complete_fields": complete,
        "gaps": gaps,
        "note": "Отсутствие фрагмента в загруженном PDF не доказывает отсутствие условия в договоре: оно может быть вынесено в правила, приложения или отдельную программу.",
        "sources": retrieved_sources or [],
    }
