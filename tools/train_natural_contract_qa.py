"""Small, reproducible LoRA pilot for natural Portuguese answers from evidence."""
import argparse
import json
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F
from torch.nn.utils.rnn import pad_sequence

from kuma_native.continuation import load_parent
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec


class LowRank(nn.Module):
    def __init__(self, base, rank=8):
        super().__init__()
        self.base = base.requires_grad_(False)
        self.down = nn.Linear(base.in_features, rank, bias=False)
        self.up = nn.Linear(rank, base.out_features, bias=False)
        nn.init.zeros_(self.up.weight)

    def forward(self, value):
        return self.base(value) + self.up(self.down(value))


def add_adapters(model):
    model.requires_grad_(False)
    parts = {f'blocks.{index}.{key}': (block, key)
             for index, block in enumerate(model.blocks)
             if index >= len(model.blocks) - 4 for key in ('v', 'o')}
    parts['output'] = model, 'output'
    layers = {}
    for name, (owner, attr) in parts.items():
        adapter = LowRank(getattr(owner, attr))
        setattr(owner, attr, adapter)
        layers[name] = adapter
    return layers


def load_adapted(parent, checkpoint, device='cpu'):
    """Load the saved adapter over the verified base for evidence-supplied QA."""
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected verified Kuma 198M')
    saved = torch.load(checkpoint, map_location='cpu', weights_only=True)
    if (saved['base_sha256'], saved['format'], saved['rank']) != (
        ACTIVE_198M_SHA, 'kuma-natural-qa-lora-v1', 8
    ):
        raise ValueError('Incompatible adapter')
    model = load_parent(parent).eval()
    layers = add_adapters(model)
    if layers.keys() != saved['weights'].keys():
        raise ValueError('Adapter projections differ from the model')
    for name, layer in layers.items():
        weights = saved['weights'][name]
        if weights.keys() != {'up.weight', 'down.weight'}:
            raise ValueError('Unexpected adapter tensors')
        layer.up.load_state_dict({'weight': weights['up.weight']})
        layer.down.load_state_dict({'weight': weights['down.weight']})
    return model.eval().to(device)


def prompt(source, question):
    return f'Kuma, responda usando a fonte.\nFonte:\n{source}\nPergunta: {question}\nResposta:'


def train_examples():
    rng = random.Random(731)
    services = (
        ('revisão de luminárias', 'ficha de inspeção assinada'),
        ('catalogação de livros', 'inventário conferido'),
        ('limpeza de placas', 'registro fotográfico'),
        ('ajuste de persianas', 'laudo de funcionamento'),
        ('montagem de divisórias', 'termo de vistoria'),
        ('reparo de cadeiras', 'lista de unidades aprovadas'),
    )
    for index in range(120):
        work, acceptance = services[index % len(services)]
        item, amount, days = rng.sample(range(6, 95), 3)
        site = rng.choice(('Sala Ipê', 'Anexo Oeste', 'Pavilhão Girassol', 'Centro do Lago'))
        if index % 5 == 0:
            source = f'Local: {site}. Prazo: {days} dias. Serviço: {work}.'
            question = rng.choice(('Onde será feito e quanto tempo temos?', 'Me diga o local e o prazo.', 'Em que lugar e em quantos dias?'))
            target = f'O serviço será feito no local indicado, {site}, e o prazo é de {days} dias.'
        elif index % 5 == 1:
            source = f'Item {item}: {work}. Aceite: {acceptance}.'
            question = rng.choice((f'Como eu provo que o item {item} foi aceito?', f'O que entrego para aprovar o {item}?'))
            target = f'Para comprovar o aceite do item {item}, entregue {acceptance}.'
        elif index % 5 == 2:
            source = f'Item {item}: {work}. Quantidade: {amount}. Unidade: lote.'
            question = rng.choice((f'São quantos lotes naquele item {item}?', f'Qual é o total de lotes do {item}?'))
            target = f'O item {item} prevê {amount} lotes.'
        elif index % 5 == 3:
            source = f'Serviço: {work}. Prazo: {days} dias. Exclusão: compra de materiais.'
            question = rng.choice(('Tem compra de material nesse serviço? E qual o prazo?', 'Vou ter que comprar material? Quanto tempo tenho?'))
            target = f'A compra de materiais está fora do escopo. O prazo é de {days} dias.'
        else:
            source = f'Serviço: {work}. Prazo: {days} dias.'
            question, missing = rng.choice((('Qual multa eu pago se atrasar?', 'o valor da multa'),
                                            ('Quem assina o aceite?', 'quem assina o aceite'),
                                            ('Quanto vou receber?', 'o valor do pagamento')))
            target = f'A fonte não informa {missing}.'
        yield prompt(source, question), target


