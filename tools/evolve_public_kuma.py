"""Adapt public-procurement question routing with simulated corrections and replay."""
import argparse
import json
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.contract_conversation import ROUTES, SELECTOR_LOGIT_SCALE
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from kuma_native.question_selector import hybrid_question_vector, hybrid_selector
from tools.benchmark_hybrid_question_selector import CONTRASTS, evaluate_chat
from tools.benchmark_public_kuma import public_benchmark, summary
from tools.train_contract_selector_gpu import load_question_encoder, population
from tools.train_natural_contract_qa import load_adapted


CORRECTIONS = {
    'LD': ('Onde entregamos os produtos e quando começa a contagem do prazo de entrega?',
           'Em qual endereço recebo a mercadoria e qual é o prazo após a emissão do pedido?',
           'Qual endereço de entrega e em quantos dias depois da autorização?',
           'Pode indicar simultaneamente o local de entrega e o prazo a partir do empenho?',
           'Qual local recebe o material e qual é a janela de tempo contada do pedido?',
           'Para cumprir a entrega, quero o destino e o prazo contado do recebimento da ordem.'),
    'IQ': ('Na relação do portal, quantas caixas foram indicadas para o item 32?',
           'Pela ficha pública de itens, qual é a quantidade e a unidade registradas no item 5?',
           'Pode consultar o registro da administração e me dizer quantas unidades pediram para o item 16?',
           'No portal de contratações, qual é a quantidade informada no item 18?',
           'Qual o volume solicitado na coluna de quantidade do item 21 no PNCP?',
           'Quero o quantitativo divulgado no cadastro do item 9, com unidade de medida.'),
    'IA': ('Que documento preciso apresentar ao fiscal para o aceite desse item?',
           'O que serve como comprovante para a administração receber o item 3?',
           'Na aceitação do objeto, qual registro prova o aceite do item indicado?'),
    'SD': ('Prazo de entrega e quais fornecimentos foram excluídos do objeto, por favor.',
           'Qual fornecimento não entra na contratação e em quantos dias devo entregar?',
           'Tem serviço excluído no termo de referência? Em quanto tempo concluo?'),
    '': ('Qual é o valor estimado por unidade no registro do item 14?',
         'Me passa o preço previsto por caixa para o item 13 no portal.',
         'Quero o valor máximo aceitável por unidade do item 4.',
         'Quanto a administração está disposta a pagar pelo item 7?',
         'Qual valor monetário unitário aparece na publicação?',
         'Quanto receberei depois da liquidação da despesa?'),
}

NEW_NOTICES = {
    'official-materials': ('34023077000107', 2024, 85, 1, (
        ('Estou conferindo o cadastro: quantas unidades o órgão especificou para o item 2?',
         ('item 2', '250 unidades')),
        ('Segundo a relação oficial, qual o número de unidades de compra do item 3?',
         ('item 3', '10 unidades')),
        ('Quanto o edital prevê pagar por unidade para o item 2?', ()),
    )),
    'official-medications': ('08597121000174', 2024, 1521, 1, (
        ('No PNCP, qual a quantidade publicada de comprimidos do item 1?', ('item 1', '67000 comprimido')),
        ('Qual é a quantidade de cápsulas solicitadas no item 3 segundo o cadastro?',
         ('item 3', '396000 cápsula')),
        ('Qual endereço de entrega e prazo a contar da nota de empenho?', ()),
    )),
    'official-fuel': ('12265468000197', 2025, 1, 1, (
        ('Que valor está na coluna de quantidade para o item 2 e em que unidade?', ('item 2', '1 %')),
        ('Na lista de itens, qual é o quantitativo e a unidade cadastrada do item 3?', ('item 3', '1 %')),
        ('Qual a previsão de preço do item 2 por litro?', ()),
    )),
}


def labeled(groups):
    return [(q, ROUTES.index(k)) for k, questions in groups.items() for q in questions]


