"""Verify historical export provenance from interview through the ET draft."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_interview_checkpoint import save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.long_training import file_hash
from tools.kuma_gps_pilot import pair_quantity
from tools.kuma_gps_history_header_experiment import select_history_by_header
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_history_header_selection import LABELS, table
from tools.verify_kuma_journey_correction import approve


def run(profile, previous, output, *, source_reserve=None, revise_quantity=False, audit_revision=False):
    if audit_revision and not revise_quantity:
        raise ValueError('Auditing paired revisions requires the quantity correction')
    active, prior = map(read, (profile, previous))
    sha = active['checkpoint_sha256']
    tool = Path(__file__).with_name('kuma_gps_history_header_experiment.py')
    if (not prior['complete'] or not prior['fictional'] or prior['promoted'] or prior['checkpoint_sha256'] != sha
            or prior['passed'] != len(prior['pairs']) or prior['tool_sha256'] != file_hash(tool)):
        raise ValueError('Expected a verified export selection and writing comparison')
    demand, historical_revision = 'FICT-QUADROS-37', 'R-04'
    source = '\n'.join(table((4, 3, 1, 2, 0), (
        (demand, 'histórico', historical_revision, 'local de execução', 'Oficina Castanha'),
        (demand, 'histórico', historical_revision, 'prazo de execução', '27 dias corridos'),
        ('FICT-QUADROS-73', 'histórico', historical_revision, 'local de execução', 'Pavilhão Breu'),
        (demand, 'histórico', 'R-01', 'prazo de execução', '54 dias úteis'),
    ), LABELS))
    state = {'checklist': ['objectDescription', 'serviceLocation', 'serviceDuration', 'activities'],
             'fields': {'objectDescription': {'confirmed': {'value': 'Conferir quadros de acervo fictício', 'source': 'ata atual'}},
                        'activities': {'confirmed': {'value': 'Item 4.07: Serviço: conferência de quadros; Unidade: lote; Quantidade: 3',
                                                     'source': 'escopo fictício da demanda atual'}}}}
    fields = ('serviceLocation', 'serviceDuration')
    historical_values = ('Oficina Castanha', '27 dias corridos')
    selected_sources = {}
    if source_reserve is not None:
        reserve = read(source_reserve)
        if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted'] or reserve['checkpoint_sha256'] != sha
                or reserve['source_sha256'] != file_hash(previous) or reserve['tool_sha256'] != file_hash(tool)):
            raise ValueError('Expected the archived reserve for competing historical sources')
        selected_sources = {row['field']: row for row in reserve['cases']
                            if row['field'] in fields and row.get('writing_preserved')}
        if set(selected_sources) != set(fields):
            raise ValueError('The source reserve must contain a cited location and duration')
        historical_values = tuple(selected_sources[field]['expected_value'] for field in fields)
    for field in fields:
        if source_reserve is None:
            selection = select_history_by_header(source, field, demand, historical_revision)
        else:
            row = selected_sources[field]
            selection = select_history_by_header(row['document'], field, row['demand'], row['revision'])
            if selection != row['header']['result']:
                raise ValueError('The archived source was not reproduced')
        state['fields'][field] = {'historical': selection['action']['historical']}
    confirmed = {'serviceLocation': {'value': 'Oficina Ipê', 'source': 'ata atual de definição do local'},
                 'serviceDuration': {'value': '14 dias úteis a partir da ordem de serviço',
                                     'source': 'ata atual de definição do prazo'}}
    identity = 'ficticia-entrevista-quadros-37'
    original = deepcopy(state)
    drafts = []
    checkpoints = []
    with TemporaryDirectory() as folder:
        root = Path(folder)
        parent = None
        for number, updates in enumerate(((), fields[:1], fields), 1):
            version = deepcopy(state)
            for field in updates:
                version['fields'][field]['confirmed'] = confirmed[field]
            path = root / f'checkpoint-{number}.json'
            saved = save_interview_checkpoint(path, version, interview_id=identity, revision=number, previous=parent)
            checkpoints.append(saved)
            parent = (path, saved['sha256'])
            drafts.append(draft_et_from_interview(
                path, interview_id=identity, revision=number, expected_sha256=saved['sha256'], et_id='et-' + demand,
                et_updated_at=f'2026-12-13T20:0{number}:00Z', contract_number=demand, include_all_sections=True,
            ))

    def attempt(candidate):
        document = candidate['document']
        selection = {'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
                     'expected_document_sha256': gps_document_sha256(document), 'source': 'ET fictícia selecionada'}
        try:
            return draft_gps_ppu(document, et_version=selection, ppu_id='ppu-' + demand,
                                 ppu_updated_at='2026-12-13T20:08:00Z')
        except DocumentReview as error:
            return {'review': str(error)}

    first, partial, final = drafts
    approved = approve(final)
    ppu = attempt({'document': approved})
    before = {row['number']: row for row in first['document']['content']['sections']}
    middle = {row['number']: row for row in partial['document']['content']['sections']}
    after = {row['number']: row for row in final['document']['content']['sections']}
    item, = ppu['document']['content']['ppu_items']
    checks = {
        'history_waits_for_confirmation': all(before[key]['status'] == 'pending' for key in ('5', '9')),
        'one_confirmation_does_not_fill_other_field': middle['5']['status'] == 'draft' and middle['9']['status'] == 'pending',
        'confirmed_location_used': after['5']['content'].endswith(confirmed['serviceLocation']['value']),
        'confirmed_duration_used': after['9']['content'].endswith(confirmed['serviceDuration']['value']),
        'historical_values_not_copied': all(value not in repr(drafts) for value in historical_values),
        'confirmed_sources_used': all(final['provenance'][section]['confirmed'] == confirmed[field]
                                      for section, field in zip(('5', '9'), fields, strict=True)),
        'original_interview_preserved': state == original,
        'revisions_linked': all(child['previous_sha256'] == parent['sha256']
                                for parent, child in zip(checkpoints, checkpoints[1:])),
        'historical_quotes_preserved': all(state['fields'][field]['historical']['quote'] in
                                           (selected_sources[field]['document'] if source_reserve else source) for field in fields),
        'draft_et_blocks_ppu': all(attempt(draft).get('review') == 'gps_document_unapproved' for draft in drafts),
        'ppu_uses_approved_revision': ppu['source_et']['document_sha256'] == gps_document_sha256(approved),
        'ppu_keeps_technical_item': (item['itemNumber'], str(item['quantity']), item['unit']) == ('4.07', '3', 'lotes'),
        'ppu_remains_draft': ppu['document']['status'] == 'draft',
    }
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous), 'selector_sha256': file_hash(tool),
              'scope': 'Scripted current confirmations and simulated review of fictional ET documents.',
              'checks': checks, 'passed': sum(checks.values()), 'drafts': drafts, 'checkpoints': checkpoints, 'ppu': ppu}
    if source_reserve is not None:
        report['source_reserve_sha256'] = file_hash(source_reserve)
        report['historical_sources'] = {field: state['fields'][field]['historical'] for field in fields}
    if revise_quantity:
        if source_reserve is None:
            raise ValueError('The quantity revision requires the archived competing historical sources')
        revised_state = deepcopy(state)
        for field in fields:
            revised_state['fields'][field]['confirmed'] = confirmed[field]
        technical = revised_state['fields']['activities']['confirmed']
        technical['value'] = technical['value'].replace('Quantidade: 3', 'Quantidade: 5')
        technical['source'] = 'confirmação da correção do quantitativo atual'
        with TemporaryDirectory() as folder:
            root = Path(folder)
            prior_path, next_path = root / 'anterior.json', root / 'correcao.json'
            prior_state = deepcopy(revised_state)
            prior_state['fields']['activities'] = deepcopy(state['fields']['activities'])
            prior = save_interview_checkpoint(prior_path, prior_state, interview_id=identity, revision=1)
            revised = save_interview_checkpoint(next_path, revised_state, interview_id=identity, revision=2,
                                                previous=(prior_path, prior['sha256']))
            corrected = draft_et_from_interview(next_path, interview_id=identity, revision=2, expected_sha256=revised['sha256'],
                                                et_id=final['document']['id'], et_updated_at=final['document']['updated_at'],
                                                contract_number=demand, include_all_sections=True)
        approved_corrected = approve(corrected)
        new_ppu = attempt({'document': approved_corrected})
        current_item, = new_ppu['document']['content']['ppu_items']
        mismatch = None
        try:
            draft_gps_ppu(approved_corrected, et_version={
                'expected_id': approved['id'], 'expected_updated_at': approved['updated_at'],
                'expected_document_sha256': gps_document_sha256(approved), 'source': 'ET anterior fictícia',
            }, ppu_id='ppu-' + demand, ppu_updated_at='2026-12-13T20:08:00Z')
        except DocumentReview as error:
            mismatch = str(error)
        unchanged_sections = {'5', '9'}
        corrected_sections = {row['number']: row for row in corrected['document']['content']['sections']}
        revision_checks = {
            'previous_ppu_preserves_quantity': str(item['quantity']) == '3',
            'new_draft_requires_approval': attempt(corrected).get('review') == 'gps_document_unapproved',
            'old_fingerprint_rejected_same_timestamp': (approved['updated_at'] == approved_corrected['updated_at']
                                                       and mismatch == 'gps_snapshot_mismatch'),
            'new_ppu_has_exact_quantity_and_citation': (str(current_item['quantity']) == '5'
                                                       and 'Quantidade: 5' in current_item['sourceSection6Excerpt']),
            'same_other_item_fields': all(current_item[key] == value for key, value in item.items()
                                          if key not in ('quantity', 'sourceSection6Excerpt')),
            'current_confirmations_preserved': all(after[key] == corrected_sections[key] for key in unchanged_sections),
            'old_and_new_cite_respective_approvals': (ppu['source_et']['document_sha256'] == gps_document_sha256(approved)
                 and new_ppu['source_et']['document_sha256'] == gps_document_sha256(approved_corrected)),
        }
        report['quantity_revision'] = {'checks': revision_checks, 'passed': sum(revision_checks.values()),
                                       'old_ppu': ppu, 'new_ppu': new_ppu, 'mismatch': mismatch}
        print('Revised quantity:', sum(revision_checks.values()), len(revision_checks), flush=True)
        if not all(revision_checks.values()):
            raise ValueError('The revised quantity did not preserve the approved ET lineage')
        if audit_revision:
            def compare_pair(et, draft, *, et_hash=None):
                ppu = {**deepcopy(draft['document']), 'status': 'approved'}
                documents = {document['id']: document for document in (et, ppu)}
                def lookup(identifier):
                    return documents[identifier], f'{identifier}.json'
                request = {role: {'document_id': doc['id'], 'updated_at': doc['updated_at'],
                                  'document_sha256': gps_document_sha256(doc)}
                           for role, doc in (('et', et), ('ppu', ppu))}
                if et_hash is not None:
                    request['et']['document_sha256'] = et_hash
                return pair_quantity(lookup, {**request, 'item': '4.07'})

            matched_old = compare_pair(approved, ppu)
            mismatched = compare_pair(approved_corrected, ppu)
            matched_new = compare_pair(approved_corrected, new_ppu)
            stale_hash = compare_pair(approved_corrected, new_ppu, et_hash=gps_document_sha256(approved))
            audits = {'old': matched_old, 'outdated': mismatched, 'new': matched_new, 'stale_hash': stale_hash}
            audit_checks = {
                'old_revision_still_matches': (matched_old.get('comparison') == 'matched_quantity'
                                               and matched_old['evidence']['et']['quantity']['text'] == '3'),
                'updated_et_flags_old_ppu': (mismatched['status'] == 'review' and not mismatched.get('evidence')
                                            and {'quantity_conflict', 'unconfirmed_ppu_source'} <=
                                            {row['code'] for row in mismatched.get('findings', [])}),
                'new_revision_matches': (matched_new.get('comparison') == 'matched_quantity'
                                         and matched_new['evidence']['et']['quantity']['text'] == '5'
                                         and matched_new['evidence']['ppu']['quantity']['text'] == '5'),
                'approved_et_cited': matched_new['documents']['et']['document_sha256'] == gps_document_sha256(approved_corrected),
                'stale_hash_rejected': stale_hash.get('reason') == 'gps_snapshot_mismatch' and not stale_hash.get('evidence'),
            }
            report['quantity_revision']['audit'] = {'checks': audit_checks, 'passed': sum(audit_checks.values()), 'cases': audits}
            print('Paired revision audit:', sum(audit_checks.values()), len(audit_checks), flush=True)
            if not all(audit_checks.values()):
                raise ValueError('The audit did not establish the correct revision pair')
    write_report(output, report)
    print(f"Historical source to ET/PPU: {report['passed']}/{len(checks)}", flush=True)
    if not all(checks.values()):
        print([name for name, passed in checks.items() if not passed], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--source-reserve', type=Path)
    parser.add_argument('--revise-quantity', action='store_true')
    parser.add_argument('--audit-revision', action='store_true')
    run(**vars(parser.parse_args()))
