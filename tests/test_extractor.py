from pathlib import Path

from app.services.extractor import extract_policy_fields
from app.services.evaluation import run_metrics

ROOT = Path(__file__).resolve().parents[1]


def load_sample(name: str) -> str:
    return (ROOT / 'data' / 'samples' / f'{name}.txt').read_text(encoding='utf-8')


def test_kasko_core_fields_are_extracted_with_evidence():
    fields = extract_policy_fields(load_sample('kasko-demo'))
    assert fields['policy_number']['value'] == 'DEMO-KASKO-2026-002'
    assert '2 100 000' in fields['insurance_sum']['value']
    assert '20 000' in fields['deductible']['value']
    assert 'ДТП' in fields['covered_risks']['value'][0]
    assert 'алкогольного' in fields['exclusions']['value'][0]
    assert fields['insurance_sum']['evidence']


def test_three_demo_contracts_benchmark_precision_target():
    metrics = run_metrics()
    assert metrics['extraction_precision'] >= 0.85
    assert metrics['simulation_agreement'] >= 0.80
    assert metrics['audit_gap_gain_percent'] >= 30
