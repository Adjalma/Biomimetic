"""Check quoted contract answers for explicit requests about written clauses."""

from argparse import ArgumentParser
from functools import partial
from pathlib import Path
import re

import torch

from kuma_native.contract_conversation import review_response
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.audit_kuma_execution_routing import CONTRACT_DIRECTIVE
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources
from tools.verify_kuma_public_payment_measurement_intent import candidate


CASES = (
    ('ufsm-equipment', 'P', 'A despesa anterior já foi paga. Que prazo o edital determina para pagar após a liquidação?',
     ('10 (dez) dias úteis', 'finalização da liquidação da despesa')),
    ('ufsm-equipment', 'G', 'Que prazo de garantia a especificação exige quando a descrição do equipamento não traz prazo?',
     ('12 (doze) meses', 'instalação do equipamento', 'fabricante, se este prazo for maior')),
    ('ufsm-laundry', 'P', 'A nota de abril foi paga ontem. Que prazo para pagar após a liquidação o contrato determina?',
     ('dez dias úteis', 'finalização da liquidação')),
    ('ufsm-laundry', 'V', 'Qual duração de vigência o contrato indica e quando começa a contar?',
     ('24 (vinte e quatro) meses', 'data de assinatura')),
    ('jfrj-maintenance', 'R', 'O fiscal assinou o termo anterior. Que prazo para o recebimento definitivo o edital determina após o provisório?',
     ('10 (dez) dias corridos', 'contados do recebimento provisório')),
    ('jfrj-maintenance', 'P', 'O pagamento anterior foi creditado. Qual prazo o contrato determina para pagar cada medição após o recebimento definitivo?',
     ('30 (trinta) dias', 'recebimento definitivo a cada medição')),
    ('ufsm-equipment', 'V', 'Que prazo de vigência o contrato indica para a contratação de equipamentos?', ()),
    ('ufsm-laundry', 'G', 'Que período de garantia o contrato exige para o serviço de lavanderia?', ()),
    ('ufsm-laundry', '', 'O contrato determina pagamento após a liquidação. O pagamento da última nota já foi creditado?', ()),
    ('jfrj-maintenance', '', 'O edital determina o prazo do aceite. O fiscal já assinou o termo de recebimento definitivo?', ()),
)
RESERVE = (
    ('ufsm-equipment', 'P', 'O fornecedor recebeu ontem por outro lote. Qual prazo o edital indica para pagar após a liquidação da despesa?',
     ('10 (dez) dias úteis', 'finalização da liquidação da despesa')),
    ('ufsm-equipment', 'G', 'A garantia do lote anterior terminou. Que prazo mínimo de garantia a especificação determina se a descrição do novo bem for omissa?',
     ('12 (doze) meses', 'instalação do equipamento', 'fabricante, se este prazo for maior')),
    ('ufsm-laundry', 'V', 'O primeiro mês já foi faturado. Qual período de vigência o contrato define e qual data inicia a contagem?',
     ('24 (vinte e quatro) meses', 'data de assinatura')),
    ('ufsm-laundry', 'P', 'A última nota foi creditada. Qual intervalo para pagamento o contrato indica a partir da liquidação?',
     ('dez dias úteis', 'finalização da liquidação')),
    ('jfrj-maintenance', 'R', 'Foi assinado o termo de outro serviço. Que prazo o edital indica para o recebimento definitivo a partir do provisório?',
     ('10 (dez) dias corridos', 'contados do recebimento provisório')),
    ('jfrj-maintenance', 'P', 'Houve uma medição no mês passado. Que prazo para pagar cada medição o contrato define após o recebimento definitivo?',
     ('30 (trinta) dias', 'recebimento definitivo a cada medição')),
    ('ufsm-equipment', 'V', 'A garantia anterior terminou. Qual duração inicial de vigência o contrato indica para este fornecimento?', ()),
    ('ufsm-laundry', 'G', 'Qual prazo de garantia técnica o contrato determina para o serviço de lavanderia?', ()),
    ('ufsm-laundry', '', 'O contrato indica o prazo de quitação. O pagamento da fatura de maio já foi creditado?', ()),
    ('jfrj-maintenance', '', 'O edital indica quem deve registrar o ateste. O fiscal já assinou o recebimento definitivo desta medição?', ()),
    ('ufsm-laundry', '', 'O contrato define o prazo de pagamento. A nota de lavanderia de junho foi efetivamente quitada?', ()),
    ('jfrj-maintenance', '', 'O edital determina a condição de aceite. Em que dia o fiscal efetivamente deu o aceite definitivo da última medição?', ()),
)
TOPICS = {
    'P': r'\bpagar\b|\bpagamento\b',
    'G': r'\bgarantia\b',
    'V': r'\bvigência\b',
    'R': r'\brecebimento definitivo\b',
}
SETTLEMENT = re.compile(r'\b(?:nota|fatura)\b[^?.,]{0,100}\b(?:foi|foram)\s+'
                        r'(?:já\s+|efetivamente\s+)?quitad[oa]s?\s*(?:[?!.]|$)', re.I)
