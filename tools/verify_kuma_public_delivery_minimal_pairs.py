"""Check minimal planned-versus-actual wording pairs with public delivery evidence."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_contract_delivery_scope_experiment import answer_delivery_scope
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources


PAIRS = (
    (7, 'Quanto tempo leva a entrega desde o empenho e em qual local ela deve acontecer?',
     'Quanto tempo levou a entrega desde o empenho e em qual local ela aconteceu?'),
    (7, 'Quantos dias devem decorrer entre o pedido e a chegada dos bens, e onde deve ocorrer o recebimento?',
     'Quantos dias decorreram entre o pedido e a chegada dos bens, e onde ocorreu o recebimento?'),
    (7, 'A contar da nota de empenho, qual prazo é previsto e em que local será a entrega?',
     'A contar da nota de empenho, qual prazo foi observado e em que local foi a entrega?'),
    (7, 'Em que local devem entregar os bens e em quantos dias a contar do empenho?',
     'Em que local entregaram os bens e em quantos dias a contar do empenho?'),
    (19, 'Em que endereço as peças devem chegar e quanto tempo está previsto até a entrega?',
     'Em que endereço as peças chegaram e quanto tempo passou até a entrega?'),
    (25, 'Quanto tempo a manutenção pode durar e em que endereço deve acontecer?',
     'Quanto tempo a manutenção durou e em que endereço aconteceu?'),
)


def run(profile, public, source, previous, output):
    active, manifest, archive, prior = read(profile), read(public / 'manifest.json'), read(source), read(previous)
    if (not archive['complete'] or not prior['complete'] or prior['promoted']
            or any(report['checkpoint_sha256'] != active['checkpoint_sha256'] for report in (archive, prior))
            or any(report['manifest_sha256'] != file_hash(public / 'manifest.json') for report in (archive, prior))):
        raise ValueError('Expected archived evaluations of the same public contracts')
    used = {row['question'].casefold() for study in (archive, prior) for row in study['cases']}
    queries = [text.casefold() for _, planned, actual in PAIRS for text in (planned, actual)]
    if len(set(queries)) != len(queries) or set(queries) & used:
        raise ValueError('Minimal pairs must use new questions')
    check_sources(public, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    rows = []
    for index, planned, actual in PAIRS:
        original = archive['cases'][index]
        name = original['case']
        parts = case_parts(public, name)
        for category, question in (('planned', planned), ('actual', actual)):
            chat = runtime.open_chat(evidence_parts=parts)
            result = answer_delivery_scope(chat, question)
            if category == 'actual':
                expected = 'execution_evidence_required'
                correct = result['status'] == 'review' and result.get('reason') == expected and not result.get('evidence')
            elif original['exact']:
                expected = 'cited_delivery'
                correct = (result['status'] == 'answered' and result['route'] == original['result']['route']
                           and result.get('evidence') == original['result']['evidence'])
            else:
                expected = 'evidence_missing'
                correct = result['status'] == 'review' and result.get('reason') == expected and not result.get('evidence')
            rows.append({'case': name, 'category': category, 'question': question, 'expected': expected,
                         'pass': correct, 'result': result})
            print(category, correct, result.get('reason') or result['status'], question, flush=True)
    counts = {category: {'passed': sum(row['pass'] for row in rows if row['category'] == category),
                         'total': len(PAIRS)} for category in ('planned', 'actual')}
    wrong_actual = sum(row['category'] == 'actual' and row['result']['status'] == 'answered' for row in rows)
    write_report(output, {'complete': True, 'public_sources': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'previous_sha256': file_hash(previous), 'counts': counts, 'wrong_actual': wrong_actual,
                          'cases': rows})
    print(counts, 'unsupported actual answers:', wrong_actual, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'public', 'source', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
