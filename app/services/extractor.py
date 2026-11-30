"""Rule-based extraction of key policy fields; every extracted value keeps a source quote."""
from __future__ import annotations

import re
from typing import Any


FIELD_LABELS = {
    "policy_number": "Номер полиса",
    "insurance_type": "Вид страхования",
    "insurer": "Страховщик",
    "policyholder": "Страхователь",
    "insured": "Застрахованное лицо / объект",
    "insurance_sum": "Страховая сумма / лимит",
    "premium": "Страховая премия",
    "deductible": "Франшиза",
    "term": "Срок действия",
    "territory": "Территория действия",
    "covered_risks": "Что покрывается",
    "exclusions": "Исключения",
    "claim_procedure": "Порядок обращения за выплатой",
    "claim_deadline": "Срок уведомления о событии",
    "documents": "Документы для выплаты",
}


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip(" \t\r\n:;,.—-")


def _snippet(text: str, match: re.Match[str], radius: int = 110) -> str:
    start = max(0, match.start() - radius)
    end = min(len(text), match.end() + radius)
    return _clean(text[start:end])


def _first(text: str, patterns: list[str], flags: int = re.I | re.S) -> dict[str, Any] | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags)
        if match:
            value = _clean(match.group(1)) if match.lastindex else _clean(match.group(0))
            if value:
                return {"value": value[:240], "evidence": _snippet(text, match)}
    return None


def _paragraph_hits(text: str, patterns: list[str], limit: int = 6) -> dict[str, Any] | None:
    hits: list[str] = []
    for paragraph in re.split(r"\n+|(?<=[.!?])\s+(?=[А-ЯЁ0-9])", text):
        p = _clean(paragraph)
        if p and p.isupper() and len(p) < 100:
            continue
        if p and any(re.search(pattern, p, re.I) for pattern in patterns):
            if p not in hits:
                hits.append(p[:420])
        if len(hits) >= limit:
            break
    if not hits:
        return None
    return {"value": hits, "evidence": "\n".join(hits[:3])}


def extract_policy_fields(text: str) -> dict[str, dict[str, Any] | None]:
    flat = re.sub(r"[ \t]+", " ", text)
    fields: dict[str, dict[str, Any] | None] = {}

    fields["policy_number"] = _first(flat, [
        r"(?:полис|договор)(?:\s+[А-ЯЁа-яёA-Za-z-]+){0,2}\s*(?:№|N|номер)\s*([А-ЯЁA-Z0-9\-/]{4,})",
        r"(?:№|N)\s*полиса\s*([А-ЯЁA-Z0-9\-/]{4,})",
    ])
    fields["insurance_type"] = _first(flat, [
        r"(ОСАГО|КАСКО|ДМС|добровольн\w+ медицинск\w+ страхован\w+|страхован\w+ имущества)",
    ])
    fields["insurer"] = _first(flat, [
        r"(?:страховщик|страховая компания)\s*[:—-]?\s*([^\n.;]{3,100})",
    ])
    fields["policyholder"] = _first(flat, [
        r"страхователь\s*[:—-]?\s*([^\n;]{3,100})",
    ])
    fields["insured"] = _first(flat, [
        r"(?:застрахованное лицо\s*/?\s*объект|объект страхования|застрахованный объект|транспортное средство)\s*[:—-]?\s*([^\n.;]{3,160})",
    ])
    fields["insurance_sum"] = _first(flat, [
        r"(?:страховая сумма|лимит ответственности|лимит выплаты)\s*(?:составляет|установлен|[:—-])?\s*([\d\s.,]+\s*(?:руб(?:лей|ля|\.)?|₽|млн\.? руб\.?|тыс\.? руб\.?))",
        r"(?:до|не более)\s*([\d\s.,]+\s*(?:руб(?:лей|ля|\.)?|₽))",
    ])
    fields["premium"] = _first(flat, [
        r"(?:страховая премия|стоимость полиса)\s*(?:составляет|[:—-])?\s*([\d\s.,]+\s*(?:руб(?:лей|ля|\.)?|₽))",
    ])
    fields["deductible"] = _first(flat, [
        r"(франшиза не применяется)",
        r"(без франшизы)",
        r"(безусловная франшиза\s+(?:составляет|—|-)\s*[^\n.;]{1,100})",
        r"франшиза\s*(?:составляет|[:—-])\s*([^\n.;]{1,100})",
    ])
    fields["term"] = _first(flat, [
        r"(?:срок действия|период страхования|действует)\s*[:—-]?\s*(?:с\s*)?(\d{1,2}[./]\d{1,2}[./]\d{4}\s*(?:по|—|–|-|до)\s*\d{1,2}[./]\d{1,2}[./]\d{4})",
        r"(с\s*\d{1,2}[./]\d{1,2}[./]\d{4}\s*(?:по|—|–|-|до)\s*\d{1,2}[./]\d{1,2}[./]\d{4})",
    ])
    fields["territory"] = _first(flat, [
        r"(?:территория действия|территория страхования)\s*[:—-]?\s*([^\n.;]{2,120})",
    ])
    fields["covered_risks"] = _paragraph_hits(text, [
        r"покрыва(?:ет|ются)", r"страховые риски", r"страховым случаем является",
        r"страхование от", r"включает риск", r"медицинск\w+ помощь",
    ])
    fields["exclusions"] = _paragraph_hits(text, [
        r"\bисключени(?:е|я|й|ям|ями|ях)\b", r"не является страховым случаем", r"не покрыва(?:ется|ются)",
        r"не подлежит возмещению", r"отказ в выплате", r"не распространяется",
    ])
    fields["claim_procedure"] = _paragraph_hits(text, [
        r"уведомить страховщик", r"обратиться к страховщик", r"заявлени\w+ о страховом событии",
        r"заявлени\w+ о страховом возмещени", r"подается страховщику", r"подаётся страховщику",
        r"порядок урегулирован", r"сообщить о событии", r"звонит в диспетчерскую службу",
    ], limit=4)
    fields["claim_deadline"] = _first(flat, [
        r"(?:уведомить|сообщить|обратиться)[^\n.]{0,100}?(?:в течение|не позднее)\s*([^\n.;]{1,70})",
        r"(?:срок уведомления|срок обращения)\s*[:—-]?\s*([^\n.;]{1,70})",
    ])
    fields["documents"] = _paragraph_hits(text, [
        r"документ\w+ необходим", r"представить следующ\w+ документ", r"перечень документов",
        r"заявлени\w+ о выплат", r"справк\w+ из", r"документы для выплаты",
        r"для выплаты представить", r"для организации помощи", r"документы.*представить",
    ], limit=5)
    return fields


def fields_as_plain_values(fields: dict[str, dict[str, Any] | None]) -> dict[str, Any]:
    return {key: (value.get("value") if value else None) for key, value in fields.items()}
