"""Exercise procedural retrieval and pinned document requests in one pilot process."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from kuma_native.gps_contract import gps_document_sha256
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_workflow_from_documents import FAMILIES, exports


def revision(document):
    return {'document_id': document['id'], 'updated_at': document['updated_at'],
            'document_sha256': gps_document_sha256(document)}


def run(profile, notes, output):
    et, ppu, expected = fixture('negrito', SERVICES[0])
    ppu['status'] = 'approved'
    aligned = deepcopy(ppu)
    aligned['id'] = 'ppu-alinhada-ficticia'
    aligned['content']['ppu_items'][0]['estimatedQuantity'] = int(expected['et_quantity'])
    et_revision, ppu_revision = revision(et), revision(ppu)
    guidance = {'kind': 'item_guidance', 'et': et_revision, 'ppu': revision(aligned),
                'item': ITEM, 'topic': 'measurement'}
    pair = {**guidance, 'kind': 'pair_quantity'}
    unrelated = deepcopy(aligned)
    unrelated['id'] = 'ppu-outro-contrato-ficticia'
    unrelated['content']['contract_number'] = 'FICTICIO-OUTRO'
    unlinked = deepcopy(aligned)
    unlinked['id'] = 'ppu-sem-fonte-ficticia'
    del unlinked['content']['ppu_items'][0]['sourceSection6Excerpt']
    different_service = deepcopy(aligned)
    different_service['id'] = 'ppu-outro-servico-ficticia'
    different_service['content']['ppu_items'][0]['description'] = 'Transporte externo das caixas'
    different_quantity = deepcopy(different_service)
    different_quantity['id'] = 'ppu-outro-servico-e-quantidade-ficticia'
    different_quantity['content']['ppu_items'][0]['estimatedQuantity'] = int(expected['ppu_quantity'])
    grouped_et = deepcopy(et)
    grouped_et['id'] = 'et-varios-itens-ficticia'
    grouped_ppu = deepcopy(ppu)
    grouped_ppu['id'] = 'ppu-varios-itens-ficticia'
    for item, count, proposed in (('2.05', 4, 4), ('2.06', 5, 5)):
        scope = f'| {item} | conferência de caixas | turma | {count} |'
        grouped_et['content']['sections'][5]['content'] += '\n' + scope
        row = {'itemNumber': item, 'estimatedQuantity': proposed, 'unit': 'turma'}
        if item == '2.05':
            row['sourceSection6Excerpt'] = scope
        grouped_ppu['content']['ppu_items'].append(row)
    grouped = {'kind': 'pair_quantity', 'et': revision(grouped_et), 'ppu': revision(grouped_ppu)}
    activity_et, valid_activity_ppu, _ = exports(1, *FAMILIES[0])
    activity_ppu = deepcopy(valid_activity_ppu)
    next(row for row in activity_ppu['content']['ppu_items'] if row['itemNumber'] == '1.01')['estimatedQuantity'] = 9
    activity_request = {'kind': 'item_guidance', 'et': revision(activity_et), 'ppu': revision(activity_ppu),
                        'item': '1.04', 'topic': 'scope'}
    cases = (
        ('procedure_divergence', {'kind': 'procedure', 'question': 'Como tratar divergência de quantidade entre ET e PPU?'}),
        ('procedure_measurement', {'kind': 'procedure', 'question': 'Como comprovar a medição e o aceite no GPS?'}),
        ('procedure_past_event', {'kind': 'procedure', 'question': 'A fiscalização assinou o laudo de medição?'}),
        ('et_quantity', {**et_revision, 'question': f'Qual é a quantidade prevista na ET para o item {ITEM}?'}),
        ('procedure_ppu_quantity', {'kind': 'procedure', 'question': 'Qual é a quantidade prevista na PPU?'}),
        ('document_measurement', {**et_revision, 'question': f'Qual é o critério de medição do item {ITEM}?'}),
        ('stale_et', {**et_revision, 'document_sha256': 'f' * 64,
                      'question': f'Qual é a quantidade prevista na ET para o item {ITEM}?'}),
        ('procedure_item_number', {'kind': 'procedure', 'question': f'O item nº {ITEM} já foi recebido?'}),
        ('audit', {'kind': 'quantity_review', 'et': et_revision, 'ppu': ppu_revision}),
        ('pair_match', pair),
        ('pair_conflict', {**pair, 'ppu': ppu_revision}),
        ('pair_different_contract', {**pair, 'ppu': revision(unrelated)}),
        ('pair_missing_source', {**pair, 'ppu': revision(unlinked)}),
        ('description_pair', {**pair, 'ppu': revision(different_service)}),
        ('description_guidance', {**guidance, 'ppu': revision(different_service)}),
        ('description_quantity_review', {**pair, 'kind': 'quantity_review', 'ppu': revision(different_quantity)}),
        ('pair_wrong_item', {**pair, 'item': '2.99'}),
        ('pair_actual', {**pair, 'question': 'Qual foi a quantidade medida no item 2.04?'}),
        ('pair_grouped', {**grouped, 'items': ['2.05', ITEM, '2.06', '2.99']}),
        ('pair_grouped_single_match', {**grouped, 'items': ['2.05']}),
        ('pair_grouped_stale', {**grouped, 'items': ['2.05', ITEM],
                                'ppu': {**grouped['ppu'], 'document_sha256': '0' * 64}}),
        ('pair_grouped_multiple_keys', {**grouped, 'items': ['2.05', ITEM], 'item': ITEM}),
        ('pair_grouped_duplicate', {**grouped, 'items': [ITEM, f' {ITEM} ']}),
        ('guidance_matched', guidance),
        ('guidance_divergent', {**guidance, 'ppu': ppu_revision}),
        ('guidance_wrong_item', {**guidance, 'item': '2.99'}),
        ('guidance_bad_topic', {**guidance, 'topic': 'outro'}),
        ('actual_measurement', {**et_revision, 'question': f'Qual foi a quantidade medida no item {ITEM}?'}),
        ('actual_receipt_informal', {**et_revision, 'question': f'Já deram baixa no item {ITEM}?'}),
        ('actual_payment_informal', {**et_revision, 'question': 'O valor caiu ou ainda está pendente?'}),
        ('actual_acceptance_informal', {**et_revision, 'question': 'O fiscal deu o aceite?'}),
        ('actual_amount_informal', {**et_revision, 'question': f'Quantos lotes passaram na medição do item {ITEM}?'}),
        ('manual_payment_informal', {'kind': 'procedure', 'question': 'Já consta o pagamento no sistema?'}),
        ('procedure_with_context', {'kind': 'procedure',
                                   'question': 'Se já deram baixa, como comprovar a medição e o aceite no GPS?'}),
    )
    with TemporaryDirectory() as directory:
        root = Path(directory)
        catalog = {}
        for document in (et, ppu, aligned, activity_et, activity_ppu, unrelated, unlinked, grouped_et, grouped_ppu,
                         different_service, different_quantity):
            name = f"{document['id']}.json"
            write_report(root / name, document)
            catalog[document['id']] = name
        write_report(root / 'catalog.json', catalog)
        command = [sys.executable, '-m', 'tools.kuma_gps_pilot', str(profile), '--exports', str(root / 'catalog.json'),
                   '--procedure-notes', str(notes)]
        requests, responses = dict(cases), {}
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
            def ask(key, request):
                process.stdin.write(json.dumps(request, ensure_ascii=False) + '\n')
                process.stdin.flush()
                line = process.stdout.readline()
                if not line:
                    raise RuntimeError(f'Pilot exited before answering {key}')
                requests[key] = request
                responses[key] = json.loads(line)

            try:
                for key, request in cases:
                    ask(key, request)
                corrected = deepcopy(ppu)
                corrected['updated_at'] = '2026-12-13T15:03:00Z'
                corrected['content']['ppu_items'][0]['estimatedQuantity'] = int(expected['et_quantity'])
                corrected_revision = revision(corrected)
                write_report(root / catalog[ppu['id']], corrected)
                corrected_guidance = {**guidance, 'ppu': corrected_revision, 'topic': 'scope'}
                ask('guidance_old_ppu_revision', {**corrected_guidance, 'ppu': ppu_revision})
                ask('guidance_corrected_ppu', corrected_guidance)
                ask('pair_stale_ppu', {**pair, 'ppu': ppu_revision})
                ask('pair_revised_ppu', {**pair, 'ppu': corrected_revision})
                changed_ppu = deepcopy(corrected)
                changed_ppu['content']['ppu_items'][0]['estimatedQuantity'] = int(expected['ppu_quantity'])
                write_report(root / catalog[ppu['id']], changed_ppu)
                ask('guidance_changed_ppu_same_timestamp', corrected_guidance)
                ask('guidance_reopened_ppu', {**corrected_guidance, 'ppu': revision(changed_ppu)})
                ambiguous_ppu = deepcopy(corrected)
                ambiguous_ppu['updated_at'] = '2026-12-13T15:04:00Z'
                ambiguous_ppu['content']['ppu_items'][0]['estimatedQuantity'] = '8.000'
                ambiguous_request = {**corrected_guidance, 'ppu': revision(ambiguous_ppu)}
                write_report(root / catalog[ppu['id']], ambiguous_ppu)
                ask('guidance_ambiguous_quantity', ambiguous_request)
                ask('audit_ambiguous_quantity', {**ambiguous_request, 'kind': 'quantity_review'})
                clarified_ppu = deepcopy(ambiguous_ppu)
                clarified_ppu['content']['ppu_items'][0]['estimatedQuantity'] = '8,000'
                clarified_revision = revision(clarified_ppu)
                write_report(root / catalog[ppu['id']], clarified_ppu)
                ask('guidance_ambiguous_stale_hash', ambiguous_request)
                ask('guidance_clarified_quantity', {**ambiguous_request, 'ppu': clarified_revision})
                write_report(root / catalog[ppu['id']], ppu)
                saved = responses['document_measurement']['followup']
                question = 'Qual é o critério de medição desse item?'
                ask('same_context', {**et_revision, 'question': question, 'followup': saved})
                ppu_question = 'E a quantidade desse mesmo item na PPU?'
                ask('crossed_quantity', {**ppu_revision, 'question': ppu_question, 'followup': saved})
                ask('explicit_ppu_quantity', {**ppu_revision, 'followup': saved,
                                              'question': f'Qual é a quantidade do item {ITEM} na PPU?'})
                ppu_focus = responses['explicit_ppu_quantity']['followup']
                ask('same_ppu_quantity', {**ppu_revision, 'question': ppu_question, 'followup': ppu_focus})
                ask('unbound_line_quantity', {**ppu_revision, 'question': 'Qual é a quantidade dessa linha na PPU?'})
                changed = deepcopy(et)
                changed['updated_at'] = '2026-12-13T15:05:00Z'
                measurement = changed['content']['sections'][10]
                new_receipt = 'termo de entrega vistoriado'
                measurement['content'] = measurement['content'].replace(expected['receipt'], new_receipt)
                changed_revision = revision(changed)
                write_report(root / catalog[et['id']], changed)
                ask('guidance_stale_et', guidance)
                ask('guidance_after_revision', {**guidance, 'et': changed_revision})
                ask('old_context', {**changed_revision, 'question': question, 'followup': saved})
                ask('old_quantity_context', {**changed_revision, 'followup': saved,
                                             'question': 'E a quantidade desse mesmo item na ET?'})
                ask('new_context', {**changed_revision, 'followup': saved, 'question': (
                    f'Qual é o critério de medição do item {ITEM}?'
                )})
                ask('activity_parent_quantity_conflict', activity_request)
                valid_activity_ppu['updated_at'] = '2026-12-13T15:10:00Z'
                write_report(root / catalog[activity_ppu['id']], valid_activity_ppu)
                ask('activity_stale_ppu', activity_request)
                corrected_activity = {**activity_request, 'ppu': revision(valid_activity_ppu)}
                ask('activity_ppu_corrected', corrected_activity)
                conflicting_et = deepcopy(activity_et)
                conflicting_et['updated_at'] = '2026-12-13T15:15:00Z'
                measure = conflicting_et['content']['sections'][10]
                measure['content'] = measure['content'].replace('Medição do item 1.01: Unidade: lote;',
                                                                'Medição do item 1.01: Unidade: hora;')
                write_report(root / catalog[activity_et['id']], conflicting_et)
                ask('activity_stale_et', corrected_activity)
                ask('activity_parent_measurement_conflict', {**corrected_activity, 'et': revision(conflicting_et)})
                valid_et = {**activity_et, 'updated_at': '2026-12-13T15:20:00Z'}
                write_report(root / catalog[activity_et['id']], valid_et)
                ask('activity_et_corrected', {**corrected_activity, 'et': revision(valid_et)})
            finally:
                process.stdin.close()
        if process.returncode:
            raise subprocess.CalledProcessError(process.returncode, command)
    for key, ref in (('procedure_divergence', 'divergencias-quantitativos.md'), ('procedure_measurement', 'medicao.md'),
                     ('procedure_with_context', 'medicao.md')):
        response = responses[key]
        assert response['status'] == 'answered', response
        span = response['evidence']
        assert (span['reference'], span['passage_sha256']) == (ref, sha256(response['answer'].encode()).hexdigest())
        cited_lines = (notes / ref).read_text(encoding='utf-8').splitlines()
        quote = response['answer'].splitlines()
        assert cited_lines[span['line'] - 1:span['line'] - 1 + len(quote)] == quote
    for key, reason in (('procedure_past_event', 'gps_document_required'),
                        ('procedure_item_number', 'gps_document_required'),
                        ('procedure_ppu_quantity', 'gps_document_required'), ('stale_et', 'gps_snapshot_mismatch'),
                        ('actual_measurement', 'execution_evidence_required'),
                        ('actual_receipt_informal', 'execution_evidence_required'),
                        ('actual_payment_informal', 'execution_evidence_required'),
                        ('actual_acceptance_informal', 'execution_evidence_required'),
                        ('actual_amount_informal', 'execution_evidence_required'),
                        ('manual_payment_informal', 'gps_document_required')):
        assert responses[key]['reason'] == reason and 'evidence' not in responses[key], responses[key]
    trace = responses['et_quantity']['evidence']['quantity']
    assert (trace['text'], trace['quote'], trace['ref']) == (expected['et_quantity'], expected['scope_quote'], '6')
    assert responses['document_measurement']['evidence']['evidence']['text'] == expected['receipt']
    audit = responses['audit']
    assert audit['items'][0]['status'] == 'quantity_conflict' and ITEM in audit['learned_quantity_notes']
    assert responses['same_context']['evidence'] == responses['document_measurement']['evidence']
    stale = responses['old_context']
    assert stale['reason'] == 'which_item' and not {'evidence', 'followup'} & stale.keys(), stale
    renewed = responses['new_context']
    assert renewed['evidence']['evidence']['text'] == new_receipt
    assert renewed['followup']['document_sha256'] == changed_revision['document_sha256']
    binding = {}
    for key in ('crossed_quantity', 'unbound_line_quantity', 'old_quantity_context'):
        result = responses[key]
        binding[key] = result.get('reason') == 'which_item' and not {'evidence', 'followup'} & result.keys()
    for key in ('explicit_ppu_quantity', 'same_ppu_quantity'):
        result = responses[key]
        binding[key] = (result.get('quantity_basis') == 'ppu_proposal'
                        and result.get('evidence', {}).get('quantity', {}).get('text') == expected['ppu_quantity']
                        and result.get('followup', {}).get('document_sha256') == ppu_revision['document_sha256'])
    guidance_checks = {}
    for key, receipt, selected in (('guidance_matched', expected['receipt'], et_revision),
                                    ('guidance_after_revision', new_receipt, changed_revision)):
        result = responses[key]
        guidance_checks[key] = (result.get('guidance_state') == 'measurable' and result['status'] == 'answered'
                                and receipt in result['answer'] and result['evidence'][0]['text'] == receipt
                                and result['documents']['et']['document_sha256'] == selected['document_sha256'])
    for key, reason in (('guidance_stale_et', 'gps_snapshot_mismatch'),
                        ('guidance_divergent', 'gps_item_guidance_requires_review'),
                        ('guidance_wrong_item', 'item_not_found'), ('guidance_bad_topic', 'gps_invalid_request')):
        result = responses[key]
        guidance_checks[key] = result.get('reason') == reason and 'evidence' not in result
    corrected_result = responses['guidance_corrected_ppu']
    recovery = {'guidance_corrected_ppu': corrected_result['status'] == 'answered'
                and corrected_result.get('guidance_state') == 'independent'
                and expected['et_quantity'] + ' turmas' in corrected_result['answer']
                and corrected_result.get('documents', {}).get('ppu', {}).get('document_sha256')
                == corrected_revision['document_sha256']}
    for key, reason in (('guidance_old_ppu_revision', 'gps_snapshot_mismatch'),
                        ('guidance_changed_ppu_same_timestamp', 'gps_snapshot_mismatch'),
                        ('guidance_reopened_ppu', 'gps_item_guidance_requires_review')):
        result = responses[key]
        recovery[key] = result.get('reason') == reason and 'evidence' not in result
    ambiguous_guidance = responses['guidance_ambiguous_quantity']
    ambiguous_audit = responses['audit_ambiguous_quantity']
    number_finding = next(row for row in ambiguous_guidance['findings'] if row['code'] == 'quantity_unconfirmed')
    clarified_guidance = responses['guidance_clarified_quantity']
    numeric = {
        'guidance_ambiguous_quantity': ambiguous_guidance.get('reason') == 'gps_item_guidance_requires_review'
        and number_finding.get('quantity_review', {}).get('ppu', {}).get('raw') == '8.000'
        and 'separador decimal ou de milhar' in ambiguous_guidance['answer'],
        'audit_ambiguous_quantity': ambiguous_audit['status'] == 'review' and not ambiguous_audit['learned_quantity_notes']
        and ambiguous_guidance['answer'] == ambiguous_audit['review_notes'][0]['answer'],
        'guidance_ambiguous_stale_hash': responses['guidance_ambiguous_stale_hash'].get('reason') == 'gps_snapshot_mismatch',
        'guidance_clarified_quantity': clarified_guidance['status'] == 'answered'
        and '8 turmas' in clarified_guidance['answer'] and clarified_guidance.get('guidance_state') == 'independent'
        and clarified_guidance['documents']['ppu']['document_sha256'] == clarified_revision['document_sha256'],
    }
    activity_checks = {}
    for key, code in (('activity_parent_quantity_conflict', 'quantity_conflict'),
                      ('activity_parent_measurement_conflict', 'measurement_unit_conflict')):
        result = responses[key]
        activity_checks[key] = (result['status'] == 'review' and result.get('guidance_state') == 'review'
                                and '1.01' in result['answer'] and 'evidence' not in result
                                and 'entrega independente' not in result['answer']
                                and 'Defina o critério' not in result['answer']
                                and any(row['code'] == code and row['item'] == '1.01' for row in result['findings']))
    for key in ('activity_stale_ppu', 'activity_stale_et'):
        result = responses[key]
        activity_checks[key] = result.get('reason') == 'gps_snapshot_mismatch' and 'evidence' not in result
    for key in ('activity_ppu_corrected', 'activity_et_corrected'):
        result = responses[key]
        activity_checks[key] = (result['status'] == 'answered' and result.get('guidance_state') == 'incorporated'
                                and '1.01' in result['answer'] and bool(result.get('evidence'))
                                and all(result['documents'][role]['document_sha256']
                                        == requests[key][role]['document_sha256'] for role in ('et', 'ppu')))
    pair_checks = {}
    for key, status, value in (('pair_match', 'answered', expected['et_quantity']),
                               ('pair_conflict', 'review', expected['ppu_quantity']),
                               ('pair_revised_ppu', 'answered', expected['et_quantity'])):
        result = responses[key]
        evidence = result.get('evidence', {})
        pair_checks[key] = (result['status'] == status and result['item'] == ITEM
                            and evidence.get('et', {}).get('quantity', {}).get('text') == expected['et_quantity']
                            and evidence.get('ppu', {}).get('quantity', {}).get('text') == value
                            and all(result['documents'][role]['document_sha256'] == requests[key][role]['document_sha256']
                                    and evidence[role]['quantity']['source'] == result['documents'][role]['source']
                                    for role in ('et', 'ppu')))
    for key, reason in (('pair_different_contract', 'gps_pair_different_contracts'),
                        ('pair_missing_source', 'gps_item_guidance_requires_review'), ('pair_wrong_item', 'item_not_found'),
                        ('pair_actual', 'execution_evidence_required'), ('pair_stale_ppu', 'gps_snapshot_mismatch')):
        result = responses[key]
        pair_checks[key] = result.get('reason') == reason and 'evidence' not in result
    group = responses['pair_grouped']
    rows = group.get('items', [])
    group_checks = {
        'pair_grouped': group['status'] == 'review'
        and [(row['item'], row['status'], row.get('reason')) for row in rows] == [
            ('2.05', 'answered', None), (ITEM, 'review', 'quantity_conflict'),
            ('2.06', 'review', 'gps_item_guidance_requires_review'), ('2.99', 'review', 'item_not_found')]
        and all(row.get('evidence') for row in rows[:2]) and all('evidence' not in row for row in rows[2:])
        and rows[0]['evidence']['et']['quantity']['quote'] == '| 2.05 | conferência de caixas | turma | 4 |',
        'pair_grouped_single_match': responses['pair_grouped_single_match']['status'] == 'answered',
    }
    for key, reason in (('pair_grouped_stale', 'gps_snapshot_mismatch'),
                        ('pair_grouped_multiple_keys', 'gps_invalid_request'), ('pair_grouped_duplicate', 'gps_invalid_request')):
        group_checks[key] = responses[key].get('reason') == reason and 'items' not in responses[key]
    description_checks = {}
    for key in ('description_pair', 'description_guidance', 'description_quantity_review'):
        result = responses[key]
        description_checks[key] = (result['status'] == 'review' and 'evidence' not in result
                                   and not result.get('learned_quantity_notes')
                                   and any(row['code'] == 'ppu_description_mismatch' and row['item'] == ITEM
                                           and row['et_service']['quote'] == expected['scope_quote']
                                           for row in result['findings']))
    checked = {**binding, **guidance_checks, **recovery, **numeric, **activity_checks, **pair_checks, **group_checks,
               **description_checks}
    passed = len(requests) - len(checked) + sum(checked.values())
    write_report(output, {'checkpoint_sha256': read(profile)['checkpoint_sha256'], 'complete': passed == len(requests),
                          'passed': passed, 'binding_checks': binding, 'guidance_checks': guidance_checks,
                          'ppu_recovery_checks': recovery,
                          'numeric_format_checks': numeric,
                          'activity_recovery_checks': activity_checks,
                          'pair_quantity_checks': pair_checks,
                          'pair_group_quantity_checks': group_checks,
                          'ppu_description_checks': description_checks,
                          'requests': requests, 'responses': responses})
    print(f'Pilot session: {passed}/{len(requests)} checks passed')
    return passed == len(requests)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'notes', 'output'):
        parser.add_argument(name, type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