HELD_OUT = (
    ('Local: Galeria Andorinha. Prazo: 19 dias. Serviço: higienização de maquetes.',
     'Me situa: onde acontece essa higienização e quando precisa estar pronta?',
     ('Galeria Andorinha', '19 dias')),
    ('Item 42: acondicionamento de medalhas. Aceite: recibo de guarda conferido.',
     'Para darem o 42 por concluído, o que fica de comprovante?',
     ('recibo de guarda conferido',)),
    ('Item 26: organização de mapas. Quantidade: 18. Unidade: lote.',
     'No fim das contas, o contrato pede quantos lotes para o item 26?',
     ('18 lotes',)),
    ('Serviço: arranjo de cabos de exposição. Prazo: 36 dias. Exclusão: compra de materiais.',
     'Além de arranjar os cabos vou ter que comprar algo? Até quando entrego?',
     ('compra de materiais', 'fora do escopo', '36 dias')),
    ('Serviço: conservação de globos. Prazo: 12 dias.',
     'Se eu passar do décimo segundo dia, quanto isso vai me custar?',
     ('não informa', 'multa')),
    ('Serviço: etiquetagem de arquivos. Prazo: 25 dias.',
     'A fonte diz em nome de quem deve sair a assinatura do recebimento?',
     ('não informa', 'assina')),
)


def tensors(rows, device):
    inputs, targets = [], []
    for query, answer in rows:
        prefix = [ByteCodec.bos, *ByteCodec.encode(query)]
        suffix = [*ByteCodec.encode(' ' + answer), ByteCodec.eos]
        inputs.append(torch.tensor((prefix + suffix)[:-1]))
        targets.append(torch.tensor([-100] * (len(prefix) - 1) + suffix))
    return (pad_sequence(inputs, batch_first=True, padding_value=ByteCodec.pad).to(device),
            pad_sequence(targets, batch_first=True, padding_value=-100).to(device))


@torch.inference_mode()
def score(model):
    records = []
    for source, question, expected in HELD_OUT:
        answer = model.generate(prompt(source, question), 128).strip()
        records.append({'source': source, 'question': question, 'answer': answer,
                        'expected_phrases': expected,
                        'all_phrases': all(piece.casefold() in answer.casefold() for piece in expected)})
    return records


def run(parent, output, steps, device):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected verified Kuma 198M')
    output.mkdir(exist_ok=False)
    torch.manual_seed(731)
    model = load_parent(parent).eval()
    model.to(device)
    baseline = score(model)
    (output / 'before.json').write_text(json.dumps(baseline, ensure_ascii=False, indent=2))
    adapters = add_adapters(model)
    model.to(device)
    parameters = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(parameters, lr=0.003)
    data = list(train_examples())
    rng = random.Random(731)
    losses = []
    for step in range(steps):
        if step % 30 == 0:
            rng.shuffle(data)
        start = step % 30 * 4
        x, labels = tensors(data[start:start + 4], device)
        loss = F.cross_entropy(model(x).flatten(0, 1), labels.flatten())
        if not torch.isfinite(loss):
            raise ValueError('Non-finite training loss')
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(parameters, 1)
        optimizer.step()
        losses.append(float(loss.detach()))
        if (step + 1) % 12 == 0:
            print(f'step {step + 1}/{steps} loss={losses[-1]:.4f}', flush=True)
    torch.save({'base_sha256': ACTIVE_198M_SHA, 'rank': 8, 'format': 'kuma-natural-qa-lora-v1',
                'weights': {name: {k: v.cpu() for k, v in layer.state_dict().items() if not k.startswith('base.')}
                            for name, layer in adapters.items()}}, output / 'adapter.pt')
    after = score(model)
    report = {'base_sha256': ACTIVE_198M_SHA, 'train_examples': len(data), 'steps': steps,
              'trainable_parameters': sum(p.numel() for p in parameters),
              'losses': losses, 'before': baseline, 'after': after,
              'score_scope': 'Exact phrase presence, not a full factuality or fluency judgment. Synthetic evidence supplied.'}
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('parent', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--steps', type=int, default=72)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    if args.steps < 1:
        parser.error('--steps must be positive')
    torch.set_num_threads(4)
    run(args.parent, args.output, args.steps, args.device)
