"""Train and check Kuma's ET/PPU quantity actions from verified fictional facts."""
import argparse
from dataclasses import replace
from pathlib import Path
import random

import torch
from torch.nn import functional as F

from kuma_native.grounded_reply import reply_prompt
from kuma_native.long_training import file_hash
from kuma_native.technical_audit import audit_technical_pair
from tools.train_grounded_contract_reply import TRAIN
from tools.train_natural_contract_qa import load_adapted, tensors
from tools.train_procedure_decoder_meta import compare_old, old_answers, scores
from tools.train_procedure_staircase import VARIANTS, adapter_state, evaluate, exercise, write_report


GROUPS = (0, 1, 7)
TARGETS = tuple(VARIANTS[group][3][0] for group in GROUPS)
WORDING = {
    'train': ('Quantidade na ET: {et}. Quantidade na PPU: {ppu}. {check}',
              'ET informa {et}; a PPU informa {ppu}. {check}'),
    'validation': ('Conferência de quantidade: registro da ET = {et}; lançamento da PPU = {ppu}. {check}',),
    'test': ('Na linha em análise, a ET registra {et} e a PPU registra {ppu}. {check}',
             'No confronto das fontes, ET ({et}) e PPU ({ppu}). {check}'),
}


def case(scenario, group, split):
    row = exercise(scenario * len(VARIANTS) + group, split, scenario=scenario)
    et_row = row.source['et_items'][0]
    ppu_row = row.source['ppu'][0]
    unit = et_row['unit']
    number = (0, 24, 85, 103, 137)[scenario % 5]
    quantity = f'{number},50' if scenario % 2 else str(number)
    written_et = None if group == 1 else quantity
    # All three variants start from the same PPU value. A missing source
    # stays missing even when that value happens to be zero.
    if group == 0 and scenario % 2:
        ppu_qty = quantity.replace(',', '.') + '0'
    elif group == 7:
        ppu_qty = quantity
        written_et = str(number + 5)
    else:
        ppu_qty = quantity
    et_row['quantity'] = written_et
    ppu_row['quantity'] = ppu_qty
    audit = audit_technical_pair(row.source['et_items'], row.source['ppu'], row.source['measurement'])
    findings = {finding['code'] for finding in audit['findings']}
    expected = {row.code} if row.code else set()
    if findings != expected:
        raise ValueError(f'Inconsistent quantity case {scenario}: {findings}')
    et = f'{written_et} {unit}' if written_et is not None else 'quantidade ausente'
    ppu = f'{ppu_qty} {unit}'
    # This is what the verifier established. The model still has to pick the action.
    checks = ('Os valores conferem.', 'Falta base da ET para confirmar a PPU.',
              'Os valores explicitados nas duas fontes são diferentes.')
    wording = WORDING[split][scenario % len(WORDING[split])]
    context = wording.format(et=et, ppu=ppu, check=checks[GROUPS.index(group)])
    prompt = row.prompt.replace(VARIANTS[group][1], context.rstrip('.'), 1)
    return replace(row, prompt=prompt, target=TARGETS[GROUPS.index(group)])


def option_rows(cases):
    return [(row.prompt, target) for row in cases for target in TARGETS]


def losses(logits, labels):
    per_byte = F.cross_entropy(logits.flatten(0, 1), labels.flatten(), reduction='none')
    return per_byte.view_as(labels).sum(1) / labels.ne(-100).sum(1)


@torch.inference_mode()
def rank(model, rows):
    device = next(model.parameters()).device
    model.eval()
    report = []
    for offset in range(0, len(rows), 2):
        batch = rows[offset:offset+2]
        inputs, labels = tensors(option_rows(batch), device)
        errors = losses(model(inputs).float(), labels).view(len(batch), len(GROUPS)).tolist()
        for row, values in zip(batch, errors):
            picked = GROUPS[min(range(len(GROUPS)), key=values.__getitem__)]
            report.append({'item': row.item, 'expected': row.group, 'picked': picked,
                           'valid': picked == row.group, 'loss_by_action': values})
    return report


