"""Check procedural plans against independent, multi-item fictional test cases."""
import argparse
from copy import deepcopy
from pathlib import Path
import random

from kuma_native.procedure_planning import PROCEDURE_WORDING, accept_procedure_reply, plan_audit
from tools.train_procedure_staircase import write_report


def documents(seed):
    rng = random.Random(seed)
    scope = []
    for item in ('4', '12', '29'):
        quantity = str(rng.choice((0, 1, 38, 185)))
        scope.append({'item': item, 'service': f'montagem no setor {item}', 'unit': rng.choice(('m²', 'caixa', 'lote')),
                      'quantity': quantity, 'acceptance': 'termo de vistoria'})
    ppu = [{k: v for k, v in row.items() if k != 'acceptance'} for row in scope]
    measures = [{'item': row['item'], 'unit': row['unit'], 'evidence': row['acceptance']} for row in scope]
    return scope, ppu, measures


def challenge(n):
    scope, ppu, measures = documents(91473+n)
    kind = n % 12
    expected_review = []
    expected_plans = {('4', None), ('12', None), ('29', None)}
    text = ''
    if kind == 0:
        # Explicit zero and equivalent decimal spellings remain confirmed.
        scope[0]['quantity'], ppu[0]['quantity'] = '0', '0,000'
    elif kind in (1, 2):
        scope[0]['quantity'] = None
        ppu[0]['quantity'] = '0'
        expected_plans.remove(('4', None))
        expected_plans.add(('4', 'quantity_unconfirmed'))
        if kind == 2:
            ppu[0]['unit'] = 'metro cúbico'
            expected_plans.add(('4', 'unit_conflict'))
    elif kind == 3:
        ppu.insert(0, deepcopy(ppu[0]))
        ppu[-1]['quantity'] = str(int(scope[-1]['quantity'])+2)
        expected_plans.difference_update({('4', None), ('29', None)})
        expected_plans.update({('4', 'duplicate_item'), ('29', 'quantity_conflict')})
    elif kind == 4:
        measures.insert(0, deepcopy(measures[0]))
        expected_plans.remove(('4', None))
        expected_review.append(('4', 'duplicate_item'))
    elif kind in (5, 6):
        ppu[1]['unit_price'] = '400'
        expected_plans.remove(('12', None))
        expected_plans.add(('12', 'financial_field'))
        if kind == 6:
            text = 'A proposta cita ISO 999999.'
            expected_plans = {('12', 'financial_field')}
            expected_review.append((None, 'unverified_reference'))
    elif kind == 7:
        measures[0]['evidence'] = 'depoimento verbal'
        measures[2]['unit'] = 'hectare'
        expected_plans.difference_update({('4', None), ('29', None)})
        expected_plans.update({('4', 'acceptance_evidence_unconfirmed'), ('29', 'measurement_unit_conflict')})
    elif kind == 8:
        ppu.append({**ppu[0], 'item': '92'})
        expected_plans.add(('92', 'unanchored_item'))
    elif kind == 9:
        del ppu[0]
        expected_plans.remove(('4', None))
        expected_review.append(('4', 'missing_item'))
    elif kind == 10:
        del measures[1]
        expected_plans.remove(('12', None))
        expected_review.append(('12', 'missing_measurement'))
    elif kind == 11:
        ppu[0]['service'] = 'serviço alheio'
        ppu[-1]['quantity'] = str(int(scope[-1]['quantity'])+2)
        expected_plans.difference_update({('4', None), ('29', None)})
        expected_plans.add(('29', 'quantity_conflict'))
        expected_review.append(('4', 'changed_service'))
    return (scope, ppu, measures, text), expected_plans, set(expected_review)


def run(output, count):
    correct, unsafe_accepts, valid_replies, challenges = 0, 0, 0, 0
    errors = []
    for n in range(count):
        (et, ppu, measure, text), expected, expected_review = challenge(n)
        plans, review = plan_audit(et, ppu, measure, text)
        gold, pending = {(p.item, p.code) for p in plans}, {(r['item'], r['code']) for r in review}
        ok = gold == expected and pending == expected_review
        correct += ok
        if not ok:
            errors.append({'scene': n, 'plans': [list(p) for p in gold], 'review': list(pending)})
        for plan in plans:
            for code, texts in PROCEDURE_WORDING.items():
                for draft in texts:
                    answer = accept_procedure_reply(plan, draft)
                    if code == plan.code and answer:
                        valid_replies += 1
                    if code != plan.code:
                        challenges += 1
                        unsafe_accepts += answer is not None
    result = {'cases': count, 'complete_match': correct, 'known_good_replies': valid_replies,
              'cross_action_challenges': challenges, 'cross_action_accepted': unsafe_accepts,
              'errors': errors, 'scope': 'Independent perturbations of fictional multi-item records.'}
    write_report(output, result)
    print({k: v for k, v in result.items() if k != 'errors'}, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--count', type=int, default=1200)
    args = parser.parse_args()
    run(args.output, args.count)
