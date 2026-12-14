"""Decompose archived PPU score inversions into feature-level logit contributions."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description_meta import features
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


SIGNALS = ('lexical_overlap', 'neural_cosine', 'formats', 'numbers', 'polarity', 'ordering')


@torch.inference_mode()
def run(profile, archive, model_report, output):
    active, prior, trained = map(read, (profile, archive, model_report))
    if (not prior['complete'] or prior['promoted'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']
            or prior['source_sha256'] != file_hash(model_report)):
        raise ValueError('Expected the fixed confirmed-calibration reserve')
    sentences = {text for left, _, _, positive, negative in prior['families'] for text in (left, positive, negative)}
    runtime = UnifiedKuma.from_profile(profile, active)
    with runtime.model.active('encoder'):
        vectors = {text: question_vector(runtime.model, text) for text in sorted(sentences)}
    width = next(iter(vectors.values())).numel()
    groups = {'neural_product': slice(width), 'neural_distance': slice(width, 2 * width),
              **{name: slice(2 * width + index, 2 * width + index + 1) for index, name in enumerate(SIGNALS)}}
    rows = []
    for arm, results in prior['arms'].items():
        model_file = model_report.with_name(f'{arm}.pt')
        if file_hash(model_file) != trained['arms'][arm]['weights_sha256']:
            raise ValueError(f'Unexpected classifier weights: {arm}')
        state = torch.load(model_file, map_location='cpu', weights_only=True)['state']
        weights = state['weight'].squeeze(0)
        bias = state['bias'].squeeze(0)
        for family, observed in zip(prior['families'], results['local']['thresholds'], strict=True):
            left, _, _, positive, negative = family
            x = features(left, positive, vectors, True, requirements=True)
            y = features(left, negative, vectors, True, requirements=True)
            probability = torch.stack((weights @ x + bias, weights @ y + bias)).sigmoid()
            if not torch.allclose(probability, torch.tensor([observed['positive'], observed['negative']]), atol=1e-6, rtol=0):
                raise ValueError(f'Classifier score differs for {left} ({arm})')
            contribution = (x - y) * weights
            differences = {name: contribution[indices].sum().item() for name, indices in groups.items()}
            logit_gap = ((weights @ x) - (weights @ y)).item()
            changed = {name: [x[groups[name]].item(), y[groups[name]].item()] for name in SIGNALS}
            rows.append({'arm': arm, 'reference': left, 'confirmed_equivalent': positive, 'confirmed_scope_change': negative,
                         'probabilities': probability.tolist(), 'logit_gap': logit_gap, 'contributions': differences,
                         'explicit_signals': changed, 'leading_negative': min(differences, key=differences.get),
                         'would_flip_without_lexical_overlap': logit_gap - differences['lexical_overlap'] > 0})
    totals = {'cases': len(rows), 'scored_change_higher': sum(row['logit_gap'] < 0 for row in rows),
              'largest_negative_is_lexical': sum(row['leading_negative'] == 'lexical_overlap' for row in rows),
              'flip_without_lexical': sum(row['would_flip_without_lexical_overlap'] for row in rows),
              'same_formats_numbers_ordering': sum(all(row['explicit_signals'][key][0] == row['explicit_signals'][key][1]
                                                       for key in ('formats', 'numbers', 'ordering')) for row in rows)}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(archive),
                          'model_report_sha256': file_hash(model_report), 'totals': totals, 'cases': rows})
    print(totals, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'model_report', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