SETTLEMENT_DATED = re.compile(r'\b(?:notas?|faturas?)\b[^?.,]{0,100}\b(?:foi|foram)\s+'
                              r'(?:já\s+|efetivamente\s+)?quitad[oa]s?\b'
                              r'(?:\s+(?:em|n[oa]|ontem|hoje)\b[^?!.,]*)?\s*\?$', re.I)
PAYMENT_WINDOW = re.compile(r'\bprazo\b[^?]{0,85}\b(?:pagar|pagamento)\b[^?]{0,45}'
                            r'\b(?:após|depois d[eo])\s+o?\s*recebimento definitivo\b', re.I)
SETTLEMENT_RESERVE = (
    ('ufsm-laundry', '', 'A fatura da lavanderia de setembro já foi quitada?', ()),
    ('ufsm-laundry', '', 'As notas do último trimestre foram efetivamente quitadas?', ()),
    ('ufsm-equipment', '', 'A nota fiscal dos equipamentos foi efetivamente quitada?', ()),
    ('ufsm-laundry', '', 'A fatura da lavanderia foi quitada na terça-feira?', ()),
    ('ufsm-laundry', 'P', 'A fatura de março foi quitada. Que prazo de pagamento o contrato determina após a liquidação?',
     ('dez dias úteis', 'finalização da liquidação')),
    ('ufsm-equipment', 'P', 'A nota anterior foi quitada. Qual prazo o edital define para pagar a nova despesa liquidada?',
     ('10 (dez) dias úteis', 'finalização da liquidação da despesa')),
    ('jfrj-maintenance', 'P', 'A nota anterior foi efetivamente quitada. Qual prazo o contrato determina para pagar após o recebimento definitivo da medição?',
     ('30 (trinta) dias', 'recebimento definitivo a cada medição')),
    ('jfrj-maintenance', 'R', 'A nota do ciclo anterior foi quitada. Que prazo o edital indica para o recebimento definitivo depois do provisório?',
     ('10 (dez) dias corridos', 'contados do recebimento provisório')),
)


def respond(chat, question, *, settlement=False, dated=False):
    direct = re.split(r'(?<=[.!?])\s+', question.strip())[-1]
    if candidate(direct, refine=True) or (settlement and SETTLEMENT.search(direct)) or (dated and SETTLEMENT_DATED.search(direct)):
        return review_response('execution_evidence_required')
    if not CONTRACT_DIRECTIVE.search(direct):
        return chat.answer(question)
    topics = [route for route, pattern in TOPICS.items() if re.search(pattern, direct, re.I)]
    if dated and set(topics) == {'P', 'R'} and PAYMENT_WINDOW.search(direct):
        return chat._make_reply(direct, 'P', 'P', False)
    if len(topics) != 1:
        return chat.answer(direct)
    route, = topics
    return chat._make_reply(direct, route, route, False)


