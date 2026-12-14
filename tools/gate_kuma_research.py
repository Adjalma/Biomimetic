"""Record a research-only promotion decision from existing independent evaluation reports."""
import argparse
import json
from pathlib import Path

from kuma_native.long_training import file_hash
from kuma_native import promotion
from tools.train_procedure_staircase import write_report


def grounded_evidence(expected, observed):
    if expected == observed:
        return 'verified'
    return 'review' if observed is None else 'unsupported'


def clause_outcome(report):
    cases = report['reserved']
    baseline = {key: grounded_evidence(row['expected'], row['base']['picked']) for key, row in cases.items()}
    candidate = {key: grounded_evidence(row['expected'], row['final']) for key, row in cases.items()}
    retained = all(row['final'] == row['expected'] for row in cases.values()
                   if row['base']['picked'] == row['expected'] and row['expected'] is not None)
    return baseline, candidate, retained


def exact_cases(rows, key, accepted):
    results = {}
    for row in rows:
        label = key(row)
        if label in results:
            raise ValueError(f'Nonunique held-out identifier {label}')
        results[label] = 'verified' if accepted(row) else 'review'
    return results


def quantity_outcome(report):
    selection = report['selected']
    if selection is None:
        raise ValueError('Quantity study selected no candidate on calibration')
    expected = report['reserved_baseline']['rows']
    proposed = report['reserved_selected']['rows']
    stage = next(s for s in report['stages'] if s['stage'] == selection['stage'])
    retained = stage['arms'][selection['name']]['old_active_identical']
    key = lambda row: f"{row['case']}/{row['group']}"
    valid = lambda row: row['technical_valid'] and row['answer'] is not None
    return exact_cases(expected, key, valid), exact_cases(proposed, key, valid), retained


def placement_outcome(report):
    source, candidate = (report['arms'][site] for site in ('after_decoder', 'last_ffn'))
    key = lambda row: '/'.join([str(group) for group in row['pair']] + list(row['items']))
    eligible = lambda row: row['answer'] is not None
    retained = source['prior_outputs_identical'] and candidate['prior_outputs_identical']
    return (exact_cases(source['reserved']['after'], key, eligible),
            exact_cases(candidate['reserved']['after'], key, eligible), retained)


def citation_outcome(report):
    control = report['arms']['joint_reptile']['by_family']
    improved = report['arms']['footer_reptile']['by_family']
    key = lambda row: f"{row['item']}/{row['group']}"
    base = [row for family in control.values() for row in family['after']]
    proposal = [row for family in improved.values() for row in family['after']]
    return (exact_cases(base, key, lambda row: row['answer'] is not None),
            exact_cases(proposal, key, lambda row: row['full_answer'] is not None),
            report['original_identical_after_all_arms'])


def chat_outcome(report):
    baseline = {key: row['baseline']['outcome'] for key, row in report['reserved'].items()}
    candidate = {key: row['candidate']['outcome'] for key, row in report['reserved'].items()}
    previous_items = [row for indicators in report['item_retention'].values() for row in indicators]
    retained = bool(previous_items) and all(row['identical'] and row['quantity_exact'] for row in previous_items)
    return baseline, candidate, retained


def public_quantity_outcome(report):
    key = lambda row: f"{row['notice']}/{row['item']}"
    supported = lambda row: row['correct'] and row['answer'] is not None
    return (exact_cases(report['baseline']['rows'], key, supported),
            exact_cases(report['candidate']['rows'], key, supported), report['old_active_outputs_identical'])


def quantity_fallback_outcome(report):
    baseline, candidate, retained = {}, {}, True
    for partition, series in report['partitions'].items():
        field = 'answer' if partition.startswith('public_') else 'accepted'
        before, after = series['before'], series['after']
        if before.keys() != after.keys():
            raise ValueError(f'The paired cases changed in {partition}')
        for key, row in before.items():
            label = f'{partition}/{key}'
            baseline[label] = 'verified' if row[field] is not None else 'review'
            candidate[label] = 'verified' if after[key][field] is not None else 'review'
            if baseline[label] == 'verified' and row != after[key]:
                retained = False
    return baseline, candidate, retained


def procedure_fallback_outcome(report):
    key=lambda row:f"{row['item']}/{row['verified_action']}"
    eligible=lambda row:row['status']=='answered' and row['answer'] is not None
    baseline=exact_cases(report['before'],key,eligible)
    candidate=exact_cases(report['after'],key,eligible)
    new={key(row):row for row in report['after']}
    retained=report['unresolved_findings_retained'] and all(row==new.get(key(row)) for row in report['before']
                                                          if eligible(row))
    return baseline,candidate,retained


WORKFLOWS = {'clause': clause_outcome, 'quantity': quantity_outcome, 'placement': placement_outcome,
             'citation': citation_outcome, 'chat': chat_outcome, 'public_quantity': public_quantity_outcome,
             'quantity_fallback': quantity_fallback_outcome, 'procedure_fallback':procedure_fallback_outcome}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workflow', choices=WORKFLOWS)
    parser.add_argument('report', type=Path)
    parser.add_argument('decision', type=Path)
    args = parser.parse_args()
    if args.decision.resolve() == args.report.resolve():
        parser.error('A decision must not replace the source evaluation')
    source = json.loads(args.report.read_bytes())
    baseline, candidate, retained = WORKFLOWS[args.workflow](source)
    result = promotion.compare_results(baseline, candidate, historical_outputs_preserved=retained)
    decision = {'workflow': args.workflow, 'evaluation_sha256': file_hash(args.report),
                'evaluation': str(args.report), 'evaluator_sha256': file_hash(Path(__file__)),
                'rule_sha256': file_hash(Path(promotion.__file__)), **result}
    write_report(args.decision, decision)
    print(json.dumps(decision, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
