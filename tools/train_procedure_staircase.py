"""Cumulative fictional ET/PPU audit explanations on the verified Kuma 198M."""
import argparse
import json
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
import random
import time

import torch
from torch.nn import functional as F

from kuma_native.grounded_reply import render_reply, reply_prompt
from kuma_native.long_training import file_hash
from kuma_native.procedure_planning import PROCEDURE_WORDING
from kuma_native.technical_audit import audit_technical_pair
from tools.train_grounded_contract_reply import examples
from tools.train_natural_contract_qa import load_adapted, tensors


FAMILIES = {
    'train': ('revisão de molduras', 'triagem de fichas', 'montagem de maquetes', 'limpeza de vitrines',
              'inventário de cadeiras', 'revisão de painéis', 'catalogação de gravuras', 'montagem de estantes',
              'conferência de etiquetas', 'organização de caixas', 'sinalização de salas', 'vistoria de cortinas',
              'colocação de expositores', 'digitalização de partituras', 'manutenção de divisórias', 'selagem de pastas'),
    'validation': ('registro de peças de cerâmica', 'checagem de luminárias', 'preparação de cenários', 'inspeção de quadros'),
    'test': ('acondicionamento de instrumentos', 'conferência de aquários', 'restauro de encadernações', 'montagem de calendários'),
}
QUESTIONS = {
    'train': ('O que preciso corrigir antes de liberar?', 'Dá para aprovar este item? Explique.',
              'Qual medida tomar a partir da conferência?', 'O que verifico antes de fechar a PPU?',
              'Pode explicar a decisão da revisão?', 'O que a auditoria pede para eu ajustar?',
              'Qual é o próximo passo técnico?', 'Diz o que ficou pendente na PPU.',
              'O que ficou certo ou precisa de revisão?', 'Como devo proceder com esse item da PPU?'),
    'validation': ('Aceito essa linha ou peço uma alteração?', 'Que orientação técnica passo à equipe?',
                   'Por que essa linha passaria ou ficaria pendente?', 'Me diga o que ajustar nessa comparação.'),
    'test': ('Antes de protocolar, que decisão devo tomar?', 'Pode dizer por que devo liberar ou segurar o item?',
             'O que você recomendaria conferir nesta PPU?', 'O que ainda preciso pedir ao responsável?'),
}
UNITS = ('peça', 'caixa', 'lote', 'conjunto', 'm²', 'unidade', 'kit', 'módulo')
ACCEPTANCES = ('ficha assinada', 'laudo dimensional', 'registro de vistoria', 'checklist aprovado',
               'ata de recebimento', 'termo de conferência', 'protocolo de entrega', 'relatório conferido')
PLACES = ('Centro Violeta', 'Arquivo Cedro', 'Anexo Galho', 'Sala Orca', 'Polo Gaivota', 'Depósito Sol',
          'Unidade Viçosa', 'Teatro Hibisco')
