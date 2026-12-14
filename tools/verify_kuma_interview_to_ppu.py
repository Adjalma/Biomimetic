"""Replay a fictional interview, ET review and technical PPU drafting workflow."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import torch

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_draft import load_gps_draft
from kuma_native.gps_interview import next_interview_question
from kuma_native.gps_interview_checkpoint import save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.gps_workflow import audit_gps_workflow, format_gps_findings
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_interview_writer import interview_case
from tools.kuma_technical_draft import clauses, unified_draft
from tools.train_procedure_staircase import write_report
from tools.train_gps_workflow_writer import NAMES, evaluate, normalize_historical_case
from tools.validate_kuma_unified import read


def verify_interview_roles(runtime):
    stamp = '2026-12-13T15:30:00Z'
    checks = []
    with TemporaryDirectory() as folder:
        for field, value, other in (('serviceDuration', '28 dias úteis', '35 dias úteis'),
                                    ('serviceLocation', 'Oficina de Cartografia', 'Depósito Azulado')):
            historic = {'value': value, 'source': 'contrato fictício encerrado', 'revision': '1'}
            proposed = {'value': value, 'source': 'mensagem fictícia atual', 'revision': '2'}
            confirmed = {'value': value, 'source': 'ata fictícia assinada', 'revision': '3'}
            disputed = {**proposed, 'value': other}
            variants = (
                ('historical_only', {'historical': historic}, 'confirm_historical_reference'),
                ('proposed_only', {'proposed': proposed}, 'confirm_proposed_value'),
                ('confirmed_only', {'confirmed': confirmed}, 'ready_for_review'),
                ('same_history_and_proposal', {'historical': historic, 'proposed': proposed}, 'confirm_proposed_value'),
                ('same_in_all_sources', {'historical': historic, 'proposed': proposed, 'confirmed': confirmed},
                 'ready_for_review'),
                ('conflicting_proposal', {'historical': historic, 'proposed': disputed, 'confirmed': confirmed},
                 'resolve_conflict'),
            )
            for label, evidence, expected in variants:
                state = {'fields': {field: evidence}, 'checklist': [field]}
                identity = f'ficticio-{field}-{label}'
                path = Path(folder) / f'{identity}.json'
                saved = save_interview_checkpoint(path, state, interview_id=identity, revision=1)
                draft = draft_et_from_interview(path, interview_id=identity, revision=1, expected_sha256=saved['sha256'],
                                                et_id=identity, et_updated_at=stamp, contract_number=identity)
                resolution = next_interview_question(state['fields'], state['checklist'])
                action = resolution['action']
                section = '9' if field == 'serviceDuration' else '5'
                row = next(row for row in draft['document']['content']['sections'] if row['number'] == section)
                published = expected == 'ready_for_review'
                passed = (action['action'] == expected and (row['status'] == 'draft') == published
                          and (value in row['content']) == published)
                if published:
                    passed = passed and draft['provenance'].get(section, {}).get('confirmed') == confirmed
                else:
                    passed = passed and any(p['reason'] == expected for p in draft['pending'] if p['section'] == section)
                if 'historical' in evidence and expected in ('confirm_proposed_value', 'resolve_conflict'):
                    passed = passed and action.get('historical') == historic
                checks.append({'field': field, 'variant': label, 'expected': expected, 'passed': passed,
                               'action': action, 'section': row, 'provenance': draft['provenance'].get(section)})

    context = {'family': 'conferência de mapas de relevo', 'place': 'arquivo fictício de cartografia'}
    cases = [interview_case(row['action'], context, key=f"{row['field']}-{row['variant']}") for row in checks
             if row['action']['action'] in ('confirm_historical_reference', 'resolve_conflict')]
    results = runtime.write(cases, evaluate, NAMES)['answers']
    pending = [normalize_historical_case(row) for row in cases
               if NAMES[row.group] == 'historic' and results[row.key]['answer'] is None]
    if pending:
        results.update(runtime.evaluate_writer(pending, evaluate))
    for case in cases:
        result = results[case.key]
        result['values_preserved'] = bool(result['answer'] and all(value in result['answer'] for value in case.values.values()))
    return {'checks': checks, 'passed': sum(row['passed'] for row in checks), 'learned_responses': results}


def run(profile, output):
    output.mkdir(parents=True, exist_ok=True)
    identity, stamp = 'entrevista-ficticia-mapas', '2026-12-13T15:30:00Z'
    scope = 'Item 2.04: Serviço: conferência de mapas; Unidade: lote; Quantidade: 8'
    incorporated = 'O acondicionamento de mapas está incorporado ao item 2.04.'
    measure = ('Medição do item 2.04: Unidade: lote; Evento: vistoria da entrega; '
               'Evidência: ficha de conferência assinada; Aceite: validação da fiscalização')
    state = {'checklist': ['objectDescription', 'serviceDuration', 'serviceLocation', 'activities', 'measurement'],
             'fields': {
                 'objectDescription': {'confirmed': {'value': 'Conferir os mapas fictícios do acervo', 'source': 'ata atual'}},
                 'serviceDuration': {'historical': {'value': '90 dias', 'source': 'contrato encerrado'}},
                 'serviceLocation': {'proposed': {'value': 'Pavilhão Azul', 'source': 'mensagem de proposta'}},
                 'activities': {'confirmed': {'value': f'{scope}\n{incorporated}', 'source': 'escopo conferido'}},
                 'measurement': {'confirmed': {'value': measure, 'source': 'ata de aceite técnico'}},
             }}

    def draft(path, info, updated):
        return draft_et_from_interview(path, interview_id=identity, revision=info['revision'],
                                       expected_sha256=info['sha256'], et_id='et-ficticia-mapas', et_updated_at=updated,
                                       contract_number='FICT-ARQUIVO-042', include_all_sections=True)

    def ppu(document):
        et_version = {'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
                      'expected_document_sha256': gps_document_sha256(document), 'source': 'et-ficticia-mapas.json'}
        return draft_gps_ppu(document, et_version=et_version, ppu_id='ppu-ficticia-mapas', ppu_updated_at=stamp)

    first = output / 'entrevista-r1.json'
    original = save_interview_checkpoint(first, state, interview_id=identity, revision=1)
    before = draft(first, original, stamp)
    pending = {row['section']: row['reason'] for row in before['pending']}
    assert pending['9'] == 'confirm_historical_reference' and pending['5'] == 'confirm_proposed_value'
    assert '90 dias' not in repr(before) and 'Pavilhão Azul' not in repr(before)
    try:
        ppu(before['document'])
    except DocumentReview as error:
        refusal = str(error)
        assert refusal == 'gps_document_unapproved'
    else:
        raise AssertionError('An unapproved ET produced a PPU')

    revised = deepcopy(state)
    location = {'value': 'Oficina de Cartografia', 'source': 'vistoria fictícia atual'}
    period = {'value': '28 dias úteis após a ordem de serviço', 'source': 'ata fictícia atual'}
    revised['fields']['serviceLocation'] = {'confirmed': location}
    revised['fields']['serviceDuration']['confirmed'] = period
    second = output / 'entrevista-r2.json'
    saved = save_interview_checkpoint(second, revised, interview_id=identity, revision=2,
                                      previous=(first, original['sha256']))
    after = draft(second, saved, '2026-12-13T15:45:00Z')
    assert after['provenance']['5']['confirmed'] == location and after['provenance']['9']['confirmed'] == period
    promoted = deepcopy(after['document'])
    promoted['status'] = 'approved'
    for section in promoted['content']['sections']:
        if section['number'] in after['provenance']:
            section['status'] = 'approved'
    result = ppu(promoted)
    item, = result['document']['content']['ppu_items']
    assert item['quantity'] == '8' and item['unit'] == 'lotes' and item['sourceSection6Excerpt'] == scope
    assert result['document']['status'] == 'draft' and result['source_et']['document_sha256'] == gps_document_sha256(promoted)

    def audit(proposal):
        document = proposal['document']
        record = audit_gps_workflow(promoted, proposal, et_version={
            'expected_id': promoted['id'], 'expected_updated_at': promoted['updated_at'],
            'expected_document_sha256': gps_document_sha256(promoted), 'source': 'et-aprovada-ficticia.json',
        }, ppu_version={
            'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
            'expected_document_sha256': gps_document_sha256(document), 'source': 'ppu-ficticia-mapas.json',
        })
        return {**record, 'review_notes': format_gps_findings(record)}

    drafted = audit(result)
    imported = deepcopy(result)
    imported['document']['content']['ppu_items'].append({'itemNumber': '2.05', 'description': 'acondicionamento de mapas',
                                                        'quantity': '8', 'unit': 'lote'})
    disputed = audit(imported)
    alerts = [row for row in disputed['findings'] if row['code'] == 'incorporated_activity_separate_ppu']
    checks = {
        'confirmed_interview_scope': after['provenance']['6']['confirmed']['value'] == f'{scope}\n{incorporated}',
        'single_draft_line': [(row['item'], row['status']) for row in drafted['items']] == [('2.04', 'matched_quantity')],
        'draft_has_no_separate_activity_alert': all(row['code'] != 'incorporated_activity_separate_ppu'
                                                   for row in drafted['findings']),
        'imported_activity_refers_to_parent': len(alerts) == 1 and alerts[0]['item'] == '2.05'
        and alerts[0]['parent_item'] == '2.04' and alerts[0]['quote'] == incorporated,
        'parent_stays_verified': disputed['items'][0] == drafted['items'][0],
    }

    approved = output / 'et-aprovada-ficticia.json'
    write_report(approved, promoted)
    drafting, _, evidence = load_gps_draft(approved, expected_id=promoted['id'], expected_updated_at=promoted['updated_at'],
                                          expected_document_sha256=gps_document_sha256(promoted))
    tasks, issues = clauses(drafting)
    settings = read(profile)
    runtime = UnifiedKuma.from_profile(profile, settings)
    drafts = unified_draft(runtime, tasks)
    text = ' '.join(part['text'] or '' for row in drafts for part in row['parts'])
    assert not any(issues.values()) and '90 dias' not in text and 'Pavilhão Azul' not in text, (issues, text)
    assert location['value'] in text and period['value'] in text, drafts
    assert all(part['technical_valid'] for row in drafts for part in row['parts']), drafts
    roles = verify_interview_roles(runtime)
    complete = (all(checks.values()) and roles['passed'] == len(roles['checks'])
                and all(row['values_preserved'] for row in roles['learned_responses'].values()))
    write_report(output / 'report.json', {'complete': complete, 'checkpoint_sha256': settings['checkpoint_sha256'],
                                         'before': before, 'after': after, 'refusal': refusal,
                                         'approval': 'explicit simulated review', 'ppu': result,
                                         'technical_drafts': drafts, 'technical_evidence': evidence,
                                         'source_roles': roles, 'incorporated_journey': {
                                             'checks': checks, 'passed': sum(checks.values()), 'draft': drafted,
                                             'import_with_separate_line': disputed,
                                         }})
    print(f'Technical clauses: {sum(len(row["parts"]) for row in drafts)}. '
          f'Interview roles: {roles["passed"]}/{len(roles["checks"])}. '
          f'Incorporated activity checks: {sum(checks.values())}/{len(checks)}.')
    return complete


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    if not run(**vars(args)):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
