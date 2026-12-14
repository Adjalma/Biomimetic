"""Check note-to-item correspondences when fictional PPU row order changes."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_document_extraction import SERVICES, SCOPE, fixture, table
from tools.benchmark_quantity_branching import ACTION
from tools.kuma_gps_pilot import quantity_review
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


ROWS = (
    ('2.04', 'catalogação de caixas', 'lote', '9', 12, 'lote'),
    ('2.4', 'limpeza de suportes', 'unidade', '21', 19, 'unidade'),
    ('2.40', 'revisão de painéis', 'm²', '2,5', 3.75, 'm^2'),
    ('20.04', 'organização de caixas', 'lote', '5', 8, 'lote'),
    ('20.4', 'triagem de películas', 'lote', '7', 7, 'lote'),
    ('20.40', 'inventário de armários', 'hora', '4', 6, 'unidade'),
)
EXPECTED = {
    '2.04': {'I': '2.04', 'E': '9 lotes', 'P': '12 lotes'},
    '2.4': {'I': '2.4', 'E': '21 unidades', 'P': '19 unidades'},
    '2.40': {'I': '2.40', 'E': '2,5 m²', 'P': '3,75 m²'},
}


def run(profile, source, output):
    active, previous = read(profile), read(source)
    if (not previous['complete'] or previous['promoted'] or not previous['fictional']
            or previous['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the verified mixed commercial and quantitative cases')
    et, ppu, plan = fixture('subsecao', SERVICES[0])
    section = next(row for row in et['content']['sections'] if row['number'] == plan['scope_ref'])
    heading, _ = table(SCOPE, ('',) * len(SCOPE))
    scope_rows, proposals = [], []
    for item, service, unit, amount, proposed, ppu_unit in ROWS:
        _, quote = table(SCOPE, (item, service, unit, amount))
        scope_rows.append(quote)
        proposal = {'itemNumber': item, 'description': service, 'estimatedQuantity': proposed, 'unit': ppu_unit,
                    'sourceSection6Excerpt': quote}
        if item == '20.04':
            proposal['sourceSection6Excerpt'] = scope_rows[0]
        if item == '2.4':
            proposal['unitPrice'] = 97.23
        proposals.append(proposal)
    section['content'] = '\n'.join([*heading.splitlines()[:2], *scope_rows])
    runtime = UnifiedKuma.from_profile(profile, active)

    def review(order):
        payload = deepcopy(ppu)
        payload['content']['ppu_items'] = [proposals[index] for index in order]
        docs = {et['id']: et, payload['id']: payload}

        def lookup(identifier):
            return docs[identifier], identifier + '.json'

        return quantity_review(runtime, lookup, {'et': revision(et), 'ppu': revision(payload)})

    orders = {'original': tuple(range(len(ROWS))), 'reversed': tuple(reversed(range(len(ROWS)))),
              'mixed': (5, 3, 1, 4, 2, 0)}
    result = {name: review(order) for name, order in orders.items()}
    choices = {item: {render_reply(text, values) for text in WORDING[ACTION]} for item, values in EXPECTED.items()}
    checks = {}
    for name, audit in result.items():
        notes = audit['learned_quantity_notes']
        findings = {(row['item'], row['code']) for row in audit['findings']}
        checks[name] = (notes.keys() == EXPECTED.keys() and all(note in choices[item] for item, note in notes.items())
                        and {('20.04', 'unconfirmed_ppu_source'), ('20.40', 'unit_conflict'), ('2.4', 'financial_field')}
                        <= findings and all('97,23' not in note and '97.23' not in note for note in notes.values()))
    checks['same_wording'] = all(audit['learned_quantity_notes'] == result['original']['learned_quantity_notes']
                                 for audit in result.values())
    for name, audit in result.items():
        items = {row['item']: row for row in audit['items']}
        checks[f'{name}_citations'] = all(items[item]['et']['quantity']['quote'] == quote
                                         and items[item]['et']['quantity']['ref'] == section['number']
                                         and items[item]['ppu']['quantity']['ref'] == f'Item {item} / quantidade'
                                         for (item, *_), quote in zip(ROWS, scope_rows, strict=True))
    report = {'complete': all(checks.values()), 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'cases': result, 'checks': checks, 'passed': sum(checks.values())}
    write_report(output, report)
    print(f"Multi-item quantity notes: {report['passed']}/{len(checks)}", flush=True)
    if not report['complete']:
        print([name for name, passed in checks.items() if not passed], flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
