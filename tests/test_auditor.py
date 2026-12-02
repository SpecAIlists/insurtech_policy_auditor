from app.services.auditor import build_gap_audit


def test_audit_marks_missing_conditions_as_checkpoints_not_legal_violations():
    fields = {
        'insurance_sum': {'value': '500 000 рублей', 'evidence': 'Лимит 500 000 рублей'},
        'covered_risks': {'value': ['ДТП'], 'evidence': 'Покрывается ДТП'},
    }
    audit = build_gap_audit(fields)
    assert audit['checked'] == 10
    assert audit['found'] == 2
    assert audit['missing'] == 8
    assert any(g['field'] == 'exclusions' for g in audit['gaps'])
    assert 'не доказывает отсутствие условия' in audit['note']
