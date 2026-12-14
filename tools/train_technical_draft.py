"""Compare shared and section-specific writers for three verified ET/PPU clauses."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import time

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import action_update, cache, schedules, train
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import old_answers, restore, state
from tools.train_procedure_staircase import exercise, write_report


ROUTES = {'shared': (0, 0, 0, 0, 0), 'section': (0, 1, 1, 2, 2)}
STATE_ROUTES = {'section': ROUTES['section'], 'evidence_state': (0, 1, 2, 3, 4)}
WORDING = (
    ('Execute [S] no item [I], em [L]. O período previsto é [D].',
     'O item [I] prevê [S] em [L]. Considere o período [D].'),
    ('Na PPU técnica, registre [Q] para o item [I].',
     'Registre o quantitativo de [Q] na linha técnica do item [I].'),
    ('Confirme o quantitativo do item [I] na ET antes de preencher a PPU.',
     'A quantidade do item [I] precisa de confirmação na ET antes do lançamento.'),
    ('Use [A] para comprovar a medição do item [I].',
     'A medição do item [I] deve ser comprovada por [A].'),
    ('Defina a evidência de aceite do item [I] na ET antes de registrar a medição.',
     'Confirme na ET como deve ser comprovada a medição do item [I].'),
)
CUES = (
    ('Objeto [S]. Local [L]. Período [D].', 'Serviço [S], a executar em [L], no período [D].'),
    ('Quantidade técnica confirmada [Q].', 'O quantitativo autorizado na fonte é [Q].'),
    ('Quantidade técnica em aberto, sem confirmação na ET.', 'A fonte não fixou um quantitativo.'),
    ('Comprovação exigida [A].', 'A evidência prevista para a medição é [A].'),
    ('Evidência de aceite ainda pendente.', 'A especificação ainda não define como comprovar a medição.'),
)
SECTION = ('escopo', 'linha da PPU técnica', 'linha da PPU técnica', 'critério de medição', 'critério de medição')


@dataclass(frozen=True)
class Clause:
    item: str
    group: int
    prompt: str
    target: str
    values: dict
    source: dict


def drafts(start, scenes, split):
    """Draw independent items with verified or explicitly missing inputs."""
    result = []
    for scenario in range(start, start + scenes):
        row = exercise(scenario * 10, split, scenario=scenario)
        source = row.source
        facts = source['et_items'][0]
        q_confirmed = scenario % 4 in (0, 1)
        a_confirmed = scenario % 4 in (0, 2)
        quantity = f"{facts['quantity']} {facts['unit']}"
        scope = {'S': facts['service'], 'L': source['place'], 'D': source['period']}
        groups = [(0, scope), (1, {'Q': quantity}) if q_confirmed else (2, {}),
                  (3, {'A': facts['acceptance']}) if a_confirmed else (4, {})]
        for group, fields in groups:
            values = {'I': row.item, **fields}
            if split == 'train':
                cue = CUES[group][0]
                subject = facts['service']
                prefix = f'Redija uma cláusula de {SECTION[group]} de {subject} para o item [I].'
                if (scenario // 4) % 2:
                    prefix = f'Item [I] de {subject}. Ajude a escrever a seção de {SECTION[group]}.'
            else:
                cue = CUES[group][1]
                prefix = f'Redação de {SECTION[group]} para {facts["service"]}. Item [I].'
            prompt = f'{prefix}\n{cue}\nUse somente os dados confirmados.\nResposta:'
            target = WORDING[group][(scenario // 4) % len(WORDING[group])]
            if render_reply(target, values) is None:
                raise ValueError('Missing required reference in a synthetic clause')
            result.append(Clause(row.item, group, prompt, target, values, source))
    return result


@torch.inference_mode()
def evaluate(model, branch, rows):
    by_group, written = defaultdict(list), defaultdict(list)
    device = model.embedding.weight.device.type
    for row in rows:
        by_group[row.group].append(row)
    for group, candidates in by_group.items():
        with branch.activate(group), torch.autocast(device, dtype=torch.float16, enabled=device == 'cuda'):
            for offset in range(0, len(candidates), 4):
                batch = candidates[offset:offset + 4]
                raw = model.generate_many([case.prompt for case in batch], 130, valid_utf8=True)
                for case, draft in zip(batch, raw):
                    rendered = render_reply(draft, case.values)
                    technical = rendered is not None and draft.strip().casefold() in {
                        choice.casefold() for choice in WORDING[group]
                    }
                    written[case.item].append({'section': SECTION[group], 'group': group, 'draft': draft,
                                               'exact_references': rendered is not None,
                                               'technical_valid': technical, 'text': rendered if technical else None})
    return [{'item': key, 'complete': len(parts) == 3 and all(part['technical_valid'] for part in parts),
             'parts': sorted(parts, key=lambda part: part['group'])} for key, parts in written.items()]


def scores(records):
    return sum(row['complete'] for row in records), sum(
        part['technical_valid'] for row in records for part in row['parts'])


def test_transfer(model, branch, rows, support, device):
    params = [p for p in branch.parameters() if p.requires_grad]
    base = state(params)
    zero_shot = evaluate(model, branch, rows)
    opt = torch.optim.AdamW(params, lr=0.0008)
    try:
        for clause, features in support:
            action_update(branch, model, opt, (clause.group, [features]), device)
        return {'before': zero_shot, 'after': evaluate(model, branch, rows), 'support_count': len(support)}
    finally:
        restore(params, base)


def run(parent, adapter, output, *, device, scenes, rounds, specialization='section'):
    output.mkdir(parents=True)
    started = time.monotonic()
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    historical = old_answers(model)
    source = drafts(5010000, scenes, 'train')
    plan = schedules(source, cache(model, source, device), rounds)
    routes_to_compare, rank = (STATE_ROUTES, 120) if specialization == 'evidence_state' else (ROUTES, 96)
    if specialization == 'evidence_state':
        validation = drafts(7520000, 8, 'validation')
        reserved = drafts(7530000, 16, 'test')
        support_rows = drafts(7531000, 4, 'test')[:8]
    else:
        validation = drafts(5020000, 4, 'validation')
        reserved = drafts(5030000, 8, 'test')
        support_rows = drafts(5031000, 4, 'test')[:8]
    support = list(zip(support_rows, cache(model, support_rows, device)))
    report = {'base_sha256': file_hash(parent), 'adapter_sha256': file_hash(adapter), 'device': device,
              'training_clauses': len(source), 'updates_per_arm': 6 * rounds, 'arms': {}, 'rank': rank,
              'scope': 'Fictional complete technical triplets. Section names and verified anchors are supplied.'}
    norm = model.norm
    for kind, routes in routes_to_compare.items():
        torch.manual_seed(8162)
        branch = ConditionedProcedure(norm, model.cfg.width, rank, routes).to(device)
        model.norm = branch
        params = [p for p in branch.parameters() if p.requires_grad]
        initial = state(params)
        for method in ('sequential', 'reptile'):
            name = f'{kind}_{method}'
            restore(params, initial)
            train(branch, model, plan, device, meta=method == 'reptile')
            outcome = evaluate(model, branch, validation)
            report['arms'][name] = {'validation': outcome, 'parameters': sum(p.numel() for p in params)}
            torch.save({'rank': rank, 'routes': routes, 'state': branch.state_dict()}, output/f'{name}.pt')
            print('DRAFT VALIDATION', name, scores(outcome), len(outcome), flush=True)
            write_report(output/'report.json', report)
    leaders = [max((f'{kind}_sequential', f'{kind}_reptile'),
                   key=lambda name: scores(report['arms'][name]['validation'])) for kind in routes_to_compare]
    report['selected_on_validation'] = leaders
    for name in leaders:
        saved = torch.load(output/f'{name}.pt', map_location=device, weights_only=True)
        branch = ConditionedProcedure(norm, model.cfg.width, saved['rank'], saved['routes']).to(device)
        branch.load_state_dict(saved['state'], strict=True)
        model.norm = branch
        transfer = test_transfer(model, branch, reserved, support, device)
        report['arms'][name]['reserved'] = transfer
        print('DRAFT RESERVED', name, scores(transfer['before']), scores(transfer['after']), len(reserved)//3,
              flush=True)
        write_report(output/'report.json', report)
    retained = old_answers(model)
    report['historical_identical'] = all(row['draft'] == retained[question]['draft']
                                         for question, row in historical.items())
    report['seconds'] = round(time.monotonic() - started, 2)
    write_report(output/'report.json', report)
    print('DRAFT COMPLETE', report['historical_identical'], report['seconds'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--device', choices=('cpu','cuda'), default='cpu')
    parser.add_argument('--scenes', type=int, default=80)
    parser.add_argument('--rounds', type=int, default=100)
    parser.add_argument('--specialization', choices=('section', 'evidence_state'), default='section')
    args = parser.parse_args()
    if args.scenes < 8 or args.rounds < 1:
        parser.error('Use at least eight scenes and a positive update budget')
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.output, device=args.device, scenes=args.scenes, rounds=args.rounds,
        specialization=args.specialization)
