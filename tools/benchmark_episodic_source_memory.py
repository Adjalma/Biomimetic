"""Evaluate few-shot, source-bound memory without updating the retrieval checkpoint."""
import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.research_sources import _words
from tools.benchmark_evidence_retrieval_meta import Ranker, collection, encode_data, retrieval_vectors
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


SETTINGS = [(0, 0., .02), *product((4, 8), (.5, 1., 2.), (.02, .065))]


def snapshot(passages, reviewed):
    return [{'question': question, 'reference': passages[target].reference,
             'text_sha256': sha256(passages[target].text.encode()).hexdigest()} for question, target in reviewed]


def activate(passages, memories):
    indices = {p.reference: i for i, p in enumerate(passages)}
    items = []
    for record in memories:
        label = indices[record['reference']]
        if sha256(passages[label].text.encode()).hexdigest() != record['text_sha256']:
            raise ValueError('A reviewed memory names a source whose content changed')
        items.append((record['question'], label))
    return items


def lexical_overlap(left, right):
    a, b = _words(left), _words(right)
    return len(a & b) / max(len(a | b), 1)


def affinity(questions, examples, vectors, mode):
    if mode == 'semantic':
        q = torch.stack([vectors[text] for text, _ in questions])
        s = torch.stack([vectors[text] for text, _ in examples])
        return q @ s.T
    return torch.tensor([[lexical_overlap(q, s) for s, _ in examples] for q, _ in questions])


@torch.no_grad()
def assess(base, domain, fixtures, encoded, vectors, setting, mode, query_variant, profile=None):
    shots, gain, temp = setting
    passages, questions = fixtures[domain]
    x, source, expected = encoded[domain][query_variant]
    baseline = base(x, source)
    before = baseline.argmax(1)
    memory = snapshot(passages, questions[0][:shots]) if profile is None else profile[:shots]
    examples = activate(passages, memory)
    scores = baseline.clone()
    if examples:
        confidence = (affinity(questions[query_variant], examples, vectors, mode) / temp).softmax(1)
        slots = torch.tensor([index for _, index in examples]).expand(len(expected), -1)
        scores.scatter_add_(1, slots, gain*confidence)
    after = scores.argmax(1)
    cases = [{'question': question, 'source_expected': passages[label].reference,
              'source_before': passages[one].reference, 'source_after': passages[two].reference,
              'topic_in_reviewed_examples': label in {index for _, index in examples},
              'before_correct': one == label, 'after_correct': two == label}
             for (question, label), one, two in zip(questions[query_variant], before.tolist(), after.tolist(), strict=True)]
    return {'cases': cases, 'before': int(before.eq(expected).sum()), 'after': int(after.eq(expected).sum()),
            'losses': sum(row['before_correct'] and not row['after_correct'] for row in cases),
            'unreviewed_losses': sum(row['before_correct'] and not row['after_correct']
                                     and not row['topic_in_reviewed_examples'] for row in cases)}


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    initial = json.loads((args.archive/'report.json').read_text())
    hashes = file_hash(args.parent), file_hash(args.adapter)
    if hashes != (initial['base_sha256'], initial['adapter_sha256']):
        raise ValueError('Episodic retrieval requires the same language features as the stored ranker')
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    all_fixtures = collection()
    fixtures = {split: all_fixtures[split] for split in ('validation', 'test')}
    vectors = {split: retrieval_vectors(model, group) for split, group in fixtures.items()}
    encoded = {split: encode_data(model, group, vectors[split]) for split, group in fixtures.items()}
    reviewed = {name: snapshot(passages, questions[0]) for name, (passages, questions) in fixtures['test'].items()}
    memory_path = args.output/'reviewed-memory.json'
    write_report(memory_path, {'scope': 'Fictional held-out libraries', 'examples': reviewed})
    checked = json.loads(memory_path.read_text())['examples']
    report = {'base_sha256': hashes[0], 'adapter_sha256': hashes[1], 'reviewed_memory_sha256': file_hash(memory_path),
              'scope': 'Fictional held-out procedure libraries. Archived weights plus local, reviewed examples.', 'arms': {}}
    for name in (arm for arm in initial['arms'] if arm.startswith('shared_reptile_')):
        weights_path = args.archive/f'{name}.pt'
        weights_hash = file_hash(weights_path)
        if weights_hash != initial['arms'][name]['sha256']:
            raise ValueError('Retrieval checkpoint changed')
        checkpoint = torch.load(weights_path, weights_only=True, map_location='cpu')
        base = Ranker(checkpoint['width'], checkpoint['channels'], checkpoint['separate_sources']).eval()
        base.load_state_dict(checkpoint['state'], strict=True)
        result = {'weights_sha256': weights_hash, 'modes': {}}
        for mode in ('semantic', 'lexical'):
            choices = []
            for candidate in SETTINGS:
                cases = [assess(base, family, fixtures['validation'], encoded['validation'], vectors['validation'],
                                candidate, mode, 1) for family in fixtures['validation']]
                choices.append({'setting': candidate, 'after': sum(item['after'] for item in cases),
                                'losses': sum(item['losses'] for item in cases),
                                'unreviewed_losses': sum(item['unreviewed_losses'] for item in cases)})
            chosen = max((row for row in choices if row['unreviewed_losses'] == 0),
                         key=lambda row: (row['after'], -row['losses'], -row['setting'][0]))['setting']
            reserved = {family: assess(base, family, fixtures['test'], encoded['test'], vectors['test'], chosen,
                                      mode, 2, checked[family]) for family in fixtures['test']}
            result['modes'][mode] = {'choice': chosen, 'calibration': choices, 'held_out': reserved}
            print('EPISODIC SOURCE', name, mode, chosen,
                  [sum(item[key] for item in reserved.values()) for key in ('before', 'after', 'losses', 'unreviewed_losses')],
                  flush=True)
        result['weights_identical'] = all(torch.equal(value, checkpoint['state'][name])
                                         for name, value in base.state_dict().items())
        report['arms'][name] = result
        write_report(args.output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'archive', 'output'):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    run(args)
