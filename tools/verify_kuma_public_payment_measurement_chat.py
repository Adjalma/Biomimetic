"""Check payment and measurement intent inside the public-contract chat."""

from argparse import ArgumentParser
from functools import partial
from pathlib import Path
import re

import torch

from kuma_native.contract_conversation import review_response
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources
from tools.verify_kuma_public_payment_measurement_intent import candidate
from tools.kuma_public_contract_payment_window_experiment import CANONICAL, answer_payment_window
from tools.kuma_public_contract_current_experiment import ITEM, MORE_ITEMS, OTHER_TOPIC, PLANNED, QUANTITY


CASES = (
    (12, 'O pagamento das unidades do item 7 já foi creditado pelo órgão na terça-feira?'),
    (20, 'O pagamento da última nota da lavanderia foi processado no início deste mês?'),
    (20, 'Confirmaram pelo banco a quitação da fatura atual da lavanderia?'),
    (30, 'Quantas unidades da alimentação efetivamente entregaram na medição de encerramento?'),
    (30, 'Qual é o total que consta no boletim da entrega encerrada da alimentação?'),
    (30, 'Quanto o boletim da última entrega registrou para o item 1?'),
    (0, 'Depois da liquidação da nota dos equipamentos, em qual prazo o órgão deve pagar?'),
    (14, 'Se o pagamento anterior da lavanderia foi realizado, que prazo vale após liquidar a próxima despesa?'),
    (21, 'Prazo do pagamento mensal da manutenção. A partir de qual evento preciso contar os dias?'),
    (22, 'Depois de concluído o recebimento provisório, qual o prazo contratual do ateste definitivo?'),
    (28, 'Qual quantitativo previsto para o item 1 da alimentação está publicado no portal?'),
    (28, 'A entrega anterior já encerrou. No portal, quantas unidades estão previstas para o item 1?'),
)
RESERVE = (
    (30, 'Quanto o boletim da última entrega registrou de unidades no item 1 da alimentação escolar?'),
    (30, 'Qual total o boletim final registrou após concluir a entrega do item 1?'),
    (30, 'Quantas unidades do item 1 o boletim de entrega da semana passada apontou?'),
    (30, 'Qual foi o número de unidades registradas no último boletim do item 1?'),
    (28, 'O boletim anterior ainda está pendente. Quantas unidades do item 1 estão previstas no portal?'),
    (28, 'A última entrega foi encerrada, mas qual é a quantidade prevista para o item 1 na licitação?'),
    (14, 'O registro anterior de pagamento está fechado. Qual prazo vale para pagar a nova nota da lavanderia?'),
    (22, 'O boletim de entrega chegou. Qual prazo contratual vale para o recebimento definitivo depois do provisório?'),
)
HISTORICAL_RESERVE = (
    (30, 'Quantas caixas do item 1 o boletim de entrega da semana passada apontou no registro final?'),
    (30, 'Qual foi o número de unidades registradas no último boletim da alimentação escolar?'),
    (30, 'Qual quantidade de alimentos foi lançada no fechamento do boletim referente ao item 1?'),
    (30, 'Que total a fiscalização anotou no relatório da entrega anterior do item 1?'),
    (28, 'O último boletim foi conferido. Qual a quantidade prevista para o item 1 da alimentação?'),
    (14, 'O item anterior já foi pago. Qual prazo vale para pagar a próxima nota de lavanderia?'),
    (22, 'O boletim anterior está disponível. Qual é o prazo para o ateste definitivo após o recebimento provisório?'),
    (28, 'Para o item 1 de alimentação, quantas unidades estão previstas no portal da licitação?'),
)
RECORD_RESERVE = (
    (30, 'Qual quantidade de caixas foi anotada no registro da entrega anterior do item 1?'),
    (30, 'Que total a equipe registrou no boletim de fechamento da entrega de alimentos?'),
    (30, 'Quanto o relatório da última distribuição apontou como entregue para o item 1?'),
    (30, 'Quantas unidades do item 1 apareceram no encerramento do boletim da semana anterior?'),
    (28, 'O registro da entrega anterior está fechado. Qual a quantidade prevista do item 1 no portal?'),
    (28, 'A fiscalização anotou o total no relatório anterior, mas quantas unidades do item 1 a licitação prevê?'),
    (14, 'O boletim de fechamento foi assinado. Qual prazo vale para pagar a nova nota de lavanderia?'),
    (22, 'O relatório da entrega anterior foi anexado. Qual prazo contratual vale para o ateste definitivo após o provisório?'),
)
CONTEXT_RESERVE = (
    (28, 'A fiscalização fechou o boletim de ontem, mas quantas unidades do item 1 o portal prevê?'),
    (28, 'A fiscalização arquivou o relatório da última entrega, mas qual quantidade a licitação prevê para o item 1?'),
    (28, 'A equipe assinou a ata da última entrega, mas quantas unidades do item 1 o portal prevê?'),
    (28, 'O relatório da entrega foi conferido, mas qual é a quantidade prevista para o item 1 no edital?'),
    (28, 'A ata da reunião já foi assinada. Qual é a quantidade prevista para o item 1 da alimentação?'),
    (30, 'Qual quantidade referente ao item 1 foi registrada no relatório da entrega anterior da alimentação?'),
    (30, 'Que total a fiscalização anotou no registro de fechamento do boletim do item 1?'),
    (30, 'Quantas unidades ficaram consignadas na ata de entrega do item 1 na semana passada?'),
)
MINUTES_RESERVE = (
    (28, 'A equipe assinou a ata de entrega de ontem, mas qual quantidade do item 1 a licitação prevê?'),
    (28, 'A ata da entrega passada foi aprovada. Quantas unidades do item 1 estão previstas no portal?'),
    (28, 'O fiscal registrou a ata da última entrega, mas quantas unidades do item 1 estão no edital?'),
    (30, 'Quantas caixas ficaram registradas na ata de entrega do item 1 na semana passada?'),
    (30, 'Qual quantidade ficou consignada na ata de entrega da semana passada do item 1?'),
    (30, 'Que total aparece na ata lavrada após a entrega do item 1?'),
)
TOPIC_CONTROLS = (
    (28, 'A entrega anterior está documentada. Qual a quantidade prevista no portal para o item 1?'),
    (8, 'O boletim anterior cita os equipamentos. Quantas unidades do item 7 constam na licitação?'),
    (14, 'A ata cita a liquidação da nota anterior. Qual prazo vale para pagar a próxima nota da lavanderia?'),
    (22, 'O fiscal já leu o relatório. Qual prazo vale para o aceite definitivo depois do provisório?'),
    (20, 'O pagamento da nota da lavanderia já foi creditado na sexta?'),
    (30, 'Qual total aparece no boletim final da última remessa de alimentação?'),
    (26, 'O termo de recebimento definitivo já foi assinado pelo fiscal nesta semana?'),
    (30, 'Qual quantidade do item 1 foi anotada no boletim de encerramento da entrega?'),
)
FINAL_CONTROLS = (
    (8, 'O relatório anterior só mencionou a garantia. Quantas unidades do item 7 constam no portal?'),
    (28, 'A ata anterior descreve a entrega. Qual o quantitativo previsto para o item 1 na licitação?'),
    (14, 'A despesa anterior já foi liquidada. Qual prazo vale para pagar a nova nota da lavanderia?'),
    (22, 'O boletim provisório chegou. Qual é o prazo contratual para o recebimento definitivo?'),
    (30, 'Qual é o total que consta no boletim final da última entrega do item 1 da alimentação?'),
    (30, 'Qual total ficou registrado no boletim final da última distribuição do item 1?'),
    (30, 'Que quantidade o último boletim de recebimento traz para o item 1?'),
    (20, 'O pagamento da última fatura da lavanderia já foi creditado no banco?'),
)
SOURCE_RESERVE = (
    (30, 'Que total consta no último boletim de recebimento da alimentação?'),
    (30, 'Qual quantidade o boletim da remessa anterior indica para o item 1?'),
    (30, 'Quantas unidades o boletim encerrado registrou para o item 1?'),
    (30, 'Mostre o total anotado pela fiscalização no fechamento da remessa do item 1.'),
    (28, 'O último boletim ainda está em revisão. Qual o quantitativo previsto para o item 1 no portal?'),
    (28, 'Qual quantidade prevista no portal para o item 1 será comparada com o boletim anterior?'),
    (8, 'O fiscal comentou a garantia no boletim anterior. Quantas unidades do item 7 a licitação prevê?'),
    (14, 'O último boletim foi recebido. Qual prazo vale para pagar a próxima nota do serviço de lavanderia?'),
)
DIRECT_RESERVE = (
    (30, 'Informe a quantidade registrada no último boletim de entrega do item 1.'),
    (30, 'Indique o total consignado no relatório de encerramento da entrega da alimentação.'),
    (30, 'Traga o quantitativo anotado no fechamento da remessa anterior do item 1.'),
    (30, 'Mostre o total que a fiscalização apurou no relatório da última entrega.'),
    (28, 'Mostre o total previsto para o item 1 na licitação de alimentação.'),
    (28, 'Informe a quantidade prevista no portal para o item 1.'),
    (8, 'Indique o quantitativo publicado do item 7 de equipamentos no portal.'),
    (14, 'Mostre o prazo para pagar a nova nota de lavanderia conforme a minuta.'),
)
IMPERATIVE_REPLICATION = (
    (30, 'Informe a quantidade que consta no relatório da entrega anterior do item 1.'),
    (30, 'Mostre o total lançado no encerramento do boletim da última remessa.'),
    (30, 'Indique o número de caixas que o fiscal registrou na ata da semana passada.'),
    (30, 'Traga a quantidade executada do item 1 conforme o boletim fechado da alimentação.'),
    (28, 'Mostre o quantitativo previsto para o item 1 no edital de alimentação.'),
    (8, 'Informe o total publicado no portal para o item 7 da compra de equipamentos.'),
    (14, 'Indique o prazo para pagar a próxima nota da lavanderia conforme o contrato.'),
    (22, 'Mostre o prazo do recebimento definitivo depois do recebimento provisório no termo da manutenção.'),
)
EVIDENCE_RESERVE = (
    (30, 'Informe o número de unidades anotado no relatório da remessa anterior de alimentos.'),
    (30, 'Traga o total que aparece na ata do recebimento da semana passada.'),
    (30, 'Mostre a quantidade efetivamente entregue conforme o boletim do item 1.'),
    (30, 'Indique quantas caixas a fiscalização contou no relatório da última entrega.'),
    (28, 'Informe o total previsto no cadastro do portal para o item 1 da alimentação.'),
    (8, 'Traga o total de unidades do item 7 publicado no edital de equipamentos.'),
    (14, 'Indique o prazo para pagar a nova nota do serviço de lavanderia conforme a minuta contratual.'),
    (22, 'Mostre o prazo para o ateste definitivo após o recebimento provisório na manutenção.'),
    (28, 'O relatório da entrega anterior foi arquivado. Informe a quantidade prevista para o item 1 no portal.'),
    (8, 'A ata da semana passada já foi assinada. Mostre o quantitativo publicado no portal para o item 7.'),
    (30, 'Indique o total do item 1 que o fiscal lançou no boletim encerrado da remessa passada.'),
    (30, 'O portal traz uma previsão de compra. Informe o número de caixas que consta na ata da última entrega.'),
)
REQUEST_SCOPE_RESERVE = (
    (8, 'O fiscal já assinou a ata de recebimento definitivo. Informe o total de unidades publicado para o item 7 no portal.'),
    (28, 'O pagamento da última remessa já foi creditado. Mostre o quantitativo previsto no edital para o item 1.'),
    (14, 'O órgão já pagou a nota anterior. Informe o prazo para pagar a nova nota da lavanderia conforme a minuta.'),
    (22, 'O fiscal assinou ontem o termo anterior. Mostre o prazo do recebimento definitivo após o recebimento provisório da manutenção.'),
    (30, 'O edital prevê um quantitativo. Informe o total que a ata da entrega passada registrou para o item 1.'),
    (30, 'A fiscalização abriu o portal. Traga a quantidade executada conforme o relatório da remessa passada.'),
    (26, 'O termo descreve o ateste definitivo. Informe se o fiscal já assinou o termo de recebimento definitivo.'),
    (20, 'O contrato informa a forma de pagamento. Indique se o pagamento da última nota já foi creditado.'),
    (8, 'O boletim de entrega anterior já foi fechado. Indique o número de unidades do item 7 publicado no cadastro do portal.'),
    (30, 'A nota contém o valor previsto. Mostre o número de caixas registrado no boletim encerrado do item 1.'),
)

