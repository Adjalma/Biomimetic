"""Process revision-bound pilot requests without reloading Kuma for each question."""
import argparse
from functools import partial
import json
import os
from pathlib import Path
import sys

import torch

from kuma_native.contract_conversation import asks_execution_status, review_response
from kuma_native.contract_intent import explicit_gps_contract_route, requests_commercial_value
from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import _key, gps_ppu_rows, read_gps_export
from kuma_native.gps_item_guidance import item_guidance_basis
from kuma_native.gps_manual import GpsManual
from kuma_native.gps_pilot import GpsPilot
from kuma_native.gps_workflow import PPU_LINK_BLOCKERS, audit_gps_workflow, format_gps_findings
from kuma_native.research_sources import fetch_gps_document
from kuma_native.unified import UnifiedKuma
from kuma_native.verified_quantities import quantity_label, read_quantity
from tools.benchmark_quantity_branching import ACTION, measure
from tools.kuma_contract_chat import open_profile
from tools.train_gps_workflow_writer import Case as GuidanceCase, FACTS, NAMES, WORDING, evaluate
from tools.train_quantity_language_diversity import Case


def export_reader(catalog):
    directory = catalog.parent.resolve()
    registered = json.loads(catalog.read_bytes())
    if not isinstance(registered, dict) or any(not isinstance(path, str) for path in registered.values()):
        raise ValueError('The pilot export catalog must map document identifiers to relative paths')
    paths = {key:(directory/name).resolve() for key,name in registered.items()}
    if any(not path.is_relative_to(directory) for path in paths.values()):
        raise ValueError('The export catalog must stay within its own directory')

    def read(identifier):
        if identifier not in paths:
            raise ValueError('The export catalog has no such document')
        path = paths[identifier]
        return read_gps_export(path), str(path)

    return read


def audit_pair(read, request):
    exports, versions = {}, {}
    for role in ('et', 'ppu'):
        spec = request.get(role)
        if not isinstance(spec, dict) or any(not isinstance(spec.get(key), str) or not spec[key].strip()
                                             for key in ('document_id', 'updated_at', 'document_sha256')):
            raise DocumentReview('gps_invalid_request')
        try:
            document, source = read(spec['document_id'])
        except (OSError, ValueError) as error:
            raise DocumentReview('gps_invalid_document') from error
        exports[role] = document
        versions[f'{role}_version'] = {'expected_id': spec['document_id'], 'expected_updated_at': spec['updated_at'],
                                      'expected_document_sha256': spec['document_sha256'], 'source': source}
    return audit_gps_workflow(exports['et'], exports['ppu'], **versions), exports['ppu']


def quantity_review(runtime, read, request):
    try:
        audit, _ = audit_pair(read, request)
    except (OSError, ValueError) as error:
        return review_response(str(error) if isinstance(error, DocumentReview) else 'gps_invalid_document')
    unconfirmed_sources = {row['item'] for row in audit['findings']
                           if row['code'] in PPU_LINK_BLOCKERS | {'financial_text'}}
    financial_sections = {row['ref'] for row in audit['findings']
                          if row['code'] == 'financial_text' and row['item'] is None}
    recipes = []
    for row in audit['items']:
        if (row['status'] != 'quantity_conflict' or row['item'] in unconfirmed_sources
                or row['et']['service']['ref'] in financial_sections):
            continue
        family = ' '.join(row['et']['service']['text'].split())[:96]
        values = {'I': row['item']}
        for role, label, format_ in (('et', 'E', 'unknown'), ('ppu', 'P', 'pt-BR')):
            current = row[role]
            amount = read_quantity(current['quantity']['text'], format_).value
            values[label] = quantity_label(amount, current['unit']['text'])
        prompt = (f'Relatório técnico de {family}. O item [I] tem [P] na PPU e [E] na ET aprovada. '
                  'Informe o ajuste de quantitativo da PPU.\nResposta:')
        recipes.append(Case(ACTION, prompt, '', values, family))
    responses = runtime.write_quantities(recipes, measure)['final'] if runtime.quantity_writers and recipes else {}
    audit['review_notes'] = format_gps_findings(audit)
    audit['learned_quantity_notes'] = {key: row['accepted'] for key, row in responses.items()
                                      if row['accepted'] is not None}
    return audit


def pair_quantity(read, request):
    """Quote quantities for explicitly selected items from one verified ET/PPU pair."""
    multiple = 'items' in request
    raw_items = request.get('items') if multiple else [request.get('item')]
    question = request.get('question', '')
    if (not isinstance(raw_items, list) or not raw_items or multiple and 'item' in request
            or not isinstance(question, str) or len(question.encode()) > 512
            or any(not isinstance(raw, str) for raw in raw_items)
            or sum(len(raw.encode()) + 1 for raw in raw_items) > 512):
        return review_response('gps_invalid_request')
    keys = [_key(raw) for raw in raw_items]
    if not all(keys) or len(set(keys)) != len(keys):
        return review_response('gps_invalid_request')
    if asks_execution_status(question):
        return review_response('execution_evidence_required')
    if requests_commercial_value(question):
        return review_response('gps_commercial_evidence_required')
    try:
        audit, _ = audit_pair(read, request)
    except (OSError, ValueError) as error:
        return review_response(str(error) if isinstance(error, DocumentReview) else 'gps_invalid_document')
    rows = {entry['item']: entry for entry in audit['items']}
    answers = [_pair_item(audit, str(key), rows.get(str(key))) for key in keys]
    if not multiple:
        return answers[0]
    return {'status': 'review' if any(row['status'] != 'answered' for row in answers) else 'answered',
            'answer': ' '.join(row['answer'] for row in answers), 'documents': audit['documents'], 'items': answers}


