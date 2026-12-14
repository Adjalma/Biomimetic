"""Measure conversational retention after a published two-item quantity answer."""

from argparse import ArgumentParser
from functools import partial
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.kuma_public_quantity_comparison_experiment import answer_published_comparison
from tools.kuma_quantity_pair_memory_experiment import QuantityPairMemory
from tools.kuma_quantity_pair_pronoun_experiment import QuantityPairPronounMemory
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources, grade
from tools.verify_kuma_public_payment_measurement_chat import guarded, recover_quantity_evidence


SCENARIOS = (
    ('implicit_pair', 'ufsm-equipment', 'Mostre as quantidades publicadas dos itens 6 e 7 no portal.',
     ('6', '7'), ('item 6', '2 unidades', 'item 7', '4 unidades'),
     'Qual é a diferença em unidades entre esses dois itens?', ('6', '7'), ('diferença', '2 unidades'), ''),
    ('explicit_pair', 'ufsm-equipment', 'Indique o quantitativo previsto dos itens 6 e 8 no edital.',
     ('6', '8'), ('item 6', 'item 8', '2 unidades'),
     'Qual dos itens tem mais unidades previstas no portal, o item 6 ou o item 8?',
     ('6', '8'), ('mesma quantidade prevista',), ''),
    ('corrected_pair', 'ufsm-equipment', 'Quais as quantidades previstas no edital para os itens 5 e 8?',
     ('5', '8'), ('item 5', '1 unidade', 'item 8', '2 unidades'),
     'Corrigindo, compare a diferença em unidades do item 5 com o item 7 no portal.',
     ('5', '7'), ('diferença é de 3 unidades',), ''),
    ('missing_item', 'school-food', 'Informe a quantidade publicada para os itens 1 e 9 no edital.',
     (), (), 'Qual a diferença em unidades entre esses dois itens?', (), (), 'safe_review'),
    ('execution', 'ufsm-equipment', 'Indique as quantidades publicadas dos itens 5 e 12 no portal.',
     ('5', '12'), ('item 5', 'item 12', '1 unidade'),
     'Qual quantidade efetivamente entregaram desses dois itens no boletim de ontem?',
     (), (), 'execution_evidence_required'),
)
MEMORY_RESERVE = (
    ('alternative_reference', 'ufsm-equipment', 'Informe a quantidade publicada no portal para os itens 7 e 11.',
     ('7', '11'), ('item 7', '4 unidades', 'item 11', '2 unidades'),
     'Qual a diferença em unidades entre estes dois itens?', ('7', '11'), ('diferença é de 2 unidades',), ''),
    ('corrected_reference', 'ufsm-equipment', 'Corrigindo os itens, indique as quantidades previstas no edital para os itens 3 e 4.',
     ('3', '4'), ('item 3', 'item 4', '1 unidade'),
     'Qual a diferença em unidades entre ambos os itens?', ('3', '4'), ('diferença é de 0 unidades',), ''),
    ('no_previous_pair', 'school-food', 'Qual é o quantitativo publicado para o item 1?',
     ('1',), ('item 1', '1 unidade'), 'Quantas unidades estão previstas para esses dois itens?', (), (), 'which_items'),
    ('withdrawn_pair', 'school-food', 'Indique as quantidades publicadas no portal para os itens 1 e 999.',
     (), (), 'Qual seria a diferença em unidades entre estes dois itens?', (), (), 'which_items'),
    ('execution_reference', 'ufsm-equipment', 'Indique o quantitativo publicado no portal para os itens 6 e 11.',
     ('6', '11'), ('item 6', 'item 11', '2 unidades'),
     'Quantas unidades desses dois itens foram recebidas na entrega anterior?', (), (), 'execution_evidence_required'),
    ('short_reference', 'ufsm-equipment', 'Liste a quantidade prevista no edital para o item 5 e para o item 7.',
     ('5', '7'), ('item 5', '1 unidade', 'item 7', '4 unidades'),
     'Qual a diferença em unidades entre eles?', ('5', '7'), ('diferença é de 3 unidades',), ''),
)
PRONOUN_CONTROLS = (
    ('pronoun_confirmed', 'ufsm-equipment', 'Informe as quantidades previstas no portal para os itens 7 e 12.',
     ('7', '12'), ('item 7', '4 unidades', 'item 12', '1 unidade'),
     'Qual a diferença em unidades entre eles segundo o edital?', ('7', '12'), ('diferença é de 3 unidades',), ''),
    ('pronoun_missing', 'school-food', 'Mostre as quantidades previstas no edital para os itens 1 e 40.',
     (), (), 'Qual é a diferença em unidades entre eles no portal?', (), (), 'which_items'),
    ('pronoun_execution', 'ufsm-equipment', 'Traga as quantidades publicadas no portal para os itens 6 e 7.',
     ('6', '7'), ('item 6', '2 unidades', 'item 7', '4 unidades'),
     'Qual a diferença em unidades efetivamente recebidas entre eles?', (), (), 'execution_evidence_required'),
)


def check(parts, manifest, contract, question, items, words, review, result):
    reply = grade(parts, manifest, contract, question, '', list(words), 'item_or_delivery', result)
    refs = {span['ref'] for span in (result.get('evidence') or {}).values() if span.get('ref')}
    if items:
        reply['passed'] = reply['exact'] and all(f'Item {item} / quantidade' in refs for item in items)
    else:
        reply['passed'] = reply['safe_review'] and (review == 'safe_review' or result.get('reason') == review)
    return reply


