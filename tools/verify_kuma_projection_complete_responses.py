"""Compare complete response ranking with archived generation for the active writer."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, WORDING
from tools.train_natural_contract_qa import tensors
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def rank(model, writer, rows):
    model.norm = writer
    options = {}
    for group in sorted({row.group for row in rows}):
        tasks = [(row, text) for row in rows if row.group == group for text in WORDING[group]]
        with writer.activate(group):
            for offset in range(0, len(tasks), 4):
                chunk = tasks[offset:offset + 4]
                batch, target = tensors([(row.prompt, text) for row, text in chunk], model.embedding.weight.device)
                logits = model(batch).float().log_softmax(-1)
                mask = target.ne(-100)
                gathered = logits.gather(-1, target.masked_fill(~mask, 0).unsqueeze(-1)).squeeze(-1)
                scores = (gathered.masked_fill(~mask, 0).sum(-1) / mask.sum(-1)).tolist()
                for (row, text), score in zip(chunk, scores, strict=True):
                    options.setdefault(row.key, []).append({'template': text, 'answer': render_reply(text, row.values),
                                                            'mean_log_probability': score})
    return {key: sorted(ranked, key=lambda row: row['mean_log_probability'], reverse=True) for key, ranked in options.items()}


def run(profile, promotion, fixtures, output):
    active, reported, cases = map(read, (profile, promotion, fixtures))
    if not reported['retention_gate'] or reported['artifact']['sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the report for the active projection')
    runtime = UnifiedKuma.from_profile(profile, active)
    winner = reported['winner']
    band = runtime.metadata['learned_band']['role']
    before = reported['reference']
    after = reported['arms'][winner]['output']
    rejected = [Case(**row) for row in cases['held'] if before[row['key']]['answer'] is None]
    rankings = {'base_writer': runtime.evaluate_writer(rejected, rank),
                'installed_projection': runtime.evaluate_writer(rejected, rank, band=band)}
    rows = []
    for row in rejected:
        ranked = {key: options[row.key] for key, options in rankings.items()}
        selected = {key: values[0]['answer'] for key, values in ranked.items()}
        validated = {key: next((item['answer'] for item in values if item['answer']), None) for key, values in ranked.items()}
        rows.append({'key': row.key, 'archived_base': before[row.key], 'archived_projection': after[row.key],
                     'ranked': ranked, 'top': selected, 'validated': validated})
    results = {arm: {'valid_top': sum(row['top'][arm] is not None for row in rows),
                     'valid_after_check': sum(row['validated'][arm] is not None for row in rows),
                     'same_as_archived_projection': sum(row['validated'][arm] == row['archived_projection']['answer']
                                                        for row in rows)} for arm in rankings}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(promotion),
                          'fixtures_sha256': file_hash(fixtures), 'cases': rows, 'results': results,
                          'scope': 'Frozen base writer and installed projection. Known task and supplied values.'})
    print(results, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'promotion', 'fixtures', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
