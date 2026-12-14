"""Check whether the unified checkpoint can adapt from a small verified support set."""

import argparse
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, NAMES, evaluate
from tools.train_kuma_unified import cache
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import compare, read


DOSES = (0, 1, 4)


def adapt(runtime, initial, encoding, group):
    device = initial.device
    features, hidden, _, target = (tensor.to(device) for tensor in encoding)
    candidate = nn.Parameter(initial.clone())
    optimizer = torch.optim.AdamW([candidate], lr=0.0002, weight_decay=0)
    variants = {0: initial}
    losses = []
    for step in range(1, max(DOSES) + 1):
        optimizer.zero_grad(set_to_none=True)
        with runtime.model.active('writer'):
            logits = runtime.model.output(runtime.writer.features(hidden + F.linear(features, candidate), group))
        loss = F.cross_entropy(logits, target)
        loss.backward()
        torch.nn.utils.clip_grad_norm_([candidate], 1.0, error_if_nonfinite=True)
        optimizer.step()
        losses.append(float(loss.detach()))
        if step in DOSES:
            variants[step] = candidate.detach().clone()
    return variants, losses


def evaluate_variant(runtime, rows, columns, original, weights):
    with torch.no_grad():
        columns.copy_(weights)
    try:
        return runtime.evaluate_writer(rows, evaluate, band='conflict')
    finally:
        with torch.no_grad():
            columns.copy_(original)


def compare_partition(runtime, groups, controls, original, variants, columns, left, right, doses,
                      *, progress=None):
    result = []
    group = NAMES.index('conflict')
    for task in groups:
        support = [Case(**row) for row in task['support']]
        query = [Case(**row) for row in task['query']]
        if ({row.prompt for row in support} & {row.prompt for row in query + controls}
                or any(row.group != group for row in support + query)):
            raise ValueError('Support must stay separate from all measured conflict cases')
        encoding, = cache(runtime, [support], left, right)
        data = {'task': task['task'], 'support': len(support), 'query': len(query), 'methods': {}}
        for name, initial in variants.items():
            weights, losses = adapt(runtime, initial, encoding, group)
            reference = evaluate_variant(runtime, controls + query, columns, original, initial)
            metrics = {}
            for step in doses.get(name, DOSES):
                tested = reference if step == 0 else evaluate_variant(
                    runtime, controls + query, columns, original, weights[step])
                metrics[str(step)] = {'query': compare(reference, tested, query),
                                      'replay': compare(reference, tested, controls),
                                      'outputs': tested}
            data['methods'][name] = {'losses': losses, 'doses': metrics}
        result.append(data)
        if progress:
            progress(result)
        print(task['task'], {method: {step: score['query']['correct'] for step, score in row['doses'].items()}
                            for method, row in data['methods'].items()}, flush=True)
    return result


def choose(calibration, method):
    scores = []
    for step in DOSES[1:]:
        outcomes = [task['methods'][method]['doses'][str(step)] for task in calibration]
        if any(row['replay']['changes'] or any(change['expected']['answer'] is not None
                                             for change in row['query']['changes'].values()) for row in outcomes):
            continue
        gain = sum(row['query']['correct'] - row['query']['archived_correct'] for row in outcomes)
        if gain > 0:
            scores.append((gain, -step))
    return -max(scores)[1] if scores else 0


def run(args):
    archives = args.previous / 'kuma-500m-adaptacao'
    old = read(archives / 'report.json')
    corpus = read(archives / 'cases.json')
    controls = [Case(**row) for row in corpus['legacy']]
    source = args.previous / 'kuma-500m-conflitos/kuma-500m-conflitos-reptile-delta.pt'
    expected = old['arms']['reptile']['checkpoint_sha256']
    if file_hash(source) != expected:
        raise ValueError('Historical Reptile projection differs')
    state = torch.load(source, map_location='cpu', weights_only=True)
    runtime = UnifiedKuma(args.checkpoint, device=args.device)
    block, (left, right) = next(iter(runtime.model.bands['conflict'].items()))
    columns = runtime.model.blocks[block].down.weight[:, left:right]
    original = columns.detach().clone()
    if state['delta'].shape != original.shape:
        raise ValueError('Unexpected Reptile shape')
    variants = {'sequential': original, 'reptile': state['delta'].to(original)}
    report = {'status': 'calibration', 'checkpoint_sha256': file_hash(args.checkpoint), 'scope': 'Archived fictional GPS cases.',
              'reptile_sha256': expected}
    write_report(args.output, report)
    def record(partition, results):
        report[partition] = results
        write_report(args.output, report)

    calibration = compare_partition(runtime, corpus['splits']['calibration'], controls,
                                    original, variants, columns, left, right, {},
                                    progress=lambda results: record('calibration', results))
    report['calibration'] = calibration
    report['selection'] = {method: choose(calibration, method) for method in variants}
    write_report(args.output, report)
    doses = {key: tuple(sorted({0, step})) for key, step in report['selection'].items()}
    report['test'] = compare_partition(runtime, corpus['splits']['test'], controls,
                                       original, variants, columns, left, right, doses,
                                       progress=lambda results: record('test', results))
    if not torch.equal(columns, original):
        raise ValueError('The immutable starting projection was modified')
    report['status'] = 'complete'
    write_report(args.output, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('checkpoint', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    run(args)


if __name__ == '__main__':
    main()
