"""Learn Portuguese wording for source-cited contractual clauses."""
import argparse
import json
from pathlib import Path
import random

import torch
from torch.nn import functional as F

from kuma_native.grounded_reply import reply_prompt
from kuma_native.long_training import file_hash
from tools.train_grounded_contract_reply import examples
from tools.train_natural_contract_qa import load_adapted, tensors


TOPICS = {
    'P': (
        'Depois de liquidar a despesa, qual prazo tenho para receber?',
        'Quando será efetuado o pagamento ao contratado?',
        'Qual é o prazo para a administração pagar?',
        'A partir de que evento contam os dias para pagar?',
        'Quantos dias úteis até o pagamento depois da liquidação?',
        'O que o termo estipula sobre o vencimento do pagamento?',
        'Me explica em que prazo o fornecedor recebe.',
        'Tem uma regra sobre quando o dinheiro precisa ser pago?',
    ),
    'V': (
        'Quanto tempo o contrato fica vigente?',
        'Qual é o prazo de vigência da contratação?',
        'Quando começa a vigência e quanto tempo o contrato dura?',
        'Qual duração o documento prevê para o contrato?',
        'Por quantos meses o contrato valerá?',
        'Quando se inicia a validade da contratação?',
        'Qual é o período de validade do contrato?',
        'Por quanto tempo a contratação fica em vigor?',
    ),
    'G': (
        'Qual o prazo da garantia do equipamento?',
        'Por quanto tempo o objeto fica na garantia?',
        'A partir de quando contam a garantia?',
        'Se o item não trouxer prazo de garantia, qual regra vale?',
        'O que fala a cláusula de garantia do objeto?',
        'Como funciona a garantia depois de instalar o equipamento?',
        'Qual prazo de garantia técnica consta nesse termo?',
        'Se der defeito, por quanto tempo está coberto pela garantia?',
    ),
    'R': (
        'Como ocorre o recebimento definitivo?',
        'O que é exigido para o aceite definitivo do objeto?',
        'Em que momento se dá o recebimento definitivo?',
        'Quais condições precisam ser cumpridas na conferência definitiva?',
        'Quando a administração dá a entrega por recebida em definitivo?',
        'O que a fiscalização verifica para o recebimento final?',
        'Aceitação definitiva depende de que verificação?',
        'Como se formaliza a aceitação final?',
    ),
    'T': (
        'Como ocorre o recebimento provisório?',
        'O que é exigido na primeira etapa de recebimento?',
        'Como a entrega é recebida inicialmente?',
        'Quem recebe o objeto em caráter provisório?',
        'Qual documento é usado para o recebimento provisório?',
        'Qual regra vale para a conferência provisória?',
        'Em que momento o fiscal faz o recebimento provisório?',
        'O que acompanha o recebimento no ato da entrega?',
    ),
    'TR': (
        'Qual a diferença entre o recebimento provisório e o definitivo?',
        'Me explique as duas etapas de recebimento.',
        'Como ocorre a conferência inicial e o aceite final?',
        'O que muda do recebimento provisório para o definitivo?',
        'Compare os dois recebimentos, provisório e definitivo.',
        'Quero a regra provisória e a regra definitiva de recebimento.',
        'Quando se recebe provisoriamente e quando se aceita definitivamente?',
        'Distingue a primeira conferência da formalização definitiva.',
    ),
}
_DRAFTS = {
    'P': ('Sobre o pagamento, o termo informa: [P].', 'A regra de pagamento é esta: [P].'),
    'V': ('Sobre a vigência, o termo informa: [V].', 'O prazo de vigência está descrito assim: [V].'),
    'G': ('Para a garantia, a regra do termo é esta: [G].', 'Sobre a garantia, o termo informa: [G].'),
    'R': ('Para o recebimento definitivo, o termo estabelece: [R].', 'A regra do recebimento definitivo é: [R].'),
    'T': ('Para o recebimento provisório, o termo estabelece: [T].', 'A regra do recebimento provisório é: [T].'),
    'TR': ('No provisório, vale a seguinte regra: [T]. No definitivo: [R].',
           'O termo distingue o recebimento provisório: [T]. Para o definitivo, informa: [R].'),
}


def run(parent, initial, output, steps):
    output.mkdir(exist_ok=False)
    torch.manual_seed(208)
    model = load_adapted(parent, initial)
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=0.002)
    rng = random.Random(208)
    unseen_in_replay = [(reply_prompt(q, k), a) for k, questions in TOPICS.items()
                        for q in questions for a in _DRAFTS[k]]
    replay = list(dict.fromkeys(examples(multi_fact=True)))
    losses = []
    for step in range(steps):
        rows = rng.sample(unseen_in_replay, 5) + rng.sample(replay, 1)
        inputs, labels = tensors(rows, 'cpu')
        loss = F.cross_entropy(model(inputs).flatten(0, 1), labels.flatten())
        if not torch.isfinite(loss):
            raise ValueError('Non-finite training loss')
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 1)
        opt.step()
        losses.append(float(loss.detach()))
        if (step + 1) % 12 == 0:
            print('step', step + 1, 'loss', losses[-1], flush=True)
    saved = torch.load(initial, map_location='cpu', weights_only=True)
    saved['source_adapter_sha256'] = file_hash(initial)
    for name, weights in saved['weights'].items():
        layer = model.get_submodule(name)
        weights.update({'up.weight': layer.up.weight.detach().cpu(), 'down.weight': layer.down.weight.detach().cpu()})
    torch.save(saved, output / 'adapter.pt')
    (output / 'fit.json').write_text(json.dumps({
        'base_sha256': saved['base_sha256'], 'synthetic_training_pairs': len(unseen_in_replay),
        'replay_pool': len(replay), 'steps': len(losses), 'losses': losses,
    }, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'initial', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--steps', type=int, default=48)
    args = parser.parse_args()
    if args.steps < 1:
        parser.error('Steps must be positive')
    torch.set_num_threads(4)
    run(args.parent, args.initial, args.output, args.steps)
