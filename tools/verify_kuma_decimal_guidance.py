"""Evaluate the active Kuma quantity writer on verified fictional decimal discrepancies."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import torch

from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_pilot import quantity_review
from tools.verify_kuma_decimal_et_ppu import CASES, fixture

ADDITIONAL = (
    ('mass-lower', '1.234,50', 'kg', '1234,51', 'kg', '1234,50 kg', '1234,51 kg'),
    ('length-higher', '10,01', 'm', '9,99', 'm', '10,01 m', '9,99 m'),
    ('unit-singular', '1', 'unidade', '1,50', 'unidade', '1 unidade', '1,5 unidades'),
    ('zero-approved', '0', 'kg', '0,08', 'kg', '0 kg', '0,08 kg'),
)


def main():
    parser = ArgumentParser()
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    profile = json.loads(args.profile.read_bytes())
    runtime = UnifiedKuma.from_profile(args.profile, profile)
    results = {}
    checks = [(key, planned, et_unit, proposed, ppu_unit, relation,
               phrases if relation == 'quantity_conflict' else ())
              for key, planned, et_unit, proposed, ppu_unit, relation, phrases in CASES]
    checks += [(key, et, source_unit, ppu, proposal_unit, 'quantity_conflict', (wanted, offered))
               for key, et, source_unit, ppu, proposal_unit, wanted, offered in ADDITIONAL]

    for key, et, source_unit, ppu, proposal_unit, relation, phrases in checks:
        documents, request, _ = fixture(et, source_unit, ppu, proposal_unit)
        result = quantity_review(runtime, lambda identity: (documents[identity], identity + '.json'), request)
        row, = result['items']
        note = result['learned_quantity_notes'].get(row['item'])
        accepted = note is None
        if phrases:
            wanted, offered = phrases
            accepted = note is not None and f'de {offered} para {wanted}' in note and row['item'] in note
        results[key] = {'expected_relation': relation, 'answer': note, 'expected_values': phrases,
                        'decision_matches': row['status'] == relation, 'wording_matches': accepted,
                        'et': row['et'], 'ppu': row['ppu']}
        print(key, row['status'], accepted, note, flush=True)

    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': profile['checkpoint_sha256'],
              'benchmark_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
              'total': len(results), 'passed': sum(r['decision_matches'] and r['wording_matches'] for r in results.values()),
              'redactions': sum(r['answer'] is not None for r in results.values()), 'results': results}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(report['passed'], '/', report['total'], flush=True)


if __name__ == '__main__':
    main()
