"""Matched Reptile and sequential LoRA updates for fictional ET/PPU explanations."""
import argparse
from dataclasses import replace
from pathlib import Path
import random

import torch
from torch.nn import functional as F

from kuma_native.grounded_reply import render_reply, reply_prompt
from kuma_native.long_training import file_hash
from tools.train_grounded_contract_reply import HELD_OUT, examples
from tools.train_natural_contract_qa import load_adapted, tensors
from tools.train_procedure_staircase import VARIANTS, adapter_state, evaluate, exercise, write_report


GROUPS = (0, 1, 3, 7)
# Hold out the last wording, service families and scenario IDs.
FINDINGS = {
    0: ('quantidade e registro da linha correspondem à ET',
        'a quantidade confirmada é a mesma nas duas fontes e o item aparece uma vez',
        'a conferência sustentou uma única linha com o quantitativo publicado'),
    1: ('a ET deixou a quantidade em branco', 'a linha tem quantidade sem confirmação na fonte',
        'o documento de origem ainda não estabelece quantas unidades são necessárias'),
    3: ('a PPU contém duas linhas com o mesmo identificador',
        'a planilha repete o código de uma mesma linha de medição',
        'o mesmo item da especificação foi lançado em dobro na relação'),
    7: ('a quantidade da PPU e a quantidade publicada são diferentes',
        'o número lançado não bate com o quantitativo confirmado na ET',
        'as duas fontes trazem quantidades explícitas e os números são diferentes'),
}
FRESH_OLD = (
    ('Em qual unidade o serviço ocorre e até quando temos para concluir?',
     {'L': 'Sala Jaspe', 'D': '41 dias'}),
    ('Que comprovante vai no dossiê para registrar a aprovação do item?',
     {'I': '72', 'A': 'relatório de verificação'}),
    ('Qual volume, com a unidade, foi previsto na linha?',
     {'I': '41', 'Q': '14 caixas'}),
    ('Me passe a exclusão do objeto e o tempo para terminar.',
     {'S': 'troca de fechaduras', 'D': '24 dias'}),
)


def case(scenario, group, split, wording):
    row = exercise(scenario * len(VARIANTS) + group, split, scenario=scenario)
    _, signal, _, references = VARIANTS[group]
    return replace(row, prompt=row.prompt.replace(signal, FINDINGS[group][wording], 1),
                   target=references[0])


def state(parameters):
    return [p.detach().clone() for p in parameters]


@torch.no_grad()
def restore(parameters, weights):
    for parameter, value in zip(parameters, weights):
        parameter.copy_(value)


@torch.inference_mode()
def old_answers(model):
    results = {}
    probes = [(q, values, list(values)[::-1]) for q, values, _ in HELD_OUT]
    probes.extend((q, values, list(values)) for q, values in FRESH_OLD)
    for question, values, order in probes:
        draft = model.generate(reply_prompt(question, order), 105)
        answer = render_reply(draft, values)
        results[question] = {'valid': answer is not None, 'answer': answer, 'draft': draft}
    return results


def batches(scenarios, split, wording, memory, seed):
    sampler = random.Random(seed)
    episodes = []
    for scenario in scenarios:
        # All four cases share the fictional setting. Two cases and one old example per update.
        group_order = sampler.sample(GROUPS, len(GROUPS))
        steps = []
        for offset in (0, 2):
            new = [case(scenario, group, split, wording) for group in group_order[offset:offset+2]]
            steps.append(([(row.prompt, row.target) for row in new], sampler.choice(memory)))
        episodes.append(steps)
    return episodes


def train_episode(model, parameters, steps, teacher_cache, lr):
    model.train()
    optimizer = torch.optim.AdamW(parameters, lr=lr)
    device = next(model.parameters()).device
    losses = []
    for new_rows, replay_row in steps:
        x, y = tensors([replay_row, *new_rows], device)
        logits = model(x)
        old = logits[0, y[0] != -100].float()
        current = F.cross_entropy(logits[1:].flatten(0, 1), y[1:].flatten())
        replay = F.cross_entropy(old, y[0, y[0] != -100])
        temperature = 2.
        distillation = F.kl_div(F.log_softmax(old / temperature, dim=-1), teacher_cache[replay_row],
                               reduction='batchmean') * temperature ** 2
        loss = current + 0.65 * replay + 0.65 * distillation
        if not torch.isfinite(loss):
            raise ValueError('Nonfinite decoder loss')
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(parameters, 1.)
        optimizer.step()
        losses.append(float(loss.detach()))
    return losses


