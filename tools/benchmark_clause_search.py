"""Compare classical and quantum-inspired search over Kuma support selection."""
import argparse
import json
from pathlib import Path
from statistics import median
import time

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_clauses import CLAUSE_ROUTES, asks_execution_status, focus_clause
from kuma_native.contract_conversation import SELECTOR_LOGIT_SCALE
from kuma_native.long_training import file_hash
from tools.benchmark_clause_evolution import CALIBRATION, TRAIN, encode
from tools.benchmark_clause_meta_update import SUPPORT
from tools.benchmark_clause_metric import CALIBRATION_EXTRA, EXAMPLES, heldout, matrix, predict, stats
from tools.kuma_contract_chat import open_clause_correction
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_procedure_staircase import write_report


THRESHOLDS = (.50, .58, .66, .74, .82, .90, .97, 1.01)
GROUPS = len(CLAUSE_ROUTES) + 1
BITS = GROUPS * 3
METHODS = ('uniform', 'classical_mutation', 'classical_distribution', 'amplitude_rotation')
SEEDS = (3, 7, 13, 17, 23, 29, 37, 43, 53, 61, 71, 83)


def decode(bits):
    return bits.reshape(GROUPS, 3) @ np.array([1, 2, 4])


def similarities(encoder, examples, vectors):
    bank = [[query for templates in examples for query in templates[route]] for route in CLAUSE_ROUTES]
    if any(len(rows) != 8 for rows in bank):
        raise ValueError('Expected eight independent support examples for each role')
    support = encode(encoder, [query for role in bank for query in role]).reshape(len(CLAUSE_ROUTES), 8, -1)
    support = F.normalize(support, dim=-1)
    scores = 15 * support @ F.normalize(vectors, dim=-1).T
    return scores.numpy(), bank


def objective(scores, original, questions, expected):
    label = {route: index for index, route in enumerate(CLAUSE_ROUTES)}
    observed = np.array([label[route] for route in original])
    desired = np.array([label[route] for route in expected])
    applicable = np.array([not asks_execution_status(question) for question in questions])
    other = label['']
    focus = np.array([[label[focus_clause(question, route)] for route in CLAUSE_ROUTES] for question in questions])
    slots = np.arange(len(CLAUSE_ROUTES))
    sample = np.arange(len(questions))
    choice_allowed = (observed == other) & applicable
    protected = observed == desired
    base_unsupported = np.count_nonzero((observed != desired) & (observed != other))

    def evaluate(bits):
        genes = decode(bits)
        available = scores[slots, genes[:-1], :].T
        best = available.argmax(axis=1)
        selected = available[sample, best]
        certainty = 1 / np.exp(available - selected[:, None]).sum(axis=1)
        preferred = focus[sample, best]
        final = np.where(choice_allowed & (certainty >= THRESHOLDS[genes[-1]]), preferred, observed)
        hit = final == desired
        extra = int(np.count_nonzero((~hit) & (final != other)) - base_unsupported)
        regression = int(np.count_nonzero(protected & (~hit)))
        return {'correct': int(np.count_nonzero(hit)), 'unsupported': int(extra + base_unsupported),
                'added_unsupported': extra, 'previous_correct_lost': regression,
                'gains': int(np.count_nonzero((~protected) & hit))}

    return evaluate


def quality(metrics):
    return (-metrics['added_unsupported'], -metrics['previous_correct_lost'], metrics['correct'])


