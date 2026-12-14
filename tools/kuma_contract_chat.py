"""Ask Kuma grounded questions about a supported plain-text contract or PNCP records."""
import argparse
import json
import os
from pathlib import Path

import torch
from torch import nn

from kuma_native.clause_correction import ClauseCorrection
from kuma_native.continuation import load_parent
from kuma_native.contract_clauses import CLAUSE_MIN_CONFIDENCE, CLAUSE_ROUTES
from kuma_native.contract_conversation import ContractConversation, ROUTES, review_response
from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.document_evidence import DocumentReview
from kuma_native.evidence_runtime import ACTIVE_198M_SHA
from kuma_native.gps_contract import bind_gps_contract, load_gps_contract
from kuma_native.long_training import file_hash
from kuma_native.public_procurement import load_public_case, pncp_references
from kuma_native.question_selector import hybrid_question_vector, hybrid_selector
from kuma_native.research_sources import add_source_options, fetch_gps_document, load_sources, lookup
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_natural_contract_qa import load_adapted
from tools.verified_research_checkpoint import require_verified_candidate


def open_clause_correction(path, decision_path, reference, router_path):
    require_verified_candidate(path, decision_path, 'clause')
    saved = torch.load(path, weights_only=True, map_location='cpu')
    if (saved['router_sha256'] != file_hash(router_path)
            or any(not torch.equal(value, saved['state'][f'parent.{key}'])
                   for key, value in reference.state_dict().items())):
        raise ValueError('Clause correction does not match the reference selector')
    correction = ClauseCorrection(reference, saved['calibration_choice']['width']).eval()
    correction.load_state_dict(saved['state'], strict=True)
    return correction.requires_grad_(False)


def open_chat(source, parent, selector_checkpoint, generator_checkpoint, *, encoder_checkpoint=None,
              retry_generation=False, evidence_parts=None, location_generator_checkpoint=None,
              clause_router_checkpoint=None, clause_generator_checkpoint=None,
              clause_correction_checkpoint=None, clause_decision=None):
    if file_hash(parent) != ACTIVE_198M_SHA:
        raise ValueError('Expected verified Kuma 198M')
    state = torch.load(selector_checkpoint, weights_only=True, map_location='cpu')
    fmt = state.get('format')
    if (state.get('base_sha256'), state.get('routes')) != (ACTIVE_198M_SHA, ROUTES) or fmt not in (
        'kuma-contract-router-v1', 'kuma-contract-router-hybrid-v1'
    ):
        raise ValueError('Incompatible question selector')
    expected_encoder = state.get('encoder_sha256')
    actual_encoder = file_hash(encoder_checkpoint) if encoder_checkpoint else None
    if expected_encoder != actual_encoder:
        raise ValueError('Question selector and encoder must be from the same experiment')
    base = load_question_encoder(parent, encoder_checkpoint) if encoder_checkpoint else load_parent(parent).eval()
    hybrid = fmt == 'kuma-contract-router-hybrid-v1'
    selector = hybrid_selector(base) if hybrid else nn.Linear(2 * base.cfg.width, len(ROUTES))
    selector.eval()
    selector.load_state_dict(state['weights'])
    generator = load_adapted(parent, generator_checkpoint)
    location_generator = None
    needed = state.get('location_generator_sha256')
    if needed is not None:
        if location_generator_checkpoint is None or file_hash(location_generator_checkpoint) != needed:
            raise ValueError('Location generator must match the validated selector')
        location_generator = load_adapted(parent, location_generator_checkpoint)
    elif location_generator_checkpoint is not None:
        raise ValueError('Selector was not validated with a separate location generator')
    clause_selector = clause_generator = None
    clause_min_confidence = CLAUSE_MIN_CONFIDENCE
    if clause_router_checkpoint is not None:
        if not hybrid or clause_generator_checkpoint is None:
            raise ValueError('Contract clause support needs the matching hybrid router and generator')
        addon = torch.load(clause_router_checkpoint, weights_only=True, map_location='cpu')
        if (
            addon.get('format'), addon.get('base_sha256'), addon.get('encoder_sha256'),
            addon.get('base_router_sha256'), addon.get('clause_generator_sha256'), addon.get('routes'),
            addon.get('gate_passed'),
        ) != (
            'kuma-contract-clause-router-v1', ACTIVE_198M_SHA, actual_encoder,
            file_hash(selector_checkpoint), file_hash(clause_generator_checkpoint), CLAUSE_ROUTES, True,
        ):
            raise ValueError('Clause extension is incompatible or has not passed the selection gate')
        clause_selector = nn.Linear(selector.in_features, len(CLAUSE_ROUTES)).eval()
        clause_selector.load_state_dict(addon['weights'])
        clause_generator = load_adapted(parent, clause_generator_checkpoint)
        clause_min_confidence = float(addon.get('threshold', CLAUSE_MIN_CONFIDENCE))
    elif clause_generator_checkpoint is not None:
        raise ValueError('Clause generator requires its validated question selector')
    clause_correction = None
    if clause_correction_checkpoint is not None or clause_decision is not None:
        if clause_correction_checkpoint is None or clause_decision is None or clause_selector is None:
            raise ValueError('Clause correction requires its checkpoint, decision and original clause router')
        clause_correction = open_clause_correction(clause_correction_checkpoint, clause_decision, clause_selector,
                                                  clause_router_checkpoint)
    return ContractConversation(source, base, selector, generator,
                                featurizer=hybrid_question_vector if hybrid else None,
                                retry_generation=retry_generation, evidence_parts=evidence_parts,
                                location_generator=location_generator, clause_selector=clause_selector,
                                clause_generator=clause_generator, clause_min_confidence=clause_min_confidence,
                                clause_correction=clause_correction)


