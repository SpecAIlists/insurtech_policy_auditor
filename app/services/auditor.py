from __future__ import annotations
from typing import Any

import httpx

from app.services.extractor import FIELD_LABELS, parse_json
from app.services.gigachat import GigaChatError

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


DEFAULT_RECOMMENDATION = "Проверьте полный текст правил, приложения и ключевой информационный документ (если он предусмотрен для данного продукта)."

PRODUCT_GAP_HINTS: dict[str, dict[str, str]] = {
    "kasko": {
        "insurance_sum": "Сверьте страховую сумму с рыночной стоимостью ТС (с учётом износа) и наличие отдельных лимитов на доп. оборудование.",
        "covered_risks": "Уточните, оформлено ли полное КАСКО (ущерб + хищение) или частичное, а также покрывается ли дополнительное оборудование.",
        "exclusions": "Проверьте в правилах и особых условиях исключения по шинам, износу, короткому замыканию, УТС, такси/аренде и перевозке ТС.",
        "deductible": "Проверьте размер и тип франшизы (безусловная/условная), а также применяется ли она к каждому страховому случаю.",
        "territory": "Уточните территорию действия полиса (РФ/СНГ) и перечень регионов-исключений в особых условиях.",
        "claim_procedure": "Проверьте форму возмещения (ремонт на СТОА страховщика или выплата), обязательность предъявления ТС к осмотру и справки ГИБДД/МВД.",
        "claim_deadline": "Уточните срок уведомления страховщика и подачи заявления с документами из компетентных органов.",
        "documents": "Проверьте, какие справки ГИБДД/МВД обязательны и допускается ли обращение без справок (например, по стёклам).",
    },
    "dms": {
        "insurance_sum": "Проверьте общую агрегатную страховую сумму и отдельные годовые подлимиты по амбулатории, стационару и стоматологии.",
        "covered_risks": "Сверьте перечень услуг и список клиник в программе ДМС: амбулатория, скорая помощь, экстренный и плановый стационар.",
        "exclusions": "Проверьте исключения программы: хронические и системные заболевания, онкология, стоматологическая ортопедия/ортодонтия, лекарства и импланты.",
        "deductible": "Уточните размер франшизы (фиксированной или процентной) по видам помощи: она может действовать на амбулаторию и не применяться к экстренному стационару.",
        "term": "Проверьте дату начала действия по всем опциям — для экстренного стационара возможен отложенный старт (период ожидания).",
        "claim_procedure": "Уточните порядок согласования через пульт/гарантийное письмо и допускается ли возмещение при самостоятельной оплате.",
        "documents": "Проверьте требования к медсправкам и выпискам (диагноз, печати, заверение), а также влияние отзыва согласия на ПДн и врачебную тайну.",
    },
    "osago": {
        "insurance_sum": "Лимиты ОСАГО установлены Законом № 40-ФЗ (вред жизни/здоровью и имуществу потерпевших); проверьте, не перепутана ли сумма с КАСКО.",
        "covered_risks": "ОСАГО страхует только гражданскую ответственность перед потерпевшими и не покрывает ремонт собственного автомобиля виновника.",
        "term": "Разделяйте общий срок действия договора ОСАГО и конкретный период использования ТС, указанный в полисе.",
        "claim_procedure": "Проверьте порядок оформления ДТП (ГИБДД или европротокол, в т.ч. через ЕПГУ) и форму возмещения (ремонт на СТОА до 30 рабочих дней или выплата).",
        "claim_deadline": "Уточните срок направления извещения о ДТП и заявления страховщику по Положению Банка России № 837-П.",
        "documents": "Уточните список документов для заявления по Положению Банка России № 837-П и способ фиксации их передачи страховщику.",
    },
}

_PRODUCT_ALIASES = {
    "auto": "kasko",
    "kasko": "kasko",
    "health": "dms",
    "dms": "dms",
    "osago": "osago",
}


def build_gap_audit(
    fields: dict[str, dict[str, Any] | None],
    retrieved_sources: list[dict[str, Any]] | None = None,
    *,
    product: str | None = None,
) -> dict[str, Any]:
    normalized_product = _PRODUCT_ALIASES.get((product or "").strip().lower(), "")
    product_hints = PRODUCT_GAP_HINTS.get(normalized_product, {})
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
                "recommendation": product_hints.get(field, DEFAULT_RECOMMENDATION),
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
        "coverage_gaps": [],
        "ai_gap_audit": False,
        "product": normalized_product or "general",
    }


_AUDIT_FIELDS = (
    "insurance_type",
    "insured",
    "covered_risks",
    "exclusions",
    "insurance_sum",
    "deductible",
    "term",
    "territory",
    "claim_procedure",
    "claim_deadline",
    "documents",
)

_ALLOWED_SEVERITIES = {"высокий", "средний", "низкий"}