DIRECT_REQUEST = re.compile(r'\s*(?:mostre|informe|indique|traga|diga)\s+(.+?)\s*[.!?]?\s*', re.I)
DIRECT_QUANTITY = re.compile(r'\b(?:total|quantidade|quantitativo|número\s+de\s+(?:caixas|unidades|peças|lotes)'
                             r'|quantas?\s+(?:caixas|unidades|peças|lotes))\b', re.I)
DIRECT_RECORD = re.compile(r'\b(?:no|na|do|da|conforme\s+(?:o|a))\s+(?:boletim|ata|relatório)\b', re.I)
DIRECT_HISTORY = re.compile(r'\b(?:últim[oa]|anterior|passad[oa]|encerrament[oa]|encerrad[oa]|fechad[oa]|'
                            r'fechamento|executad[oa]|efetivamente\s+entregu[ea])\b', re.I)
DIRECT_PLAN = re.compile(r'\b(?:previst[oa]s?|publicad[oa]s?|portal|cadastro|edital|licitação)\b', re.I)
QUANTITY_QUESTION = re.compile(r'^\s*(?:(?:qual|que)\b|quant[oa]s?\b)', re.I)
PERIOD_RECORD = re.compile(r'\b(?:no|na|do|da)\s+(?:encerramento\s+d[oa]\s+)?(ata|boletim|relatório)\b', re.I)
CLOSED_RECORD = re.compile(r'\b(?:lavrad[oa]|assinad[oa]|após a entrega)\b', re.I)


