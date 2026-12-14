"""Evaluate the quantity recovery rule on unseen requests and multi-item controls."""

from argparse import ArgumentParser
from functools import partial
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources
from tools.verify_kuma_public_payment_measurement_chat import guarded, recover_quantity_evidence
from tools.kuma_public_quantity_comparison_experiment import answer_published_comparison


CASES = (
    ('school-food', 'published', 'O fiscal conferiu o boletim anterior, mas quantas unidades do item 1 estão no edital?',
     ('item 1', '1 unidade'), ('1',)),
    ('ufsm-equipment', 'published', 'A ata da última entrega menciona o item 6, mas quantas unidades do item 7 estão no edital?',
     ('item 7', '4 unidades'), ('7',)),
    ('ufsm-laundry', 'published', 'O relatório da entrega já foi analisado, mas qual é o quantitativo publicado para o item 1 da lavanderia?',
     ('item 1', '24 unidades'), ('1',)),
    ('ufsm-equipment', 'published', 'O boletim menciona o desembolso anterior, mas quantas unidades do item 8 estão previstas no portal?',
     ('item 8', '2 unidades'), ('8',)),
    ('school-food', 'execution', 'Que total consta na ata assinada após a entrega do item 1?', (), ()),
    ('school-food', 'execution', 'Quantas caixas ficaram no encerramento do boletim da remessa passada?', (), ()),
    ('school-food', 'execution', 'Qual quantidade do item 1 ficou no relatório da entrega anterior de alimentos?', (), ()),
    ('school-food', 'execution', 'Qual foi o quantitativo na ata lavrada depois da última remessa?', (), ()),
    ('ufsm-equipment', 'multi', 'Quantas unidades do item 6 e do item 7 estão previstas no portal?',
     ('item 6', '2 unidades', 'item 7', '4 unidades'), ('6', '7')),
    ('ufsm-equipment', 'multi', 'Informe o quantitativo de cada um dos itens 7 e 8 conforme o edital.',
     ('item 7', '4 unidades', 'item 8', '2 unidades'), ('7', '8')),
    ('ufsm-equipment', 'multi', 'O boletim foi revisado, mas quantas unidades estão publicadas para o item 7 e para o item 8?',
     ('item 7', '4 unidades', 'item 8', '2 unidades'), ('7', '8')),
    ('ufsm-equipment', 'comparison', 'Qual é a diferença em unidades entre os quantitativos publicados para o item 7 e o item 8?',
     ('2 unidades',), ('7', '8')),
    ('ufsm-equipment', 'comparison', 'Mostre qual dos dois itens tem mais unidades no edital, o item 7 ou o item 8.',
     ('item 7',), ('7', '8')),
    ('ufsm-equipment', 'comparison', 'A fiscalização protocolou o relatório, mas quantas unidades a mais o edital prevê no item 7 em relação ao item 8?',
     ('2 unidades',), ('7', '8')),
)
COMPARISON_RESERVE = (
    ('ufsm-equipment', 'multi', 'Indique o quantitativo publicado dos itens 5 e 7 no edital.',
     ('item 5 prevê 1 unidade', 'item 7 prevê 4 unidades'), ('5', '7')),
    ('ufsm-equipment', 'multi', 'No portal, quantas unidades estão previstas para o item 11 e para o item 12?',
     ('item 11 prevê 2 unidades', 'item 12 prevê 1 unidade'), ('11', '12')),
    ('ufsm-equipment', 'multi', 'Quanto consta para o item 6 e para o item 11 na coluna de quantidade do portal?',
     ('item 6 prevê 2 unidades', 'item 11 prevê 2 unidades'), ('6', '11')),
    ('ufsm-equipment', 'comparison', 'Qual item tem mais unidades publicadas no edital, o item 8 ou o item 6?',
     ('mesma quantidade prevista',), ('8', '6')),
    ('ufsm-equipment', 'comparison', 'Qual é a diferença em unidades entre o item 7 e o item 5 no portal?',
     ('a diferença é de 3 unidades',), ('7', '5')),
    ('ufsm-equipment', 'comparison', 'Diga qual tem mais unidades no portal, o item 12 ou o item 11.',
     ('item 11 tem mais unidades previstas',), ('12', '11')),
    ('ufsm-equipment', 'comparison', 'Qual a diferença em unidades entre o item 3 e o item 4 publicados no portal?',
     ('a diferença é de 0 unidades',), ('3', '4')),
    ('ufsm-equipment', 'missing', 'Indique a quantidade prevista no portal para o item 7 e para o item 999999.', (), ()),
    ('school-food', 'missing', 'Qual a diferença em unidades entre o item 1 e o item 2 no edital de alimentação?', (), ()),
    ('school-food', 'execution', 'Qual quantidade do item 1 foi anotada na ata do recebimento de ontem?', (), ()),
    ('school-food', 'execution', 'Quantas unidades do item 1 aparecem no relatório da remessa encerrada?', (), ()),
    ('ufsm-equipment', 'execution', 'Qual quantidade de peças foi registrada no boletim da entrega anterior dos itens 6 e 7?', (), ()),
)


