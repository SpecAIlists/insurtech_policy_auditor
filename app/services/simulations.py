from __future__ import annotations

import logging
from typing import Any

import httpx

from app.services.extractor import FIELD_LABELS, parse_json
from app.services.gigachat import GigaChatError

logger = logging.getLogger("polis_ponyatno")

DEFAULT_SCENARIOS = [
    "ДТП: автомобиль получил повреждения при столкновении с другим автомобилем.",
    "Угон: застрахованный автомобиль похищен неизвестными лицами.",
    "Залив: квартиру повредило из-за протечки у соседей сверху.",
    "Пожар: имущество повреждено в результате пожара.",
    "Медицинский случай: застрахованному требуется консультация врача и обследование.",
]

STATUSES = ("предварительно покрывается", "вероятно не покрывается", "недостаточно данных")


def _strip_title_prefix(title: str, event: str) -> str:
    """Remove a duplicated 'Title:' or 'Title —' prefix from the scenario text."""
    clean_title = title.strip()
    clean_event = event.strip()
    if not clean_title or not clean_event:
        return clean_event
    low_title = clean_title.lower()
    low_event = clean_event.lower()
    if low_event.startswith(low_title):
        after = clean_event[len(clean_title):]
        if after and after[0] in (" ", ":", "—", "–", "-", "."):
            stripped_after = after.lstrip(" ")
            if stripped_after and stripped_after[0] in (":", "—", "–", "-", "."):
                rest = stripped_after.lstrip(" :—–-.")
                if len(rest) >= 10:
                    return rest[0].upper() + rest[1:]
    return clean_event


def _split_scenario_text(text: str) -> dict[str, str]:
    clean = " ".join(str(text or "").split())
    if ":" in clean:
        head, tail = clean.split(":", 1)
        title = head.strip()
        body = tail.strip()
        if 2 <= len(title) <= 48 and len(body) >= 10:
            body = body[0].upper() + body[1:]
            return {"title": title, "event": body}
    title = clean if len(clean) <= 56 else f"{clean[:53].rstrip()}…"
    return {"title": title, "event": clean}


def default_scenario_items() -> list[dict[str, str]]:
    """Return fallback What-if scenarios in structured title+event format."""
    return [_split_scenario_text(item) for item in DEFAULT_SCENARIOS]


def normalize_scenarios(raw_scenarios: Any, limit: int = 5) -> list[dict[str, str]]:
    """Validate and normalize scenario objects returned by the LLM or fallback."""
    if isinstance(raw_scenarios, dict):
        raw_scenarios = raw_scenarios.get("scenarios")
    if not isinstance(raw_scenarios, list):
        return []

    items: list[dict[str, str]] = []
    seen_events: set[str] = set()
    for entry in raw_scenarios:
        if isinstance(entry, dict):
            raw_event = entry.get("event") or entry.get("description") or entry.get("scenario") or ""
            raw_title = entry.get("title") or entry.get("label") or ""
            event = " ".join(str(raw_event).split())
            title = " ".join(str(raw_title).split())
            if not event and title:
                event = title
            if not title and event:
                parsed = _split_scenario_text(event)
                title, event = parsed["title"], parsed["event"]
            else:
                event = _strip_title_prefix(title, event)
        elif isinstance(entry, str):
            parsed = _split_scenario_text(entry)
            title, event = parsed["title"], parsed["event"]
        else:
            continue

        if len(event) < 2 or event.casefold() in {"да", "нет"}:
            continue
        event = event[:500]
        title = (title or event)[:80]
        key = event.lower()
        if key in seen_events:
            continue
        seen_events.add(key)
        items.append({"title": title, "event": event})
        if len(items) >= limit:
            break
    return items


def _build_policy_context(fields: dict[str, Any], limit: int = 12000) -> str:
    priority = (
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
        "insurer",
        "policyholder",
        "policy_number",
        "premium",
    )
    ordered_keys = [k for k in priority if k in fields] + [k for k in fields if k not in priority]
    lines: list[str] = []
    total = 0
    for key in ordered_keys:
        item = fields.get(key)
        if not item:
            continue
        text = item.get("evidence") or item.get("value")
        if not text:
            continue
        if isinstance(text, list):
            text = "; ".join(str(x) for x in text)
        label = FIELD_LABELS.get(key, key)
        chunk = f"{label}: {text}"
        if total + len(chunk) > limit:
            remaining = limit - total
            if remaining > 120:
                lines.append(chunk[:remaining])
            break
        lines.append(chunk)
        total += len(chunk) + 1
    return "\n".join(lines)


async def generate_scenarios(fields: dict[str, Any], client) -> list[dict[str, str]]:
    """Ask GigaChat to propose 5 What-if scenarios tailored to the parsed policy."""
    context = _build_policy_context(fields)
    if not context or not getattr(client, "configured", True):
        return default_scenario_items()

    prompt = (
        "На основе извлечённых условий конкретного страхового полиса предложи 5 реалистичных "
        'сценариев для симуляции «Что если…», чтобы пользователь мог проверить работу именно этого договора.\n'
        "Требования:\n"
        "- Учитывай вид страхования, застрахованный объект/лицо, покрываемые риски, исключения, территорию, сроки и лимиты из данных ниже.\n"
        "- Включи как вероятные страховые случаи из покрытия полиса, так и пограничные ситуации или случаи под возможным исключением.\n"
        "- Не придумывай чужие риски (например, ДТП или угон, если полис не про автомобиль).\n"
        "- Каждый title — короткое название (2–5 слов); каждый event — одно конкретное предложение от 20 до 180 символов.\n"
        "- Описывай только обстоятельства. Не включай вывод о покрытии или выплате, имена, номера и марки. "
        "Используй слова «застрахованный», «застрахованное имущество», чтобы событие можно было проверить и по другому договору.\n"
        'Верни строго JSON без пояснений: {"scenarios":[{"title":"...","event":"..."}]}\n'
        "УСЛОВИЯ ПОЛИСА:\n"
        + context
    )
    try:
        raw = await client.complete(prompt, temperature=0.3, max_tokens=900)
        parsed = parse_json(raw)
        scenarios = normalize_scenarios(parsed, limit=5)
        if scenarios:
            return scenarios
    except (GigaChatError, httpx.RequestError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Failed to generate GigaChat What-if scenarios; using defaults: %s", exc)
    return default_scenario_items()