def search(evaluate, method, budget, seed):
    rng = np.random.default_rng(seed)
    # Every method begins with the same no-fallback option and counts it in its budget.
    champion = np.ones(BITS, dtype=np.int8)
    best = evaluate(champion)
    seen = {tuple(champion)}
    ran = 1
    classical = np.full(BITS, .5)
    angles = np.full(BITS, np.pi/4)
    limit = np.arcsin(np.sqrt(.05))
    for _ in range((budget+7)//8):
        population = []
        for _ in range(min(8, budget-ran)):
            for retry in range(50):
                if method == 'uniform' or retry > 40:
                    genome = rng.integers(0, 2, BITS, dtype=np.int8)
                elif method == 'classical_mutation':
                    genome = champion ^ (rng.random(BITS) < .13).astype(np.int8)
                else:
                    probabilities = classical if method == 'classical_distribution' else np.sin(angles)**2
                    genome = (rng.random(BITS) < probabilities).astype(np.int8)
                key = tuple(genome)
                if key not in seen:
                    break
            else:
                raise RuntimeError('Unable to generate a distinct candidate within the search budget')
            seen.add(key)
            result = evaluate(genome)
            population.append((genome, result))
            ran += 1
            if quality(result) > quality(best):
                champion, best = genome, result
        if population:
            local, _ = max(population, key=lambda entry: quality(entry[1]))
            if method == 'classical_distribution':
                classical = np.clip(.87*classical + .13*local, .05, .95)
            elif method == 'amplitude_rotation':
                angles = np.clip(angles + .075*(2*local-1), limit, np.pi/2-limit)
    assert ran == budget
    return champion, best


def run(args):
    profile = json.loads(args.profile.read_bytes())
    roles = {role: Path(profile['artifacts'][role]['path'])
             for role in ('parent', 'encoder', 'clause_router', 'clause_correction')}
    if any(file_hash(path) != profile['artifacts'][role]['sha256'] for role,path in roles.items()):
        raise ValueError('A selected base artifact changed')
    state = torch.load(roles['clause_router'], weights_only=True, map_location='cpu')
    reference = nn.Linear(state['weights']['weight'].shape[1], len(CLAUSE_ROUTES))
    reference.load_state_dict(state['weights'], strict=True)
    reference.requires_grad_(False)
    correction = open_clause_correction(roles['clause_correction'],
                                        Path(profile['clause_correction_arguments']['decision']),
                                        reference, roles['clause_router'])
    encoder = load_question_encoder(roles['parent'], roles['encoder'])
    groups, cal_vectors = matrix(encoder, (CALIBRATION, CALIBRATION_EXTRA),
                                 ('reposição de suprimentos', 'organização de instrumentos'))
    reserved = heldout(args.suite)
    cal_truth, cal_phrases = map(list, zip(*groups, strict=True))
    test_truth = [truth for _,truth,_ in reserved]
    test_phrases = [phrase for _,_,phrase in reserved]
    test_vectors = encode(encoder, test_phrases)

    def incumbent(features, phrases):
        threshold = float(state['threshold'])
        old = predict(reference(features) * SELECTOR_LOGIT_SCALE, phrases, threshold)
        residual = predict(correction(features) * SELECTOR_LOGIT_SCALE, phrases, threshold)
        return [first or second for first,second in zip(old,residual,strict=True)]

    old_cal = incumbent(cal_vectors, cal_phrases)
    old_test = incumbent(test_vectors, test_phrases)
    cal_score, bank = similarities(encoder, (TRAIN, EXAMPLES, SUPPORT), cal_vectors)
    test_score, _ = similarities(encoder, (TRAIN, EXAMPLES, SUPPORT), test_vectors)
    calibrate = objective(cal_score, old_cal, cal_phrases, cal_truth)
    examine = objective(test_score, old_test, test_phrases, test_truth)
    report = {'scope': 'CPU search simulation on fictional QA. Route outcomes only.',
              'profile_sha256': file_hash(args.profile), 'suite_sha256': file_hash(args.suite),
              'budget_including_no_fallback': args.budget, 'candidate_space': 2**BITS,
              'baseline_calibration': stats(cal_truth, old_cal), 'baseline_reserved': stats(test_truth, old_test),
              'reserved_questions': len(reserved), 'calibration_questions': len(cal_truth),
              'bank': dict(zip(CLAUSE_ROUTES, bank, strict=True)), 'methods': {}}
    for method in METHODS:
        records = []
        for seed in SEEDS:
            started = time.perf_counter()
            bits, best = search(calibrate, method, args.budget, seed)
            elapsed = time.perf_counter() - started
            test = examine(bits)
            records.append({'seed': seed, 'calibration': best, 'reserved': test,
                            'roles_and_threshold': decode(bits).tolist(), 'seconds': elapsed})
        report['methods'][method] = {
            'median_calibration': median(row['calibration']['correct'] for row in records),
            'median_reserved': median(row['reserved']['correct'] for row in records),
            'seeds_with_reserved_gain_and_no_regression': sum(
                row['reserved']['gains'] > 0 and row['reserved']['previous_correct_lost'] == 0
                and row['reserved']['added_unsupported'] == 0 for row in records),
            'median_search_seconds': median(row['seconds'] for row in records), 'runs': records,
        }
        stats_summary = {key:value for key,value in report['methods'][method].items() if key != 'runs'}
        print(method, stats_summary, flush=True)
        write_report(args.output, report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('profile', 'suite', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--budget', type=int, default=128)
    args = parser.parse_args()
    if not 1 <= args.budget <= 4096:
        parser.error('Choose a search budget from 1 to 4096 distinct evaluations')
    torch.set_num_threads(1)
    run(args)
