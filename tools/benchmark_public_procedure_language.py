"""Check zero-shot native writing with public PNCP values and fictional PPU overlays."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import accept_evidence_note, evidence_note
from kuma_native.procedure_planning import plan_audit
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_public_procedure_overlay import NAMES, checked_contract, fixtures
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


def cases(directory):
    manifest = json.loads((directory/'manifest.json').read_bytes())
    result = []
    for name in NAMES:
        rows = checked_contract(directory, name, manifest[name])
        records = json.loads((directory/f'{name}-items.json').read_bytes())
        descriptions = {row['numeroItem']: row['descricao'] for row in records}
        ids = sorted(rows)
        ids = sorted({ids[0], ids[len(ids)//2], ids[-1]})
        for identifier in ids:
            real = rows[identifier]
            added = list(fixtures(identifier, real))
            for title, et, ppu, measurement, expected, _ in added:
                if title not in ('verified_equivalence', 'altered_ppu_quantity', 'missing_et_quantity'):
                    continue
                et['service'] = ppu['service'] = descriptions[identifier]
                plans, review = plan_audit([et], [ppu], [measurement], quantity_formats=('pt-BR', 'machine'))
                if review or len(plans) != 1 or plans[0].code != expected:
                    raise ValueError('Invalid public fixture overlay')
                note = evidence_note(plans[0], et, ppu, formats=('pt-BR', 'machine'))
                if note is None:
                    raise ValueError('Public facts lack an expected evidence field')
                summary = {'notice': name, 'item': identifier, 'overlay': title, 'values': note.values,
                           'source': real['quantity'].source, 'quantity_record': real['quantity'].ref}
                result.append((note, summary))
    return result


@torch.inference_mode()
def run(parent, adapter, archive, directory, output, *, checkpoint_name='sequential_uniform'):
    training = json.loads((archive/'report.json').read_text(encoding='utf-8'))
    hash_pair = (file_hash(parent), file_hash(adapter))
    if hash_pair != (training['base_sha256'], training['adapter_sha256']):
        raise ValueError('The archived writer was trained from different weights')
    new_cases = cases(directory)
    writer = archive/f'{checkpoint_name}.pt'
    checkpoint = torch.load(writer, map_location='cpu', weights_only=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).eval()
    branch = ConditionedProcedure(model.norm, model.cfg.width, checkpoint['rank'], checkpoint['routes'])
    branch.load_state_dict(checkpoint['state'], strict=True)
    model.norm = branch
    groups = defaultdict(list)
    for note, summary in new_cases:
        groups[note.group].append((note, summary))
    report = {'source_scope': 'Public PNCP quantities, units and descriptions. PPU edits and measurement evidence are fictional.',
              'base_sha256': hash_pair[0], 'adapter_sha256': hash_pair[1], 'writer_sha256': file_hash(writer),
              'writer': checkpoint_name,
              'expected_count': len(new_cases), 'records': []}
    for group, prompts in sorted(groups.items()):
        with branch.activate(group):
            for start in range(0, len(prompts), 4):
                batch = prompts[start:start + 4]
                drafts = model.generate_many([note.prompt for note, _ in batch], 145, valid_utf8=True)
                for (note, fields), draft in zip(batch, drafts):
                    answer = accept_evidence_note(note, draft)
                    report['records'].append({**fields, 'valid': answer is not None, 'answer': answer,
                                              'draft': draft})
        write_report(output, report)
    report['accepted'] = sum(row['valid'] for row in report['records'])
    write_report(output, report)
    print('PUBLIC NATIVE LANGUAGE', report['accepted'], len(new_cases), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'archive', 'directory', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--checkpoint', choices=('sequential_uniform', 'reptile_weighted',
                                                'canonical_only', 'multiple_layouts'),
                        default='sequential_uniform')
    args = parser.parse_args()
    torch.set_num_threads(4)
    run(args.parent, args.adapter, args.archive, args.directory, args.output, checkpoint_name=args.checkpoint)
