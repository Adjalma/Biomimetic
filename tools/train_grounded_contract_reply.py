"""Train Kuma to write prose with exact, source-bound references."""
import argparse
import json
from pathlib import Path
import random

import torch
from torch.nn import functional as F

from kuma_native.grounded_reply import render_reply, reply_prompt
from kuma_native.long_training import file_hash
from tools.train_natural_contract_qa import load_adapted, tensors


# Each group has a different response objective. Reference values stay outside the decoder.
TRAIN = (
    ('LD', ('Onde é o trabalho e em que prazo?', 'Diz o local e o tempo para concluir.',
            'Onde fazemos isso? E quando termina?', 'Em que lugar e quantos dias temos?'),
     ('O serviço acontece em [L] e o prazo é de [D].', 'O local de execução é [L]. O prazo é de [D].')),
    ('IA', ('Como comprovo que o item foi aprovado?', 'Qual documento eu entrego para o aceite?',
            'O que prova a conclusão do item?', 'Do que preciso para conseguirem aceitar o serviço?'),
     ('Para comprovar o aceite do item [I], entregue [A].', 'O aceite do item [I] exige [A].')),
    ('IQ', ('Quanto tem de entregar nesse item?', 'Quantos lotes o item prevê?',
            'Qual a quantidade com a unidade?', 'Quantas unidades preciso entregar para cumprir o item?'),
     ('O item [I] prevê [Q].', 'A quantidade prevista para o item [I] é de [Q].')),
    ('SD', ('Tem algo fora do escopo? Qual o prazo?', 'O que não entra e quanto tempo tenho?',
            'O que fica de fora e quanto tempo dura?', 'Qual é a exclusão e qual é o prazo de execução?'),
     ('Fica fora do escopo: [S]. O prazo é de [D].', 'O prazo é de [D]. O escopo exclui [S].')),
    ('', ('Quanto vou pagar de multa?', 'Quem aprova o serviço?', 'O preço aparece no texto?',
          'A quem cabe o pagamento?', 'Dá para saber a garantia?', 'Qual documento pede para a aprovação?'),
     ('A fonte não informa isso.', 'O documento não informa isso.')),
)

# Test locations, identifiers and quantities are replaced in pairs without changing the question.
HELD_OUT = (
    ("Me situa: onde acontece a higienização e quando precisa estar pronta?",
     {'L': 'Galeria Andorinha', 'D': '19 dias'}, {'L': 'Anexo Jatobá', 'D': '31 dias'}),
    ("Para darem o serviço por concluído, o que fica de comprovante?",
     {'I': '42', 'A': 'recibo de guarda conferido'}, {'I': '73', 'A': 'folha de conferência assinada'}),
    ("No fim das contas, o contrato pede quantos lotes para esse serviço?",
     {'I': '26', 'Q': '18 lotes'}, {'I': '54', 'Q': '67 lotes'}),
    ("Além de arranjar os cabos vou ter que comprar algo? Até quando entrego?",
     {'S': 'compra de materiais', 'D': '36 dias'}, {'S': 'instalação de luminárias', 'D': '14 dias'}),
    ("Se eu atrasar, quanto isso vai me custar?", {}, {}),
    ("A fonte diz em nome de quem deve sair a assinatura do recebimento?", {}, {}),
)


def examples(*, multi_fact=False):
    rng = random.Random(121)
    rows = [(reply_prompt(question, order), answer) for keys, questions, answers in TRAIN
            for order in (keys, keys[::-1]) for question in questions for answer in answers]
    if multi_fact:
        extra = (
            ('LD', ('Onde a equipe comparece e em quantos dias conclui?',
                    'Me informe juntos o endereço e o tempo para terminar.',
                    'Onde começa o trabalho? Qual prazo vale?',
                    'Qual unidade recebe o trabalho e quantos dias estão previstos?',
                    'Qual endereço devo encaminhar e até quando podemos entregar?',
                    'Preciso de uma frase com o local e o prazo.',
                    'Em que endereço acontece a atividade e quanto tempo temos?',
                    'Que lugar eu coloco no cronograma e qual duração devo usar?'),
             ('A execução ocorre em [L], com prazo de [D].',
              'O local de execução é [L]. O prazo é de [D].')),
            ('SD', ('O que fica excluído do objeto e qual a data limite?',
                    'A equipe precisa saber a exclusão e o tempo previsto.',
                    'O que podemos deixar de fora e quantos dias constam na fonte?',
                    'Que tarefa está excluída e qual é a duração?'),
             ('O escopo exclui [S]. O prazo é de [D].',)),
            ('IQ', ('Qual é o quantitativo e qual a unidade de medida do item?',
                    'Pode me confirmar quantas unidades foram solicitadas?',
                    'Qual é a quantidade publicada para o item indicado?',
                    'Na relação de itens, quanto foi previsto para esse número?'),
             ('O item [I] prevê [Q].',)),
        )
        rows.extend((reply_prompt(q, order), answer) for keys, questions, answers in extra
                    for order in (keys, keys[::-1]) for q in questions for answer in answers)
    rng.shuffle(rows)
    return rows


@torch.inference_mode()
def evaluate(model):
    rows = []
    for question, first, second in HELD_OUT:
        order = list(first)[::-1]
        raw = model.generate(reply_prompt(question, order), 120).strip()
        rows.append({'question': question, 'raw_generation': raw, 'initial_source': first,
                     'changed_source': second, 'initial_answer': render_reply(raw, first),
                     'changed_answer': render_reply(raw, second)})
    return rows


def run(parent, initial, output, steps, device, *, multi_fact=False):
    output.mkdir(exist_ok=False)
    torch.manual_seed(121)
    model = load_adapted(parent, initial, device)
    data = examples(multi_fact=multi_fact)
    rng = random.Random(121)
    parameters = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(parameters, lr=0.002)
    losses = []
    index = 0
    for step in range(steps):
        if index >= len(data):
            rng.shuffle(data)
            index = 0
        inputs, labels = tensors(data[index:index + 4], device)
        index += 4
        loss = F.cross_entropy(model(inputs).flatten(0, 1), labels.flatten())
        if not torch.isfinite(loss):
            raise ValueError('Non-finite training loss')
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(parameters, 1)
        optimizer.step()
        losses.append(float(loss.detach()))
        if (step + 1) % 12 == 0:
            print(f'step {step + 1}/{steps} loss={losses[-1]:.4f}', flush=True)
    saved = torch.load(initial, weights_only=True, map_location='cpu')
    saved['source_adapter_sha256'] = file_hash(initial)
    for name, weights in saved['weights'].items():
        adapted = model.get_submodule(name)
        for name, layer in (('up.weight', adapted.up), ('down.weight', adapted.down)):
            weights[name] = layer.weight.detach().cpu()
    torch.save(saved, output / 'adapter.pt')
    report = {'base_sha256': saved['base_sha256'], 'training_pairs': len(set(data)),
              'steps': steps, 'losses': losses,
              'scope': 'Fictional questions with manually selected and typed snippets.',
              'evaluation': evaluate(model)}
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'initial', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--steps', type=int, default=60)
    parser.add_argument('--multi-fact', action='store_true')
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    if args.steps < 1:
        parser.error('--steps must be positive')
    torch.set_num_threads(4)
    run(args.parent, args.initial, args.output, args.steps, args.device, multi_fact=args.multi_fact)
