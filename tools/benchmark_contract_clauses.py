"""Measure contract-clause expansion with unchanged ET/PPU retention cases."""
import argparse
import json
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_clauses import CLAUSE_ROUTES
from kuma_native.contract_conversation import ContractConversation, SELECTOR_LOGIT_SCALE, ROUTES
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from kuma_native.public_procurement import load_public_case, pncp_references
from kuma_native.question_selector import hybrid_question_vector, hybrid_selector, lexical_features
from tools.benchmark_hybrid_question_selector import CONTRASTS
from tools.benchmark_public_kuma import CASES
from tools.evolve_public_kuma import CORRECTIONS, NEW_NOTICES
from tools.train_contract_clause_reply import TOPICS
from tools.train_contract_selector_gpu import encode_batch, load_question_encoder, population
from tools.train_natural_contract_qa import load_adapted


EXTRA_OTHER = (
    'Quanto será pago por unidade de produto?', 'Qual o valor ou percentual da garantia contratual?',
    'Qual é o valor unitário estimado do item 9?', 'O que serve como comprovante de aceite do item 2?',
    'Quanto tempo tenho de execução para entregar depois de receber a ordem?',
    'Qual o endereço para entregar e qual o prazo de execução do serviço?',
    'Qual o prazo de entrega dos materiais e seu destino?',
    'É possível saber da modalidade de pagamento, como cheque ou transferência?',
    'O termo fala de uma multa pela entrega fora do prazo?', 'Qual é o total de unidades previsto no item 5?',
    'Pode dizer o valor da caução?', 'Quanto custa o item 7 e de quem é a nota fiscal?',
)

VARIATIONS = {
    'P': (
        'Que limite de tempo há para pagar a prestação mensal de serviços?',
        'Quanto tempo depois da medição o fornecedor deve aguardar pelo pagamento?',
        'Qual condição dispara a contagem para o contratante efetuar o pagamento?',
        'A contratada recebe em quantos dias a partir da liquidação?',
        'Quanto tempo o órgão pode demorar para pagar cada fatura?',
        'O pagamento mensal tem prazo contado do aceite ou da emissão da nota?',
    ),
    'V': (
        'Qual é a duração inicial do ajuste e quando começa a contar?',
        'Qual marco dá início ao período em que o contrato está vigente?',
        'Da assinatura em diante, por quanto tempo permanece em vigor?',
        'Qual a duração contratual antes de qualquer prorrogação?',
        'Quantos meses de duração a contratação tem de início?',
        'A partir de qual data começa a contar o prazo de vigência?',
    ),
    'G': (
        'Se não houver duração no item, que período de garantia uso?',
        'Qual a cobertura mínima a partir da instalação dos produtos?',
        'A garantia do fabricante tem precedência se for mais longa?',
        'Quanto tempo de garantia técnica é exigido para os bens?',
    ),
    'T': (
        'Quem confere a entrega na etapa inicial e que termo deve preencher?',
        'Qual o procedimento preliminar para receber o serviço?',
        'Como é feito o ateste provisório e quem o registra?',
        'O fiscal recebe provisoriamente com qual documentação?',
        'Como a fiscalização dá o primeiro recebimento, ainda provisório?',
    ),
    'R': (
        'Qual o prazo para o atesto definitivo depois de receber provisoriamente?',
        'O que precisa ocorrer para que o fiscal possa atestar de forma definitiva?',
        'O aceite final é dado quantos dias depois do provisório?',
        'Depois da etapa provisória, como a administração formaliza a aprovação definitiva?',
        'Quando pode formalizar a aceitação final após a primeira conferência?',
        'Como é o ateste de encerramento do recebimento?',
    ),
    'TR': (
        'Descreva as duas etapas, a conferência preliminar e a confirmação final.',
        'Como é recebido inicialmente e como termina a verificação de aceite?',
        'Quero entender o que acontece no primeiro ateste e no encerramento.',
        'Quais são as condições para receber primeiro e depois aceitar em definitivo?',
        'Como o documento distingue o primeiro recebimento e o aceite final da fiscalização?',
        'Me explique a passagem do recebimento preliminar ao definitivo.',
    ),
}


