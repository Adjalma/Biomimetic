"""Compare the active execution rule with learned classifiers on archived predictions."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import re

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_payment_measurement_intent import candidate


def outcome(choice, actual):
    if choice is None:
        return 'review_execution' if actual else 'review_planned'
    if choice == actual:
        return 'automatic_correct'
    return 'missed_execution' if actual else 'false_execution'


def evaluate(trial):
    names = ('agreement_only', 'router_only', 'router_breaks_ties', 'unanimous')
    counts = {name: Counter(dict.fromkeys(('automatic_correct', 'missed_execution', 'false_execution',
                                          'review_execution', 'review_planned'), 0)) for name in names}
    transitions = Counter(dict.fromkeys(('joint_errors_router_fixed', 'joint_correct_router_lost',
                                         'router_correct_when_models_disagreed', 'model_disagreements'), 0))
    cases = []
    for case in trial['cases']:
        actual = case['actual_execution']
        rule = asks_execution_status(case['question'])
        outcomes = []
        for row in case['decisions']:
            sequential, reptile = row['sequential'], row['reptile']
            agreement = sequential if sequential == reptile else None
            choices = (agreement, rule, rule if agreement is None else agreement,
                       rule if rule == agreement else None)
            decisions = {name: outcome(choice, actual) for name, choice in zip(names, choices, strict=True)}
            for name, decision in decisions.items():
                counts[name][decision] += 1
            transitions['joint_errors_router_fixed'] += agreement is not None and agreement != actual and rule == actual
            transitions['joint_correct_router_lost'] += agreement == actual and rule != actual
            transitions['router_correct_when_models_disagreed'] += agreement is None and rule == actual
            transitions['model_disagreements'] += agreement is None
            outcomes.append({'assignment': row['assignment'], 'decisions': decisions})
        cases.append({'question': case['question'], 'rule': rule, 'outcomes': outcomes})
    if dict(counts['agreement_only']) != {key: value for key, value in trial['counts'].items() if key != 'predictions'}:
        raise ValueError('Agreement outcomes differ from the archived study')
    return {'counts': {name: dict(values) for name, values in counts.items()}, 'transitions': dict(transitions), 'cases': cases}


CONTRACT_DIRECTIVE = re.compile(
    r'\b(?:a ET|a PPU|a especificação|o procedimento|o projeto|o mapa|o edital|o contrato)\s+'
    r'(?:pede|indica|manda|define|determina|exige)\b|\b(?:pedid[oa]s?|exigid[oa]s?)\s+(?:na ET|no edital|no contrato)\b',
    re.I,
)


def evaluate_temporal_review(trial, cues, *, directive_review=False):
    patterns = {label: re.compile(pattern, re.I) for label, pattern in cues.items()}
    totals = Counter(dict.fromkeys(('automatic_correct', 'missed_execution', 'false_execution',
                                    'review_execution', 'review_planned'), 0))
    cases = []
    for case in trial['cases']:
        question = case['question']
        direct = ' '.join(part for part in re.split(r'(?<=[.!?])\s+', question) if part.endswith('?')) or question
        labels = [label for label, pattern in patterns.items() if pattern.search(direct)]
        recorded = candidate(question, refine=True, bulletin=True, historical_bulletin=True, record_quantity=True,
                             delivery_minutes=True, final_bulletin=True, bulletin_source=True, direct_request=True)
        planned = bool({'obligation', 'projection'}.intersection(labels))
        if directive_review:
            planned = planned or bool(CONTRACT_DIRECTIVE.search(direct))
        decisions = []
        for row in case['decisions']:
            a, b = row['sequential'], row['reptile']
            choice = a if a == b else None
            if (choice is True and planned and not recorded) or (choice is False and recorded):
                choice = None
            result = outcome(choice, case['actual_execution'])
            totals[result] += 1
            decisions.append({'assignment': row['assignment'], 'decision': result})
        cases.append({'question': question, 'cues': labels, 'recorded': recorded, 'decisions': decisions})
    return {'cases': cases, 'counts': dict(totals)}


def run(profile, source, output, *, temporal=None, directive_review=False):
    if directive_review and temporal is None:
        raise ValueError('Directive review requires the archived temporal cues')
    active, archive = read(profile), read(source)
    if (not archive['complete'] or not archive['fictional'] or archive['promoted']
            or archive['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the current checkpoint disagreement audit')
    reports = {name: evaluate(trial) for name, trial in archive['trials'].items()}
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source), 'trials': reports}
    if temporal is not None:
        settings = read(temporal)
        if (not settings['complete'] or settings['promoted'] or settings['checkpoint_sha256'] != active['checkpoint_sha256']):
            raise ValueError('Expected the previously archived temporal cues')
        report['temporal_sha256'] = file_hash(temporal)
        for name, trial in archive['trials'].items():
            reports[name]['temporal_review'] = evaluate_temporal_review(trial, settings['temporal_cues'])
            if directive_review:
                reports[name]['directive_review'] = evaluate_temporal_review(trial, settings['temporal_cues'],
                                                                            directive_review=True)
    write_report(output, report)
    for name, trial in reports.items():
        print(name, trial['transitions'], trial['counts'], flush=True)
        if 'temporal_review' in trial:
            print('temporal review', trial['temporal_review']['counts'], flush=True)
        if 'directive_review' in trial:
            print('directive review', trial['directive_review']['counts'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--temporal', type=Path)
    parser.add_argument('--directive-review', action='store_true')
    run(**vars(parser.parse_args()))
