import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from app.services.gigachat import GigaChatError
from app.services.simulations import default_scenario_items, generate_scenarios, normalize_scenarios
from app.services.workflow import PolicyWorkflow


class SimulationTests(unittest.TestCase):
    def test_no_evidence_returns_uncertain_without_guessing(self):
        workflow = PolicyWorkflow()
        workflow.gigachat = AsyncMock()
        workflow.gigachat.complete.return_value = '{"items":[]}'
        result = asyncio.run(workflow.answer(["Указан адрес офиса."], "Случился пожар", simulation=True))
        self.assertEqual(result["status"], "недостаточно данных")
        self.assertEqual(workflow.gigachat.complete.await_count, 1)

    def test_unknown_reference_is_rejected(self):
        text = "Вода не входит в перечень."
        entry = {"key": "passage", "value": text, "quote": text}
        workflow = PolicyWorkflow()
        workflow.gigachat = AsyncMock()
        workflow.gigachat.complete.side_effect = [
            json.dumps({"items": [entry]}),
            json.dumps({"answer": "Да", "refs": [2]}),
            json.dumps({"answer": "Нет", "refs": [1]}),
        ]
        result = asyncio.run(workflow.answer([text], "Покрывается ли вода?"))
        self.assertIn("Стр. 1", result["answer"])
        self.assertIn(text, result["answer"])

    def test_generate_scenarios_uses_gigachat_for_policy_conditions(self):
        client = AsyncMock()
        client.configured = True
        client.complete.return_value = json.dumps({
            "scenarios": [
                {"title": "Конденсат при перевозке", "event": "Проектор вышел из строя из-за конденсата после доставки."},
                {"title": "Кража из зала", "event": "Оборудование похищено со взломом помещения в ночное время."},
                {"title": "Падение со стойки", "event": "Проектор упал со стойки во время монтажа и разбил оптику."},
            ]
        })
        fields = {
            "insurance_type": {"value": "Страхование оборудования", "evidence": "Стр. 1 · «Страхование оборудования»"},
            "exclusions": {"value": "конденсат", "evidence": "Стр. 8 · «Конденсат не покрывается»"},
        }
        scenarios = asyncio.run(generate_scenarios(fields, client))
        self.assertEqual(len(scenarios), 3)
        self.assertEqual(scenarios[0]["title"], "Конденсат при перевозке")
        self.assertIn("Проектор", scenarios[0]["event"])
        sent_prompt = client.complete.await_args.args[0]
        self.assertIn("Страхование оборудования", sent_prompt)
        self.assertIn("Конденсат не покрывается", sent_prompt)

    def test_generate_scenarios_falls_back_on_model_error_or_invalid_json(self):
        fields = {"insurance_type": {"value": "ДМС", "evidence": "Стр. 1 · «ДМС»"}}
        failing = AsyncMock()
        failing.configured = True
        failing.complete.side_effect = GigaChatError("timeout")
        self.assertEqual(asyncio.run(generate_scenarios(fields, failing)), default_scenario_items())

        garbage = AsyncMock()
        garbage.configured = True
        garbage.complete.return_value = "Невалидный ответ без JSON"
        self.assertEqual(asyncio.run(generate_scenarios(fields, garbage)), default_scenario_items())

    def test_normalize_scenarios_deduplicates_and_caps_at_five(self):
        raw = [
            {"title": "Первый", "event": "Событие первое достаточно длинное."},
            {"title": "Дубликат", "event": "событие первое достаточно длинное."},
            {"title": "Короткий", "event": "Нет"},
            "Второй: Событие второе для проверки.",
            {"title": "Третий", "event": "Событие третье для проверки."},
            {"title": "Четвёртый", "event": "Событие четвёртое для проверки."},
            {"title": "Пятый", "event": "Событие пятое для проверки."},
            {"title": "Шестой", "event": "Событие шестое лишнее."},
        ]
        normalized = normalize_scenarios(raw)
        self.assertEqual(len(normalized), 5)
        self.assertEqual(normalized[1]["title"], "Второй")
        self.assertEqual(normalized[1]["event"], "Событие второе для проверки.")
        self.assertEqual(normalized[-1]["title"], "Пятый")

    def test_normalize_scenarios_strips_repeated_title_prefix(self):
        raw = [
            {"title": "ДТП", "event": "ДТП: автомобиль получил повреждения на парковке."},
            {"title": "Кража", "event": "Кража — имущество похищено из закрытого офиса."},
        ]
        normalized = normalize_scenarios(raw)
        self.assertEqual(normalized[0]["event"], "Автомобиль получил повреждения на парковке.")
        self.assertEqual(normalized[1]["event"], "Имущество похищено из закрытого офиса.")