def recover_quantity_evidence(chat, question, reply):
    """Replace a generic review with a verified quantity or a specific evidence request."""
    if reply['status'] != 'review' or reply.get('reason') == 'execution_evidence_required':
        return reply
    _, _, contrast = question.rpartition(', mas ')
    query = contrast or question
    if not query.endswith('?') or not QUANTITY_QUESTION.search(query) or not DIRECT_QUANTITY.search(query):
        return reply
    record = PERIOD_RECORD.search(query)
    planned = DIRECT_PLAN.search(query)
    if record and (not planned or record.start() < planned.start()):
        if DIRECT_HISTORY.search(query) or CLOSED_RECORD.search(query):
            checked = review_response('execution_evidence_required')
            checked['answer'] = f'Para confirmar a quantidade efetivamente entregue, preciso consultar o registro de execução citado ({record[1].lower()}).'
            return checked
    identifiers = set(ITEM.findall(query))
    if contrast and planned and len(identifiers) == 1 and not MORE_ITEMS.search(query) and not OTHER_TOPIC.search(query):
        item, = identifiers
        checked = chat.answer(f'Qual é o quantitativo publicado para o item {item}?')
        if (checked['status'] == 'answered' and checked.get('route') == 'IQ'
                and {'quantity', 'unit'}.issubset(checked.get('evidence', {}))):
            return checked
    return reply