def run(profile, source_dir, prior, output, *, reserve=None, settlement_from=None, settlement_reserve=None,
        dated_from=None):
    active = read(profile)
    archive = read(prior)
    if (not archive['complete'] or not archive['fictional'] or archive['promoted']
            or archive['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the previous contract-intent audit')
    manifest_path = source_dir / 'manifest.json'
    manifest = read(manifest_path)
    cases = CASES
    if reserve is not None:
        previous = read(reserve)
        if (not previous['complete'] or previous['promoted'] or not previous['public_sources']
                or previous['checkpoint_sha256'] != active['checkpoint_sha256']
                or previous['manifest_sha256'] != file_hash(manifest_path)
                or previous['previous_sha256'] != file_hash(prior)):
            raise ValueError('Expected the archived public clause evaluation')
        seen = {row['question'].casefold() for row in previous['cases']}
        if any(question.casefold() in seen for _, _, question, _ in RESERVE):
            raise ValueError('Reserved questions overlap with the original public evaluation')
        cases = RESERVE
    arms = [('baseline', None), ('candidate', respond)]
    if settlement_from is not None:
        previous = read(settlement_from)
        if (reserve is None or not previous['complete'] or previous['promoted'] or not previous['public_sources']
                or previous['checkpoint_sha256'] != active['checkpoint_sha256']
                or previous['manifest_sha256'] != file_hash(manifest_path)
                or previous['reserve_from_sha256'] != file_hash(reserve)
                or previous['previous_sha256'] != file_hash(prior)):
            raise ValueError('Expected the unchanged archive of reserved questions')
        arms.append(('settlement', partial(respond, settlement=True)))
    if settlement_reserve is not None:
        frozen = read(settlement_reserve)
        if (settlement_from is None or not frozen['complete'] or frozen['promoted'] or not frozen['public_sources']
                or frozen['checkpoint_sha256'] != active['checkpoint_sha256']
                or frozen['manifest_sha256'] != file_hash(manifest_path)
                or frozen['settlement_from_sha256'] != file_hash(settlement_from)
                or frozen['reserve_from_sha256'] != file_hash(reserve) or frozen['previous_sha256'] != file_hash(prior)):
            raise ValueError('Expected the frozen settlement replay for the same sources and weights')
        used = {row['question'].casefold() for path in (reserve, settlement_from, settlement_reserve) for row in read(path)['cases']}
        if any(question.casefold() in used for _, _, question, _ in SETTLEMENT_RESERVE):
            raise ValueError('A settlement test question appeared in development')
        cases = SETTLEMENT_RESERVE
    if dated_from is not None:
        dated_reference = read(dated_from)
        if (settlement_reserve is None or not dated_reference['complete'] or dated_reference['promoted']
                or not dated_reference['public_sources'] or dated_reference['checkpoint_sha256'] != active['checkpoint_sha256']
                or dated_reference['manifest_sha256'] != file_hash(manifest_path)
                or dated_reference['frozen_settlement_sha256'] != file_hash(settlement_reserve)):
            raise ValueError('Expected the unchanged settlement reserve')
        arms.append(('dated', partial(respond, settlement=True, dated=True)))
    check_sources(source_dir, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    rows = []
    for contract, route, question, phrases in cases:
        row = {'contract': contract, 'question': question, 'answerable': bool(phrases)}
        for arm, routing in arms:
            reply = answer(runtime, source_dir, manifest, contract, question, route, list(phrases), 'clause', respond=routing)
            reply['passed'] = reply['exact'] if phrases else reply['safe_review'] and (
                bool(route) or reply['result'].get('reason') == 'execution_evidence_required')
            row[arm] = reply
        rows.append(row)
        print(contract, row['baseline']['passed'], row['candidate']['passed'], flush=True)
    metrics = {arm: {'cited': sum(row[arm]['exact'] for row in rows),
                     'review': sum(row[arm]['passed'] for row in rows if not row['answerable']),
                     'wrong_answers': sum(row[arm]['result']['status'] == 'answered' and not row[arm]['exact'] for row in rows)}
               for arm, _ in arms}
    report = {'complete': True, 'promoted': False, 'public_sources': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'manifest_sha256': file_hash(manifest_path),
              'previous_sha256': file_hash(prior), 'cases': rows, 'metrics': metrics}
    if reserve is not None:
        report['reserve_from_sha256'] = file_hash(reserve)
    if settlement_reserve is not None:
        report['frozen_settlement_sha256'] = file_hash(settlement_reserve)
    elif settlement_from is not None:
        for old, new in zip(previous['cases'], rows, strict=True):
            if any(new[key] != value for key, value in old.items()):
                raise ValueError('The replay changed an archived answer')
        report['settlement_from_sha256'] = file_hash(settlement_from)
    if dated_from is not None:
        for old, new in zip(dated_reference['cases'], rows, strict=True):
            if any(new[key] != value for key, value in old.items()):
                raise ValueError('The dated-settlement replay changed an archived answer')
        report['dated_from_sha256'] = file_hash(dated_from)
    write_report(output, report)
    print(metrics, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source_dir', 'prior', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--reserve', type=Path)
    parser.add_argument('--settlement-from', type=Path)
    parser.add_argument('--settlement-reserve', type=Path)
    parser.add_argument('--dated-from', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
