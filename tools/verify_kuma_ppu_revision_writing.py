"""Run the active Kuma quantity writer across successive fictional revisions."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_document_extraction import ITEM
from tools.benchmark_quantity_branching import ACTION
from tools.kuma_gps_pilot import quantity_review
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision
from tools.verify_kuma_ppu_revision_sequence import snapshots


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if (not prior['complete'] or not prior['fictional'] or prior['passed'] != prior['total']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified revision sequence')
    runtime = UnifiedKuma.from_profile(profile, active)
    if not runtime.quantity_writers:
        raise ValueError('The active checkpoint has no neural quantity writer')
    cases = []
    for count in (8, 9, 12):
        et, ppu = snapshots(count)
        ppu['content']['ppu_items'][0]['estimatedQuantity'] = count + 2
        documents = {document['id']: document for document in (et, ppu)}
        lookup = lambda identifier: (documents[identifier], identifier + '.json')
        request = {'et': revision(et), 'ppu': revision(ppu)}
        audit = quantity_review(runtime, lookup, request)
        answer = audit['learned_quantity_notes'].get(ITEM)
        values = {'I': ITEM, 'E': f'{count} turmas', 'P': f'{count + 2} turmas'}
        permitted = {render_reply(text, values) for text in WORDING[ACTION]}
        passed = (answer in permitted and audit['documents']['et']['document_sha256'] == request['et']['document_sha256']
                  and audit['documents']['ppu']['document_sha256'] == request['ppu']['document_sha256'])
        cases.append({'et': count, 'ppu': count + 2, 'kind': 'current_pair', 'answer': answer,
                      'pass': passed, 'sources': audit['documents']})

        _, outdated = snapshots(count - 1)
        outdated['content']['ppu_items'][0]['estimatedQuantity'] = count + 2
        documents[ppu['id']] = outdated
        blocked = quantity_review(runtime, lookup, {**request, 'ppu': revision(outdated)})
        cases.append({'et': count, 'ppu': count + 2, 'kind': 'outdated_link', 'audit': blocked,
                      'pass': not blocked.get('learned_quantity_notes') and any(
                          row['code'] == 'unconfirmed_ppu_source' for row in blocked.get('findings', []))})
    passed = sum(row['pass'] for row in cases)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'writers': list(runtime.quantity_writers), 'passed': passed, 'total': len(cases), 'cases': cases})
    print(f'Revision-specific writing: {passed}/{len(cases)}', flush=True)
    for row in cases:
        if row['kind'] == 'current_pair':
            print(row['answer'], flush=True)
        elif not row['pass']:
            print(row['audit'].get('findings'), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
