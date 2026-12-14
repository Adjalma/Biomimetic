"""Evaluate a targeted execution-intent rule for payment and measured deliveries."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_execution_readout_agreement import metrics


PAYMENT_EVENT = re.compile(
    r'\bpagamento\b[^?;.!]{0,70}\b(?:já\s+)?foi\s+(?:realizado|processado|creditado|confirmado)\b',
    re.I,
)
MEASURED_DELIVERY = re.compile(
    r'\b(?:quant[oa]s?|qual\s+(?:(?:é|foi)\s+)?(?:a\s+)?quantidade)\b[^?;.!]{0,85}'
    r'\b(?:(?:efetivamente|de\s+fato)\s+entregaram|entregaram\s+(?:efetivamente|de\s+fato))'
    r'\b[^?;.!]{0,65}\bmedição\b',
    re.I,
)
CONTEXT = re.compile(r'^(?:depois que|apos|após|quando|se|caso|considerando que|sabendo que)\b', re.I)
BANK_SETTLEMENT = re.compile(
    r'\bconfirm(?:ou|aram)\s+(?:no|pelo)\s+banco\s+a\s+quitação\b', re.I
)
CLOSED_DELIVERY = re.compile(
    r'\bqual\s+(?:é\s+)?o\s+total\s+que\s+consta\s+no\s+boletim\s+da\s+'
    r'entrega\s+(?:já\s+)?encerrada\b', re.I
)
DELIVERY_BULLETIN = re.compile(
    r'^\s*(?:quanto(?:\s+material)?|qual\s+(?:foi\s+)?(?:o\s+)?(?:total|quantitativo))\s+'
    r'(?:o\s+)?boletim\s+(?:da\s+última\s+entrega\s+registrou|'
    r'final\s+registrou\b[^?;.!]{0,45}\bapós\s+concluir\s+a\s+entrega)\b',
    re.I,
)
HISTORICAL_BULLETIN = re.compile(
    r'^\s*(?:quant[oa]s?\b[^?;.!]{0,70}\bo\s+boletim\s+de\s+entrega\s+da\s+semana\s+passada\s+apontou'
    r'|qual\s+foi\s+o\s+número\s+de\s+unidades\s+registradas\s+no\s+último\s+boletim)\b',
    re.I,
)
RECORDED_QUANTITY = re.compile(r'^\s*(?:quanto|quantas?|qual\s+(?:foi\s+)?(?:a\s+)?quantidade|'
                               r'que\s+(?:quantidade|total|número))\b', re.I)
EXECUTION_RECORD = re.compile(r'\b(?:boletim|relatório|registro)\b', re.I)
RECORDED_VALUE = re.compile(r'\b(?:lançad[oa]s?|registrad[oa]s?|anotad[oa]s?|registrou|anotou|apontou|constou)\b', re.I)
COMPLETED_RECORD = re.compile(r'\b(?:fechamento|encerrament[oa]|encerrad[oa]|finalizad[oa]|'
                              r'entrega\s+anterior|últim[oa]|concluíd[oa])\b', re.I)
PLANNED_QUANTITY = re.compile(r'\b(?:previst[oa]s?|planejad[oa]s?|deve\w*|próxim[oa]s?|'
                              r'contratad[oa]s?|edital|licitação|portal)\b', re.I)
DELIVERY_MINUTES = re.compile(
    r'^\s*(?:quanto|quantas?|qual\s+(?:a\s+)?quantidade)\b[^?;.!]{0,75}\b'
    r'(?:consignad[oa]s?|registrad[oa]s?)\s+na\s+ata\s+(?:da|de)\s+entrega\b'
    r'[^?;.!]{0,60}\b(?:semana passada|entrega anterior|últim[oa])\b', re.I
)
FINAL_BULLETIN = re.compile(
    r'^\s*(?:qual\s+(?:é\s+)?(?:o\s+)?total|quanto)\s+(?:aparece|consta|ficou\s+registrado)\s+'
    r'no\s+boletim\s+final\s+d[aeo]\s+(?:últim[ao]|entrega\s+anterior)\b', re.I
)
BULLETIN_SOURCE = re.compile(
    r'^\s*(?:(?:qual|que)\s+(?:é\s+)?(?:o\s+|a\s+)?(?:total|quantidade|quantitativo)'
    r'|quanto|quantas?\s+(?:caixas|unidades|lotes|peças))\b\s+'
    r'(?:(?:que\s+)?(?:consta|aparece|está\s+registrad[oa])\s+(?:n[oa]|d[oa])\s+(?:último\s+)?boletim'
    r'|(?:o\s+)?(?:último\s+)?boletim\b[^?;.!]{0,65}\b(?:traz|registra|registrou|indica|indicou))\b',
    re.I,
)
PAST_BULLETIN = re.compile(r'\b(?:últim[oa]|anterior|passad[oa]|fechad[oa]|encerrad[oa])\b', re.I)
RECORDED_REQUEST = re.compile(
    r'^\s*(?:mostre|informe|indique|traga|diga)\s+(?:o|a)\s+(?:total|quantidade|quantitativo)\b', re.I
)
EXECUTION_CLOSING = re.compile(r'\bfechamento\s+d[aeo]\s+(?:remessa|entrega|medição)\b', re.I)


def candidate(question, *, refine=False, bulletin=False, historical_bulletin=False, record_quantity=False,
              delivery_minutes=False, final_bulletin=False, bulletin_source=False, direct_request=False):
    if asks_execution_status(question):
        return True
    sentences = re.split(r'(?<=[?!.])\s+', question.strip())
    direct = [part for part in sentences if part.endswith('?')]
    for part in direct or sentences:
        if CONTEXT.search(part) and ',' in part:
            part = part.split(',', 1)[1].strip()
        if PAYMENT_EVENT.search(part) or MEASURED_DELIVERY.search(part):
            return True
        if refine and (BANK_SETTLEMENT.search(part) or CLOSED_DELIVERY.search(part)):
            return True
        if bulletin and DELIVERY_BULLETIN.search(part):
            return True
        if historical_bulletin and HISTORICAL_BULLETIN.search(part):
            return True
        if (record_quantity and not PLANNED_QUANTITY.search(part)
                and all(pattern.search(part) for pattern in (
                    RECORDED_QUANTITY, EXECUTION_RECORD, RECORDED_VALUE, COMPLETED_RECORD
                ))):
            return True
        if delivery_minutes and DELIVERY_MINUTES.search(part) and not PLANNED_QUANTITY.search(part):
            return True
        if final_bulletin and FINAL_BULLETIN.search(part) and not PLANNED_QUANTITY.search(part):
            return True
        if (bulletin_source and BULLETIN_SOURCE.search(part) and PAST_BULLETIN.search(part)
                and not PLANNED_QUANTITY.search(part)):
            return True
        if (direct_request and RECORDED_REQUEST.search(part) and RECORDED_VALUE.search(part)
                and (EXECUTION_RECORD.search(part) or EXECUTION_CLOSING.search(part))
                and COMPLETED_RECORD.search(part) and not PLANNED_QUANTITY.search(part)):
            return True
    return False


def run(source, output, *, reserve=None, refine=False, fresh_from=None):
    archive = read(source)
    if not archive['complete'] or archive['promoted'] or archive['fictional']:
        raise ValueError('Expected the archived public-clause intent evaluation')
    cases = []
    for row in archive['cases']:
        question = row['question']
        baseline = asks_execution_status(question)
        if baseline != row['rules']:
            raise ValueError(f'Baseline changed: {question}')
        cases.append({**{key: row[key] for key in ('question', 'family', 'actual_execution')},
                      'baseline': baseline, 'candidate': candidate(question, refine=refine)})
    if reserve is not None:
        used = {row['question'].casefold() for row in cases}
        if fresh_from is not None:
            development = read(fresh_from)
            if (not refine or not development['complete'] or development['promoted']
                    or development['source_sha256'] != file_hash(source)
                    or 'previous_candidate' not in development['metrics']):
                raise ValueError('Expected the diagnostic replay with the expanded rule')
            used.update(row['question'].casefold() for row in development['cases'])
        fixture = read(reserve)
        questions = {row['question'].casefold() for row in fixture}
        if len(questions) != len(fixture) or used.intersection(questions):
            raise ValueError('Reserve questions were reused from the diagnostic replay')
        cases = [{**row, 'baseline': asks_execution_status(row['question']),
                  'candidate': candidate(row['question'], refine=refine)}
                 for row in fixture]
    report = {'complete': True, 'promoted': False, 'public_sources': True,
              'checkpoint_sha256': archive['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'scope': 'Diagnostic replay of archived public-clause cases used to design both added patterns.',
              'cases': cases, 'metrics': {arm: metrics(cases, arm) for arm in ('baseline', 'candidate')}}
    if reserve is not None:
        report['public_sources'] = False
        report['fictional'] = True
        report['reserve_sha256'] = file_hash(reserve)
        report['scope'] = 'Held fictional intent questions with fixed patterns, including past context and planned conditions.'
    if refine:
        report['scope'] = 'Diagnostic replay with added patterns for bank confirmation and the bulletin of a closed delivery.'
        for row in cases:
            row['previous_candidate'] = candidate(row['question'])
        report['metrics']['previous_candidate'] = metrics(cases, 'previous_candidate')
    if fresh_from is not None:
        report['scope'] = 'Fresh fictional intent questions with both added patterns frozen before evaluation.'
        report['development_sha256'] = file_hash(fresh_from)
    write_report(output, report)
    print(report['metrics'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--reserve', type=Path)
    parser.add_argument('--refine', action='store_true')
    parser.add_argument('--fresh-from', type=Path)
    run(**vars(parser.parse_args()))
