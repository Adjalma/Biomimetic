from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from kuma_native.gps_audit_policy import CRITERIA, AuditPolicy, apply_audit_policy, load_audit_policies, select_audit_policy


def policy(**kwargs):
    return AuditPolicy(contract='FICT-TESTE', family='dutos', source='Procedimento fictício rev. 1',
                       procedures='A ET deve indicar o controle de segurança.\n', rules=[{
                           'opinion': 'p3_checklist', 'criterion': 'd',
                           'rule_quote': 'A ET deve indicar o controle de segurança.',
                           'operation': 'required_clause', 'sections': ['7'], 'clauses': ['Controle de segurança confirmado.'],
                       }], **kwargs)


def packet():
    return {'id': 'p3_checklist', 'status': 'partial', 'findings': [], 'criteria': [
        {'id': 'd', 'title': 'SMS', 'result': 'pending', 'evidence': []},
    ]}


def test_review_policy_matches_literal_clause_outside_fenced_examples():
    et = {'content': {'sections': [{'number': '7', 'content': 'Controle de segurança confirmado.'}]}}
    row = packet()
    apply_audit_policy(policy(), et, [row])
    assert row['status'] == 'complete' and row['criteria'][0]['result'] == 'verified'
    assert row['criteria'][0]['rule']['quote'] == 'A ET deve indicar o controle de segurança.'
    altered = deepcopy(et)
    altered['content']['sections'][0]['content'] = '```\nControle de segurança confirmado.\n```'
    row = packet()
    apply_audit_policy(policy(), altered, [row])
    assert row['criteria'][0]['result'] == 'finding' and row['criteria'][0]['severity'] == 'ALTA'


def test_partial_policy_does_not_close_unmapped_criteria_or_overwrite_findings():
    et = {'content': {'sections': [{'number': '7', 'content': 'Controle de segurança confirmado.'}]}}
    row = packet()
    row['criteria'][0]['result'] = 'finding'
    row['criteria'].append({'id': 'a', 'title': 'Escopo', 'result': 'verified'})
    apply_audit_policy(policy(), et, [row])
    assert row['criteria'][0]['result'] == 'finding'
    assert row['status'] == 'partial' and row['pending'] == ['Escopo']


def test_policy_rejects_rule_without_literal_normative_evidence():
    data = policy().model_dump()
    data['procedures'] = 'Outra revisão do procedimento.'
    with pytest.raises(ValidationError, match='linha literal'):
        AuditPolicy.model_validate(data)


def test_policy_binds_quote_to_one_named_gps_document():
    data = policy().model_dump()
    rule = data['rules'][0]
    quote = rule['rule_quote']
    authority = f'### PROCEDIMENTO: Revisão aplicável\nCategoria: sms\n{quote}\n---\n'
    other_contract = '### PROCEDIMENTO: Outro contrato\nCategoria: sms\nTexto de outro escopo.\n---\n'
    data['procedures'] = authority + '\n' + other_contract
    rule['document_title'] = 'Outro contrato'
    with pytest.raises(ValidationError, match='pertencer ao documento'):
        AuditPolicy.model_validate(data)

    rule['document_title'] = 'Revisão aplicável'
    row = packet()
    apply_audit_policy(AuditPolicy.model_validate(data), {'content': {'sections': []}}, [row])
    assert row['criteria'][0]['rule']['source'] == 'Revisão aplicável'

    data['procedures'] += '\n' + authority
    with pytest.raises(ValidationError, match='único documento'):
        AuditPolicy.model_validate(data)


def test_literal_citation_to_unavailable_reference_keeps_criterion_pending():
    data = policy().model_dump()
    data['rules'][0].update(operation='reference_required', required_reference='Manual de segurança, versão vigente',
                            sections=[], clauses=[])
    row = packet()
    row['criteria'][0]['result'] = 'verified'
    apply_audit_policy(AuditPolicy.model_validate(data), {'content': {}}, [row])
    assert row['criteria'][0]['required_reference'] == 'Manual de segurança, versão vigente'
    assert row['criteria'][0]['result'] == 'pending'
    assert row['status'] == 'partial'