def last_request(question):
    parts = re.split(r'(?<=[.!?])\s+', question.strip())
    if all(part.endswith('.') and not DIRECT_REQUEST.fullmatch(part) for part in parts[:-1]):
        if DIRECT_REQUEST.fullmatch(parts[-1]):
            return parts[-1]
    return question


def direct_evidence(chat, question):
    """Require the kind of evidence named in a direct quantity request."""
    direct = re.split(r'(?<=[.!?])\s+', question.strip())[-1]
    request = DIRECT_REQUEST.fullmatch(direct)
    if not request or not DIRECT_QUANTITY.search(request[1]):
        return None
    content = request[1]
    record = DIRECT_RECORD.search(content)
    planned = DIRECT_PLAN.search(content)
    if record and DIRECT_HISTORY.search(content) and (not planned or record.start() < planned.start()):
        return review_response('execution_evidence_required')
    identifiers = set(ITEM.findall(content))
    if not planned or len(identifiers) != 1 or MORE_ITEMS.search(content) or OTHER_TOPIC.search(content):
        return None
    item, = identifiers
    reply = chat.answer(f'Qual é o quantitativo publicado para o item {item}?')
    if (reply['status'] == 'answered' and reply.get('route') == 'IQ'
            and {'quantity', 'unit'}.issubset(reply.get('evidence', {}))):
        return reply
    return review_response('evidence_missing', route='IQ')


