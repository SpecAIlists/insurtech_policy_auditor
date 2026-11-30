from __future__ import annotations

import re
from typing import Any, TypedDict

from app.services.auditor import build_gap_audit
from app.services.extractor import extract_policy_fields
from app.services.gigachat import GigaChatClient
from app.services.rag import KnowledgeBase


class PolicyState(TypedDict, total=False):
    policy_text: str
    file_name: str
    fields: dict[str, Any]
    sources: list[dict[str, Any]]
    audit: dict[str, Any]
    narrative: str
    ai_enabled: bool
    error: str
    warning: str


class PolicyWorkflow:
    def __init__(self) -> None:
        self.knowledge = KnowledgeBase()
        self.gigachat = GigaChatClient()
        self.graph = self._build_graph()

    def _extract_node(self, state: PolicyState) -> PolicyState:
        return {"fields": extract_policy_fields(state.get('policy_text', ''))}

    def _retrieve_node(self, state: PolicyState) -> PolicyState:
        text = state.get('policy_text', '')
        fields = state.get('fields', {})
        insurance_type = (fields.get('insurance_type') or {}).get('value', '') if isinstance(fields.get('insurance_type'), dict) else ''
        query = f"{insurance_type} страховое покрытие исключения страховая сумма франшиза порядок выплаты {text[:1800]}"
        sources = self.knowledge.search(query, top_k=4)
        return {"sources": sources, "audit": build_gap_audit(fields, sources)}

    async def _llm_node(self, state: PolicyState) -> PolicyState:
        if not self.gigachat.configured:
            return {
                "ai_enabled": False,
                "narrative": self._local_narrative(state),
                "warning": (
                    "GigaChat не настроен: в .env не задан GIGACHAT_API_KEY. "
                    "Выполнен локальный анализ по тексту PDF и контрольным правилам."
                ),
            }
        fields = state.get('fields', {})
        audit = state.get('audit', {})
        evidence = "\n".join(f"[{s['source']}] {s['text']}\nИсточник: {s['url']}" for s in state.get('sources', []))
        prompt = (
            "Сделай понятную расшифровку полиса в 4 коротких блоках: что застраховано; лимиты/франшиза/срок; "
            "важные исключения и действия клиента; что нужно уточнить. Не утверждай, что событие точно будет оплачено. "
            "Каждый факт привязывай к извлечённым полям или цитате. Общие нормы помечай как справочный контекст.\n\n"
            f"ИМЯ ФАЙЛА: {state.get('file_name', 'полис')}\n"
            f"ИЗВЛЕЧЁННЫЕ ПОЛЯ: {fields}\n"
            f"АУДИТ ПРОБЕЛОВ: {audit.get('gaps', [])}\n"
            f"ТЕКСТ ПОЛИСА (фрагмент):\n{state.get('policy_text', '')[:8000]}\n\n"
            f"СПРАВОЧНЫЕ ИСТОЧНИКИ:\n{evidence[:5000]}"
        )
        try:
            narrative = await self.gigachat.complete(prompt, max_tokens=1500)
            return {"ai_enabled": True, "narrative": narrative}
        except Exception as exc:
            error = str(exc)[:350]
            return {
                "ai_enabled": False,
                "narrative": self._local_narrative(state),
                "error": error,
                "warning": f"Не удалось получить ответ GigaChat ({error}). Выполнен локальный анализ.",
            }

    @staticmethod
    def _local_narrative(state: PolicyState) -> str:
        fields = state.get('fields', {})
        def val(key: str) -> str:
            item = fields.get(key)
            if not item:
                return "не найдено в загруженном тексте"
            value = item.get('value')
            return "; ".join(value) if isinstance(value, list) else str(value)
        return (
            "**Что застраховано.** " + val('covered_risks') + "\n\n"
            "**Лимиты, срок и франшиза.** Страховая сумма: " + val('insurance_sum') + ". Срок: " + val('term') + ". Франшиза: " + val('deductible') + ".\n\n"
            "**Исключения.** " + val('exclusions') + "\n\n"
            "**Что проверить.** Сверьте извлечённые условия с полными правилами страхования, приложениями и программой. Отсутствие условия в распознанном фрагменте не означает, что его нет в полном договоре."
        )

    def _build_graph(self):
        try:
            from langgraph.graph import END, StateGraph
            builder = StateGraph(PolicyState)
            builder.add_node('extract', self._extract_node)
            builder.add_node('retrieve', self._retrieve_node)
            builder.add_node('explain', self._llm_node)
            builder.set_entry_point('extract')
            builder.add_edge('extract', 'retrieve')
            builder.add_edge('retrieve', 'explain')
            builder.add_edge('explain', END)
            return builder.compile()
        except Exception:
            return None

    async def analyze(self, policy_text: str, file_name: str) -> dict[str, Any]:
        initial: PolicyState = {"policy_text": policy_text, "file_name": file_name}
        if self.graph is not None:
            state = await self.graph.ainvoke(initial)
        else:
            state = self._extract_node(initial)
            state.update(self._retrieve_node({**initial, **state}))
            state.update(await self._llm_node({**initial, **state}))
        return {
            "file_name": file_name,
            "fields": state.get('fields', {}),
            "audit": state.get('audit', {}),
            "sources": state.get('sources', []),
            "narrative": state.get('narrative', ''),
            "ai_enabled": state.get('ai_enabled', False),
            "ai_error": state.get('error'),
            "ai_warning": state.get('warning'),
            "rag_backend": self.knowledge.backend,
        }

    async def answer_question(self, policy_text: str, fields: dict[str, Any], question: str) -> dict[str, Any]:
        sources = self.knowledge.search(question + " " + policy_text[:1500], top_k=4)
        if self.gigachat.configured:
            source_text = "\n".join(f"{s['source']}: {s['text']} ({s['url']})" for s in sources)
            prompt = (
                "Ответь на вопрос пользователя по тексту полиса. Сначала опирайся на полис, затем на справочные источники. "
                "Отмечай, что не найдено, не додумывай, ссылайся на точные формулировки и не выдавай юридическое заключение.\n\n"
                f"ВОПРОС: {question}\nПОЛЯ: {fields}\nТЕКСТ ПОЛИСА:\n{policy_text[:10000]}\n\nИСТОЧНИКИ:\n{source_text[:3500]}"
            )
            try:
                answer = await self.gigachat.complete(prompt, max_tokens=1000)
                return {"answer": answer, "ai_enabled": True, "sources": sources}
            except Exception as exc:
                error = str(exc)[:300]
                warning = f"Не удалось обратиться к GigaChat ({error}). Ответ сформирован локально."
        else:
            error = None
            warning = "GigaChat не настроен: задайте GIGACHAT_API_KEY в .env. Ответ сформирован локально."
        # Safe local fallback: surface matched evidence rather than fabricate an answer.
        terms = set(re.findall(r"[а-яёa-z0-9]{3,}", question.lower()))
        candidates = []
        for key, item in fields.items():
            if not item:
                continue
            val = item.get('value')
            blob = str(val).lower()
            overlap = len(terms & set(re.findall(r"[а-яёa-z0-9]{3,}", blob)))
            if overlap:
                candidates.append((overlap, key, item))
        candidates.sort(reverse=True, key=lambda x: x[0])
        if candidates:
            _, key, item = candidates[0]
            answer = f"В извлечённом тексте найден раздел «{key}»: {item.get('value')}\n\nФрагмент-основание: «{item.get('evidence', '')}»"
        else:
            answer = "В извлечённых полях прямой ответ не найден. Проверьте полный текст правил страхования и приложений; загруженный PDF может содержать не все документы договора."
        return {
            "answer": answer,
            "ai_enabled": False,
            "ai_error": error,
            "ai_warning": warning,
            "sources": sources,
        }
