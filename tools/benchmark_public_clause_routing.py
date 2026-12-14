"""Use the validated Kuma question router to rank the same official clause candidates."""
import argparse
import json
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_clauses import CLAUSE_FIELDS, CLAUSE_ROUTES, _MATCHES, asks_execution_status, focus_clause
from kuma_native.contract_conversation import SELECTOR_LOGIT_SCALE
from kuma_native.long_training import file_hash
from kuma_native.question_selector import hybrid_question_vector
from kuma_native.research_sources import Passage, search
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_procedure_staircase import write_report


@torch.inference_mode()
def evaluate(question, passages, model, selector, threshold):
    vector = hybrid_question_vector(model, question)
    return choose_clause(question, passages, selector(vector), threshold)


def choose_clause(question, passages, logits, threshold):
    confidence, chosen = (logits*SELECTOR_LOGIT_SCALE).softmax(0).max(0)
    route = focus_clause(question, CLAUSE_ROUTES[int(chosen)])
    roles = [CLAUSE_FIELDS[key] for key in route]
    eligible = [p for p in passages if len(p.text) <= 850 and p.text.endswith(('.', ':', ';'))
                and any(_MATCHES[field].search(p.text) for field in roles)]
    picked = None
    if confidence >= threshold and not asks_execution_status(question) and len(route) == 1:
        if len(eligible) == 1:
            picked = eligible[0].reference
        elif eligible:
            ranked = search(question, eligible, 1)
            if ranked:
                picked = ranked[0]['reference']
    return {'route': route, 'confidence': float(confidence), 'n_eligible': len(eligible), 'picked': picked}


def run(args):
    state = json.loads(args.profile.read_text())
    sources = {role: args.root/state['artifacts'][role]['path'] for role in ('parent', 'encoder', 'clause_router')}
    for role, path in sources.items():
        if file_hash(path) != state['artifacts'][role]['sha256']:
            raise ValueError(f'Altered research checkpoint for {role}')
    router = torch.load(sources['clause_router'], weights_only=True, map_location='cpu')
    if (router['routes'], router['gate_passed'], router['encoder_sha256']) != (
        CLAUSE_ROUTES, True, state['artifacts']['encoder']['sha256']
    ):
        raise ValueError('Incompatible clause router')
    model = load_question_encoder(sources['parent'], sources['encoder']).eval()
    weights = router['weights']
    selector = nn.Linear(weights['weight'].shape[1], len(CLAUSE_ROUTES)).eval()
    selector.load_state_dict(weights)
    cases = json.loads(args.cases.read_text())
    results = {}
    threshold = float(router['threshold'])
    for key, row in cases['cases'].items():
        records = [Passage(**entry) for entry in row['candidates']]
        result = evaluate(row['question'], records, model, selector, threshold)
        result['expected'] = row['expected']['reference']
        result['correct'] = result['picked'] == result['expected']
        results[key] = result
    report = {'scope': 'Official PNCP excerpts from the held public retrieval set. The question is routed before retrieval.',
              'tested': len(results), 'correct': sum(v['correct'] for v in results.values()),
              'review': sum(row['picked'] is None for row in results.values()), 'threshold': threshold,
              'selector_sha256': file_hash(sources['clause_router']), 'rows': results,
              'lexical_correct': sum(cases['lexical'].values())}
    write_report(args.output, report)
    print('PUBLIC CLAUSE ROUTING', report['correct'], report['tested'], 'review', report['review'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root', 'profile', 'cases', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    run(args)
