"""Measure the effect of reducing lexical overlap in frozen PPU classifiers."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description_meta import encode
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


SCALES = (1., .75, .5, .25, 0.)


@torch.inference_mode()
def run(profile, archive, model_report, output):
    active, prior, trained = map(read, (profile, archive, model_report))
    if (not prior['complete'] or prior['promoted'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']
            or prior['source_sha256'] != file_hash(model_report)):
        raise ValueError('Expected the archived calibration test for the active model')
    texts = {row[key] for data in prior['arms'].values() for row in data['baseline']['rows'] for key in ('et', 'ppu')}
    texts.update(row[key] for data in trained['arms'].values() for row in data['retention_before']['rows'] for key in ('et', 'ppu'))
    runtime = UnifiedKuma.from_profile(profile, active)
    with runtime.model.active('encoder'):
        vectors = {text: question_vector(runtime.model, text) for text in sorted(texts)}
    lexical_index = 2 * next(iter(vectors.values())).numel()
    results = {}
    for arm, report in prior['arms'].items():
        path = model_report.with_name(f'{arm}.pt')
        if file_hash(path) != trained['arms'][arm]['weights_sha256']:
            raise ValueError(f'Unexpected archived weights: {arm}')
        saved = torch.load(path, map_location='cpu', weights_only=True)
        weights = saved['state']['weight'].squeeze(0)
        bias = saved['state']['bias'].squeeze(0)
        threshold = saved['threshold']
        cases = {}
        for split, rows in (('fresh', report['baseline']['rows']), ('retention', trained['arms'][arm]['retention_before']['rows'])):
            features, labels = encode([(row['et'], row['ppu'], row['equivalent']) for row in rows], vectors, True, requirements=True)
            logits = features @ weights + bias
            term = features[:, lexical_index] * weights[lexical_index]
            archived = torch.tensor([row['accepted'] for row in rows])
            baseline = logits.sigmoid() > threshold
            if not torch.equal(archived, baseline):
                raise ValueError(f'Baseline decisions differ for {arm} {split}')
            tested = []
            for scale in SCALES:
                probs = (logits - (1 - scale) * term).sigmoid()
                decisions = probs > threshold
                changed = [{'et': row['et'], 'ppu': row['ppu'], 'equivalent': row['equivalent'],
                            'baseline': bool(before), 'adjusted': bool(after), 'new_score': score}
                           for row, before, after, score in zip(rows, baseline, decisions, probs.tolist(), strict=True)
                           if before != after]
                tested.append({'scale': scale, 'cases': len(rows), 'equivalents': int(labels.sum()),
                               'accepted_equivalents': int((decisions & labels.bool()).sum()),
                               'false_equivalences': int((decisions & ~labels.bool()).sum()), 'changed': changed})
            cases[split] = tested
        results[arm] = cases
        print(arm, {split: [(row['scale'], row['accepted_equivalents'], row['false_equivalences'], len(row['changed']))
                            for row in rows] for split, rows in cases.items()}, flush=True)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
                          'source_sha256': file_hash(archive), 'model_report_sha256': file_hash(model_report),
                          'thresholds_unchanged': True, 'scales': SCALES, 'results': results})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'model_report', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
