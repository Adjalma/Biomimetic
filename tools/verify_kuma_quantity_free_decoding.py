"""Measure the effect of removing the phrase constraint from quantity drafting."""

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


def generate_without_phrase_constraint(model, writer, cases):
    model.norm = writer
    with writer.activate(ACTION):
        drafts = model.generate_many([case.prompt for case in cases], 145, valid_utf8=True)
    return dict(zip((case.values['I'] for case in cases), drafts, strict=True))


def run(profile, previous, output):
    active, archive = map(read, (profile, previous))
    if (not archive['complete'] or not archive['fictional'] or archive['promoted']
            or archive['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the archived quantity drafting results for the active model')
    runtime = UnifiedKuma.from_profile(profile, active)
    groups = {}
    for group, control in archive['outcomes'].items():
        cases = [Case(ACTION, record['prompt'], '', record['values'], '') for record in control['cases'].values()]
        pending = cases
        attempts = {}
        accepted = {}
        for name, writer in runtime.quantity_writers.items():
            if not pending:
                break
            drafts = runtime.evaluate_writer(pending, generate_without_phrase_constraint, writer=writer)
            attempts[name] = {}
            for case in pending:
                item = case.values['I']
                draft = drafts[item]
                rendered = render_reply(draft, case.values)
                exact = rendered is not None and draft.strip().casefold() in {
                    text.casefold() for text in WORDING[ACTION]
                }
                if exact:
                    accepted[item] = rendered
                attempts[name][item] = {'draft': draft, 'bound_values': rendered, 'exact': exact}
            pending = [case for case in pending if case.values['I'] not in accepted]
        groups[group] = {'constrained': control['passed'], 'free_accepted': len(accepted), 'cases': len(cases),
                         'attempts': attempts, 'accepted': accepted, 'constrained_answers': {
                             item: case['answer'] for item, case in control['cases'].items()}}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'benchmark_sha256': file_hash(Path(__file__)),
              'scope': 'Same archived prompts and writer order, with phrase prefix constraint removed and output validation retained.',
              'groups': groups, **{key: sum(group[key] for group in groups.values())
                                   for key in ('constrained', 'free_accepted', 'cases')}}
    write_report(output, report)
    print({key: report[key] for key in ('constrained', 'free_accepted', 'cases')}, flush=True)
    for group, outcome in groups.items():
        print(group, {name: {item: row['draft'] for item, row in drafts.items()}
                      for name, drafts in outcome['attempts'].items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
