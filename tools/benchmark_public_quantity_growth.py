"""Check an isolated quantity-writing mutation on new public items without answer prefixes."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import exact_reply_prefix
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING, accept_evidence_note, evidence_note
from kuma_native.procedure_growth import ProcedureGrowth
from kuma_native.procedure_planning import plan_audit
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_public_procedure_overlay import checked_contract, fixtures
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


def known_items(session):
    previous = json.loads((session/'public-native-language-diverse.json').read_text())['records']
    guided = json.loads((session/'public-guidance-quantity-difference.json').read_text())
    previous.extend(guided['held_out']['unchanged']['rows'])
    earlier = {(row['notice'], int(row['item'])) for row in previous}
    for report in ('public-review-final-input.json', 'public-minuta-runtime-final-input.json'):
        old = json.loads((session/report).read_text())
        if 'expected' in old:
            earlier.update((row['notice'], int(row['id'])) for row in old['expected'].values())
        else:
            earlier.update((row['source']['notice'], int(row['source']['item'])) for row in old['items'])
    return earlier


def build(public, exclusion):
    manifest = json.loads((public/'manifest.json').read_text())
    prepared = []
    for notice in ('official-materials', 'ufsm-equipment', 'official-medications', 'official-fuel'):
        verified = checked_contract(public, notice, manifest[notice])
        raw = json.loads((public/f'{notice}-items.json').read_text())
        descriptions = {row['numeroItem']: row['descricao'] for row in raw}
        candidates = sorted(key for key in verified if (notice, key) not in exclusion)
        for index in range(min(3, len(candidates))):
            item = candidates[index*len(candidates)//min(3, len(candidates))]
            facts = verified[item]
            _, source, ppu, evidence, _, _ = next(row for row in fixtures(item, facts) if row[0] == 'altered_ppu_quantity')
            source['service'] = ppu['service'] = descriptions[item]
            plan, unresolved = plan_audit([source], [ppu], [evidence], quantity_formats=('pt-BR', 'machine'))
            if len(plan) != 1 or unresolved or plan[0].code != 'quantity_conflict':
                raise ValueError('Public fixture did not produce the expected quantity discrepancy')
            note = evidence_note(plan[0], source, ppu, formats=('pt-BR', 'machine'))
            prepared.append((note, {'notice': notice, 'item': item, 'source': facts['quantity'].source,
                                    'reference': facts['quantity'].ref, 'values': note.values}))
    return prepared


@torch.inference_mode()
def score(model, branch, cases):
    model.norm = branch
    responses = []
    prefix_ok = exact_reply_prefix(WORDING[7])
    with branch.activate(7):
        for start in range(0, len(cases), 4):
            portion = cases[start:start+4]
            candidates = model.generate_many([note.prompt for note, _ in portion], 145, valid_utf8=True, prefix_ok=prefix_ok)
            for (note, metadata), text in zip(portion, candidates, strict=True):
                reply = accept_evidence_note(note, text)
                responses.append({**metadata, 'answer': reply, 'draft': text, 'correct': reply is not None})
    return {'correct': sum(row['correct'] for row in responses), 'total': len(responses), 'rows': responses}


def run(args):
    original = torch.load(args.writer, weights_only=True, map_location='cpu')
    stage = torch.load(args.candidate, weights_only=True, map_location='cpu')
    pair = file_hash(args.parent), file_hash(args.adapter)
    if pair != (original['base_sha256'], original['adapter_sha256']) or (pair, file_hash(args.writer), 7) != (
        (stage['base_sha256'], stage['adapter_sha256']), stage['parent_writer_sha256'], stage['route']
    ):
        raise ValueError('Quantity profile does not match the original language and writing weights')
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    baseline = ConditionedProcedure(model.norm, model.cfg.width, original['rank'], original['routes']).eval()
    baseline.load_state_dict(original['state'], strict=True)
    candidate = ProcedureGrowth(baseline, model.cfg.width, stage['inserted_width'], (7,)).eval()
    if any(not torch.equal(value, stage['state'][f'parent.{name}']) for name, value in baseline.state_dict().items()):
        raise ValueError('Quantity mutation changed its frozen parent writer')
    candidate.load_state_dict(stage['state'], strict=True)
    cases = build(args.public, known_items(args.session))
    staircase_path = args.candidate.parent/'report.json'
    staircase = json.loads(staircase_path.read_text())
    candidate_sha = file_hash(args.candidate)
    training_arm = next(arm for stage_result in staircase['stages'] for arm in stage_result['arms'].values()
                        if arm['sha256'] == candidate_sha)
    data = {'scope': 'New verified PNCP item IDs and quantities with fictional PPU edits. No first-word hint.',
            'baseline_sha256': file_hash(args.writer), 'candidate_sha256': candidate_sha,
            'retention_report_sha256': file_hash(staircase_path),
            'old_active_outputs_identical': training_arm['old_active_identical'],
            'baseline': score(model, baseline, cases), 'candidate': score(model, candidate, cases)}
    write_report(args.output, data)
    print('PUBLIC QUANTITY GROWTH', data['baseline']['correct'], data['candidate']['correct'], len(cases), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'writer', 'candidate', 'public', 'session', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    run(args)
