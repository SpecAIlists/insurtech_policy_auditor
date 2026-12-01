from pathlib import Path

from app.services.extractor import extract_policy_fields
from app.services.simulations import local_simulation

ROOT = Path(__file__).resolve().parents[1]


def test_five_kasko_scenarios_match_labeled_demo_expectations():
    text = (ROOT / 'data' / 'samples' / 'kasko-demo.txt').read_text(encoding='utf-8')
    fields = extract_policy_fields(text)
    cases = [
        ('Автомобиль получил повреждения в ДТП', 'предварительно покрывается'),
        ('Произошёл угон автомобиля', 'предварительно покрывается'),
        ('Автомобиль уничтожен пожаром', 'предварительно покрывается'),
        ('Водитель управлял автомобилем в состоянии алкогольного опьянения', 'вероятно не покрывается'),
        ('Поломка возникла вследствие естественного износа', 'вероятно не покрывается'),
    ]
    for event, expected in cases:
        assert local_simulation(text, fields, event)['status'] == expected
