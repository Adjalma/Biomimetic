"""Audit case-level agreement in the three archived paired reserve comparisons."""

from collections import Counter, defaultdict
from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
from unicodedata import normalize


ROOT = Path(__file__).resolve().parent
TRIALS = (
    (382236607, 'liberacao-v3/verificacao.json', 'kaggle-382236607/kuma-unificada/casos-dificeis/cases.json'),
    (382271103, 'kaggle-382271103/report.json', 'kaggle-382271103/cases.json'),
    (382402853, 'redacao-identidade-gpu/report.json', 'redacao-identidade-gpu/cases.json'),
)
ARMS = ('sequential', 'reptile')


def audit_reserves(trials):
    held_rows = set()
    held_prompts = set()
    held_families = set()
    shared_controls = None
    rounds = []
    for version, _, fixture_name in trials:
        fixtures, _ = read(fixture_name)
        held = fixtures['held']
        training = fixtures['train'] + fixtures['replay']
        controls = fixtures['protected'] if 'protected' in fixtures else fixtures['controls']
        cases = {json.dumps(row, sort_keys=True, ensure_ascii=False) for row in held}
        prompts = {row['prompt'] for row in held}
        families = {row['family'] for row in held}
        control_rows = {json.dumps(row, sort_keys=True, ensure_ascii=False) for row in controls}
        if shared_controls is None:
            shared_controls = control_rows
        if (len(control_rows) != 40 or control_rows != shared_controls or len(cases) != len(held)
                or cases & held_rows or prompts & held_prompts or families & held_families
                or prompts & {row['prompt'] for row in training + controls}
                or families & {row['family'] for row in training}):
            raise ValueError(f'Unexpected overlap among training, reserves and controls: {fixture_name}')
        held_rows.update(cases)
        held_prompts.update(prompts)
        held_families.update(families)
        rounds.append({'version': version, 'train': len(fixtures['train']), 'replay': len(fixtures['replay']),
                       'held_cases': len(cases), 'held_prompts': len(prompts), 'held_families': len(families)})
    return {'rounds': rounds, 'held_cases': len(held_rows), 'held_prompts': len(held_prompts),
            'held_families': len(held_families), 'shared_controls': len(shared_controls)}


def audit_cross_rounds(trials):
    def values(rows, key):
        return {' '.join(normalize('NFKC', row[key]).casefold().split()) for row in rows}

    fixtures = {version: read(name)[0] for version, _, name in trials}
    partitions = ('train', 'replay', 'calibration')
    comparisons = []
    for reserved_version, reserved in fixtures.items():
        held = reserved['held']
        for training_version, development in fixtures.items():
            for partition in partitions:
                rows = development[partition]
                matches = {key: sorted(values(held, key) & values(rows, key)) for key in ('prompt', 'family')}
                comparisons.append({'reserved_version': reserved_version, 'checked_version': training_version,
                                    'partition': partition, **matches})
    return {'comparisons': len(comparisons), 'leaks': [row for row in comparisons if row['prompt'] or row['family']]}


def audit_values_and_templates(trials):
    def binding(row):
        return row['group'], json.dumps(row['values'], sort_keys=True, ensure_ascii=False)

    rounds = []
    for version, report_name, fixture in trials:
        cases, digest = read(fixture)
        results, _ = read(report_name)
        train = cases['train']
        bindings = {binding(row) for row in train}
        templates = {(row['group'], row['target']) for row in train}
        held = cases['held']
        baseline = results['reference'] if 'reference' in results else results['baseline']['held']['answers']
        drafts = {}
        for method in ('baseline', *ARMS):
            changes = {} if method == 'baseline' else results['arms'][method]['held']['changes']
            rejected = Counter()
            for row in held:
                key = row['key']
                answer = changes[key]['measured'] if key in changes else baseline[key]
                if answer['answer'] is None:
                    ending = 'with_terminal_punctuation' if answer['draft'].rstrip().endswith(('.', '?', '!')) else 'without_terminal_punctuation'
                    rejected[(answer['group'], answer['draft'].strip(), ending)] += 1
            drafts[method] = [{'task': task, 'draft': draft, 'ending': ending, 'cases': total}
                              for (task, draft, ending), total in rejected.items()]
        shared = [row['key'] for row in held if binding(row) in bindings]
        new_recoveries = []
        for row in held:
            key = row['key']
            if key in shared or baseline[key]['answer'] is not None:
                continue
            improvements = {method: changes[key]['measured'] for method in ARMS
                            if key in (changes := results['arms'][method]['held']['changes'])
                            and changes[key]['measured']['answer'] is not None}
            if improvements:
                new_recoveries.append({'key': key, 'values': row['values'], 'reference': baseline[key],
                                       'improvements': improvements})
        strata = {}
        for label, keys in (('seen', shared), ('new', [row['key'] for row in held if row['key'] not in shared])):
            correct = {'baseline': sum(baseline[key]['answer'] is not None for key in keys)}
            for method in ARMS:
                changes = results['arms'][method]['held']['changes']
                correct[method] = sum((changes[key]['measured'] if key in changes else baseline[key])['answer'] is not None
                                      for key in keys)
            strata[label] = {'cases': len(keys), 'correct': correct}
        for method in ARMS:
            if sum(group['correct'][method] for group in strata.values()) != results['arms'][method]['held']['correct']:
                raise ValueError(f'Value-stratified results differ from the archived totals: {report_name}')
        rounds.append({'version': version, 'fixture': fixture, 'fixture_sha256': digest, 'cases': len(held),
                       'shared_bindings': shared,
                       'shared_target_templates': [row['key'] for row in held if (row['group'], row['target']) in templates],
                       'strata': strata, 'new_recoveries': new_recoveries, 'rejected_drafts': drafts})
    return {'complete': True, 'promoted': False, 'rounds': rounds}


