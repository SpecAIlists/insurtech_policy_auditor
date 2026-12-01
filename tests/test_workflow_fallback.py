import asyncio
from types import SimpleNamespace

from app.services.workflow import PolicyWorkflow


def test_no_api_key_returns_warning_and_local_answer():
    workflow = PolicyWorkflow()
    workflow.gigachat = SimpleNamespace(configured=False)
    sample = (
        "ДОГОВОР КАСКО. Страховая сумма 1 000 000 рублей. "
        "Покрываются ДТП и угон. Исключение: управление в состоянии опьянения."
    )

    result = asyncio.run(workflow.analyze(sample, 'sample.pdf'))
    assert result['ai_enabled'] is False
    assert 'GIGACHAT_API_KEY' in result['ai_warning']
    assert 'Покрываются ДТП и угон' in result['narrative']

    answer = asyncio.run(workflow.answer_question(
        sample,
        {'covered_risks': {'value': 'ДТП и угон', 'evidence': 'Покрываются ДТП и угон'}},
        'Покрываются ли риски ДТП?',
    ))
    assert answer['ai_enabled'] is False
    assert answer['ai_warning']
    assert 'ДТП и угон' in answer['answer']


def test_configured_gigachat_is_used_for_policy_explanation():
    class FakeGigaChat:
        configured = True

        def __init__(self):
            self.called = False

        async def complete(self, prompt, max_tokens=1300):
            self.called = True
            assert 'ТЕКСТ ПОЛИСА' in prompt
            return 'Расшифровка от GigaChat для теста.'

    workflow = PolicyWorkflow()
    fake_client = FakeGigaChat()
    workflow.gigachat = fake_client
    sample = 'ДОГОВОР КАСКО. Покрываются ДТП и угон. Страховая сумма 1 000 000 рублей.'

    result = asyncio.run(workflow.analyze(sample, 'sample.pdf'))
    assert fake_client.called is True
    assert result['ai_enabled'] is True
    assert result['narrative'] == 'Расшифровка от GigaChat для теста.'
    assert result['ai_warning'] is None