PERIODS = ('turno matinal', 'turno vespertino', 'etapa inicial', 'etapa complementar', 'leva de conferência')
VARIANTS = (
    (None, 'dados conferidos', ('quantidade', 'medição'), PROCEDURE_WORDING[None]),
    ('quantity_unconfirmed', 'quantidade da fonte ausente', ('quantidade', 'confirma'), PROCEDURE_WORDING['quantity_unconfirmed']),
    ('unit_conflict', 'unidade da PPU diverge', ('unidade', 'et'), PROCEDURE_WORDING['unit_conflict']),
    ('duplicate_item', 'identificador repetido na PPU', ('duplic', 'item'), PROCEDURE_WORDING['duplicate_item']),
    ('acceptance_evidence_unconfirmed', 'aceite indicado diverge da evidência da ET', ('aceite', 'evidência'), PROCEDURE_WORDING['acceptance_evidence_unconfirmed']),
    ('unverified_reference', 'referência citada não consta na fonte', ('referência', 'fonte'), (
        'Confirme a referência do item [I] na fonte antes de declarar conformidade.',
        'Peça a fonte da referência citada para o item [I]. A aplicabilidade ainda exige revisão.',
    )),
    ('financial_field', 'valor preenchido na PPU técnica', ('valor', 'técnica'), PROCEDURE_WORDING['financial_field']),
    ('quantity_conflict', 'quantidade diverge do valor confirmado', ('quantidade', 'fonte'), PROCEDURE_WORDING['quantity_conflict']),
    ('measurement_unit_conflict', 'unidade da medição diverge da unidade da ET', ('medição', 'unidade'), PROCEDURE_WORDING['measurement_unit_conflict']),
    ('unanchored_item', 'linha sem vínculo com a ET', ('escopo', 'ppu'), PROCEDURE_WORDING['unanchored_item']),
)
ANCHORS = (
    ('Onde é o trabalho e em que prazo?', {'L': 'Sala Jatobá', 'D': '27 dias'}),
    ('O que prova a conclusão do item?', {'I': '17', 'A': 'ficha assinada'}),
    ('Quantos lotes o item prevê?', {'I': '26', 'Q': '18 lotes'}),
    ('O que fica de fora e quanto tempo dura?', {'S': 'fornecimento de tinta', 'D': '21 dias'}),
    ('A fonte informa a multa?', {}),
)


@dataclass(frozen=True)
class Exercise:
    group: int
    prompt: str
    target: str
    item: str
    code: str | None
    source: dict


def exercise(index, split, *, scenario=None):
    seed_index = index if scenario is None else scenario
    rng = random.Random({'train': 3811, 'validation': 6519, 'test': 7949}[split] + 97 * seed_index)
    kind = index % len(VARIANTS)
    code, signal, _, answers = VARIANTS[kind]
    family = rng.choice(FAMILIES[split])
    unit, acceptance, place, period = (rng.choice(v) for v in (UNITS, ACCEPTANCES, PLACES, PERIODS))
    item = str(1 + index)
    quantity = str(rng.randint(5, 325))
    fact = dict(item=item, service=family, unit=unit, quantity=quantity, acceptance=acceptance)
    ppu = [dict(item=item, service=family, unit=unit, quantity=quantity)]
    measurements = [dict(item=item, unit=unit, evidence=acceptance)]
    technical_text = ''
    if kind == 1:
        fact['quantity'] = None
        ppu[0]['quantity'] = '0'
    elif kind == 2:
        ppu[0]['unit'] = 'hora'
    elif kind == 3:
        ppu.append(ppu[0].copy())
    elif kind == 4:
        measurements[0]['evidence'] = 'comentário sem registro'
    elif kind == 5:
        technical_text = 'Referência na proposta: ISO 999999.'
    elif kind == 6:
        ppu[0]['unit_price'] = str(rng.randint(10, 250))
    elif kind == 7:
        ppu[0]['quantity'] = str(int(quantity) + rng.randint(1, 70))
    elif kind == 8:
        measurements[0]['unit'] = 'turno'
    elif kind == 9:
        item = str(int(item) + 39001)
        ppu.append(dict(item=item, service='atividade sem fonte', unit=unit, quantity=quantity))
    result = audit_technical_pair([fact], ppu, measurements, technical_text)
    if {x['code'] for x in result['findings']} != ({code} if code else set()):
        raise ValueError(f'Unexpected ground truth: {index}: {result}')
    source = {'et_items': [fact], 'ppu': ppu, 'measurement': measurements, 'technical_text': technical_text,
              'fictional': True, 'place': place, 'period': period}
    prompt = (f'Kuma, explique a conferência técnica.\n{family}; {place}; {period}.\n'
              f'Dado verificado para [I]: {signal}.\n'
              f'Pergunta: {rng.choice(QUESTIONS[split])}\nResposta:')
    return Exercise(kind, prompt, rng.choice(answers), item, code, source)


