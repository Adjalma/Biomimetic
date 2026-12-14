"""Train a small Kuma question encoder adapter and test paired adaptations."""
from copy import deepcopy
import json
from pathlib import Path
import random
import time

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.continuation import load_parent
from kuma_native.contract_conversation import ROUTES, SELECTOR_LOGIT_SCALE, _ITEM
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec
from tools.benchmark_contract_adaptation import (
    NEW, OLD, FAMILIES, adapt, gate, hits, paired_models, partition,
)
from tools.train_natural_contract_qa import add_adapters


PARAPHRASES = (
    ('Onde a equipe vai trabalhar e quantos dias terá?', 'Me passa o endereço e o prazo.',
     'Qual é o local de execução e a duração?', 'Em que prédio vamos e até quando?',
     'Quantos dias temos e em que unidade será feito?', 'Onde ocorre a execução? Qual o prazo?'),
    ('Que papel confirma o aceite do item 17?', 'O que eu entrego para comprovarem a aprovação?',
     'Qual comprovante tenho de apresentar no aceite?', 'Que registro demonstra o recebimento desse item?',
     'Como comprovo que o serviço foi aceito?', 'Tem uma ficha exigida para aprovarem essa entrega?'),
    ('Quantas peças são previstas no item 17?', 'Qual é o quantitativo da entrega?',
     'Quantos lotes o contrato manda entregar?', 'Quanto desse serviço está previsto no item?',
     'Qual é a quantidade e a unidade do item 21?', 'Qual o número de unidades que precisam ser entregues?'),
    ('O que está excluído e qual o prazo?', 'O que eu deixo de fora e em quanto tempo termino?',
     'Qual atividade está fora do escopo e quanto tempo tenho?', 'Quais os limites e os dias para entregar?',
     'Além do que fica fora, me diga o prazo.', 'Que serviço não foi incluído e quantos dias temos?'),
    ('Qual o valor da multa por atraso?', 'Dá para saber quanto será pago?', 'Quem assina pela fiscalização?',
     'O serviço tem garantia contratual?', 'O edital diz se haverá reajuste?', 'Qual é a forma de pagamento?'),
)


def population():
    # Different asking styles and older validated support only. Held-out queries never train.
    rows = [(q, label) for label, questions in enumerate(PARAPHRASES) for q in questions]
    rows += [(question, label) for family in OLD for label, group in enumerate(FAMILIES[family])
             for question in group[:2]]
    return list(dict.fromkeys(rows))


def encode_batch(model, questions):
    device = model.embedding.weight.device
    tokens = [torch.tensor([ByteCodec.bos, *ByteCodec.encode(_ITEM.sub('item', q.casefold().strip()))])
              for q in questions]
    lengths = torch.tensor([len(x) for x in tokens], device=device)
    batch = nn.utils.rnn.pad_sequence(tokens, batch_first=True).to(device)
    x = model.embedding(batch)
    for block in model.blocks:
        x = block(x)
    x = model.norm(x)
    mask = (torch.arange(x.shape[1], device=device)[None, :] < lengths[:, None])
    mask[:, 0] = False
    mean = (x * mask[..., None]).sum(1) / (lengths - 1)[:, None]
    last = x[torch.arange(x.shape[0], device=device), lengths - 1]
    return F.normalize(torch.cat((mean, last), dim=1), dim=1)


@torch.no_grad()
def encode_families(model):
    result = {}
    for family, groups in FAMILIES.items():
        entries = [(question, label) for label, group in enumerate(groups) for question in group]
        vectors = encode_batch(model, [q for q, _ in entries]).cpu()
        result[family] = [(v, label, q) for v, (q, label) in zip(vectors, entries)]
    return result


def paired_evaluation(encoded, embedding_name):
    memory = [r for k in OLD for r in partition(encoded[k], (0,))]
    old_eval = {f: partition(encoded[f], (2,)) for f in OLD}
    records = []
    for seed in (17, 23, 41, 67, 101):
        for method, model in paired_models(encoded, seed).items():
            old_before = {f: hits(model, x) for f, x in old_eval.items()}
            for family in NEW:
                new_query = partition(encoded[family], (2,))
                candidate = adapt(model, partition(encoded[family], (0,)), memory)
                old_after = {f: hits(candidate, x) for f, x in old_eval.items()}
                before, after = hits(model, new_query), hits(candidate, new_query)
                records.append(dict(embedding=embedding_name, method=method, seed=seed, family=family,
                                    before=before, after=after, cases=len(new_query),
                                    old_before=old_before, old_after=old_after,
                                    eligible=gate(old_before, old_after, before, after)))
    return records