def _pair_item(audit, item, row):
    if row is None:
        return {**review_response('item_not_found'), 'item': item,
                'answer': f'Não encontrei o item {item} nas revisões selecionadas.'}
    result = {'item': item, 'documents': audit['documents'], 'comparison': row['status']}
    findings = [entry for entry in audit['findings'] if entry['item'] == item]
    blockers = PPU_LINK_BLOCKERS | {'incorporated_activity_separate_ppu', 'incorporated_activity_conflicting_parents'}
    if row['status'] not in ('matched_quantity', 'quantity_conflict') or any(f['code'] in blockers for f in findings):
        notes = format_gps_findings({**audit, 'findings': findings})
        response = review_response('gps_item_guidance_requires_review')
        if notes:
            response['answer'] = ' '.join(note['answer'] for note in notes)
        return {**result, **response, 'findings': findings}
    evidence = {role: {field: row[role][field] for field in ('quantity', 'unit')} for role in ('et', 'ppu')}
    et, ppu = evidence['et'], evidence['ppu']
    a = quantity_label(read_quantity(et['quantity']['text']).value, et['unit']['text'])
    b = quantity_label(read_quantity(ppu['quantity']['text'], 'pt-BR').value, ppu['unit']['text'])
    matched = row['status'] == 'matched_quantity'
    answer = (f"Para o item {item}, a ET prevê {a} na seção {et['quantity']['ref']} e a PPU propõe {b}. "
              + ('Os quantitativos coincidem.' if matched else 'Os quantitativos divergem. Revise a PPU com base na ET.'))
    if matched:
        result['status'] = 'answered'
    else:
        result.update(status='review', reason='quantity_conflict')
    return {**result, 'answer': answer, 'evidence': evidence}


def item_guidance(runtime, read, request):
    raw_item = request.get('item')
    topic = request.get('topic')
    item = _key(raw_item) if isinstance(raw_item, str) else None
    if not item or topic not in ('scope', 'measurement'):
        return review_response('gps_invalid_request')
    item = str(item)
    try:
        audit, ppu = audit_pair(read, request)
        rows = gps_ppu_rows(ppu.get('document', ppu)['content'])
    except (OSError, ValueError) as error:
        return review_response(str(error) if isinstance(error, DocumentReview) else 'gps_invalid_document')
    row = next((entry for entry in audit['items'] if entry['item'] == item), None)
    if row is None:
        return review_response('item_not_found')
    proposal = next((entry for entry in rows if str(_key(entry.get('itemNumber', entry.get('item_number')))) == item), {})
    activity = proposal.get('description')
    findings = [entry for entry in audit['findings'] if entry['item'] == item]
    state, fields, evidence = item_guidance_basis(row, findings, topic=topic,
                                                  activity=activity.strip() if isinstance(activity, str) else '',
                                                  audit=audit)
    context = {'item': item, 'topic': topic, 'guidance_state': state, 'documents': audit['documents']}
    if state == 'review':
        notes = format_gps_findings({**audit, 'findings': evidence})
        result = review_response('gps_item_guidance_requires_review')
        if notes:
            result['answer'] = ' '.join(note['answer'] for note in notes)
        return {**result, **context, 'findings': evidence}
    group = NAMES.index(state)
    prompt = f'Revisão do item de uma ET e PPU.\n{FACTS[group][0]}\nRedija a orientação técnica.\nResposta:'
    case = GuidanceCase(item, 'revisão técnica', group, prompt, WORDING[group][0], fields)
    answer = runtime.write([case], evaluate, NAMES)['answers'][item]['answer']
    if answer is None:
        return {**review_response('unsupported_generation'), **context, 'evidence': evidence}
    status = 'review' if state == 'acceptance_pending' else 'answered'
    result = {'status': status, 'answer': answer, 'evidence': evidence, **context}
    if status == 'review':
        result['reason'] = 'gps_item_acceptance_pending'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--exports', type=Path, help='JSON map of explicitly available local exports')
    source.add_argument('--gps-url', help='Use the selected read-only GPS session')
    parser.add_argument('--procedure-notes',type=Path,help='Curated local notes for explicit procedure requests')
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('Choose a positive thread count')
    torch.set_num_threads(args.threads)
    read = (export_reader(args.exports) if args.exports else
            partial(fetch_gps_document, args.gps_url, os.environ.get('KUMA_GPS_TOKEN')))
    settings = json.loads(args.profile.read_bytes())
    unified = settings.get('format') == 'kuma-unified-profile-v1'
    runtime = UnifiedKuma.from_profile(args.profile, settings) if unified else None
    conversation = runtime.open_chat(evidence_parts=({}, {}, [])) if unified else open_profile(args.profile)[0]
    conversation.intent_resolver = explicit_gps_contract_route
    pilot = GpsPilot(conversation, read)
    manual = GpsManual(args.procedure_notes) if args.procedure_notes else None
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            request = None
        if isinstance(request,dict) and request.get('kind')=='procedure':
            result=manual.answer(request.get('question')) if manual else review_response('gps_invalid_request')
        elif isinstance(request, dict) and request.get('kind') == 'quantity_review':
            result = quantity_review(runtime, read, request) if runtime else review_response('gps_invalid_request')
        elif isinstance(request, dict) and request.get('kind') == 'pair_quantity':
            result = pair_quantity(read, request)
        elif isinstance(request, dict) and request.get('kind') == 'item_guidance':
            result = item_guidance(runtime, read, request) if runtime else review_response('gps_invalid_request')
        elif isinstance(request, dict):
            result = pilot.answer(request.get('document_id'),request.get('updated_at'),
                                  request.get('question'), followup=request.get('followup'),
                                  expected_document_sha256=request.get('document_sha256'))
        else:
            result = review_response('gps_invalid_request')
        print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__ == '__main__':
    main()