def checked(ex, draft):
    draft = draft.strip()
    answer = render_reply(draft, {'I': ex.item})
    matches = draft.casefold() in {reference.casefold() for reference in VARIANTS[ex.group][3]}
    return answer is not None and matches, answer


@torch.inference_mode()
def evaluate(model, rows):
    results = []
    model.eval()
    for ex in rows:
        draft = model.generate(ex.prompt, 140)
        correct, answer = checked(ex, draft)
        results.append({'group': ex.group, 'expected_code': ex.code, 'item': ex.item,
                        'valid': correct, 'draft': draft, 'answer': answer})
    return results


@torch.inference_mode()
def retention(model):
    return [render_reply(model.generate(reply_prompt(question, keys), 120), keys) is not None
            for question, keys in ANCHORS]


def adapter_state(initial, model):
    saved = torch.load(initial, weights_only=True, map_location='cpu')
    for name, weights in saved['weights'].items():
        layer = model.get_submodule(name)
        weights.update({k + '.weight': getattr(layer, k).weight.detach().cpu().clone() for k in ('up', 'down')})
    return saved


def write_report(path, report):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    tmp.replace(path)


def build(train_count, output):
    output.mkdir(parents=True, exist_ok=False)
    digest = sha256()
    train, contexts = [], set()
    sizes = {'train': train_count, 'validation': 30, 'test': 50}
    for split, count in sizes.items():
        with (output/(split+'.jsonl')).open('w', encoding='utf-8') as stream:
            for i in range(count):
                row = exercise(i, split)
                line = json.dumps(asdict(row), ensure_ascii=False, separators=(',', ':')) + '\n'
                digest.update(line.encode())
                stream.write(line)
                if split == 'train':
                    train.append(row)
                    contexts.add((row.prompt, row.target))
    manifest = {'split_counts': sizes, 'corpus_sha256': digest.hexdigest(),
                'unique_prompt_target_pairs': len(contexts), 'family_split': FAMILIES,
                'scope': 'Fictional variants with verified findings; model learns to explain them.'}
    write_report(output/'manifest.json', manifest)
    return train, manifest