def load_question_encoder(parent, checkpoint, *, device='cpu'):
    """Load the GPU-trained selector encoder with a verified backbone."""
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected exact Kuma 198M base')
    state = torch.load(checkpoint, weights_only=True, map_location='cpu')
    if (state.get('format'), state.get('base_sha256')) != ('kuma-question-encoder-v1', ACTIVE_198M_SHA):
        raise ValueError('Incompatible question encoder')
    model = load_parent(parent).eval()
    adapters = add_adapters(model)
    del adapters['output']
    weights = state['weights']
    if adapters.keys() != weights.keys():
        raise ValueError('Unexpected question encoder projections')
    for name, layer in adapters.items():
        pair = weights[name]
        if pair.keys() != {'down.weight', 'up.weight'}:
            raise ValueError('Unexpected question encoder tensors')
        layer.down.load_state_dict({'weight': pair['down.weight']})
        layer.up.load_state_dict({'weight': pair['up.weight']})
    return model.eval().requires_grad_(False).to(device)


def run(parent, output, *, steps=180, max_seconds=1800, device='cuda'):
    if steps < 1 or max_seconds <= 0:
        raise ValueError('Positive budget required')
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected exact Kuma 198M base')
    start = time.monotonic()
    torch.manual_seed(271)
    rng = random.Random(271)
    output.mkdir(exist_ok=False)
    model = load_parent(parent).eval().to(device)
    frozen = encode_families(model)
    adapters = add_adapters(model)
    model.output.requires_grad_(False)
    model.to(device)
    selector = nn.Linear(2 * model.cfg.width, len(ROUTES)).to(device)
    parameters = [p for p in model.parameters() if p.requires_grad] + list(selector.parameters())
    optim = torch.optim.AdamW(parameters, lr=0.001)
    rows = population()
    losses = []
    for step in range(steps):
        if time.monotonic() - start >= max_seconds:
            break
        batch = rng.sample(rows, 8)
        x = encode_batch(model, [q for q, _ in batch])
        labels = torch.tensor([label for _, label in batch], device=device)
        loss = F.cross_entropy(selector(x) * SELECTOR_LOGIT_SCALE, labels)
        if not torch.isfinite(loss):
            raise ValueError('Non-finite training loss')
        optim.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(parameters, 1)
        optim.step()
        losses.append(float(loss.detach()))
        if (step + 1) % 30 == 0:
            print(f'encoder step {step + 1}/{steps}, loss={losses[-1]:.4f}', flush=True)
    torch.save({'base_sha256': ACTIVE_198M_SHA, 'format': 'kuma-question-encoder-v1',
                'weights': {name: {k: v.cpu() for k, v in layer.state_dict().items() if not k.startswith('base.')}
                            for name, layer in adapters.items() if name != 'output'}}, output / 'encoder.pt')
    tuned = encode_families(model)
    results = paired_evaluation(frozen, 'frozen') + paired_evaluation(tuned, 'trained')
    report = {'base_sha256': ACTIVE_198M_SHA, 'training_examples': len(rows), 'steps': len(losses),
              'trainable_parameters': sum(p.numel() for p in parameters), 'losses': losses,
              'device': device, 'gpu_count': torch.cuda.device_count() if device == 'cuda' else 0,
              'evaluation_scope': 'Handwritten synthetic questions; selector only; old and new queries outside training.',
              'rounds': results, 'seconds': time.monotonic() - start}
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    for name in ('frozen', 'trained'):
        for method in ('reptile', 'sequential'):
            group = [r for r in results if r['embedding'] == name and r['method'] == method]
            print(name, method, {k: sum(r[k] for r in group) for k in ('before', 'after', 'cases', 'eligible')}, flush=True)
    return report