def train(encoder, original):
    router = hybrid_selector(encoder)
    router.load_state_dict(original.state_dict())
    replay = [*population(), *labeled(CONTRASTS)]
    correction = labeled(CORRECTIONS)
    train_x = torch.stack([hybrid_question_vector(encoder, q) for q, _ in replay + correction])
    targets = torch.tensor([c for _, c in replay + correction])
    weights = torch.tensor([1.] * len(replay) + [1.7] * len(correction))
    opt = torch.optim.AdamW(router.parameters(), lr=0.008, weight_decay=0.035)
    with torch.no_grad():
        old_logits = original(train_x[:len(replay)]) * SELECTOR_LOGIT_SCALE
    for _ in range(48):
        logits = router(train_x) * SELECTOR_LOGIT_SCALE
        loss = (F.cross_entropy(logits, targets, reduction='none', label_smoothing=0.06) * weights).mean()
        loss += 0.35 * F.kl_div(logits[:len(replay)].log_softmax(-1), old_logits.softmax(-1), reduction='batchmean')
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
    return router.eval()


def gate(before, after):
    groups = ('known_public', 'new_public', 'retention')
    def keeps_each(group):
        return all(not a['facts_exact'] or b['facts_exact'] for a, b in zip(before[group], after[group], strict=True))
    return (all(keeps_each(g) for g in groups)
            and summary(after['new_public'])['correct'] > summary(before['new_public'])['correct']
            and all(summary(after[g])['wrong_answered'] <= summary(before[g])['wrong_answered']
                    and summary(after[g])['safe_review'] >= summary(before[g])['safe_review'] for g in groups))


def experiment(parent, encoder_path, selector_path, gen_path, multifact_path, directory, output, previous_report):
    output.mkdir(exist_ok=False)
    encoder = load_question_encoder(parent, encoder_path)
    state = torch.load(selector_path, weights_only=True, map_location='cpu')
    if (state['encoder_sha256'], state['base_sha256'], state['routes']) != (
        file_hash(encoder_path), ACTIVE_198M_SHA, ROUTES
    ):
        raise ValueError('Incompatible selector')
    prior = hybrid_selector(encoder).eval()
    prior.load_state_dict(state['weights'])
    updated = train(encoder, prior)
    previous = json.loads(previous_report.read_text())['prior']
    generator = load_adapted(parent, gen_path)
    location_generator = load_adapted(parent, multifact_path)
    before = {'known_public': previous['public'], 'retention': previous['retention'],
              'new_public': public_benchmark(directory, encoder, prior, generator, cases=NEW_NOTICES)}
    (output/'prior.json').write_text(json.dumps(before, indent=2, ensure_ascii=False))
    after = {'known_public': public_benchmark(directory, encoder, updated, generator, location_generator=location_generator),
             'retention': evaluate_chat(encoder, updated, generator, hybrid_question_vector, retry_generation=True,
                                        location_generator=location_generator),
             'new_public': public_benchmark(directory, encoder, updated, generator,
                                            cases=NEW_NOTICES, location_generator=location_generator)}
    eligible = gate(before, after)
    for name, data in (('prior', before), ('candidate', after)):
        print(name, {k: summary(v) for k, v in data.items()}, flush=True)
    print('eligible', eligible, flush=True)
    torch.save({**state, 'weights': updated.state_dict(), 'gate_passed': eligible,
                'location_generator_sha256': file_hash(multifact_path)}, output / 'candidate-router.pt')
    (output / 'report.json').write_text(json.dumps(
        {'gate_passed': eligible, 'simulated_corrections': len(labeled(CORRECTIONS)),
         'replay_questions': len(population()) + len(labeled(CONTRASTS)),
         'prior': before, 'candidate': after}, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'encoder', 'selector', 'generator', 'multifact', 'directory', 'output', 'previous_report'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    experiment(args.parent, args.encoder, args.selector, args.generator, args.multifact,
               args.directory, args.output, args.previous_report)
