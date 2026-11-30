from __future__ import annotations
import re
from typing import Any

DEFAULT_SCENARIOS = [
    "ДТП: автомобиль получил повреждения при столкновении с другим автомобилем.",
    "Угон: застрахованный автомобиль похищен неизвестными лицами.",
    "Залив: квартиру повредило из-за протечки у соседей сверху.",
    "Пожар: имущество повреждено в результате пожара.",
    "Медицинский случай: застрахованному требуется консультация врача и обследование.",
]


def _text_value(fields: dict[str, dict[str, Any] | None], key: str) -> str:
    found = fields.get(key)
    if not found:
        return ""
    value = found.get("value", "")
    if isinstance(value, list):
        return " ".join(value)
    return str(value)


def local_simulation(policy_text: str, fields: dict[str, dict[str, Any] | None], event: str) -> dict[str, Any]:
    corpus = (policy_text or "").lower()
    event_l = event.lower()
    exclusions = _text_value(fields, "exclusions").lower()
    covered = _text_value(fields, "covered_risks").lower()

    exclusion_terms = ["алкогол", "умышлен", "грубая неосторожность", "износ", "военные действия", "террорист", "не по назначению"]
    direct_exclusion = next((term for term in exclusion_terms if term in event_l and term in (corpus + " " + exclusions)), None)
    if direct_exclusion:
        status = "вероятно не покрывается"
        confidence = 0.68
        explanation = f"В тексте полиса найдено ограничение, связанное с формулировкой «{direct_exclusion}». Сверьте полный пункт исключений и фактические обстоятельства."
    else:
        event_keywords = {
            "дтп": ["дтп", "столкнов", "авари", "поврежден"],
            "угон": ["угон", "хищен", "краж"],
            "залив": ["залив", "протеч", "вод"],
            "пожар": ["пожар", "огн", "задым"],
            "медицинский": ["медицин", "врач", "обследован", "лечен", "медицинск"],
        }
        label = next((name for name in event_keywords if any(x in event_l for x in event_keywords[name])), None)
        related = event_keywords.get(label, []) if label else []
        matched_coverage = any(term in covered or term in corpus for term in related)
        if matched_coverage:
            status = "предварительно покрывается"
            confidence = 0.62
            explanation = "В договоре найдено совпадение с описанием риска. Нужно дополнительно проверить лимит, франшизу, территорию и исключения."
        elif not covered:
            status = "недостаточно данных"
            confidence = 0.35
            explanation = "Не удалось надёжно извлечь раздел о покрываемых рисках. Нужны правила страхования и приложения к полису."
        else:
            status = "недостаточно данных"
            confidence = 0.42
            explanation = "Явное условие о покрытии этого события не найдено. Отсутствие совпадения в извлечённом тексте не означает автоматический отказ."

    exclusions_text = _text_value(fields, "exclusions")
    return {
        "event": event,
        "status": status,
        "confidence": confidence,
        "explanation": explanation,
        "relevant_coverage": _text_value(fields, "covered_risks")[:900],
        "relevant_exclusions": exclusions_text[:900],
        "next_steps": [
            "Найдите точный пункт правил и проверьте, относится ли событие к страховому случаю.",
            "Сверьте дату, территорию, лимит и размер франшизы.",
            "Соберите документы и уведомите страховщика способом и в срок, указанными в договоре.",
        ],
        "disclaimer": "Это учебная предварительная симуляция, а не решение страховщика и не юридическое заключение.",
    }
