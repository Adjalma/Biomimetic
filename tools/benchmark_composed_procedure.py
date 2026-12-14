"""Compare two-item review with independent conditioned writers and registered verification."""
import argparse
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.kuma_procedure_review import combine_review, review
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_memory import RESERVED, collection, refs
from tools.train_procedure_staircase import VARIANTS, write_report


def solve(model, branch, case):
    emissions = {}

    def generate(group, prompt, limit):
        key = (group, prompt, limit)
        if key not in emissions:
            prefix = prompt.rpartition('Resposta:')[2]
            guard = exact_reply_prefix(VARIANTS[group][3])
            with branch.activate(group):
                answer, = model.generate_many([prompt], limit, valid_utf8=True,
                                              prefix_ok=lambda suffix: guard(prefix + suffix))
            emissions[key] = answer
        return emissions[key]

    values = dict(zip(('I', 'J'), case.items, strict=True))
    valid = {render_reply(phrase, values).casefold() for phrase in refs(case.groups)}
    result = {'items': case.items, 'groups': case.groups}
    for key, guided in (('free', False), ('with_guidance', True)):
        written = review(case.document, lambda *_: '', write_action=generate, allow_guidance=guided)
        answer = combine_review(case.document, written)
        result[key] = {'answer': answer, 'correct': answer is not None and answer.casefold() in valid,
                       'notes': written['items'], 'unresolved': written['unresolved_findings']}
    return result


def run(args):
    frozen = torch.load(args.writer, weights_only=True, map_location='cpu')
    checksums = file_hash(args.parent), file_hash(args.adapter)
    if checksums != (frozen['base_sha256'], frozen['adapter_sha256']):
        raise ValueError('Procedure expert requires its original language weights')
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    branch = ConditionedProcedure(model.norm, model.cfg.width, frozen['rank'], frozen['routes']).eval()
    branch.load_state_dict(frozen['state'], strict=True)
    model.norm = branch
    original = collection(7870000, RESERVED, 11, 'test')
    equal_cases = [case for index, case in enumerate(original) if index % 11 >= 8]
    fresh = collection(8410000, ((4, 2), (7, 0), (1, 8), (3, 7)), 3, 'test')
    report = {'scope': 'Two independently verified item actions composed into one report. Fictional procurement exercises.',
              'base_sha256': checksums[0], 'adapter_sha256': checksums[1], 'writer_sha256': file_hash(args.writer),
              'sets': {}}
    for name, cases in (('matched_memory_placement', equal_cases), ('fresh_pairs', fresh)):
        rows = []
        for case in cases:
            rows.append(solve(model, branch, case))
            report['sets'][name] = {'rows': rows, 'free': sum(row['free']['correct'] for row in rows),
                                    'guided': sum(row['with_guidance']['correct'] for row in rows), 'total': len(rows)}
            write_report(args.output, report)
        scores = report['sets'][name]
        print('COMPOSED PROCEDURE', name, scores['free'], scores['guided'], scores['total'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'writer', 'output'):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    run(args)
