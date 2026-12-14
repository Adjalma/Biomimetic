"""Compare each installed quantity adapter on the same archived prompts."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.unified import UnifiedKuma
from tools.benchmark_quantity_branching import ACTION
from tools.train_procedure_staircase import write_report
from tools.train_quantity_language_diversity import Case
from tools.validate_kuma_unified import read
from tools.verify_kuma_quantity_free_decoding import generate_without_phrase_constraint


def run(profile, wording, previous, output):
    active, sample, archived = map(read, (profile, wording, previous))
    digest = active['checkpoint_sha256']
    if (any(not report['complete'] or not report['fictional'] or report['promoted']
            or report['checkpoint_sha256'] != digest for report in (sample, archived))
            or archived['source_sha256'] != file_hash(wording)):
        raise ValueError('Expected paired archived results for the active release')
    runtime = UnifiedKuma.from_profile(profile, active)
    allowed = {text.casefold() for text in WORDING[ACTION]}
    groups = {}
    for group, source in sample['outcomes'].items():
        inputs = [Case(ACTION, row['prompt'], '', row['values'], '') for row in source['cases'].values()]
        prior = archived['groups'][group]
        observed = {}
        for name, writer in runtime.quantity_writers.items():
            drafts = runtime.evaluate_writer(inputs, generate_without_phrase_constraint, writer=writer)
            entries = {}
            for question in inputs:
                item = question.values['I']
                draft = drafts[item]
                exact = draft.strip().casefold() in allowed
                entries[item] = {'draft': draft, 'accepted': render_reply(draft, question.values) if exact else None}
                if item in prior['attempts'].get(name, {}) and draft != prior['attempts'][name][item]['draft']:
                    raise ValueError(f'Archived generation changed for {group}, {name}, item {item}')
            observed[name] = entries
        reconstructed = {}
        for results in observed.values():
            for item, row in results.items():
                if row['accepted'] is not None:
                    reconstructed.setdefault(item, row['accepted'])
        if reconstructed != prior['accepted']:
            raise ValueError(f'The installed chain differs from the archived answers for {group}')
        groups[group] = {'stages': observed, 'chain': reconstructed}
    scores = {name: sum(row['accepted'] is not None for group in groups.values()
                        for row in group['stages'][name].values()) for name in runtime.quantity_writers}
    chain_count = sum(len(group['chain']) for group in groups.values())
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': digest,
              'scope': 'Same six archived prompts, tested with each installed adapter and without a phrase constraint.',
              'source_sha256': file_hash(previous), 'wording_sha256': file_hash(wording),
              'benchmark_sha256': file_hash(Path(__file__)), 'cases': sample['cases'], 'scores': scores,
              'chain': chain_count, 'groups': groups}
    write_report(output, report)
    print(f"{scores}, cadeia {chain_count}/{report['cases']}", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'wording', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