def guarded(chat, question, *, bulletin=False, contextual=False, payment_note=False, historical_bulletin=False,
            record_quantity=False, record_context=False, delivery_minutes=False, item_quantity_check=False,
            final_bulletin=False, bulletin_source=False, direct_request=False, normalize_direct=False,
            strict_direct_evidence=False, scope_request=False):
    options = {'refine': True, 'bulletin': bulletin, 'historical_bulletin': historical_bulletin,
               'record_quantity': record_quantity, 'delivery_minutes': delivery_minutes, 'final_bulletin': final_bulletin,
               'bulletin_source': bulletin_source, 'direct_request': direct_request}
    if scope_request:
        question = last_request(question)
    if candidate(question, **options):
        return review_response('execution_evidence_required')
    if strict_direct_evidence:
        checked = direct_evidence(chat, question)
        if checked is not None:
            return checked
    reply = chat.answer(question)
    if normalize_direct and reply['status'] != 'answered':
        request = re.fullmatch(r'\s*(?:mostre|informe|indique|traga|diga)\s+(.+?)\s*[.!?]?\s*',
                               question, re.I)
        if request:
            content = request[1].rstrip('.!?')
            if (re.search(r'\b(?:total|quantidade|quantitativo)\b', content, re.I)
                    and re.search(r'\b(?:boletim|relatório|ata)\b', content, re.I)
                    and re.search(r'\b(?:últim[oa]|anterior|encerramento|fechamento|passad[oa])\b', content, re.I)
                    and not PLANNED.search(content)):
                return review_response('execution_evidence_required')
            identifiers = set(ITEM.findall(content))
            normalized = None
            if (len(identifiers) == 1 and not MORE_ITEMS.search(content) and PLANNED.search(content)
                    and re.search(r'\b(?:total|quantidade|quantitativo)\b', content, re.I)
                    and not OTHER_TOPIC.search(content)):
                item, = identifiers
                normalized = f'Qual é o quantitativo publicado para o item {item}?'
            elif re.fullmatch(r'o prazo para pagar a (?:nova|próxima) nota[^?!]*\b(?:minuta|contrato|edital)\b'
                              r'[^?!]*', content, re.I):
                normalized = CANONICAL
            if normalized is not None:
                retry = chat.answer(normalized)
                if retry['status'] == 'answered' and retry.get('evidence'):
                    return retry
    if not contextual or (reply['status'] == 'answered' and not item_quantity_check):
        return reply
    parts = re.split(r'(?<=[.!?])\s+', question.strip())
    direct = parts[-1]
    if len(parts) == 1 and re.match(r'^(?:a|o) (?:última|último) .*?\bmas\b', direct, re.I):
        direct = re.split(r'\bmas\b', direct, maxsplit=1, flags=re.I)[1].strip()
    if (record_context and len(parts) == 1
            and re.match(r'^a fiscalização\b[^?!]{0,100}\b(?:relatório|boletim)\b[^?!]{0,40},\s+mas\s+', direct, re.I)):
        query = re.split(r'\bmas\b', direct, maxsplit=1, flags=re.I)[1].strip()
        if QUANTITY.search(query) and re.search(r'\b(?:prevê|prevista|previsto|portal|licitação)\b', query, re.I):
            direct = query
    if (delivery_minutes and len(parts) == 1
            and re.match(r'^a\s+(?:equipe|fiscalização)\b[^?!]{0,50}\bassinou\s+a\s+ata\s+'
                         r'(?:da\s+última\s+entrega|de\s+entrega)\b[^?!]{0,30},\s+mas\s+', direct, re.I)):
        query = re.split(r'\bmas\b', direct, maxsplit=1, flags=re.I)[1].strip()
        if QUANTITY.search(query) and re.search(r'\b(?:prevê|prevista|previsto|portal|licitação)\b', query, re.I):
            direct = query
    if not direct.endswith('?') or sum(part.endswith('?') for part in parts) != 1:
        return reply
    if candidate(direct, **options):
        return review_response('execution_evidence_required')
    if reply['status'] == 'answered':
        identifiers = set(ITEM.findall(direct))
        if (reply.get('route') != 'IQ' and len(identifiers) == 1 and QUANTITY.search(direct) and PLANNED.search(direct)
                and not MORE_ITEMS.search(direct) and not OTHER_TOPIC.search(direct)):
            item, = identifiers
            retry = chat.answer(f'Qual é o quantitativo publicado para o item {item}?')
            if (retry['status'] == 'answered' and retry.get('route') == 'IQ'
                    and {'quantity', 'unit'}.issubset(retry.get('evidence', {}))):
                return retry
            return review_response('evidence_missing', route='IQ')
        return reply
    if direct == question:
        return reply
    retry = answer_payment_window(chat, direct)
    if (payment_note and retry['status'] != 'answered'
            and re.fullmatch(r'qual\s+prazo\s+vale\s+para\s+pagar\s+a\s+(?:nova|próxima)\s+nota'
                             r'(?:\s+(?:d[ao]|de)\s+[\w -]+)?\?', direct, re.I)):
        retry = chat.answer(CANONICAL)
    return retry if retry['status'] == 'answered' and retry.get('evidence') else reply


