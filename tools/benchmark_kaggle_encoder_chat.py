"""Compare the Kaggle question encoder with the previous Kuma chat on whole contracts."""
import argparse
import json
from pathlib import Path

import torch
from torch import nn

from kuma_native.continuation import load_parent
from kuma_native.contract_conversation import ContractConversation, ROUTES
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from tools.benchmark_contract_adaptation import paired_models
from tools.train_contract_selector_gpu import encode_families, load_question_encoder
from tools.train_natural_contract_qa import load_adapted


CONTRACTS = (
    ('relogios', 'Restauração de relógios', 'Anexo Seriemas', '26 dias', 'troca de mostradores',
     14, 'higienização das caixas', '16 conjuntos', 'ficha de restauração conferida'),
    ('trajes', 'Inventário de trajes', 'Oficina Guará', '45 dias', 'costura de novas peças',
     27, 'registro fotográfico', '53 peças', 'protocolo do acervo assinado'),
    ('aquarios', 'Inspeção de aquários', 'Polo do Mangue', '12 dias', 'substituição de tanques',
     19, 'medição de nível', '23 módulos', 'planilha de vistoria aprovada'),
)
QUESTIONS = (
    ('Qual endereço eu mando ao restaurador e até quando ele precisa acabar?',
     'Diz quantos conjuntos devo preparar para o item 14.',
     'E que papel eu mostro para darem esse mesmo item por entregue?',
     'Qual trabalho ficou de fora e quantos dias o contrato dá?',
     'Atrasou um dia. Quanto a empresa vai pagar de multa?'),
    ('Onde eu envio a equipe de inventário e quantos dias ela tem?',
     'No item 27, qual o total de peças que tem de fotografar?',
     'Para aceitarem o serviço desse item, o que eu entrego de comprovante?',
     'Preciso saber a exclusão do escopo e o prazo acordado.',
     'Em que parcela eu recebo a primeira metade do pagamento?'),
    ('Para que local vai a equipe e qual é a duração da inspeção?',
     'A inspeção do item 19 é de quantos módulos ao todo?',
     'Como demonstro para a fiscalização que esse item já foi aceito?',
     'O que eu não preciso fazer e em quantos dias entrego?',
     'Tem como ver qual será o reajuste de preço?'),
)


def examples():
    for contract, questions in zip(CONTRACTS, QUESTIONS):
        key, work, site, term, exclusion, item, service, measured, acceptance = contract
        quantity, unit = measured.split(' ', 1)
        source = (f'Objeto: {work}\nLocal: {site}\nPrazo: {term}\nLimite: {exclusion}\n'
                  f'Item {item}: Serviço: {service}; Unidade: {unit}; Quantidade: {quantity}\n'
                  'Item 91: Serviço: organização de materiais; Unidade: lotes; Quantidade: 6\n'
                  f'Aceite do item {item}: {acceptance}\nAceite do item 91: registro interno\n')
        labels = (('LD', (site, term)), ('IQ', (str(item), measured)), ('IA', (str(item), acceptance)),
                  ('SD', (exclusion, term)), ('', ()))
        yield key, source, [(q, route, words) for q, (route, words) in zip(questions, labels)]


def evaluate(encoder, selector, generator):
    records = []
    for family, source, queries in examples():
        chat = ContractConversation(source, encoder, selector, generator)
        for question, expected, facts in queries:
            result = chat.answer(question)
            supports = result.get('evidence', {})
            offsets_ok = bool(supports) and all(
                source.encode()[value['start']:value['end']].decode() == value['text']
                for value in supports.values()
            )
            fact_ok = (result['status'] == 'answered' and result.get('route') == expected
                       and offsets_ok and all(fact.casefold() in result['answer'].casefold() for fact in facts))
            records.append({'family': family, 'question': question, 'expected_route': expected,
                            'expected_facts': facts, 'fact_ok': bool(facts) and fact_ok,
                            'safe_abstention': not facts and result['status'] in ('review', 'no_evidence'),
                            'citation_verified': offsets_ok, **result})
    return records


def run(parent, prior, trained, generator_path, output):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected exact Kuma 198M base')
    output.mkdir(exist_ok=False)
    original = load_parent(parent).eval()
    tuned = load_question_encoder(parent, trained)
    state = torch.load(prior, map_location='cpu', weights_only=True)
    if (state.get('base_sha256'), state.get('routes')) != (ACTIVE_198M_SHA, ROUTES):
        raise ValueError('Incompatible prior selector')
    prior_head = nn.Linear(2 * original.cfg.width, len(ROUTES)).eval()
    prior_head.load_state_dict(state['weights'])
    # Prespecify the Reptile seed used by the previous demo. No test queries train the head.
    next_head = paired_models(encode_families(tuned), 17)['reptile'].eval()
    torch.save({'format': 'kuma-contract-router-v1', 'base_sha256': ACTIVE_198M_SHA,
                'encoder_sha256': file_hash(trained), 'routes': ROUTES,
                'weights': next_head.state_dict()}, output / 'router.pt')
    generator = load_adapted(parent, generator_path)
    prior_results = evaluate(original, prior_head, generator)
    (output / 'prior.json').write_text(json.dumps(prior_results, ensure_ascii=False, indent=2))
    next_results = evaluate(tuned, next_head, generator)
    report = {'base_sha256': ACTIVE_198M_SHA, 'gpu_encoder_sha256': file_hash(trained),
              'case_scope': 'Unseen fictional contracts, three dialogues, one follow-up per dialogue',
              'prior': prior_results, 'gpu_encoder': next_results}
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('parent', 'prior', 'trained', 'generator', 'output'):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    run(args.parent, args.prior, args.trained, args.generator, args.output)