def test_policies_are_selected_by_snapshot_family_and_demand(tmp_path):
    first = policy()
    second = first.model_copy(update={'contract': 'FICT-OUTRO', 'family': 'drenagem'})
    first_path, second_path = tmp_path / 'cal.json', tmp_path / 'dre.json'
    first_path.write_text(first.model_dump_json())
    second_path.write_text(second.model_dump_json())
    policies = load_audit_policies([first_path, second_path])
    assert policies[first.digest, first.family, first.contract] == first
    assert policies[second.digest, second.family, second.contract] == second
    assert policies.get((first.digest, second.family, first.contract)) is None
    assert policies.get(('0' * 64, first.family, first.contract)) is None
    with pytest.raises(ValueError, match='duas políticas'):
        load_audit_policies([first_path, first_path])


def test_shared_policy_is_bound_to_exact_family_and_source_revision(tmp_path):
    specific = policy()
    shared_data = {**specific.model_dump(), 'contract': None}
    shared = AuditPolicy.model_validate(shared_data)
    files = [tmp_path / name for name in ('contract.json', 'family.json')]
    for path, entry in zip(files, (specific, shared)):
        path.write_text(entry.model_dump_json())
    policies = load_audit_policies(files)
    assert select_audit_policy(policies, shared.digest, shared.family, specific.contract) == specific
    assert select_audit_policy(policies, shared.digest, shared.family, 'OUTRO-CONTRATO') == shared
    assert select_audit_policy(policies, shared.digest, 'outra família', 'OUTRO-CONTRATO') is None
    assert select_audit_policy(policies, '0' * 64, shared.family, 'OUTRO-CONTRATO') is None
    shared_data['rules'][0].update(operation='not_applicable', sections=[], clauses=[])
    with pytest.raises(ValidationError, match='critérios reutilizáveis'):
        AuditPolicy.model_validate(shared_data)


def test_tender_catalog_can_supply_missing_rules_and_preserve_existing_evidence():
    expected = policy()
    data = expected.model_dump()
    data['rules'][0]['document_title'] = 'Procedimento vigente'
    data['procedures'] = '### PROCEDIMENTO: Procedimento vigente\nCategoria: sms\n' + data['procedures']
    catalog = AuditPolicy.model_validate(data)
    data = expected.model_dump()
    data['rules'][0].update(operation='reference_required', required_reference='Manual de segurança vigente', sections=[], clauses=[])
    missing = AuditPolicy.model_validate(data)
    et = {'content': {'sections': [{'number': '7', 'content': 'Controle de segurança confirmado.'}]}}
    for base, supplement, status, source in (
        (missing, catalog, 'complete', 'Procedimento vigente'),
        (expected, catalog, 'complete', expected.source),
        (missing, expected, 'partial', expected.source),
    ):
        row = packet()
        apply_audit_policy(base, et, [row], catalog_policy=supplement)
        assert row['status'] == status
        assert row['criteria'][0]['rule']['source'] == source


def test_specialist_consolidates_only_after_all_other_criteria_are_reviewed():
    fixture = Path(__file__).resolve().parents[2] / 'docs/kuma/piloto-v3/extracao-gps/pig60-politica-ficticia.json'
    reviewed = AuditPolicy.model_validate_json(fixture.read_bytes())
    sections = {}
    for rule in reviewed.rules:
        for section in rule.sections:
            sections.setdefault(section, set()).update(rule.clauses)
    evidence = {'content': {'sections': [{'number': number, 'content': '\n'.join(sorted(clauses))}
                                        for number, clauses in sections.items()]}}
    rows = [{'id': key, 'status': 'partial', 'findings': [], 'criteria': [
        {'id': item, 'title': item, 'result': 'pending' if (key, item) == ('p5_especialista', 'riscos') else 'verified',
         'evidence': []} for item in sorted(CRITERIA[key])]} for key in reversed(CRITERIA)]
    missing = deepcopy(rows[:-1])
    apply_audit_policy(reviewed, evidence, missing)
    assert missing[0]['status'] == 'partial'

    apply_audit_policy(reviewed, evidence, rows)
    assert all(row['status'] == 'complete' for row in rows)
    consolidation = next(item for item in rows[0]['criteria'] if item['id'] == 'riscos')
    assert consolidation['result'] == 'verified'
