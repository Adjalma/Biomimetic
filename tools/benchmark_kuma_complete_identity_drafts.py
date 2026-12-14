"""Rank complete, evidence-checked formulations for rejected identity drafts."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_identity_adaptation import GROUP, identity_valid
from tools.train_gps_workflow_writer import Case, WORDING
from tools.train_natural_contract_qa import tensors
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


@torch.inference_mode()
def rank_formulations(model, writer, rows):
    model.norm = writer
    candidates = [(row, wording) for row in rows for wording in WORDING[GROUP]]
    batch, target = tensors([(row.prompt, wording) for row, wording in candidates], model.embedding.weight.device)
    if batch.shape[1] > model.cfg.context:
        raise ValueError('Prompt and formulation exceed the context window')
    with writer.activate(GROUP):
        logits = model(batch).float().log_softmax(-1)
    mask = target.ne(-100)
    selected = logits.gather(-1, target.masked_fill(~mask, 0).unsqueeze(-1)).squeeze(-1)
    scores = (selected.masked_fill(~mask, 0).sum(-1) / mask.sum(-1)).tolist()
    ranked = {row.key: [] for row in rows}
    for (row, wording), score in zip(candidates, scores, strict=True):
        answer = render_reply(wording, row.values)
        ranked[row.key].append({'wording': wording, 'answer': answer, 'mean_log_probability': score,
                                'exact': identity_valid(row, {'answer': answer})})
    return {key: sorted(drafts, key=lambda draft: draft['mean_log_probability'], reverse=True)
            for key, drafts in ranked.items()}


def run(profile, archive, source, output):
    active, prior = read(profile), read(source)
    gpu = read(archive / 'report.json')
    weights_path = archive / 'reptile.pt'
    weight_hash = file_hash(weights_path)
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']
            or prior['reptile_sha256'] != weight_hash or gpu['arms']['reptile']['weights_sha256'] != weight_hash):
        raise ValueError('Expected the saved Reptile weight and the matched evaluation')
    original = [row for row in prior['cases'] if row['case'].endswith('/labels')]
    rejected = [row for row in original if not row['outcomes']['reptile']['exact']]
    if len(original) != 12 or len(rejected) != 5:
        raise ValueError('Expected five rejected cases from the twelve paired examples')
    rows = [Case(row['case'], '', GROUP, row['prompt'], '', row['values']) for row in rejected]
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, 512)
    weight = torch.load(weights_path, map_location='cpu', weights_only=True)
    if [start, stop] != gpu['band'] or weight.shape != columns.shape or not torch.isfinite(weight).all():
        raise ValueError('Unexpected candidate projection')
    active_scores = runtime.evaluate_writer(rows, rank_formulations)
    with torch.no_grad():
        columns.copy_(weight)
    try:
        reptile_scores = runtime.evaluate_writer(rows, rank_formulations, band='gps_transfer')
    finally:
        with torch.no_grad():
            columns.zero_()
    if torch.count_nonzero(columns):
        raise ValueError('The experimental projection was not restored')
    evaluated = []
    for row in original:
        key = row['case']
        baseline = row['outcomes']['reptile']
        comparisons = {name: scores.get(key, []) for name, scores in (('active', active_scores), ('reptile', reptile_scores))}
        selected = baseline if baseline['exact'] else next((draft for draft in comparisons['reptile'] if draft['exact']), None)
        evaluated.append({'case': key, 'baseline': baseline, 'ranked': comparisons, 'selected': selected})
    recovered = sum(not row['baseline']['exact'] and row['selected'] is not None for row in evaluated)
    report = {'complete': True, 'promoted': False, 'fictional': True, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'reptile_sha256': weight_hash, 'ranked_cases': len(rows),
              'before': len(original) - len(rejected), 'after': len(original) - len(rejected) + recovered,
              'recovered': recovered, 'cases': evaluated}
    write_report(output, report)
    print(f"Complete formulations: {report['before']} -> {report['after']}/{len(original)}", flush=True)
    print('Different highest scoring formulation:', sum(active_scores[row.key][0]['wording'] != reptile_scores[row.key][0]['wording']
                                                          for row in rows), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for arg in ('profile', 'archive', 'source', 'output'):
        parser.add_argument(arg, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