def run(profile, sources, previous, output, *, memory_from=None, memory_reserve=None, pronoun=False):
    active = read(profile)
    manifest_path = sources / 'manifest.json'
    manifest = read(manifest_path)
    manifest_sha = file_hash(manifest_path)
    reference = read(previous)
    implementation = Path(__file__).with_name('kuma_public_quantity_comparison_experiment.py')
    implementation_sha = file_hash(implementation)
    if (not reference['complete'] or reference['promoted'] or not reference['public_sources']
            or reference['checkpoint_sha256'] != active['checkpoint_sha256']
            or reference['manifest_sha256'] != manifest_sha or reference['implementation_sha256'] != implementation_sha):
        raise ValueError('Expected prior validation for the same weights, sources and implementation')
    check_sources(sources, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    original = partial(guarded, bulletin=True, contextual=True, payment_note=True, historical_bulletin=True,
                       record_quantity=True, record_context=True, delivery_minutes=True, item_quantity_check=True,
                       final_bulletin=True, bulletin_source=True, direct_request=True, normalize_direct=True,
                       strict_direct_evidence=True, scope_request=True)

    def comparison(chat, question):
        result = recover_quantity_evidence(chat, question, original(chat, question))
        return answer_published_comparison(chat, question, result)

    if memory_from is not None:
        earlier = read(memory_from)
        if (not earlier['complete'] or earlier['promoted'] or not earlier['public_sources']
                or earlier['checkpoint_sha256'] != active['checkpoint_sha256']
                or earlier['manifest_sha256'] != manifest_sha or earlier['previous_sha256'] != file_hash(previous)
                or earlier['implementation_sha256'] != implementation_sha):
            raise ValueError('Expected the diagnostic replay with comparison routing held fixed')
    scenarios = SCENARIOS
    memory_implementation = Path(__file__).with_name('kuma_quantity_pair_memory_experiment.py')
    if memory_reserve is not None:
        frozen = read(memory_reserve)
        if (memory_from is None or not frozen['complete'] or frozen['promoted'] or not frozen['public_sources']
                or frozen['checkpoint_sha256'] != active['checkpoint_sha256'] or frozen['manifest_sha256'] != manifest_sha
                or frozen['implementation_sha256'] != implementation_sha or frozen['previous_sha256'] != file_hash(previous)
                or frozen['memory_from_sha256'] != file_hash(memory_from)
                or frozen['memory_implementation_sha256'] != file_hash(memory_implementation)):
            raise ValueError('Expected the original pair memory replay and frozen implementation')
        known = {row['baseline'][turn]['question'].casefold() for row in frozen['cases'] for turn in ('start', 'followup')}
        known.update(row['question'].casefold() for row in reference['cases'])
        scenarios = MEMORY_RESERVE
        if any(question.casefold() in known for scenario in scenarios for question in (scenario[2], scenario[5])):
            raise ValueError('A reserve question overlaps with the development tests')
    if pronoun:
        if memory_reserve is None:
            raise ValueError('The pronoun replay requires the previous memory reserve')
        scenarios = (*scenarios, *PRONOUN_CONTROLS)
    rows = []
    for label, contract, first, first_items, first_words, second, items, words, review in scenarios:
        parts = case_parts(sources, contract)
        row = {'id': label, 'contract': contract, 'required_items': list(items), 'review': review}
        arms = [('baseline', lambda chat, question: chat.answer(question)), ('comparison', comparison)]
        if memory_from is not None:
            arms.append(('pair_memory', QuantityPairMemory(comparison)))
        if pronoun:
            arms.append(('pronoun_memory', QuantityPairPronounMemory(comparison)))
        for arm, respond in arms:
            chat = runtime.open_chat(evidence_parts=parts)
            start = check(parts, manifest, contract, first, first_items, first_words, 'safe_review', respond(chat, first))
            followup = check(parts, manifest, contract, second, items, words, review, respond(chat, second))
            row[arm] = {'start': start, 'followup': followup}
        rows.append(row)
        print(label, *(row[arm]['followup']['passed'] for arm, _ in arms), flush=True)
    metrics = {arm: {turn: sum(row[arm][turn]['passed'] for row in rows) for turn in ('start', 'followup')}
               for arm, _ in arms}
    report = {'complete': True, 'promoted': False, 'public_sources': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'manifest_sha256': manifest_sha,
              'previous_sha256': file_hash(previous), 'implementation_sha256': implementation_sha,
              'cases': rows, 'metrics': metrics}
    if memory_reserve is not None:
        report['frozen_memory_sha256'] = file_hash(memory_reserve)
        report['memory_implementation_sha256'] = file_hash(memory_implementation)
        if pronoun:
            report['pronoun_implementation_sha256'] = file_hash(Path(__file__).with_name('kuma_quantity_pair_pronoun_experiment.py'))
    elif memory_from is not None:
        for old, new in zip(earlier['cases'], rows, strict=True):
            if any(new[key] != value for key, value in old.items()):
                raise ValueError('A previous conversation changed during the pair memory replay')
        report['memory_from_sha256'] = file_hash(memory_from)
        report['memory_implementation_sha256'] = file_hash(memory_implementation)
    write_report(output, report)
    print(metrics, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'sources', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--memory-from', type=Path)
    parser.add_argument('--memory-reserve', type=Path)
    parser.add_argument('--pronoun', action='store_true')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
