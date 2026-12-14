"""Calibrate review thresholds on other purchases and measure held-out retrieval risk."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_clauses import CLAUSE_ROUTES
from kuma_native.long_training import file_hash
from kuma_native.research_sources import Passage
from tools.benchmark_clause_chat_runtime import case_name
from tools.benchmark_clause_evolution import encode
from tools.benchmark_clause_safeguards import FRESH
from tools.benchmark_public_clause_routing import choose_clause
from tools.kuma_contract_chat import open_clause_correction
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_procedure_staircase import write_report


THRESHOLDS = (.35, .45, .50, .55, .58, .62, .68, .75, .85, .95, 1.01)


def counts(records, threshold):
    proposed = [row['base'] or (row['correction'] if row['confidence'] >= threshold else None) for row in records]
    truth = [row['expected'] for row in records]
    return {'answered': sum(picked is not None for picked in proposed),
            'correct_references': sum(picked is not None and picked == expected for picked, expected in zip(proposed, truth)),
            'wrong_references': sum(picked is not None and picked != expected for picked, expected in zip(proposed, truth)),
            'correct_reviews': sum(picked is None and expected is None for picked, expected in zip(proposed, truth)),
            'total': len(records)}


def choose_threshold(calibration, reference):
    pairs = [(threshold, counts(calibration, threshold)) for threshold in THRESHOLDS]
    baseline_errors = counts(calibration, 1.01)['wrong_references']
    return max((entry for entry in pairs if entry[1]['wrong_references'] <= baseline_errors),
               key=lambda entry: (entry[1]['correct_references'], -entry[1]['wrong_references'], -abs(entry[0]-reference)))[0]


def reliability(records):
    proposals = [row for row in records if row['correction'] is not None]
    if not proposals:
        return {'n': 0, 'brier': None, 'bins': []}
    loss = sum((row['confidence'] - (row['correction'] == row['expected']))**2 for row in proposals)/len(proposals)
    bins = []
    for low, high in zip((0., .4, .6, .8), (.4, .6, .8, 1.01)):
        selected = [row for row in proposals if low <= row['confidence'] < high]
        if selected:
            bins.append({'interval': [low, high], 'n': len(selected),
                         'mean_confidence': sum(row['confidence'] for row in selected)/len(selected),
                         'observed_accuracy': sum(row['correction'] == row['expected'] for row in selected)/len(selected)})
    return {'n': len(proposals), 'brier': loss, 'bins': bins}


@torch.no_grad()
def run(args):
    profile = json.loads(args.profile.read_text())
    archived = json.loads(args.public.read_text())['cases']
    proved = json.loads(args.evaluation.read_text())['reserved']
    files = {role: args.root/profile['artifacts'][role]['path'] for role in ('parent', 'encoder', 'clause_router')}
    for role, path in files.items():
        if file_hash(path) != profile['artifacts'][role]['sha256']:
            raise ValueError(f'Unverified weights for {role}')
    saved = torch.load(files['clause_router'], weights_only=True, map_location='cpu')
    reference = nn.Linear(saved['weights']['weight'].shape[1], len(CLAUSE_ROUTES)).eval()
    reference.load_state_dict(saved['weights'], strict=True)
    threshold = float(saved['threshold'])
    candidate = open_clause_correction(args.candidate, args.decision, reference, files['clause_router'])
    encoder = load_question_encoder(files['parent'], files['encoder']).eval()
    cases = list(proved.items())
    vectors = encode(encoder, [value['question'] for _, value in cases])
    by_purchase = defaultdict(list)
    for (key, row), query in zip(cases, vectors, strict=True):
        if key.startswith('fresh/'):
            original = archived[FRESH[int(key.split('/')[1])][0]]
        elif key.startswith('absent/'):
            original = list(archived.values())[int(key.split('/')[1])*3]
        else:
            original = archived[key]
        passages = [Passage(**source) for source in original['candidates']]
        base = choose_clause(row['question'], passages, reference(query), threshold)
        residual = choose_clause(row['question'], passages, candidate(query), 0.)
        by_purchase[case_name(key)].append({'key': key, 'expected': row['expected'], 'base': base['picked'],
                                           'correction': residual['picked'], 'confidence': residual['confidence']})
    report = {'scope': 'Small public reference set. Each threshold is selected on the other two purchases.',
              'reference_threshold': threshold, 'folds': {}}
    for purchase, reserved in by_purchase.items():
        calibration = [row for name, rows in by_purchase.items() if name != purchase for row in rows]
        selected = choose_threshold(calibration, threshold)
        report['folds'][purchase] = {'selected': selected, 'reference': counts(reserved, threshold),
                                     'reserved': counts(reserved, selected), 'baseline': counts(reserved, 1.01),
                                     'reliability': reliability(reserved), 'cases': reserved}
        print('CLAUSE CALIBRATION', purchase, selected, report['folds'][purchase]['reserved'], flush=True)
    write_report(args.output, report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('root', 'profile', 'public', 'evaluation', 'candidate', 'decision', 'output'):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    run(args)
