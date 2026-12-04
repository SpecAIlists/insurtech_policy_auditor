import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.services.gigachat import GigaChatError
from app.services.workflow import PolicyWorkflow


class AvailabilityTests(unittest.TestCase):
    def test_no_model_no_report(self):
        workflow = PolicyWorkflow()
        workflow.gigachat = SimpleNamespace(configured=False)
        with self.assertRaisesRegex(GigaChatError, "GIGACHAT_API_KEY"):
            asyncio.run(workflow.analyze(["Полис"], "a.pdf"))

    def test_failure_after_first_chunk_does_not_return_partial_audit(self):
        workflow = PolicyWorkflow()
        workflow.gigachat = AsyncMock()
        workflow.gigachat.complete.side_effect = ['{"items":[]}', GigaChatError("нет связи")]
        with self.assertRaisesRegex(GigaChatError, "нет связи"):
            asyncio.run(workflow.analyze(["Фрагмент. " * 1200], "a.pdf"))
