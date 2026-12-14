"""Run the existing correction writer from fictional ET and PPU exports."""

from argparse import ArgumentParser
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import torch

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.unified import UnifiedKuma
from kuma_native.verified_quantities import quantity_label
from tools.benchmark_kuma_document_extraction import ITEM, fixture
from tools.benchmark_kuma_quantity_prompt_pairs import FIXTURES
from tools.benchmark_quantity_branching import ACTION
from tools.kuma_gps_pilot import quantity_review
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


LAYOUTS = ('linha', 'reordenada', 'negrito', 'subsecao')


def run(profile, source, output):
    active, prior = read(profile), read(source)
    if (not prior['complete'] or prior['promoted'] or not prior['fictional']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the completed paired wording evaluation')
    runtime = UnifiedKuma.from_profile(profile, active)
    results, controls = [], []

    def review(et, ppu, *, ppu_revision=None):
        docs = {doc['id']: doc for doc in (et, ppu)}

        def lookup(identifier):
            return docs[identifier], identifier + '.json'

        return quantity_review(runtime, lookup, {'et': revision(et), 'ppu': ppu_revision or revision(ppu)})

    for index, (family, unit, et_value, ppu_value) in enumerate(FIXTURES):
        variant = LAYOUTS[index % len(LAYOUTS)]
        et_amount, proposal_amount = Decimal(et_value), Decimal(ppu_value)
        et, ppu, expected = fixture(variant, (family, unit, et_value.replace('.', ','),
                                              float(proposal_amount) if proposal_amount % 1 else int(proposal_amount),
                                              'ficha fictícia de conferência'))
        et['id'], ppu['id'] = f'et-quantitativo-{index:02d}', f'ppu-quantitativo-{index:02d}'
        result = review(et, ppu)
        row, = result['items']
        notes = result['learned_quantity_notes']
        expected_values = {'I': ITEM, 'E': quantity_label(et_amount, unit), 'P': quantity_label(proposal_amount, unit)}
        notes_allowed = {render_reply(template, expected_values) for template in WORDING[ACTION]}
        extraction = (row['item'] == ITEM and row['status'] == 'quantity_conflict'
                      and row['et']['quantity']['ref'] == expected['scope_ref']
                      and row['et']['quantity']['quote'] == expected['scope_quote']
                      and all(result['documents'][role]['document_sha256'] == gps_document_sha256(document)
                              for role, document in (('et', et), ('ppu', ppu))))
        results.append({'layout': variant, 'family': family, 'expected_values': expected_values,
                        'extraction': extraction, 'exact': extraction and notes.get(ITEM) in notes_allowed,
                        'result': result})
        if index:
            continue
        for name, patch, flag in (
            ('unlinked_section', {'sourceSection6Excerpt': 'Trecho de outra revisão'}, 'unconfirmed_ppu_source'),
            ('missing_link', {'sourceSection6Excerpt': None}, 'missing_ppu_source'),
            ('unit_conflict', {'unit': 'hora'}, 'unit_conflict'),
            ('other_description', {'description': 'descrição de outro serviço'}, 'ppu_description_mismatch'),
            ('same_quantity', {'estimatedQuantity': int(et_amount)}, None),
        ):
            changed = deepcopy(ppu)
            changed['content']['ppu_items'][0].update(**patch)
            reviewed = review(et, changed)
            exact = (not reviewed['learned_quantity_notes'] and
                     (flag in {finding['code'] for finding in reviewed['findings']} if flag
                      else reviewed['items'][0]['status'] == 'matched_quantity'))
            controls.append({'kind': name, 'exact': exact, 'result': reviewed})
        stale = review(et, changed, ppu_revision=revision(ppu))
        controls.append({'kind': 'stale', 'exact': stale.get('reason') == 'gps_snapshot_mismatch'
                         and not stale.get('learned_quantity_notes'), 'result': stale})
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'cases': results, 'controls': controls,
              'extracted': sum(row['extraction'] for row in results), 'exact': sum(row['exact'] for row in results),
              'controls_exact': sum(row['exact'] for row in controls)}
    write_report(output, report)
    print(f"Document quantities: extraction {report['extracted']}/{len(results)}, wording {report['exact']}/{len(results)}, "
          f"controls {report['controls_exact']}/{len(controls)}", flush=True)
    for row in results + controls:
        if not row['exact']:
            print(row.get('family', row.get('kind')), row['result'].get('learned_quantity_notes'), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
