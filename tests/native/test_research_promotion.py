import json
from types import SimpleNamespace

import pytest
import torch

from kuma_native.long_training import file_hash
from kuma_native.promotion import compare_results
from tools import benchmark_quantity_curriculum as curriculum
from tools.benchmark_quantity_curriculum import ACTION, resume_stages


def test_promotion_preserves_each_verified_case_even_when_totals_improve():
    before = {'known': 'verified', 'new': 'review', 'other': 'review'}
    after = {'known': 'review', 'new': 'verified', 'other': 'verified'}
    decision = compare_results(before, after, historical_outputs_preserved=True)
    assert decision['candidate_correct'] > decision['baseline_correct']
    assert decision['regressions'] == ['known']
    assert not decision['approved_for_research']


def test_promotion_requires_verified_gain_and_no_unsupported_answer():
    before = {'known': 'verified', 'new': 'review', 'other': 'review'}
    after = {**before, 'new': 'verified'}
    assert compare_results(before, after, historical_outputs_preserved=True)['approved_for_research']
    assert not compare_results(before, after, historical_outputs_preserved=False)['approved_for_research']
    unresolved = {**after, 'other': 'unsupported'}
    assert not compare_results(before, unresolved, historical_outputs_preserved=True)['approved_for_research']
    with pytest.raises(ValueError, match='same nonempty'):
        compare_results(before, {'unknown': 'verified'}, historical_outputs_preserved=True)


def test_quantity_curriculum_resumes_the_last_complete_pair(tmp_path):
    source = tmp_path / 'previous'
    source.mkdir()
    candidates = {name: torch.nn.Linear(2, 1, bias=False) for name in ('sequential', 'reptile')}
    hashes = {'base_sha256': 'base', 'adapter_sha256': 'adapter', 'parent_writer_sha256': 'writer'}
    arms = {}
    for index, (name, writer) in enumerate(candidates.items(), 1):
        path = source / f'{name}-1.pt'
        weights = torch.full_like(writer.weight, index)
        payload = {**hashes, 'route': ACTION, 'inserted_width': 32, 'state': {'weight': weights}}
        torch.save(payload, path)
        arms[name] = {'checkpoint': path.name, 'sha256': file_hash(path),
                      'calibration': {'correct': 4}, 'old_active_identical': True}
    previous = {**hashes, 'scope': 'fictional', 'calibration_baseline': {'correct': 1},
                'old_active_baseline': {'correct': 2},
                'stages': [{'stage': 1, 'new_cases': 8, 'cumulative_cases': 8, 'arms': arms},
                           {'stage': 2, 'new_cases': 8, 'cumulative_cases': 16,
                            'arms': {'sequential': {}}}]}
    manifest = source / 'report.json'
    manifest.write_text(json.dumps(previous), encoding='utf-8')

    destination = tmp_path / 'continued'
    report = resume_stages(source, destination, tuple(hashes.values()), candidates, block_size=8, blocks=3, rank=32)
    assert len(report['stages']) == 1
    assert report['selected']['name'] == 'sequential'
    assert report['resumed_from']['report_sha256'] == file_hash(manifest)
    assert (destination / 'reptile-1.pt').read_bytes() == (source / 'reptile-1.pt').read_bytes()
    assert torch.equal(candidates['reptile'].weight, torch.full((1, 2), 2.0))

    (source / 'reptile-1.pt').write_bytes(b'changed in prior archive')
    with pytest.raises(ValueError, match='earlier checkpoint changed'):
        resume_stages(source, tmp_path / 'rejected', tuple(hashes.values()), candidates,
                      block_size=8, blocks=3, rank=32)
    assert not list((tmp_path / 'rejected').glob('*.pt'))


def test_quantity_cache_reuses_complete_chunks_only_for_matching_frozen_basis(tmp_path, monkeypatch):
    calls = []
    model = SimpleNamespace(cfg=SimpleNamespace(width=2))
    rows = [SimpleNamespace(prompt='Conferir [I].', target='Ajuste [I].')]

    def encode(_, inputs, device):
        calls.append((len(inputs), device))
        return [(torch.zeros(3, 2, dtype=torch.float16), torch.zeros(3, dtype=torch.long))]

    monkeypatch.setattr(curriculum, 'cache', encode)
    _, reused = curriculum.encode_chunk(model, rows, tmp_path, ('base', 'adapter'))
    assert not reused and len(calls) == 1
    features, reused = curriculum.encode_chunk(model, rows, tmp_path, ('base', 'adapter'))
    assert reused and features[0][0].shape == (3, 2) and len(calls) == 1
    prior, = list(tmp_path.iterdir())
    prior.write_bytes(b'incomplete cache file')
    _, reused = curriculum.encode_chunk(model, rows, tmp_path, ('base', 'adapter'))
    assert not reused and len(calls) == 2
    _, reused = curriculum.encode_chunk(model, rows, tmp_path, ('base', 'new-adapter'))
    assert not reused and len(calls) == 3