def run(parent, reference, output, steps, device):
    output.mkdir(parents=True)
    model = load_adapted(parent, reference, device)
    torch.manual_seed(771)
    sampler = random.Random(771)
    parameters = [p for p in model.parameters() if p.requires_grad]
    memory = [(reply_prompt(question, order), answers[0]) for order, questions, answers in TRAIN
              for question in questions[:2]]
    # Reuse four training anchors per step so pressure on old skills is consistent.
    memory_plan = [[memory[(2 * slot + step) % len(memory)] for slot in range(4)]
                   for step in range(len(memory))]
    with torch.no_grad():
        soft_targets = {}
        for row in memory:
            x, y = tensors([row], device)
            soft_targets[row] = F.softmax(model(x)[0, y[0] != -100].float() / 2., dim=-1)
    train = [case(66000 + i, k, 'train') for i in range(max(6, steps)) for k in GROUPS]
    rows = [case(67103 + i, k, 'validation') for i in range(2) for k in GROUPS]
    reserved = [case(68201 + i, k, 'test') for i in range(4) for k in GROUPS]
    baseline_rank = rank(model, rows)
    baseline_old = old_answers(model)
    baseline_free = evaluate(model, rows)
    report = {'base_sha256': file_hash(parent), 'reference_adapter_sha256': file_hash(reference),
              'method': 'Action preference with replay and reference distillation',
              'scope': 'Fictional ET/PPU quantity questions with facts established by the verifier.',
              'baseline': {'validation_rank': baseline_rank, 'old': baseline_old, 'validation_free': baseline_free},
              'history': []}
    write_report(output/'report.json', report)
    print('BASELINE', scores(baseline_rank), len(rows), 'free', scores(baseline_free),
          'old', scores(baseline_old.values()), len(baseline_old), flush=True)
    opt = torch.optim.AdamW(parameters, lr=0.0003)
    model.train()
    for step in range(steps):
        # Keep each batch contrastive and cycle through all three pairs of states.
        scenario = sampler.randrange(len(train) // len(GROUPS)) * len(GROUPS)
        choices = [train[scenario + step % 3], train[scenario + (step+1) % 3]]
        replay = memory_plan[step % len(memory_plan)]
        x, y = tensors([*option_rows(choices), *replay], device)
        opt.zero_grad(set_to_none=True)
        logits = model(x).float()
        count = len(choices) * len(GROUPS)
        errors = losses(logits[:count], y[:count]).view(len(choices), len(GROUPS))
        expected = torch.tensor([GROUPS.index(row.group) for row in choices], device=device)
        preference = F.cross_entropy(-errors * 12., expected)
        writing = errors.gather(1, expected[:, None]).mean()
        old_errors = losses(logits[count:], y[count:]).mean()
        distillation = torch.stack([
            F.kl_div(F.log_softmax(logits[count+i, y[count+i] != -100] / 2., dim=-1),
                     soft_targets[example], reduction='batchmean') * 4.
            for i, example in enumerate(replay)]).mean()
        loss = preference + writing + 1.35 * old_errors + 2. * distillation
        if not torch.isfinite(loss):
            raise ValueError('Nonfinite quantity training loss')
        loss.backward()
        torch.nn.utils.clip_grad_norm_(parameters, 1.)
        opt.step()
        report['history'].append({'loss': float(loss.detach()), 'preference': float(preference.detach()),
                                  'replay': float(old_errors.detach()), 'distillation': float(distillation.detach())})
        if (step + 1) % 4 == 0 or step + 1 == steps:
            print('UPDATE', step + 1, round(float(loss.detach()), 4), flush=True)
    model.eval()
    torch.save(adapter_state(reference, model), output/'candidate.pt')
    candidate_rank = rank(model, rows)
    candidate_old = old_answers(model)
    candidate_free = evaluate(model, rows)
    changes = compare_old(baseline_old, candidate_old)
    report['candidate'] = {'validation_rank': candidate_rank, 'old': candidate_old,
                           'validation_free': candidate_free, 'old_changes': changes}
    report['passed_validation_gate'] = (not changes['lost'] and scores(candidate_rank) > scores(baseline_rank)
                                        and scores(candidate_free) >= scores(baseline_free))
    write_report(output/'report.json', report)
    print('CANDIDATE', scores(candidate_rank), len(rows), 'free', scores(candidate_free),
          'old', scores(candidate_old.values()), len(candidate_old), flush=True)
    report['candidate']['reserved_rank'] = rank(model, reserved)
    report['candidate']['reserved_free'] = evaluate(model, reserved[:6])
    del model, opt, parameters, soft_targets, logits, old_errors, loss
    reference_model = load_adapted(parent, reference, device)
    report['baseline']['reserved_rank'] = rank(reference_model, reserved)
    report['baseline']['reserved_free'] = evaluate(reference_model, reserved[:6])
    base_rank = scores(report['baseline']['reserved_rank'])
    new_rank = scores(report['candidate']['reserved_rank'])
    report['eligible_for_research'] = (report['passed_validation_gate'] and new_rank > base_rank
                                      and scores(report['candidate']['reserved_free'])
                                      >= scores(report['baseline']['reserved_free']))
    write_report(output/'report.json', report)
    print('RESERVED', base_rank, new_rank, len(reserved), 'eligible', report['eligible_for_research'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'reference', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--steps', type=int, default=12)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    if args.steps < 1:
        parser.error('--steps must be positive.')
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.reference, args.output, args.steps, args.device)
