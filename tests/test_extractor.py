import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from app.services.extractor import _claim_vehicle, extract_policy_fields
from app.services.gigachat import GigaChatError


class EvidenceTests(unittest.TestCase):
    def test_numeric_amount_below_header_is_verified(self):
        client = AsyncMock()
        client.complete.return_value = json.dumps({"items": [
            {"key": "premium", "rows": [1], "value": "7 300 руб."},
            {"key": "insurance_sum", "rows": [1], "value": "185 000 руб."},
        ]})
        page = "Взнос           Лимит\n7 300 руб.      185 000 руб."
        fields = asyncio.run(extract_policy_fields([page], client))
        self.assertEqual(fields["premium"]["value"], "7 300 руб.")
        self.assertIn("185 000 руб.", fields["insurance_sum"]["evidence"])
        with self.assertRaises(GigaChatError):
            asyncio.run(extract_policy_fields(["Взнос\nДругие условия"], client))

    def test_repeated_row_range_cannot_skip_a_qualification(self):
        client = AsyncMock()
        client.complete.return_value = json.dumps({"items": [
            {"key": "insured", "rows": [1, 3], "value": "Экран"},
        ]})
        fields = asyncio.run(extract_policy_fields(["Экран 1\nЭкран 2\nЭкран 3"], client))
        self.assertIn("Экран 2", fields["insured"]["evidence"])
        with self.assertRaises(GigaChatError):
            asyncio.run(extract_policy_fields(["Экран 1\nИсключение\nЭкран 3"], client))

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

    def test_document_heading_cannot_be_a_field_key(self):
        wrong = {"key": "Лимит на стекло", "rows": [1], "value": "Лимит на стекло"}
        valid = {"key": "insurance_sum", "rows": [1, 2], "value": "400 у.е."}
        fields = self.extract([json.dumps({"items": [item]}) for item in (wrong, valid)])
        self.assertNotIn(wrong["key"], fields)
        self.assertEqual(fields["insurance_sum"]["value"], "400 у.е.")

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

    def test_claim_vehicle_requires_unambiguous_label_and_keeps_model_verbatim(self):
        text = ("Сообщаю о повреждении/хищении ТС (ДО)\nHyundai Solaris VIN XTA2106\n"
                "(марка, модель автомобиля)\nВторой участник BMW")
        self.assertEqual(
            _claim_vehicle(["", text], []),
            [{"value": "Hyundai Solaris", "quote": "Hyundai Solaris VIN XTA2106", "pages": [2]}],
        )
        self.assertFalse(_claim_vehicle([text, text.replace("Hyundai", "Other")], []))
        self.assertFalse(_claim_vehicle([text], [1]))
        self.assertFalse(_claim_vehicle([text.split("\n", 1)[1]], []))
