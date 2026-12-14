"""Audit review decisions in archived fictional contract directive predictions."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


EXPLICIT_PROHIBITION = re.compile(
    r'^(?:em hipótese alguma|sob nenhuma (?:condição|circunstância)|é (?:vedad[oa]|proibid[oa])|'
    r'fica (?:vedad[oa]|proibid[oa])|não (?:utilizar|usar|realizar)|'
    r'(?:retirar|excluir) .+ da lista de .+ permitid[oa]s)\b', re.I,
)


def evaluate(methods, split, *, reserve):
    sequential, reptile = methods
    rows = []
    for left, right in zip(sequential, reptile, strict=True):
        expected, text = left['expected'], left['sentence']
        if any(left[key] != right[key] for key in ('family', 'sentence', 'expected')):
            raise ValueError('Paired predictions refer to different cases')
        if split == 'query':
            origins = [left['family'] + '/replay' if reserve else left['family']]
        else:
            origins = [key for key in left['predictions'] if key.endswith('/replay')] if reserve else list(left['predictions'])
        for origin in origins:
            a, b = left['predictions'][origin], right['predictions'][origin]
            agreed = a if a == b else 'review'
            phrase = bool(EXPLICIT_PROHIBITION.search(text))
            guarded = 'review' if phrase and agreed != 'prohibition' else agreed
            rows.append({'sentence': text, 'expected': expected, 'adaptation': origin,
                         'sequential': a, 'reptile': b, 'agreement': agreed, 'explicit_guard': guarded,
                         'explicit_prohibition': phrase})
    counts = {}
    for method in ('sequential', 'reptile', 'agreement', 'explicit_guard'):
        counts[method] = {
            'correct': sum(row[method] == row['expected'] for row in rows),
            'review': sum(row[method] == 'review' for row in rows),
            'wrong': sum(row[method] not in (row['expected'], 'review') for row in rows),
            'missed_prohibition': sum(row['expected'] == 'prohibition' and row[method] not in ('prohibition', 'review')
                                     for row in rows),
        }
    return {'total': len(rows), 'counts': counts, 'rows': rows}


def run(holdout, prior, output):
    reserve, previous = map(read, (holdout, prior))
    if (any(not report['complete'] or not report['fictional'] or report['promoted'] for report in (reserve, previous))
            or reserve['checkpoint_sha256'] != previous['checkpoint_sha256']):
        raise ValueError('Expected the archived fictional directive predictions')
    groups = {}
    for split in ('query', 'retention'):
        groups[f'reserve_{split}'] = evaluate(
            [reserve['results'][method]['cases'][split] for method in ('sequential', 'reptile')], split, reserve=True,
        )
        groups[f'previous_{split}'] = evaluate([
            [row for row in previous['results'][method]['0.25']['rows'] if row['split'] == split]
            for method in ('sequential', 'reptile')
        ], split, reserve=False)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False, 'retrospective': True,
                          'checkpoint_sha256': reserve['checkpoint_sha256'], 'source_sha256': file_hash(holdout),
                          'previous_sha256': file_hash(prior), 'groups': groups})
    for name, group in groups.items():
        print(name, group['counts'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('holdout', 'prior', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