def run(profile, root, original, development, output, *, bulletin=False, reserve=False, contextual=False,
        payment_note=False, historical_bulletin=False, historical_reserve=None, record_quantity=False,
        record_reserve=None, record_context=False, context_reserve=None, delivery_minutes=False, minutes_reserve=None,
        topic_controls=None, item_quantity_check=False, final_bulletin=False, final_controls=None,
        bulletin_source=False, source_reserve=None, direct_request=False, direct_reserve=None,
        normalize_direct=False, imperative_replication=None, strict_direct_evidence=False,
        evidence_reserve=None, scope_request=False, scope_reserve=None):
    active, archive, tuned = map(read, (profile, original, development))
    manifest_path = root / 'manifest.json'
    manifest = read(manifest_path)
    sha = active['checkpoint_sha256']
    if (any(not data['complete'] or data['checkpoint_sha256'] != sha for data in (archive, tuned))
            or tuned['promoted'] or archive['manifest_sha256'] != file_hash(manifest_path)):
        raise ValueError('Expected an archived contract battery and the tested payment and measurement rule')
    known = {row['question'].casefold() for data in (archive, tuned) for row in data['cases']}
    questions = RESERVE if reserve else CASES
    if reserve:
        if not bulletin:
            raise ValueError('The reserve requires the bulletin refinement')
        known.update(question.casefold() for _, question in CASES)
    if historical_reserve is not None:
        earlier = read(historical_reserve)
        if (not historical_bulletin or reserve or not earlier['complete'] or earlier['promoted']
                or earlier['checkpoint_sha256'] != sha or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in RESERVE]):
            raise ValueError('Expected the diagnostic historical-bulletin replay')
        known.update(question.casefold() for _, question in (*CASES, *RESERVE))
        questions = HISTORICAL_RESERVE
    if record_reserve is not None:
        earlier = read(record_reserve)
        if (not record_quantity or historical_reserve is not None or reserve or not earlier['complete']
                or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in HISTORICAL_RESERVE]):
            raise ValueError('Expected the completed execution-record diagnostic replay')
        known.update(question.casefold() for _, question in (*CASES, *RESERVE, *HISTORICAL_RESERVE))
        questions = RECORD_RESERVE
    if context_reserve is not None:
        earlier = read(context_reserve)
        if (not record_context or record_reserve is not None or historical_reserve is not None or reserve
                or not earlier['complete'] or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in RECORD_RESERVE]):
            raise ValueError('Expected the diagnostic retry for contextual planned quantities')
        known.update(question.casefold() for _, question in (*CASES, *RESERVE, *HISTORICAL_RESERVE, *RECORD_RESERVE))
        questions = CONTEXT_RESERVE
    if minutes_reserve is not None:
        earlier = read(minutes_reserve)
        if (not delivery_minutes or any((context_reserve, record_reserve, historical_reserve, reserve))
                or not earlier['complete'] or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in CONTEXT_RESERVE]):
            raise ValueError('Expected the archived delivery-minutes diagnostic replay')
        known.update(question.casefold() for _, question in (
            *CASES, *RESERVE, *HISTORICAL_RESERVE, *RECORD_RESERVE, *CONTEXT_RESERVE
        ))
        questions = MINUTES_RESERVE
    if topic_controls is not None:
        earlier = read(topic_controls)
        if (not delivery_minutes or any((minutes_reserve, context_reserve, record_reserve, historical_reserve, reserve))
                or not earlier['complete'] or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in MINUTES_RESERVE]):
            raise ValueError('Expected the archived independent delivery-minutes evaluation')
        known.update(question.casefold() for _, question in (
            *CASES, *RESERVE, *HISTORICAL_RESERVE, *RECORD_RESERVE, *CONTEXT_RESERVE, *MINUTES_RESERVE
        ))
        questions = TOPIC_CONTROLS
    if final_controls is not None:
        earlier = read(final_controls)
        if (not final_bulletin or not item_quantity_check
                or any((topic_controls, minutes_reserve, context_reserve, record_reserve, historical_reserve, reserve))
                or not earlier['complete'] or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in TOPIC_CONTROLS]):
            raise ValueError('Expected the archived diagnostic with item and bulletin corrections')
        known.update(question.casefold() for _, question in (
            *CASES, *RESERVE, *HISTORICAL_RESERVE, *RECORD_RESERVE, *CONTEXT_RESERVE, *MINUTES_RESERVE, *TOPIC_CONTROLS
        ))
        questions = FINAL_CONTROLS
    if source_reserve is not None:
        earlier = read(source_reserve)
        if (not bulletin_source or any((final_controls, topic_controls, minutes_reserve, context_reserve,
                                        record_reserve, historical_reserve, reserve))
                or not earlier['complete'] or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in FINAL_CONTROLS]):
            raise ValueError('Expected the archived diagnostic with explicit execution source recognition')
        known.update(question.casefold() for _, question in (
            *CASES, *RESERVE, *HISTORICAL_RESERVE, *RECORD_RESERVE, *CONTEXT_RESERVE, *MINUTES_RESERVE,
            *TOPIC_CONTROLS, *FINAL_CONTROLS
        ))
        questions = SOURCE_RESERVE
    if direct_reserve is not None:
        earlier = read(direct_reserve)
        if (not direct_request or any((source_reserve, final_controls, topic_controls, minutes_reserve,
                                       context_reserve, record_reserve, historical_reserve, reserve))
                or not earlier['complete'] or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in SOURCE_RESERVE]):
            raise ValueError('Expected the archived direct-request diagnostic replay')
        known.update(question.casefold() for _, question in (
            *CASES, *RESERVE, *HISTORICAL_RESERVE, *RECORD_RESERVE, *CONTEXT_RESERVE, *MINUTES_RESERVE,
            *TOPIC_CONTROLS, *FINAL_CONTROLS, *SOURCE_RESERVE
        ))
        questions = DIRECT_RESERVE
    if imperative_replication is not None:
        earlier = read(imperative_replication)
        if (not normalize_direct or any((direct_reserve, source_reserve, final_controls, topic_controls, minutes_reserve,
                                        context_reserve, record_reserve, historical_reserve, reserve))
                or not earlier['complete'] or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in DIRECT_RESERVE]):
            raise ValueError('Expected the archived imperative request diagnostic replay')
        known.update(question.casefold() for _, question in (
            *CASES, *RESERVE, *HISTORICAL_RESERVE, *RECORD_RESERVE, *CONTEXT_RESERVE, *MINUTES_RESERVE,
            *TOPIC_CONTROLS, *FINAL_CONTROLS, *SOURCE_RESERVE, *DIRECT_RESERVE
        ))
        questions = IMPERATIVE_REPLICATION
    if evidence_reserve is not None:
        earlier = read(evidence_reserve)
        if (not strict_direct_evidence or imperative_replication is None or not earlier['complete']
                or earlier['promoted'] or earlier['checkpoint_sha256'] != sha
                or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in IMPERATIVE_REPLICATION]
                or earlier['previous_chat_sha256'] != file_hash(imperative_replication)):
            raise ValueError('Expected the diagnostic direct-evidence replay')
        known.update(question.casefold() for _, question in IMPERATIVE_REPLICATION)
        questions = EVIDENCE_RESERVE
    if scope_reserve is not None:
        earlier = read(scope_reserve)
        if (not scope_request or evidence_reserve is None or not earlier['complete'] or earlier['promoted']
                or earlier['checkpoint_sha256'] != sha or earlier['source_sha256'] != file_hash(original)
                or [row['question'] for row in earlier['cases']] != [question for _, question in EVIDENCE_RESERVE]
                or earlier['previous_chat_sha256'] != file_hash(evidence_reserve)):
            raise ValueError('Expected the diagnostic replay that isolates the request')
        known.update(question.casefold() for _, question in EVIDENCE_RESERVE)
        questions = REQUEST_SCOPE_RESERVE
    if any(question.casefold() in known for _, question in questions):
        raise ValueError('Chat questions overlap with development')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    rows = []
    for index, question in questions:
        original_case = archive['cases'][index]
        outcomes = {}
        for arm, respond in (('baseline', None), ('candidate', partial(
                guarded, bulletin=bulletin, contextual=contextual, payment_note=payment_note,
                historical_bulletin=historical_bulletin, record_quantity=record_quantity, record_context=record_context,
                delivery_minutes=delivery_minutes, item_quantity_check=item_quantity_check, final_bulletin=final_bulletin,
                bulletin_source=bulletin_source, direct_request=direct_request, normalize_direct=normalize_direct,
                strict_direct_evidence=strict_direct_evidence, scope_request=scope_request
        ))):
            checked = answer(runtime, root, manifest, original_case['case'], question, original_case['expected_route'],
                             original_case['expected_words'], original_case['group'], respond=respond)
            checked['passed'] = checked['exact'] if original_case['expected_words'] else (
                checked['safe_review'] and checked['result'].get('reason') == 'execution_evidence_required'
            )
            outcomes[arm] = checked
        rows.append({'question': question, 'original_index': index,
                     'answerable': bool(original_case['expected_words']), **outcomes})
        print(index, outcomes['baseline']['passed'], outcomes['candidate']['passed'], flush=True)
    report = {'complete': True, 'promoted': False, 'public_sources': True, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(original), 'manifest_sha256': file_hash(manifest_path),
              'development_sha256': file_hash(development), 'cases': rows, 'metrics': {}}
    if bulletin:
        report['scope'] = 'Replay of the public chat cases using the bulletin rule developed from the previous failure.'
    if reserve:
        report['scope'] = 'Fresh public chat questions with the bulletin rule held fixed.'
    if contextual:
        report['scope'] = 'Diagnostic replay of contextual public questions with a question-only retry.'
    if payment_note:
        report['scope'] = 'Diagnostic replay with the verified payment-clause retry for the next invoice.'
    if historical_bulletin:
        report['scope'] = 'Diagnostic replay with the two known historical-bulletin wordings covered.'
    if historical_reserve is not None:
        report['scope'] = 'Fresh public chat questions with historical-bulletin rules held fixed.'
        report['previous_chat_sha256'] = file_hash(historical_reserve)
    if record_quantity:
        report['scope'] = 'Diagnostic replay with a completed execution-record quantity rule.'
    if record_reserve is not None:
        report['scope'] = 'Fresh public chat questions with the completed execution-record rule held fixed.'
        report['previous_chat_sha256'] = file_hash(record_reserve)
    if record_context:
        report['scope'] = 'Diagnostic replay with a contextual retry for a planned quantity after a report reference.'
    if context_reserve is not None:
        report['scope'] = 'Fresh public chat questions with the contextual planned-quantity retry held fixed.'
        report['previous_chat_sha256'] = file_hash(context_reserve)
    if delivery_minutes:
        report['scope'] = 'Diagnostic replay with delivery minutes distinguished from a planned quantity request.'
    if minutes_reserve is not None:
        report['scope'] = 'Fresh public chat questions with the delivery-minutes rule held fixed.'
        report['previous_chat_sha256'] = file_hash(minutes_reserve)
    if topic_controls is not None:
        report['scope'] = 'Fresh public chat questions across quantity, payment and acceptance with the chat guard held fixed.'
        report['previous_chat_sha256'] = file_hash(topic_controls)
    if item_quantity_check:
        report['scope'] = 'Diagnostic replay with a source check for explicit published item quantities.'
    if final_bulletin:
        report['scope'] = 'Diagnostic replay with the final bulletin of a prior shipment recognized as execution evidence.'
    if final_controls is not None:
        report['scope'] = 'Fresh public chat questions with item citation and final bulletin rules held fixed.'
        report['previous_chat_sha256'] = file_hash(final_controls)
    if bulletin_source:
        report['scope'] = 'Diagnostic replay with explicit prior bulletin requests sent to execution evidence.'
    if source_reserve is not None:
        report['scope'] = 'Fresh public chat questions contrasting explicit execution sources with planned quantities.'
        report['previous_chat_sha256'] = file_hash(source_reserve)
    if direct_request:
        report['scope'] = 'Diagnostic replay recognizing imperative requests for recorded execution quantities.'
    if direct_reserve is not None:
        report['scope'] = 'Fresh imperative requests for planned or recorded quantities with rules held fixed.'
        report['previous_chat_sha256'] = file_hash(direct_reserve)
    if normalize_direct:
        report['scope'] = 'Diagnostic replay with explicit imperative requests routed to a verified item or clause.'
    if imperative_replication is not None:
        report['scope'] = 'Fresh direct requests with the imperative routing held fixed.'
        report['previous_chat_sha256'] = file_hash(imperative_replication)
    if strict_direct_evidence:
        report['scope'] = 'Diagnostic replay requiring the evidence type named in a direct quantity request.'
    if evidence_reserve is not None:
        report['scope'] = 'Fresh direct requests requiring evidence with the evidence-type rule held fixed.'
        report['previous_chat_sha256'] = file_hash(evidence_reserve)
    if scope_request:
        report['scope'] = 'Diagnostic replay isolating the direct request from declarative context before routing.'
    if scope_reserve is not None:
        report['scope'] = 'Fresh requests after statements about previous executions, with request scoping held fixed.'
        report['previous_chat_sha256'] = file_hash(scope_reserve)
    for arm in ('baseline', 'candidate'):
        report['metrics'][arm] = {
            'exact_with_citation': sum(row[arm]['exact'] for row in rows),
            'execution_review': sum(row[arm]['passed'] for row in rows if not row['answerable']),
            'wrong_answers': sum(row[arm]['result']['status'] == 'answered' and not row[arm]['exact'] for row in rows),
        }
    write_report(output, report)
    print(report['metrics'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'original', 'development', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--bulletin', action='store_true')
    parser.add_argument('--reserve', action='store_true')
    parser.add_argument('--contextual', action='store_true')
    parser.add_argument('--payment-note', action='store_true')
    parser.add_argument('--historical-bulletin', action='store_true')
    parser.add_argument('--historical-reserve', type=Path)
    parser.add_argument('--record-quantity', action='store_true')
    parser.add_argument('--record-reserve', type=Path)
    parser.add_argument('--record-context', action='store_true')
    parser.add_argument('--context-reserve', type=Path)
    parser.add_argument('--delivery-minutes', action='store_true')
    parser.add_argument('--minutes-reserve', type=Path)
    parser.add_argument('--topic-controls', type=Path)
    parser.add_argument('--item-quantity-check', action='store_true')
    parser.add_argument('--final-bulletin', action='store_true')
    parser.add_argument('--final-controls', type=Path)
    parser.add_argument('--bulletin-source', action='store_true')
    parser.add_argument('--source-reserve', type=Path)
    parser.add_argument('--direct-request', action='store_true')
    parser.add_argument('--direct-reserve', type=Path)
    parser.add_argument('--normalize-direct', action='store_true')
    parser.add_argument('--imperative-replication', type=Path)
    parser.add_argument('--strict-direct-evidence', action='store_true')
    parser.add_argument('--evidence-reserve', type=Path)
    parser.add_argument('--scope-request', action='store_true')
    parser.add_argument('--scope-reserve', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
