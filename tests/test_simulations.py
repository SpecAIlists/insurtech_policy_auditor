import asyncio
import json
import unittest
from unittest.mock import AsyncMock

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