def read(name):
    with (ROOT / name).open('rb') as stream:
        sha = file_digest(stream, 'sha256').hexdigest()
        stream.seek(0)
        return json.load(stream), sha


def compare(version, report_name, fixture_name):
    report, report_sha = read(report_name)
    fixtures, fixture_sha = read(fixture_name)
    held = {row['key']: row['family'] for row in fixtures['held']}
    if len(held) != len(fixtures['held']):
        raise ValueError(f'Duplicate held keys in {fixture_name}')
    results = {arm: report['arms'][arm]['held'] for arm in ARMS}
    transitions = defaultdict(dict)
    for arm, result in results.items():
        if result['cases'] != len(held) or set(result['changes']) - held.keys():
            raise ValueError(f'Unexpected held keys in {report_name}')
        for key, change in result['changes'].items():
            transitions[key][arm] = (change['expected']['answer'], change['measured']['answer'])
    counts = Counter()
    families = defaultdict(Counter)
    discordant = []
    for key, changes in transitions.items():
        before, = {pair[0] for pair in changes.values()}
        sequential, reptile = (changes.get(arm, (before, before))[1] for arm in ARMS)
        checks = {'text_changed_in_either': True,
                  'both_recovered': before is None and sequential is not None and reptile is not None,
                  'sequential_only_correct': sequential is not None and reptile is None,
                  'reptile_only_correct': reptile is not None and sequential is None}
        for arm, answer in zip(ARMS, (sequential, reptile), strict=True):
            checks[f'{arm}_gained'] = before is None and answer is not None
            checks[f'{arm}_lost'] = before is not None and answer is None
        counts.update(checks)
        families[held[key]].update(checks)
        if (sequential is None) != (reptile is None):
            discordant.append({'key': key, 'family': held[key], 'sequential': sequential, 'reptile': reptile})
    baseline, = {result['archived_correct'] for result in results.values()}
    correct = {arm: result['correct'] for arm, result in results.items()}
    if any(correct[arm] != baseline + counts[f'{arm}_gained'] - counts[f'{arm}_lost'] for arm in ARMS):
        raise ValueError(f'Archived counts disagree with the case changes in {report_name}')
    control = 'retention' if version == 382236607 else 'controls'
    protection = {arm: report['arms'][arm][control] for arm in ARMS}
    if any(len(protection[arm]['changes']) or protection[arm]['cases'] != 40 for arm in ARMS):
        raise ValueError(f'Protected controls changed in {report_name}')
    return {'version': version, 'report': report_name, 'report_sha256': report_sha, 'fixtures': fixture_name,
            'fixtures_sha256': fixture_sha, 'cases': len(held), 'family_count': len(set(held.values())),
            'baseline': baseline, 'correct': correct, 'controls_unchanged': 40,
            'changes': {name: int(value) for name, value in counts.items() if value},
            'families_with_changes': {family: {name: int(value) for name, value in metrics.items() if value}
                                      for family, metrics in families.items()}, 'discordant_correctness': discordant}


def equal_family_weight(trials):
    rounds = []
    differences = []
    for metadata, trial in zip(TRIALS, trials, strict=True):
        fixtures, _ = read(metadata[2])
        sizes = Counter(row['family'] for row in fixtures['held'])
        shifts = defaultdict(Counter)
        for row in trial['discordant_correctness']:
            shifts[row['family']]['sequential_only_correct'] += row['sequential'] is not None
            shifts[row['family']]['reptile_only_correct'] += row['reptile'] is not None
        families = {}
        for family, size in sizes.items():
            counts = shifts[family]
            difference = (counts['sequential_only_correct'] - counts['reptile_only_correct']) / size
            families[family] = {'cases': size, 'sequential_only_correct': counts['sequential_only_correct'],
                                'reptile_only_correct': counts['reptile_only_correct'], 'difference': difference}
            differences.append(difference)
        rounds.append({'version': trial['version'], 'families': families,
                       'mean_accuracy_difference': sum(row['difference'] for row in families.values()) / len(families)})
    return {'complete': True, 'promoted': False, 'rounds': rounds, 'families': len(differences),
            'mean_accuracy_difference': sum(differences) / len(differences)}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--equal-family-report', type=Path)
    parser.add_argument('--values-report', type=Path)
    args = parser.parse_args()
    trials = [compare(*trial) for trial in TRIALS]
    for trial in trials:
        print(trial['version'], trial['correct'], trial['changes'], flush=True)
    text = json.dumps({'complete': True, 'promoted': False, 'trials': trials}, ensure_ascii=False, indent=2) + '\n'
    destination = ROOT / 'comparacao-metodos-pareados.json'
    if args.equal_family_report is None and args.values_report is None:
        destination.write_text(text, encoding='utf-8')
    else:
        if destination.read_text(encoding='utf-8') != text:
            raise ValueError('The new comparison differs from the archived paired report')
        if args.equal_family_report is not None:
            summary = equal_family_weight(trials)
            args.equal_family_report.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            print('Mean accuracy difference across families:', summary['mean_accuracy_difference'], flush=True)
        if args.values_report is not None:
            summary = audit_values_and_templates(TRIALS)
            args.values_report.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            for row in summary['rounds']:
                print(row['version'], len(row['shared_bindings']), len(row['shared_target_templates']), row['cases'], flush=True)
