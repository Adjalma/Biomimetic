"""Experimental conversational QA from a complete ET/PPU text source."""
from dataclasses import asdict
import re

import torch
from torch.nn import functional as F

from .contract_clauses import (CLAUSE_FIELDS, CLAUSE_MIN_CONFIDENCE, CLAUSE_ROUTES, asks_execution_status,
                               focus_clause, render_clause_reply, verified_clause_excerpt)
from .contract_intent import (explicit_clause_or_scope_guard, item_group_reference, refers_to_previous_item, requests_item_acceptance,
                              requests_item_measurement, requests_item_quantities)
from .document_evidence import DocumentReview, extract_document
from .evidence_learning import features
from .grounded_reply import render_reply, reply_prompt


SELECTOR_LOGIT_SCALE = 3
ROUTES = ('LD', 'IA', 'IQ', 'SD', '')
_DRAFT_INSTRUCTIONS = {
    'LD': 'Qual é o local de execução e qual é o prazo?',
    'IA': 'Qual documento eu entrego para o aceite?',
    'IQ': 'Qual a quantidade com a unidade?',
    'SD': 'Qual é a exclusão e qual é o prazo de execução?',
    'P': 'Qual é o prazo para a administração pagar?',
    'V': 'Por quantos meses o contrato valerá?',
    'G': 'Qual o prazo da garantia do equipamento?',
    'R': 'Como ocorre o recebimento definitivo?',
    'T': 'Como ocorre o recebimento provisório?',
    'TR': 'Qual a diferença entre o recebimento provisório e o definitivo?',
}
_GPS_SCOPE_REPLIES = {
    'L': 'O local de execução é {value}.',
    'D': 'A ET informa o prazo de execução como “{value}”.',
}
_ITEM_ID = r'[0-9][0-9a-z]*(?:\.[0-9][0-9a-z]*)*'
_ITEM = re.compile(
    rf'\bit(?:em|ens)\s+(?:(?:n[.°º]|n[úu]mero|#)\.?\s*)?'
    rf'(?P<ids>{_ITEM_ID}(?:\s*(?:[,/–—-]|\b(?:e|a|até)\b)\s*(?:(?:o|do)\s+)?{_ITEM_ID})*)\b',
    re.I,
)
_IDENTIFIER = re.compile(_ITEM_ID, re.I)


_REVIEW_TEXT = {
    'uncertain_question': 'Ainda não consegui identificar o que você quer confirmar nesse contrato. Pode reformular a pergunta?',
    'which_item': 'De qual item do contrato você está falando?',
    'which_items': 'Quais são os itens do contrato que devo consultar?',
    'ambiguous_item': 'Você citou mais de um item. Qual deles devo consultar?',
    'item_not_found': 'Não encontrei esse número de item no contrato.',
    'evidence_missing': 'Não encontrei evidência suficiente neste conjunto de documentos para confirmar a resposta.',
    'unsupported_generation': 'Encontrei dados no contrato, mas não consegui formular uma resposta que eu pudesse verificar.',
    'unsupported_question_length': 'Pode enviar uma pergunta mais curta sobre o contrato?',
    'execution_evidence_required': 'Para confirmar que isso já aconteceu, preciso do registro de execução correspondente.',
    'gps_invalid_document': 'Preciso de uma versão válida do documento selecionado no GPS.',
    'gps_invalid_request': 'Informe o documento, a revisão selecionada e a pergunta.',
    'gps_item_guidance_requires_review': 'Preciso confirmar as evidências da ET e da PPU antes de orientar este item.',
    'gps_snapshot_mismatch': 'O documento do GPS diverge da versão selecionada. Confirme a revisão antes de consultar.',
    'gps_ppu_source_et_mismatch': 'A referência de origem da PPU diverge da revisão da ET selecionada. '
                                  'Confira o vínculo antes de comparar os quantitativos.',
    'gps_document_unapproved': 'A versão selecionada precisa ter aprovação registrada para confirmar a resposta.',
    'gps_commercial_evidence_required': 'Para confirmar preços ou valores, preciso da fonte comercial do item.',
    'gps_duplicate_item': 'A versão selecionada contém um item repetido. Confirme qual registro tem validade.',
    'gps_conflicting_section': 'Há duas versões da mesma seção no documento. Confirme qual tem validade.',
    'gps_et_definition_ambiguous': 'Há mais de uma definição para esse termo na ET. Indique qual subseção devo consultar.',
    'gps_et_reference_revision_ambiguous': 'A ET cita mais de uma revisão para esse código. Indique a subseção que devo consultar.',
    'gps_conflicting_fields': 'A versão selecionada apresenta registros incompatíveis para o mesmo campo.',
    'outside_contract_scope': 'Essa pergunta pede outra fonte além do contrato aberto. Indique o documento a consultar.',
    'ambiguous_question_scope': 'Você pediu duas condições contratuais. Indique qual deseja consultar primeiro.',
}


