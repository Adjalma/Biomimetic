"""Audit item-level ET/PPU discrepancies hidden by an unchanged total."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.unified import UnifiedKuma
from tools.benchmark_quantity_branching import ACTION
from tools.kuma_gps_pilot import pair_quantity, quantity_review
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_gps_revision_followup import CODES
from tools.verify_kuma_mixed_session import revision


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified fictional revisions')
    runtime = UnifiedKuma.from_profile(profile, active)
    et, aligned = prior['exports']['original']
    proposed = deepcopy(aligned)
    before = {row['itemNumber']: row['estimatedQuantity'] for row in aligned['content']['ppu_items']}
    after = {CODES[0]: before[CODES[1]], CODES[1]: before[CODES[0]], CODES[2]: before[CODES[2]]}
    for row in proposed['content']['ppu_items']:
        row['estimatedQuantity'] = after[row['itemNumber']]
    total_et, total_ppu = sum(before.values()), sum(after.values())
    if total_et != total_ppu or before == after:
        raise ValueError('Fixture must have matching totals with changes in individual items')
    wrongly_linked = deepcopy(proposed)
    affected = {row['itemNumber']: row for row in wrongly_linked['content']['ppu_items']}
    affected[CODES[0]]['sourceSection6Excerpt'], affected[CODES[1]]['sourceSection6Excerpt'] = (
        affected[CODES[1]]['sourceSection6Excerpt'], affected[CODES[0]]['sourceSection6Excerpt'])
    documents = {et['id']: et, aligned['id']: aligned}
    cases = []

    def lookup(identifier):
        return documents[identifier], identifier + '-total-igual.json'

    def select(ppu, *, current=None):
        documents[ppu['id']] = ppu if current is None else current
        return {'et': revision(et), 'ppu': revision(ppu)}

    def record(name, result, passed):
        cases.append({'name': name, 'result': result, 'pass': bool(passed)})
        print(name, bool(passed), result.get('status'), result.get('reason'), flush=True)

    request = select(aligned)
    reference = pair_quantity(lookup, {**request, 'items': list(CODES)})
    record('aligned_rows', reference, reference['status'] == 'answered' and
           [row['comparison'] for row in reference['items']] == ['matched_quantity'] * 3)

    request = select(proposed)
    crossed = pair_quantity(lookup, {**request, 'items': list(reversed(CODES))})
    record('same_total_different_items', crossed, crossed['status'] == 'review' and
           [(row['item'], row['comparison'], row['evidence']['et']['quantity']['text'], row['evidence']['ppu']['quantity']['text'])
            for row in crossed['items']] == [(code, 'matched_quantity' if code == CODES[2] else 'quantity_conflict',
                                             str(before[code]), str(after[code])) for code in reversed(CODES)])

    audit = quantity_review(runtime, lookup, request)
    notes = audit['learned_quantity_notes']
    acceptable = {code: {render_reply(text, {'I': code, 'E': f'{before[code]} lotes', 'P': f'{after[code]} lotes'})
                         for text in WORDING[ACTION]} for code in CODES[:2]}
    record('write_both_corrections', audit, set(notes) == set(CODES[:2]) and
           all(notes[code] in acceptable[code] for code in CODES[:2]) and
           all(audit['documents'][role]['document_sha256'] == request[role]['document_sha256'] for role in ('et', 'ppu')))

    request = select(wrongly_linked)
    mismatched = pair_quantity(lookup, {**request, 'items': list(CODES)})
    record('swapped_source_lines', mismatched, mismatched['status'] == 'review' and
           all(row.get('reason') == 'gps_item_guidance_requires_review' and 'evidence' not in row
               for row in mismatched['items'][:2]) and mismatched['items'][2]['comparison'] == 'matched_quantity')
    audit_bad = quantity_review(runtime, lookup, request)
    record('no_neural_correction_without_item_link', audit_bad, not audit_bad['learned_quantity_notes'] and
           {row['item'] for row in audit_bad['findings'] if row['code'] == 'unconfirmed_ppu_source'} == set(CODES[:2]))

    request = select(proposed, current=wrongly_linked)
    stale = pair_quantity(lookup, {**request, 'items': list(CODES)})
    record('different_contents_same_timestamp', stale, stale.get('reason') == 'gps_snapshot_mismatch' and 'items' not in stale)
    request = select(proposed)
    delivered = pair_quantity(lookup, {**request, 'items': list(CODES), 'question': 'Quantos lotes já foram entregues nesses três itens?'})
    record('execution_requires_proof', delivered, delivered.get('reason') == 'execution_evidence_required')

    passed = sum(row['pass'] for row in cases)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'totals': {'et': total_et, 'ppu': total_ppu}, 'amounts': {'et': before, 'ppu': after},
                          'exports': {'et': et, 'matched_ppu': aligned, 'swapped_ppu': proposed, 'wrongly_linked_ppu': wrongly_linked},
                          'passed': passed, 'total': len(cases), 'cases': cases})
    print(f'{passed}/{len(cases)}', flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