# Public documents are evaluation only. Questions were authored independently of training rows.
PUBLIC = {
    'ufsm-equipment': (
        ('Depois de liquidada a despesa, de quanto tempo o órgão dispõe para me pagar?', 'P',
         ('10 (dez) dias úteis', 'finalização da liquidação da despesa')),
        ('Se a descrição do equipamento vier sem prazo de garantia, qual condição se aplica?', 'G',
         ('12 (doze) meses', 'instalação do equipamento', 'fabricante, se este prazo for maior')),
        ('Pode separar o que é feito na entrega provisória do que é feito para aceitar em definitivo?', 'TR',
         ('no ato da entrega', 'nota fiscal', 'qualidade e quantidade', 'termo detalhado')),
        ('Em que situação a equipe formaliza o recebimento definitivo dos bens?', 'R',
         ('qualidade e quantidade', 'termo detalhado')),
        ('Na entrega dos bens, como é feito o recebimento em caráter provisório?', 'T',
         ('no ato da entrega', 'nota fiscal')),
        ('Por quantos meses a contratação de equipamentos fica em vigor?', 'V', ()),
        ('Qual é o preço unitário que o órgão estima para o item 7?', '', ()),
    ),
    'ufsm-laundry': (
        ('Qual duração foi indicada na minuta e qual é o marco inicial da vigência?', 'V',
         ('24 (vinte e quatro) meses', 'data de assinatura')),
        ('Qual intervalo máximo para pagar o serviço de lavanderia, contado de qual evento?', 'P',
         ('dez dias úteis', 'finalização da liquidação')),
        ('Quem faz o recebimento inicial dos serviços e como registra?', 'T',
         ('pelos fiscais', 'termos detalhados')),
        ('Como o mesmo termo descreve o recebimento definitivo?', 'R', ()),
        ('Por quantos meses a garantia do serviço estará valendo?', 'G', ()),
    ),
    'jfrj-maintenance': (
        ('Qual prazo mensal para pagar cada medição e a partir de quando ele corre?', 'P',
         ('30 (trinta) dias', 'recebimento definitivo a cada medição')),
        ('Até quando pode ocorrer o ateste definitivo, contado de qual recebimento?', 'R',
         ('10 (dez) dias corridos', 'contados do recebimento provisório')),
        ('Do primeiro recebimento à aceitação final, quais são as duas regras?', 'TR',
         ('medição mensal', '10 (dez) dias corridos', 'contados do recebimento provisório')),
    ),
    'school-food': (
        ('Qual é a duração inicial escrita para a vigência do contrato de fornecimento?', 'V', ()),
    ),
}


def questions_for_training(expanded=False):
    old = [q for q, _ in population()]
    old += [q for sets in (CONTRASTS, CORRECTIONS) for values in sets.values() for q in values]
    rows = [(q, len(CLAUSE_ROUTES) - 1) for q in dict.fromkeys([*old, *EXTRA_OTHER])]
    rows += [(q, CLAUSE_ROUTES.index(label)) for label, group in TOPICS.items() for q in group]
    if expanded:
        rows += [(q, CLAUSE_ROUTES.index(label)) for label, group in VARIATIONS.items() for q in group]
    public_questions = {q.casefold() for set_ in PUBLIC.values() for q, _, _ in set_}
    assert not public_questions.intersection(q.casefold() for q, _ in rows)
    return rows


def train_router(encoder, expanded=False):
    rows = questions_for_training(expanded)
    torch.manual_seed(204)
    vectors = []
    with torch.no_grad():
        for offset in range(0, len(rows), 12):
            questions = [q for q, _ in rows[offset:offset + 12]]
            dense = encode_batch(encoder, questions).cpu()
            vectors.append(torch.cat((dense, torch.stack([lexical_features(q) for q in questions])), dim=1))
    x = torch.cat(vectors)
    y = torch.tensor([label for _, label in rows])
    weights = torch.bincount(y).float().rsqrt()
    cls = nn.Linear(x.shape[1], len(CLAUSE_ROUTES))
    opt = torch.optim.AdamW(cls.parameters(), lr=0.014, weight_decay=0.05)
    for _ in range(110):
        loss = F.cross_entropy(cls(x) * SELECTOR_LOGIT_SCALE, y, weight=weights, label_smoothing=0.04)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
    return cls.eval()


def case_parts(root, name):
    cnpj, year, sequence, attachment, _ = CASES[name]
    urls = pncp_references(cnpj, year, sequence, attachment)
    document = {'ufsm-laundry': 'ufsm-laundry-minuta.txt', 'school-food': 'school-food.txt'}.get(name)
    extras = [(root / document, urls['document'])] if document else []
    return load_public_case(root, name, urls, clause_documents=extras)


