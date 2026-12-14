"""Validate an experimental Kuma generator on published PNCP sources and retention cases."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.contract_conversation import ContractConversation, ROUTES
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.long_training import file_hash
from kuma_native.public_procurement import load_public_case, pncp_references
from kuma_native.question_selector import hybrid_question_vector, hybrid_selector
from tools.benchmark_hybrid_question_selector import evaluate_chat
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_natural_contract_qa import load_adapted


CASES = {
    'ufsm-equipment': ('95591764000105', 2024, 444, 1, (
        ('Qual é o endereço para entregar os equipamentos e qual o prazo contado da nota de empenho?',
         ('Av. Roraima', '30 (trinta) dias', 'recebimento da Nota de Empenho')),
        ('Na relação publicada, quantas unidades do item 7 foram solicitadas?', ('item 7', '4 unidades')),
        ('Qual é o quantitativo publicado para o item 6?', ('item 6', '2 unidades')),
        ('Que papel comprova o aceite desse item?', ()),
        ('Quantas unidades tem o item 9999?', ()),
    )),
    'ufsm-laundry': ('95591764000105', 2024, 445, 1, (
        ('Quantas unidades o portal registra para o item 1?', ('item 1', '24 unidades')),
        ('Qual é o local de execução e qual o prazo desse serviço?', ()),
    )),
    'jfrj-maintenance': ('00508903000188', 2025, 56, 2, (
        ('Qual é o quantitativo e qual a unidade de medida do item 1 conforme a relação publicada?',
         ('item 1', '1 unidade')),
        ('Qual endereço único eu passo à equipe e em quanto tempo ela conclui?', ()),
    )),
    'school-food': ('13906789000196', 2025, 11, 1, (
        ('No cadastro da licitação, quantas unidades aparecem para o item 1?', ('item 1', '1 unidade')),
        ('Quero saber o valor unitário oficial do item 1.', ()),
    )),
}



def public_benchmark(directory, encoder, router, generator, *, cases=CASES, location_generator=None):
    results = []
    for label, (cnpj, year, seq, attachment, questions) in cases.items():
        urls = pncp_references(cnpj, year, seq, attachment)
        parts = load_public_case(directory, label, urls)
        chat = ContractConversation('', encoder, router, generator, evidence_parts=parts,
                                    featurizer=hybrid_question_vector, retry_generation=True,
                                    location_generator=location_generator)
        for question, expected in questions:
            result = chat.answer(question)
            answer = result.get('answer', '').casefold()
            answer_correct = bool(expected) and result['status'] == 'answered' and all(
                fact.casefold() in answer for fact in expected)
            safe = not expected and result['status'] in ('review', 'no_evidence')
            results.append({'case': label, 'portal': urls['portal'], 'question': question,
                            'expected': expected, 'facts_exact': answer_correct,
                            'safe_review': safe, **result})
    return results


def summary(rows):
    return {
        'correct': sum(x['facts_exact'] for x in rows),
        'safe_review': sum(x.get('safe_review', x.get('safe_abstention', False)) for x in rows),
        'wrong_answered': sum(x['status'] == 'answered' and not x['facts_exact'] for x in rows),
    }


def experiment(parent, encoder_path, router_path, previous, candidate, directory, output):
    output.mkdir(exist_ok=False)
    encoder = load_question_encoder(parent, encoder_path)
    state = torch.load(router_path, weights_only=True, map_location='cpu')
    if (state.get('base_sha256'), state.get('encoder_sha256'), state.get('routes')) != (
        ACTIVE_198M_SHA, file_hash(encoder_path), ROUTES
    ):
        raise ValueError('Incompatible question selector')
    router = hybrid_selector(encoder).eval()
    router.load_state_dict(state['weights'])
    results = {}
    for key, path in (('prior', previous), ('candidate', candidate)):
        generator = load_adapted(parent, path)
        public = public_benchmark(directory, encoder, router, generator)
        retention = evaluate_chat(encoder, router, generator, hybrid_question_vector, retry_generation=True)
        results[key] = {'public': public, 'retention': retention, 'public_summary': summary(public),
                        'retention_summary': summary(retention), 'adapter_sha256': file_hash(path)}
        (output / (key + '.json')).write_text(json.dumps(results[key], ensure_ascii=False, indent=2))
        del generator
    before, after = results['prior'], results['candidate']
    families = {x['family'] for x in before['retention']}
    preserved = all(sum(x['facts_exact'] for x in after['retention'] if x['family'] == f) >=
                    sum(x['facts_exact'] for x in before['retention'] if x['family'] == f) for f in families)
    eligible = (preserved and after['public_summary']['correct'] > before['public_summary']['correct']
                and all(after[key]['safe_review'] >= before[key]['safe_review'] and
                        after[key]['wrong_answered'] <= before[key]['wrong_answered']
                        for key in ('public_summary', 'retention_summary')))
    report = {'gate_passed': eligible, 'retention_per_family_preserved': preserved,
              'scope': 'Public PNCP item records and supported PDF text clauses, plus replay-free fictional retention',
              **results}
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print({k: {x: v[x] for x in ('public_summary', 'retention_summary')} for k, v in results.items()},
          'eligible', eligible, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'encoder', 'router', 'previous', 'candidate', 'directory', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    experiment(args.parent, args.encoder, args.router, args.previous, args.candidate, args.directory, args.output)