def run(parent, initial, output, *, rounds=26, step_size=1500, batch_size=32,
        max_seconds=3600, device='cuda', smoke=False):
    if smoke:
        rounds, step_size, batch_size = 2, 10, 5
    if min(rounds, step_size, batch_size, max_seconds) < 1:
        raise ValueError('Positive budgets required')
    train, manifest = build(rounds * step_size, output)
    print('CORPUS', json.dumps(manifest['split_counts']),
          'unique_prompt_target_pairs', manifest['unique_prompt_target_pairs'], flush=True)
    torch.manual_seed(311)
    sampler = random.Random(311)
    model = load_adapted(parent, initial, device)
    trainable = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=0.00055)
    scaler = torch.amp.GradScaler('cuda', enabled=device == 'cuda')
    replay = list(dict.fromkeys(examples(multi_fact=True)))
    validation_rows = [exercise(i, 'validation') for i in range(10 if not smoke else 2)]
    keep = retention(model) if not smoke else []
    initial_score = evaluate(model, validation_rows)
    best = sum(r['valid'] for r in initial_score)
    report = {**manifest, 'parent_sha256': file_hash(parent), 'adapter_parent_sha256': file_hash(initial),
              'device': device, 'trainable_parameters': sum(p.numel() for p in trainable),
              'baseline': initial_score, 'retention_baseline': keep, 'rounds': [], 'promoted_round': None}
    write_report(output/'report.json', report)
    print('BASELINE', best, len(validation_rows), 'retention', keep, flush=True)
    start = time.monotonic()
    weak = []
    cumulative = 0
    for stage in range(1, rounds + 1):
        model.train()
        begin = (stage - 1) * step_size
        block = train[begin:begin + step_size]
        sampler.shuffle(block)
        recent = train[max(0, begin - 2 * step_size):begin]
        focus = [row for row in recent if row.group in weak]
        adaptive_replay, steps_done, core_seen = 0, 0, 0
        loss_sum = 0.
        for step in range(0, len(block), batch_size):
            if time.monotonic() - start >= max_seconds:
                break
            core = block[step:step + batch_size]
            rows = [(ex.prompt, ex.target) for ex in core] + sampler.sample(replay, 3)
            if focus:
                repeats = sampler.sample(focus, min(3, len(focus)))
                adaptive_replay += len(repeats)
                rows.extend((ex.prompt, ex.target) for ex in repeats)
            inputs, labels = tensors(rows, device)
            optimizer.zero_grad(set_to_none=True)
            amp = torch.autocast('cuda', dtype=torch.float16) if device == 'cuda' else nullcontext()
            with amp:
                loss = F.cross_entropy(model(inputs).flatten(0, 1), labels.flatten())
            if not torch.isfinite(loss):
                raise ValueError('Non-finite training loss')
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(trainable, 1.)
            scaler.step(optimizer)
            scaler.update()
            core_seen += len(core)
            steps_done += 1
            loss_sum += float(loss.detach())
        cumulative += core_seen
        checks = evaluate(model, validation_rows)
        after = retention(model) if not smoke else []
        score = sum(r['valid'] for r in checks)
        retained = all(not passed or after[i] for i, passed in enumerate(keep))
        accepted = core_seen == len(block) and retained and score > best
        weak = [r['group'] for r in checks if not r['valid']]
        if not retained:
            for group in optimizer.param_groups:
                group['lr'] = max(0.00006, group['lr'] * 0.65)
        elif not accepted and stage % 3 == 0:
            for group in optimizer.param_groups:
                group['lr'] = max(0.00006, group['lr'] * 0.87)
        record = {
            'round': stage, 'new_examples': core_seen, 'cumulative_examples': cumulative,
            'mean_train_loss': loss_sum / max(steps_done, 1), 'steps': steps_done, 'validation_correct': score,
            'validation_total': len(checks), 'retention': after, 'retention_passed': retained, 'eligible': accepted,
            'priority_for_next_round': weak, 'focused_replay': adaptive_replay, 'validation': checks,
            'seconds': round(time.monotonic() - start, 2), 'next_lr': optimizer.param_groups[0]['lr'],
        }
        report['rounds'].append(record)
        if accepted:
            best = score
            torch.save(adapter_state(initial, model), output/'best-adapter.pt')
            report['promoted_round'] = stage
        torch.save(adapter_state(initial, model), output/'latest-adapter.pt')
        write_report(output/'report.json', report)
        print('ROUND', json.dumps({k: v for k, v in record.items() if k != 'validation'}, ensure_ascii=False), flush=True)
        if core_seen != len(block):
            break
    report['completed_examples'] = cumulative
    report['planned_examples'] = rounds * step_size
    report['finished'] = cumulative == rounds * step_size
    # Keep test examples outside all decisions. Compare on this split once, at the end.
    chosen = output/'best-adapter.pt' if report['promoted_round'] is not None else initial
    report['latest_round'] = report['rounds'][-1]['round']
    del model, optimizer, trainable
    if device == 'cuda':
        torch.cuda.empty_cache()
    sealed = [exercise(i, 'test') for i in range(2 if smoke else 30)]
    report['sealed_baseline'] = evaluate(load_adapted(parent, initial, device), sealed)
    report['sealed_test'] = evaluate(load_adapted(parent, chosen, device), sealed)
    report['sealed_test_adapter_sha256'] = file_hash(chosen)
    write_report(output/'report.json', report)
    print('FINAL', cumulative, 'chosen', report['promoted_round'],
          'test', sum(x['valid'] for x in report['sealed_baseline']),
          sum(x['valid'] for x in report['sealed_test']), 'of', len(sealed), flush=True)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'initial', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cuda')
    parser.add_argument('--smoke', action='store_true')
    args = parser.parse_args()
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.initial, args.output, device=args.device, smoke=args.smoke)
