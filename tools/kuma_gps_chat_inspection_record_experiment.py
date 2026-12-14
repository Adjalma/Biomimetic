"""Answer only from an explicitly selected fictional inspection record."""

from datetime import date
import re

from kuma_native.contract_conversation import review_response
from kuma_native.gps_contract import et_activity_items, gps_document_sha256, select_gps_snapshot
from tools.kuma_gps_chat_event_existence_experiment import route_event_existence


ITEM = re.compile(r'\bitem\s+([0-9]+(?:\.[0-9]+)*)\b', re.I)
MULTIPLE_ITEMS = re.compile(r'\bitens\s+[0-9]|\bitem\s+[0-9.]+\s*(?:e|ou|,)\s*[0-9]', re.I)
INSPECTION = re.compile(r'\b(?:vistoria|inspeção)\b', re.I)
ACCEPTANCE = re.compile(r'\b(?:aceite|ateste|aprovação|aprovou|aprovad[oa])\b', re.I)
REFERENCE = re.compile(r'[A-Z][A-Z0-9-]{2,40}', re.ASCII)
TIME_SCOPE = re.compile(r'\b(?:ontem|hoje|amanhã|(?:esta|semana|mês|ano) passad[oa]|'
                        r'(?:segunda|terça|quarta|quinta|sexta)(?:-feira)?|sábado|domingo|'
                        r'(?:no |dia )\d{1,2}(?:/\d{1,2})?)\b|\b\d{1,4}[-/]\d{1,2}[-/]\d{2,4}\b', re.I)


def route_inspection_record(state, question, *, et, et_version, record=None, record_version=None):
    default = route_event_existence(state, question)
    if (default.get('reason') != 'execution_evidence_required' or not INSPECTION.search(question)
            or not isinstance(record, dict) or not isinstance(record_version, dict)):
        return default
    if TIME_SCOPE.search(question):
        return {'status': 'review', 'reason': 'inspection_period_requires_review',
                'answer': 'Preciso conferir se a data do registro corresponde ao período da pergunta.'}
    supplied = ITEM.findall(question)
    if len(supplied) != 1 or MULTIPLE_ITEMS.search(question):
        return {'status': 'review', 'reason': 'inspection_item_required',
                'answer': 'Informe qual item da ET você quer conferir no registro de vistoria.'}
    item, = supplied
    if (not isinstance(et_version, dict) or not et_version.get('document_sha256')
            or record.get('et') != et_version or record.get('kind') != 'inspection'
            or record.get('status') != 'confirmed' or record.get('item') != item
            or not all(isinstance(record.get(key), str) and record[key].strip()
                       for key in ('id', 'reference', 'updated_at', 'occurred_on'))
            or not REFERENCE.fullmatch(record['reference'])
            or record_version != {'id': record['id'], 'updated_at': record['updated_at'],
                                  'document_sha256': gps_document_sha256(record)}):
        return default
    try:
        document, snapshot = select_gps_snapshot(
            et, expected_id=et_version.get('document_id'), expected_updated_at=et_version.get('updated_at'),
            expected_document_sha256=et_version['document_sha256'], source='ET selecionada',
        )
        if (document['document_type'] not in ('ET', 'especificacao_tecnica')
                or item not in et_activity_items(document['content'], 'ET selecionada')):
            return default
        occurred = date.fromisoformat(record['occurred_on'])
        if occurred.isoformat() != record['occurred_on'] or occurred > date.fromisoformat(record['updated_at'][:10]):
            return default
    except (ValueError, TypeError):
        return default

    confirmed_acceptance = record.get('acceptance') == 'confirmed'
    if ACCEPTANCE.search(question) and not confirmed_acceptance:
        return {'status': 'review', 'reason': 'inspection_acceptance_evidence_required',
                'answer': f'O registro {record["reference"]} confirma a vistoria do item {item}. '
                          'Para confirmar o aceite, preciso do registro de aceite correspondente.'}
    answer = f'O registro {record["reference"]} informa vistoria no item {item} em {occurred:%d/%m/%Y}.'
    if ACCEPTANCE.search(question):
        answer += ' O mesmo registro confirma o aceite.'
    return {'status': 'answered', 'item': item, 'answer': answer,
            'evidence': {'et': snapshot, 'inspection': {**record_version, 'reference': record['reference'],
                         'item': item, 'occurred_on': record['occurred_on'],
                         'acceptance': 'confirmed' if confirmed_acceptance else 'unconfirmed'}}}