def _compact_policy_summary(fields: dict[str, Any], max_chars: int = 6000) -> str:
    lines: list[str] = []
    used = 0
    for key in _AUDIT_FIELDS:
        item = fields.get(key)
        if not item:
            continue
        raw_val = item.get("value") or item.get("evidence")
        if not raw_val:
            continue
        val = "; ".join(str(x) for x in raw_val) if isinstance(raw_val, list) else str(raw_val)
        label = FIELD_LABELS.get(key, key)
        line = f"- {label}: {' '.join(val.split())}"
        if used + len(line) + 1 > max_chars:
            remaining = max_chars - used
            if remaining > 80:
                lines.append(line[: remaining - 1].rstrip() + "…")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def _format_rule_excerpts(sources: list[dict[str, Any]], max_chars: int = 2400) -> str:
    parts: list[str] = []
    used = 0
    for idx, src in enumerate(sources, 1):
        text = " ".join(str(src.get("text") or "").split())
        if not text:
            continue
        title = str(src.get("source") or "Справочный материал").strip()
        entry = f"[{idx}] ({title}) {text}"
        if used + len(entry) + 2 > max_chars:
            remaining = max_chars - used
            if not parts and remaining > 100:
                parts.append(entry[: remaining - 1].rstrip() + "…")
            break
        parts.append(entry)
        used += len(entry) + 2
    return "\n\n".join(parts)


async def audit_policy_gaps(
    fields: dict[str, Any],
    retrieved_sources: list[dict[str, Any]],
    client: Any,
    *,
    product: str | None = None,
    hint: str = "",
) -> list[dict[str, Any]]:
    """Compare extracted policy terms against public insurance rules to surface coverage gaps."""
    if not fields or not any(fields.values()) or not retrieved_sources:
        return []
    if not getattr(client, "configured", True):
        return []

    policy_summary = _compact_policy_summary(fields)
    rules_text = _format_rule_excerpts(retrieved_sources)
    if not policy_summary or not rules_text:
        return []

    product_label = _PRODUCT_ALIASES.get((product or "").strip().lower(), product or "не определён")
    prompt = (
        "АУДИТ ПОКРЫТИЯ:\n"
        "Ты агент-аудитор «дыр» страхового покрытия. Сравни извлечённые условия конкретного полиса "
        "с базой публичных правил страхования и найди до 6 содержательных пробелов, скрытых ограничений, "
        "недостающих рисков/подлимитов или важных оговорок, которых не хватает в покрытии.\n"
        "Правила:\n"
        "- Не придумывай факты о полисе: опирайся только на ИЗВЛЕЧЁННЫЕ УСЛОВИЯ и БАЗУ ПУБЛИЧНЫХ ПРАВИЛ.\n"
        "- Если условие явно есть в полисе, не записывай его в дыры.\n"
        "- Не дублируй очевидные пустые поля, если по ним уже нечего добавить.\n"
        "- Для каждого пробела укажи severity ('высокий', 'средний' или 'низкий') и source_ref (целый номер [N] из базы правил).\n"
        '- Верни строго JSON без пояснений: {"coverage_gaps":[{"title":"...","severity":"высокий|средний|низкий","why":"...","recommendation":"...","source_ref":1}]}\n'
        f"Продукт: {product_label}\n"
        "ИЗВЛЕЧЁННЫЕ УСЛОВИЯ:\n"
        f"{policy_summary}\n\n"
        "БАЗА ПУБЛИЧНЫХ ПРАВИЛ:\n"
        f"{rules_text}"
    )
    if hint and len(prompt) < 8800:
        prompt += f"\nКонтекст начала документа: {' '.join(hint[:240].split())}"

    try:
        raw = await client.complete(prompt, temperature=0, max_tokens=1100)
        parsed = parse_json(raw)
        raw_gaps = parsed.get("coverage_gaps") if isinstance(parsed, dict) else parsed
        if not isinstance(raw_gaps, list):
            return []
    except (GigaChatError, httpx.RequestError, ValueError, KeyError, TypeError):
        return []

    validated: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for item in raw_gaps:
        if not isinstance(item, dict):
            continue
        title = " ".join(str(item.get("title") or "").split())
        why = " ".join(str(item.get("why") or "").split())
        recommendation = " ".join(str(item.get("recommendation") or "").split())
        if not title or not why or not recommendation:
            continue
        key = title.casefold()
        if key in seen_titles:
            continue
        seen_titles.add(key)

        sev_raw = str(item.get("severity") or "").strip().lower()
        severity = sev_raw if sev_raw in _ALLOWED_SEVERITIES else "средний"

        source_title = ""
        source_url = ""
        ref = item.get("source_ref")
        if isinstance(ref, str) and ref.strip().isdecimal():
            ref = int(ref.strip())
        if type(ref) is int and 1 <= ref <= len(retrieved_sources):
            src = retrieved_sources[ref - 1]
            source_title = str(src.get("source") or "").strip()
            url = str(src.get("url") or "").strip()
            if url.startswith(("https://", "http://")):
                source_url = url

        validated.append({
            "title": title[:160],
            "severity": severity,
            "why": why[:400],
            "recommendation": recommendation[:400],
            "source": source_title,
            "source_url": source_url,
        })
        if len(validated) >= 6:
            break

    return validated


def merge_coverage_gaps(audit: dict[str, Any], coverage_gaps: list[dict[str, Any]]) -> dict[str, Any]:
    """Attach LLM+RAG coverage gaps onto an existing structural gap audit dict."""
    updated = dict(audit)
    gaps = list(coverage_gaps or [])
    updated["coverage_gaps"] = gaps
    updated["ai_gap_audit"] = bool(gaps)
    return updated
