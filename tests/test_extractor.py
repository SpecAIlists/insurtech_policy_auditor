import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from app.services.extractor import extract_policy_fields
from app.services.gigachat import GigaChatError


class EvidenceTests(unittest.TestCase):
    def extract(self, replies):
        client = AsyncMock()
        client.complete.side_effect = replies
        return asyncio.run(extract_policy_fields(["\nЛимит на стекло", "всего 400 у.е."], client))

    def test_cross_page_clause(self):
        item = {"key": "insurance_sum", "value": "400 у.е.", "quote": "Лимит на стекло всего 400 у.е."}
        fields = self.extract([json.dumps({"items": [item]})])
        self.assertEqual(fields["insurance_sum"]["citations"][0]["pages"], [1, 2])
        self.assertIsNone(fields["exclusions"])

    def test_unverified_amount_is_retried_and_fails_closed(self):
        wrong = {"key": "insurance_sum", "value": "999 у.е.", "quote": "всего 400 у.е."}
        with self.assertRaises(GigaChatError):
            self.extract([json.dumps({"items": [wrong]})] * 2)

    def test_invalid_json_can_recover(self):
        fields = self.extract(["ответ без JSON", '{"items":[]}'])
        self.assertFalse(any(fields.values()))

    def test_multiple_sublimits_retained(self):
        items = [{"key": "insurance_sum", "value": v, "quote": v} for v in ("Стекло до 100.", "Корпус до 500.")]
        client = AsyncMock()
        client.complete.return_value = json.dumps({"items": items})
        fields = asyncio.run(extract_policy_fields(["Стекло до 100.", "Корпус до 500."], client))
        self.assertEqual(fields["insurance_sum"]["value"], ["Стекло до 100.", "Корпус до 500."])

    def test_dense_fragment_retries_in_smaller_windows_with_original_pages(self):
        quote = "Береговые работы оплачивает подрядчик."
        client = AsyncMock()
        async def respond(prompt, **kwargs):
            part = prompt.split("ТЕКСТ ПОЛИСА:", 1)[1]
            if len(part) > 2900:
                return '{"items":['
            items = [{"key": "exclusions", "value": quote, "quote": quote}] if quote in part else []
            return json.dumps({"items": items})
        client.complete.side_effect = respond
        fields = asyncio.run(extract_policy_fields(["", "Другое. " * 480 + quote], client))
        self.assertEqual(fields["exclusions"]["citations"][0]["pages"], [2])