def train(model, parameters, plan, teachers, reptile):
    losses = []
    for start in range(0, len(plan), 2):
        middle = state(parameters)
        candidates = []
        for steps in plan[start:start+2]:
            if reptile:
                restore(parameters, middle)
            losses.extend(train_episode(model, parameters, steps, teachers, 0.00055))
            if reptile:
                candidates.append(state(parameters))
        if reptile:
            restore(parameters, [weight.lerp(torch.stack(branches).mean(0), 0.7)
                                 for weight, branches in zip(middle, zip(*candidates))])
    model.eval()
    return losses


def scores(rows):
    return sum(row['valid'] for row in rows)


def compare_old(reference, candidate):
    lost = [q for q, row in reference.items() if row['valid'] and not candidate[q]['valid']]
    gained = [q for q, row in reference.items() if not row['valid'] and candidate[q]['valid']]
    return {'lost': lost, 'gained': gained}


def checkpoint(path, initial, model):
    torch.save(adapter_state(initial, model), path)


def run(parent, initial, output, device):
    output.mkdir(parents=True)
    model = load_adapted(parent, initial, device)
    torch.manual_seed(1929)
    parameters = [p for p in model.parameters() if p.requires_grad]
    origin = state(parameters)
    memory = list(dict.fromkeys(examples(multi_fact=True)))
    training = batches(range(42000, 42006), 'train', 0, memory, 799)
    training += batches(range(42006, 42012), 'train', 1, memory, 1410)
    support = batches((51000,), 'validation', 2, memory, 116)[0]
    validation = [case(51001 + i, group, 'validation', 2) for i in range(2) for group in GROUPS]
    reserved = [case(61001 + i, group, 'test', i + 1) for i in range(2) for group in GROUPS]
    phrases = [row for episode in [*training, support] for _, row in episode]
    teachers = {}
    with torch.no_grad():
        for row in dict.fromkeys(phrases):
            x, y = tensors([row], device)
            teachers[row] = F.softmax(model(x)[0, y[0] != -100].float()/2., dim=-1)
    evaluation = {'base_sha256': file_hash(parent), 'source_adapter_sha256': file_hash(initial),
                  'pre_adaptation_updates_per_arm': sum(len(e) for e in training),
                  'support_examples': sum(len(new) for new, _ in support),
                  'train_distinct_procedure_examples': 4 * len(training),
                  'scope': 'Portuguese open generation from fictional verified findings, exact accepted wording.',
                  'training_families': 'fictional train split only',
                  'arms': {}}
    baseline = evaluate(model, validation)
    baseline_old = old_answers(model)
    evaluation['baseline'] = {'validation': baseline, 'retention': baseline_old}
    print('BASELINE', scores(baseline), len(baseline), 'retention',
          scores(baseline_old.values()), len(baseline_old), flush=True)
    write_report(output/'report.json', evaluation)
    eligible = []
    candidates = {}
    for name in ('sequential', 'reptile'):
        restore(parameters, origin)
        losses = train(model, parameters, training, teachers, reptile=name == 'reptile')
        before = evaluate(model, validation)
        support_loss = train_episode(model, parameters, support, teachers, 0.00055)
        after = evaluate(model, validation)
        old = old_answers(model)
        differences = compare_old(baseline_old, old)
        passed = scores(after) > scores(baseline) and not differences['lost']
        if passed:
            eligible.append(name)
        candidates[name] = state(parameters)
        checkpoint(output/f'{name}.pt', initial, model)
        evaluation['arms'][name] = {'before_support': before, 'after_support': after,
                                    'retention': old, 'changes_in_retention': differences,
                                    'passed_validation_gate': passed,
                                    'training_loss': losses, 'support_loss': support_loss}
        print(name, 'before/after', scores(before), scores(after), len(after),
              'retention', scores(old.values()), len(old), 'passed', passed, flush=True)
        write_report(output/'report.json', evaluation)
    selected = max(eligible, key=lambda name: scores(evaluation['arms'][name]['after_support'])) if eligible else None
    evaluation['selected_for_reserved_confirmation'] = selected
    restore(parameters, origin)
    reference = evaluate(model, reserved)
    evaluation['reserved_baseline'] = reference
    # Score both candidates for diagnosis only. No reserved result changes the earlier selection.
    for name, weights in candidates.items():
        restore(parameters, weights)
        results = evaluate(model, reserved)
        evaluation['arms'][name]['reserved'] = results
        print('RESERVED', name, scores(reference), scores(results), len(reserved), flush=True)
        write_report(output/'report.json', evaluation)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'initial', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.initial, args.output, args.device)