def open_profile(profile_path):
    profile = json.loads(profile_path.read_bytes())
    if profile.get('format') == 'kuma-unified-profile-v1':
        from kuma_native.unified import UnifiedKuma
        return UnifiedKuma.from_profile(profile_path, profile).open_chat(evidence_parts=({}, {}, [])), profile
    roles = {name: Path(artifact['path']) for name, artifact in profile['artifacts'].items()}
    for name, path in roles.items():
        if file_hash(path) != profile['artifacts'][name]['sha256']:
            raise ValueError(f'Invalid profile artifact: {name}')
    correction_decision = profile.get('clause_correction_arguments', {}).get('decision')
    chat = open_chat('', roles['parent'], roles['selector'], roles['generator'],
                     encoder_checkpoint=roles.get('encoder'), retry_generation=profile['retry_generation'],
                     location_generator_checkpoint=roles.get('location_generator'),
                     clause_router_checkpoint=roles.get('clause_router'),
                     clause_generator_checkpoint=roles.get('clause_generator'),
                     clause_correction_checkpoint=roles.get('clause_correction'),
                     clause_decision=Path(correction_decision) if correction_decision else None,
                     evidence_parts=({}, {}, []))
    return chat, profile


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('document', 'parent', 'selector', 'generator'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--encoder', type=Path)
    parser.add_argument('--location-generator', type=Path)
    parser.add_argument('--clause-router', type=Path)
    parser.add_argument('--clause-generator', type=Path)
    parser.add_argument('--clause-correction', type=Path)
    parser.add_argument('--clause-decision', type=Path)
    parser.add_argument('--clause-text', type=Path, action='append', default=[],
                        help='Add the extracted text of a PDF from the same PNCP attachment')
    parser.add_argument('--retry-generation', action='store_true')
    input_modes = parser.add_mutually_exclusive_group()
    input_modes.add_argument('--pncp', nargs=5, metavar=('CASE', 'CNPJ', 'YEAR', 'SEQUENCE', 'ATTACHMENT'),
                             help='Interpret document as the local directory of official PNCP records')
    input_modes.add_argument('--gps-revision', nargs=2, metavar=('DOCUMENT_ID', 'UPDATED_AT'),
                             help='Interpret document as a GPS JSON export pinned to an approved revision')
    parser.add_argument('--gps-intent-guard', action='store_true',
                        help='Use the verified scope and clause guard for the GPS pilot')

    parser.add_argument('questions', nargs='+')
    add_source_options(parser)
    args = parser.parse_args()
    torch.set_num_threads(4)
    if args.clause_text and not args.pncp:
        parser.error('--clause-text requires --pncp')
    if args.gps_document_id and not args.gps_url:
        parser.error('--gps-document-id exige --gps-url.')
    live_gps = args.gps_revision and args.gps_url
    if args.gps_revision and args.gps_document_id:
        parser.error('--gps-revision já identifica o documento consultado.')
    if args.gps_intent_guard and not args.gps_revision:
        parser.error('--gps-intent-guard exige --gps-revision.')
    if live_gps and args.document != Path('-'):
        parser.error('Use "-" como documento com --gps-revision e --gps-url.')
    if args.gps_revision and not live_gps and args.document == Path('-'):
        parser.error('A leitura de "-" exige --gps-url.')
    if not 1 <= args.source_limit <= 30:
        parser.error('--source-limit deve ficar entre 1 e 30.')
    parts = snapshot = None
    if args.pncp:
        case, cnpj, year, sequence, attachment = args.pncp
        if not cnpj.isascii() or not cnpj.isdigit() or len(cnpj) != 14 or not all(
            value.isascii() and value.isdigit() for value in (year, sequence, attachment)
        ) or Path(case).name != case or case in ('.', '..'):
            parser.error('Invalid PNCP case or notice identifiers')
        refs = pncp_references(cnpj, year, sequence, attachment)
        extras = [(document, refs['document']) for document in args.clause_text] if args.clause_router else None
        parts = load_public_case(args.document, case, refs, clause_documents=extras)
        source = ''
    elif args.gps_revision:
        identifier, updated_at = args.gps_revision
        try:
            if live_gps:
                payload, reference = fetch_gps_document(args.gps_url, os.environ.get('KUMA_GPS_TOKEN'), identifier)
                parts, snapshot = bind_gps_contract(payload, expected_id=identifier,
                                                    expected_updated_at=updated_at, source=reference)
            else:
                parts, snapshot = load_gps_contract(args.document, expected_id=identifier,
                                                    expected_updated_at=updated_at)
        except (OSError, ValueError) as error:
            reason = str(error) if isinstance(error, DocumentReview) else 'gps_invalid_document'
            print(json.dumps([{'question': question, **review_response(reason)} for question in args.questions],
                             ensure_ascii=False, indent=2))
            raise SystemExit(0)
        source = ''
    else:
        with args.document.open(encoding='utf-8', newline='') as stream:
            source = stream.read()
    chat = open_chat(source, args.parent, args.selector, args.generator, encoder_checkpoint=args.encoder,
                     retry_generation=args.retry_generation, evidence_parts=parts,
                     location_generator_checkpoint=args.location_generator,
                     clause_router_checkpoint=args.clause_router, clause_generator_checkpoint=args.clause_generator,
                     clause_correction_checkpoint=args.clause_correction, clause_decision=args.clause_decision)
    if args.gps_intent_guard:
        chat.intent_resolver = explicit_gps_contract_route
    if live_gps:
        args.gps_url = None
    use_sources = bool(args.obsidian_root or args.gps_url or args.gps_export)
    passages, source_errors = load_sources(args) if use_sources else ([], [])
    answers = []
    for question in args.questions:
        answer = {'question': question, **chat.answer(question)}
        if snapshot is not None:
            answer['document'] = snapshot
        if use_sources:
            answer['evidence_lookup'] = lookup(question, passages, source_errors, args.source_limit)
        answers.append(answer)
    print(json.dumps(answers, ensure_ascii=False, indent=2))