def review_response(reason, *, route=None):
    text = _REVIEW_TEXT.get(reason, 'Preciso de revisão para confirmar os dados deste contrato.')
    result = {'status': 'review', 'reason': reason, 'answer': text}
    if route is not None:
        result['route'] = route
    return result


def verified_scope_reply(role, value):
    return _GPS_SCOPE_REPLIES[role].format(value=value)


def question_vector(model, question):
    """Encode a conversational question using the frozen Kuma Transformer."""
    normalized = _ITEM.sub('item', question.strip().casefold())
    hidden = features(model, normalized)
    return F.normalize(torch.cat((hidden.mean(0), hidden[-1])), dim=0)


class ContractConversation:
    """Local per-document turn state. Document evidence is extracted before generation."""

    def __init__(self, source, encoder, selector, generator, *, min_confidence=0.40, featurizer=None, retry_generation=False, evidence_parts=None, location_generator=None, clause_selector=None, clause_generator=None,
                 clause_min_confidence=CLAUSE_MIN_CONFIDENCE, clause_correction=None, intent_resolver=None):
        self.source = source
        self.parts = evidence_parts
        self.document_review = None
        if evidence_parts is None:
            try:
                self.parts = extract_document(source)
            except DocumentReview as error:
                self.document_review = str(error)
        self.encoder, self.selector, self.generator = encoder, selector, generator
        self.min_confidence = min_confidence
        self.featurizer = featurizer or question_vector
        self.retry_generation = retry_generation
        self.location_generator = location_generator
        self.clause_selector = clause_selector
        self.clause_generator = clause_generator
        self.clause_min_confidence = clause_min_confidence
        self.clause_correction = clause_correction
        self.intent_resolver = intent_resolver
        self.last_item = None
        self.last_items = ()

    def _clause_route(self, selector, vector, question):
        confidence, index = (selector(vector) * SELECTOR_LOGIT_SCALE).softmax(-1).max(0)
        if confidence >= self.clause_min_confidence:
            return focus_clause(question, CLAUSE_ROUTES[int(index)]) or None
        return None

    def _classify(self, question):
        vector = self.featurizer(self.encoder, question)
        confidence, index = (self.selector(vector) * SELECTOR_LOGIT_SCALE).softmax(-1).max(0)
        route = ROUTES[int(index)]
        clause_route = self._clause_route(self.clause_selector, vector, question) if self.clause_selector is not None else None
        identified_item = route in ('IQ', 'IA') and self.last_item is not None and confidence >= self.min_confidence
        if clause_route is None and self.clause_correction is not None and not identified_item:
            selected = self._clause_route(self.clause_correction, vector, question)
            if selected is not None and all(CLAUSE_FIELDS[key] in self.parts[0] for key in selected):
                return selected, selected, True, True
        if clause_route:
            return clause_route, clause_route, False, True
        return route, None, False, confidence >= self.min_confidence

    def _resolve(self, route, item=None):
        header, items, _ = self.parts
        header_keys = {'L': 'location', 'D': 'deadline', 'S': 'limits', **CLAUSE_FIELDS}
        required = {key: header_keys[key] for key in route if key in header_keys}
        if any(field not in header for field in required.values()):
            raise DocumentReview('evidence_missing')
        evidence = {key: header[field] for key, field in required.items()}
        values = {key: span.text for key, span in evidence.items()}
        if 'I' in route:
            item = self.last_item if item is None else item
            if item is None and len(items) == 1:
                item = next(iter(items))
            if item is None:
                raise DocumentReview('which_item')
            if item not in items:
                raise DocumentReview('item_not_found')
            row = items[item]
            values['I'] = str(item)
            if 'A' in route:
                if 'acceptance' not in row:
                    raise DocumentReview('evidence_missing')
                evidence['A'] = row['acceptance']
                values['A'] = evidence['A'].text
            if 'Q' in route:
                if 'quantity' not in row or 'unit' not in row:
                    raise DocumentReview('evidence_missing')
                evidence.update(quantity=row['quantity'], unit=row['unit'])
                if 'quantity_pdf' in row:
                    evidence['quantity_pdf'] = row['quantity_pdf']
                values['Q'] = f"{row['quantity'].text} {row['unit'].text}"
            if route == 'IM':
                if 'measurement' not in row:
                    raise DocumentReview('evidence_missing')
                evidence.update(row['measurement'])
        return values, evidence, item

    def _item_list(self, question, identifiers, route):
        intent = self.intent_resolver(question, item=identifiers[0] if route in ('IA', 'IM') else None)
        if intent is not None and (intent.review or intent.route != route):
            return review_response(intent.review or 'ambiguous_question_scope')
        prompt = {'IA': 'Qual é a evidência de aceite do item {item}?', 'IM': 'Qual é o critério de medição do item {item}?',
                  'IQ': 'Qual é a quantidade prevista para o item {item}?'}[route]
        results = []
        for item in identifiers:
            if item in self.parts[1]:
                answer = self._make_reply(prompt.format(item=item), route, None, False, item=item)
            else:
                answer = review_response('item_not_found')
            results.append({'item': str(item), **answer})
        self.last_item = None
        snippets = [item['answer'] for item in results if item['status'] == 'answered']
        missing = [item['item'] for item in results if item['status'] != 'answered']
        self.last_items = () if missing else identifiers
        output = {'status': 'answered' if not missing else 'review', 'route': f'{route}-list', 'items': results}
        if missing:
            output['reason'] = 'some_items_require_review'
            unresolved = {'IQ': 'a quantidade', 'IA': 'a evidência de aceite', 'IM': 'o critério de medição'}[route]
            references = f'do item {missing[0]}' if len(missing) == 1 else f"dos itens {', '.join(missing)}"
            snippets.append(f'Preciso confirmar {unresolved} {references}.')
        output['answer'] = ' '.join(snippets)
        return output

    @torch.inference_mode()
    def answer(self, question):
        if self.document_review:
            return review_response(self.document_review)
        if not question.strip() or len(question.encode()) > 512:
            return review_response('unsupported_question_length')
        identifiers = tuple(dict.fromkeys(
            int(value) if value.isdecimal() else value.casefold()
            for match in _ITEM.finditer(question) for value in _IDENTIFIER.findall(match['ids'])
        ))
        group_size = item_group_reference(question) if self.intent_resolver is not None else None
        if len(identifiers) > 1 or (group_size is not None and not identifiers):
            if identifiers:
                self.last_item, self.last_items = None, ()
            if asks_execution_status(question):
                return review_response('execution_evidence_required')
            if not identifiers and (not self.last_items or (group_size and len(self.last_items) != group_size)):
                return review_response('which_items')
            if self.intent_resolver is None:
                return review_response('ambiguous_item')
            routes = [route for route, applies in (('IQ', requests_item_quantities(question)),
                       ('IA', requests_item_acceptance(question)), ('IM', requests_item_measurement(question))) if applies]
            if len(routes) != 1:
                return review_response('ambiguous_item')
            return self._item_list(question, identifiers or self.last_items, routes[0])
        if identifiers:
            self.last_items = ()
            item, = identifiers
            if item not in self.parts[1]:
                self.last_item = None
                if asks_execution_status(question):
                    return review_response('execution_evidence_required')
                return review_response('item_not_found')
            # Explicit, verified references remain available even when an answer needs review.
            self.last_item = item
        if not identifiers and self.last_items and (requests_item_acceptance(question) or requests_item_measurement(question)):
            return review_response('which_item')
        if asks_execution_status(question):
            return review_response('execution_evidence_required')
        if not identifiers and self.last_item is None and refers_to_previous_item(question):
            return review_response('which_item')
        intent = self.intent_resolver(question, item=self.last_item) if self.intent_resolver else None
        if intent is None and self.intent_resolver is None:
            intent = explicit_clause_or_scope_guard(question)
        if intent is not None:
            if intent.review:
                return review_response(intent.review)
            route = intent.route
            clause_route = route if route in CLAUSE_ROUTES else None
            used_correction = False
        else:
            route, clause_route, used_correction, confident = self._classify(question)
            if not confident:
                return review_response('uncertain_question', route=route)
        return self._make_reply(question, route, clause_route, used_correction)

    def _make_reply(self, question, route, clause_route, used_correction, *, item=None):
        try:
            values, evidence, item = self._resolve(route, item)
        except DocumentReview as error:
            return review_response(str(error), route=route)
        if route in _GPS_SCOPE_REPLIES:
            return {'status': 'answered', 'answer': verified_scope_reply(route, values[route]),
                    'route': route, 'redrafted': False, 'mode': 'verified_excerpt',
                    'evidence': {route: asdict(evidence[route])}}
        if route == 'IM':
            fields = {name: evidence[name].text for name in ('unit', 'event', 'evidence', 'acceptance')}
            answer = (f'A ET prevê a medição do item {item} em “{fields["unit"]}” no evento “{fields["event"]}”. '
                      f'A evidência é “{fields["evidence"]}” e a condição de aceite é “{fields["acceptance"]}”.')
            self.last_item, self.last_items = item, ()
            return {'status': 'answered', 'answer': answer, 'route': route, 'redrafted': False,
                    'mode': 'verified_excerpt', 'evidence': {key: asdict(span) for key, span in evidence.items()}}
        generator = self.location_generator if route == 'LD' and self.location_generator is not None else self.generator
        if clause_route and self.clause_generator is not None:
            generator = self.clause_generator
        raw = generator.generate(reply_prompt(question, route), 120)
        renderer = render_clause_reply if clause_route else render_reply
        result = renderer(raw, values)
        retried = False
        excerpt = False
        if result is None and self.retry_generation and route in _DRAFT_INSTRUCTIONS:
            directive = _DRAFT_INSTRUCTIONS[route]
            raw = generator.generate(reply_prompt(directive, route if clause_route else route[::-1]), 120)
            result = renderer(raw, values)
            retried = True
        if result is None and self.retry_generation and route == 'TR':
            drafts = []
            for key in route:
                raw = generator.generate(reply_prompt(_DRAFT_INSTRUCTIONS[key], key), 120)
                sentence = render_clause_reply(raw, {key: values[key]})
                if sentence is None:
                    break
                drafts.append(sentence)
            if len(drafts) == len(route):
                result = ' '.join(drafts)
        if (result is None and clause_route and values and
                (self.retry_generation or explicit_clause_or_scope_guard(question))):
            result = verified_clause_excerpt(values)
            excerpt = True
        if result is None:
            return review_response('unsupported_generation', route=route)
        if item is not None:
            self.last_item = item
            self.last_items = ()
        if not values:
            result = 'Não encontrei uma resposta que eu possa confirmar neste contrato.'
        answer = {'status': 'answered' if values else 'no_evidence', 'answer': result, 'route': route, 'redrafted': retried,
                  'evidence': {key: asdict(span) for key, span in evidence.items()}}
        if used_correction:
            answer['clause_correction'] = True
        if excerpt:
            answer['mode'] = 'verified_excerpt'
        return answer