def evaluate_public(root, encoder, selector, generator, location, extension, clause_writer, threshold=0.66):
    results = []
    for case, questions in PUBLIC.items():
        chat = ContractConversation('', encoder, selector, generator, retry_generation=True,
                                    evidence_parts=case_parts(root, case), featurizer=hybrid_question_vector,
                                    location_generator=location, clause_selector=extension, clause_generator=clause_writer, clause_min_confidence=threshold)
        for question, expected_route, words in questions:
            row = chat.answer(question)
            exact = bool(words) and row['status'] == 'answered' and row.get('route') == expected_route and all(
                w.casefold() in row['answer'].casefold() for w in words)
            cite = bool(row.get('evidence')) and all(v['page'] is not None and bool(v['quote'])
                                                   for v in row['evidence'].values())
            if exact and not cite:
                exact = False
            results.append({'case': case, 'question': question, 'expected_route': expected_route,
                            'expected_words': words, 'facts_exact': exact,
                            'safe_review': not words and row['status'] != 'answered', **row})
    return results


def evaluate_retention(root, encoder, selector, generator, location, extension, clause_writer, threshold=0.66):
    rows = []
    for case, (cnpj, year, seq, attachment, questions) in {**CASES, **NEW_NOTICES}.items():
        urls = pncp_references(cnpj, year, seq, attachment)
        evidence = case_parts(root, case) if case in PUBLIC else load_public_case(root, case, urls)
        chat = ContractConversation('', encoder, selector, generator, retry_generation=True,
                                    evidence_parts=evidence, featurizer=hybrid_question_vector,
                                    location_generator=location, clause_selector=extension, clause_generator=clause_writer, clause_min_confidence=threshold)
        for question, words in questions:
            row = chat.answer(question)
            exact = bool(words) and row['status'] == 'answered' and all(w.casefold() in row['answer'].casefold()
                                                                     for w in words)
            rows.append({'case': case, 'question': question, 'facts_exact': exact,
                         'safe_review': not words and row['status'] != 'answered', **row})
    return rows


def run(args):
    args.output.mkdir(exist_ok=False)
    encoder = load_question_encoder(args.parent, args.encoder)
    state = torch.load(args.router, map_location='cpu', weights_only=True)
    if (state['base_sha256'], state['encoder_sha256'], state['routes'], state['location_generator_sha256']) != (
        ACTIVE_198M_SHA, file_hash(args.encoder), ROUTES, file_hash(args.location)
    ):
        raise ValueError('Incompatible base recipe')
    selector = hybrid_selector(encoder).eval()
    selector.load_state_dict(state['weights'])
    extension = train_router(encoder, args.expanded)
    threshold = 0.58 if args.expanded else 0.66
    writer = load_adapted(args.parent, args.clause_generator)
    generator = load_adapted(args.parent, args.generator)
    location = load_adapted(args.parent, args.location)
    before = (json.loads(args.baseline.read_text())['before'] if args.baseline else
              evaluate_public(args.directory, encoder, selector, generator, location, None, None))
    after = evaluate_public(args.directory, encoder, selector, generator, location, extension, writer, threshold)
    (args.output/'new-clauses.json').write_text(json.dumps({'before': before, 'after': after}, indent=2, ensure_ascii=False))
    previous = json.loads(args.previous_report.read_text())['candidate']
    prior_old = previous['known_public'] + previous['new_public']
    after_old = evaluate_retention(args.directory, encoder, selector, generator, location, extension, writer, threshold)
    preserved = all((not a['facts_exact'] or b['facts_exact']) and (not a['safe_review'] or b['safe_review'])
                    for a, b in zip(prior_old, after_old, strict=True))
    assert all(a['question'] == b['question'] for a, b in zip(prior_old, after_old, strict=True))
    pass_gate = (preserved and sum(x['facts_exact'] for x in after) > sum(x['facts_exact'] for x in before)
                 and not any(x['status'] == 'answered' and not x['facts_exact'] for x in after))
    torch.save({'format': 'kuma-contract-clause-router-v1', 'base_sha256': ACTIVE_198M_SHA,
                'encoder_sha256': file_hash(args.encoder), 'base_router_sha256': file_hash(args.router),
                'clause_generator_sha256': file_hash(args.clause_generator),
                'routes': CLAUSE_ROUTES, 'weights': extension.state_dict(), 'gate_passed': pass_gate,
                'threshold': threshold},
               args.output/'clause-router.pt')
    report = {'gate_passed': pass_gate, 'retention_preserved_per_case': preserved,
              'training_questions': len(questions_for_training(args.expanded)), 'before': before, 'after': after,
              'retention': after_old}
    (args.output/'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print({name: sum(x['facts_exact'] for x in rows) for name, rows in (('before', before), ('after', after), ('retention', after_old))},
          'gate', pass_gate, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('parent', 'encoder', 'router', 'generator', 'location', 'clause_generator',
                  'directory', 'previous_report', 'output'):
        parser.add_argument(field, type=Path)
    parser.add_argument('--expanded', action='store_true')
    parser.add_argument('--baseline', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    run(args)