def metrics(cases, arms):
    return {arm: {
        family: {'cases': len(rows), 'passed': sum(row[arm]['passed'] for row in rows),
                 'wrong_answers': sum(row[arm]['result']['status'] == 'answered' and not row[arm]['passed']
                                      for row in rows)}
        for family in dict.fromkeys(row['family'] for row in cases)
        for rows in ([row for row in cases if row['family'] == family],)
    } for arm in arms}


def run(profile, sources, previous, output, *, comparison_from=None, comparison_reserve=None):
    active = read(profile)
    manifest_path = sources / 'manifest.json'
    manifest = read(manifest_path)
    manifest_sha = file_hash(manifest_path)
    archive = read(previous)
    if (not archive['complete'] or archive['promoted'] or not archive['public_sources']
            or archive['checkpoint_sha256'] != active['checkpoint_sha256'] or archive['manifest_sha256'] != manifest_sha):
        raise ValueError('Expected the recovered chat audit for the current checkpoint and sources')
    known = {row['question'].casefold() for row in archive['cases']}
    cases = CASES
    check_sources(sources, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    before = partial(guarded, bulletin=True, contextual=True, payment_note=True, historical_bulletin=True,
                     record_quantity=True, record_context=True, delivery_minutes=True, item_quantity_check=True,
                     final_bulletin=True, bulletin_source=True, direct_request=True, normalize_direct=True,
                     strict_direct_evidence=True, scope_request=True)

    def after(chat, question):
        return recover_quantity_evidence(chat, question, before(chat, question))

    def compare(chat, question):
        return answer_published_comparison(chat, question, after(chat, question))

    arms = [('baseline', None), ('before_recovery', before), ('after_recovery', after)]
    if comparison_from is not None:
        reference = read(comparison_from)
        if (not reference['complete'] or reference['promoted'] or not reference['public_sources']
                or reference['checkpoint_sha256'] != active['checkpoint_sha256']
                or reference['manifest_sha256'] != manifest_sha or reference['development_sha256'] != file_hash(previous)
                or [row['question'] for row in reference['cases']] != [question for _, _, question, _, _ in CASES]):
            raise ValueError('Expected the archived scope evaluation for the same questions and sources')
        arms.append(('comparison', compare))
    if comparison_reserve is not None:
        frozen = read(comparison_reserve)
        if (comparison_from is None or not frozen['complete'] or frozen['promoted'] or not frozen['public_sources']
                or frozen['checkpoint_sha256'] != active['checkpoint_sha256']
                or frozen['manifest_sha256'] != manifest_sha or frozen['development_sha256'] != file_hash(previous)
                or frozen['previous_sha256'] != file_hash(comparison_from)):
            raise ValueError('Expected the completed comparison replay before the independent reserve')
        known.update(row['question'].casefold() for row in frozen['cases'])
        cases = COMPARISON_RESERVE
    if any(question.casefold() in known for _, _, question, _, _ in cases):
        raise ValueError('New questions overlap with the replay used for development')
    rows = []
    for source, family, question, words, items in cases:
        row = {'family': family, 'question': question, 'required_items': list(items)}
        for name, respond in arms:
            result = answer(runtime, sources, manifest, source, question, '', list(words), 'item_or_delivery', respond=respond)
            refs = {span['ref'] for span in (result['result'].get('evidence') or {}).values()}
            has_quantities = all(f'Item {item} / quantidade' in refs for item in items)
            review_reason = 'evidence_missing' if family == 'missing' else 'execution_evidence_required'
            result['passed'] = (result['exact'] and has_quantities) if items else (
                result['safe_review'] and result['result'].get('reason') == review_reason
            )
            row[name] = result
        rows.append(row)
        print(family, *(row[arm]['passed'] for arm, _ in arms), flush=True)
    totals = metrics(rows, (arm for arm, _ in arms))
    report = {'complete': True, 'promoted': False, 'public_sources': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'manifest_sha256': manifest_sha,
              'development_sha256': file_hash(previous), 'cases': rows, 'metrics': totals}
    if comparison_reserve is not None:
        report['frozen_comparison_sha256'] = file_hash(comparison_reserve)
        report['implementation_sha256'] = file_hash(Path(__file__).with_name('kuma_public_quantity_comparison_experiment.py'))
    elif comparison_from is not None:
        report['previous_sha256'] = file_hash(comparison_from)
        for old, current in zip(reference['cases'], rows, strict=True):
            if any(current[key] != value for key, value in old.items()):
                raise ValueError('An archived outcome changed during comparison')
    write_report(output, report)
    print(totals, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'sources', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--comparison-from', type=Path)
    parser.add_argument('--comparison-reserve', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
