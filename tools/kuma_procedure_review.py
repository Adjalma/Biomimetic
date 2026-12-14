"""Write verified ET/PPU review notes from a local public or fictional JSON document."""
import argparse
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from functools import partial
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import read_gps_export
from kuma_native.gps_quantity_pair import compare_gps_quantity_pair
from kuma_native.grounded_reply import exact_reply_prefix
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING as EVIDENCE_WORDING, accept_evidence_note, evidence_note
from kuma_native.procedure_expert import ProcedureExpert
from kuma_native.procedure_growth import ProcedureGrowth
from kuma_native.procedure_planning import PROCEDURE_WORDING, ProcedurePlan, accept_procedure_reply, complete_verified_procedure, plan_audit
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import FINDING_TEXT
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import VARIANTS
from tools.verified_research_checkpoint import require_verified_candidate


WRITING_GROUP = {variant[0]: group for group, variant in enumerate(VARIANTS) if variant[0] in PROCEDURE_WORDING}
QUANTITY_CONFLICT_START = ' A ET confirma'


def _try_note(note, write_evidence, allow_guidance):
    if note is None:
        return None, None
    answer = accept_evidence_note(note, write_evidence(note))
    if answer is not None:
        return 'evidence_anchored', answer
    if allow_guidance and note.group == 7:
        continued = write_evidence(replace(note, prompt=note.prompt + QUANTITY_CONFLICT_START))
        answer = accept_evidence_note(note, QUANTITY_CONFLICT_START + continued)
        if answer is not None:
            return 'evidence_guided', answer
    return None, None


def verified_note(note, write_evidence, allow_guidance, write_fallback=None):
    mode, answer = _try_note(note, write_evidence, allow_guidance)
    if answer is None and note is not None and note.group == 7 and write_fallback is not None:
        mode, answer = _try_note(note, write_fallback, allow_guidance)
        if answer is not None:
            mode = f'fallback_{mode}'
    return mode, answer


def review_gps_quantities(comparison, write_evidence, *, write_fallback=None):
    """Draft a quantity correction only from the two verified role-specific figures."""
    items = []
    for row in comparison['items']:
        if row['status'] != 'quantity_conflict':
            items.append(row)
            continue
        fact = {key: span['text'] for key, span in row['et'].items()}
        proposal = {key: span['text'] for key, span in row['ppu'].items()}
        plan = ProcedurePlan(row['item'], 'quantity_conflict')
        note = evidence_note(plan, fact, proposal, formats=('unknown', 'pt-BR'))
        mode, answer = verified_note(note, write_evidence, True, write_fallback)
        items.append({**row, 'mode': mode, 'answer': answer})
    return {**comparison, 'items': items}


def _write_review(plan, prompt, writer, allow_guidance):
    answer=accept_procedure_reply(plan,writer(prompt,145))
    if answer is not None:
        return {'status':'answered','mode':'free_checked','answer':answer}
    if not allow_guidance:
        return {'status':'review','mode':None,'answer':None}
    revised=complete_verified_procedure(plan,prompt,writer)
    mode={1:'first_word',2:'action_prefix'}[revised['attempts']] if revised['answer'] else None
    return {**revised,'mode':mode}


def review(document, generate, *, write_evidence=None, write_action=None, allow_guidance=True,
           write_fallback=None, write_action_retry=None):
    source, proposed, measurements = (document[key] for key in ('et_items', 'ppu', 'measurement'))
    formats = document.get('quantity_formats', {})
    if not isinstance(formats, dict):
        raise ValueError('quantity_formats must contain ET and PPU format names')
    quantity_formats = (formats.get('et', 'unknown'), formats.get('ppu', 'unknown'))
    plans, unresolved = plan_audit(source, proposed, measurements, document.get('technical_text', ''),
                                   quantity_formats=quantity_formats)
    et_index = {fact['item']: fact for fact in source}
    ppu_index = {}
    for fact in proposed:
        ppu_index.setdefault(fact['item'], fact)
    results = []
    for plan in plans:
        entry = {'item': plan.item, 'verified_action': plan.code, 'related_findings': plan.related_findings}
        group = WRITING_GROUP.get(plan.code)
        source_fact = et_index.get(plan.item)
        if write_evidence is not None:
            note = evidence_note(plan, source_fact, ppu_index.get(plan.item), formats=quantity_formats)
            mode, answer = verified_note(note, write_evidence, allow_guidance, write_fallback)
            if answer is not None:
                results.append({**entry, 'status': 'answered', 'mode': mode, 'answer': answer})
                continue
        if group is None:
            results.append({**entry, 'status': 'review', 'mode': None, 'answer': None})
            continue
        subject_fact = ppu_index.get(plan.item, {}) if plan.code == 'unanchored_item' else source_fact or {}
        subject = ' '.join(str(subject_fact.get('service') or 'item em conferência').split())[:96]
        signal = FINDING_TEXT[group][2]
        writer = partial(write_action, group) if write_action is not None else generate
        prompt = (f'Kuma, explique a conferência técnica.\n{subject}.\n'
                  f'Dado verificado para [I]: {signal}.\n'
                  'Pergunta: Qual é o próximo passo para este item?\nResposta:')
        revised=_write_review(plan,prompt,writer,allow_guidance)
        if revised['answer'] is None and write_action_retry is not None:
            alternate=_write_review(plan,prompt,partial(write_action_retry,group),allow_guidance)
            if alternate['answer'] is not None:
                revised={**alternate,'mode':f'fallback_{alternate["mode"]}'}
        results.append({**entry, **revised})
    return {'items': results, 'unresolved_findings': unresolved}


def combine_review(document, result):
    """Join verified item notes in the document order when the whole review is covered."""
    if result['unresolved_findings'] or not result['items'] or any(not row['answer'] for row in result['items']):
        return None
    ordered = list(dict.fromkeys(row['item'] for key in ('et_items', 'ppu') for row in document[key]))
    positions = {item: index for index, item in enumerate(ordered)}
    notes = sorted(result['items'], key=lambda row: positions[row['item']])
    return ' '.join(row['answer'] for row in notes)


def open_quantity_correction(path, decision, baseline, baseline_path, parent_sha, adapter_sha, width, *,
                             fallback_to=None):
    workflow = 'quantity_fallback' if fallback_to is not None else 'public_quantity'
    evaluation = require_verified_candidate(path, decision, workflow)
    if fallback_to is not None and evaluation['reference_sha256'] != file_hash(fallback_to):
        raise ValueError('The fallback requires the approved primary quantity writer')
    saved = torch.load(path, map_location='cpu', weights_only=True)
    if (saved['base_sha256'], saved['adapter_sha256'], saved['parent_writer_sha256'], saved['route']) != (
        parent_sha, adapter_sha, file_hash(baseline_path), 7
    ) or any(not torch.equal(value, saved['state'][f'parent.{key}']) for key, value in baseline.state_dict().items()):
        raise ValueError('The quantity correction must match the original evidence writer')
    correction = ProcedureGrowth(baseline, width, saved['inserted_width'], (7,)).eval()
    correction.load_state_dict(saved['state'], strict=True)
    return correction.requires_grad_(False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('document', 'parent', 'adapter', 'expert'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--evidence-archive', type=Path, help='Use a compatible archived evidence-writing experiment')
    parser.add_argument('--evidence-checkpoint', help='Choose a named writer from the evidence archive')
    parser.add_argument('--quantity-correction', type=Path, help='Use a validated, isolated quantity writer')
    parser.add_argument('--quantity-decision', type=Path, help='Decision approving the quantity writer for research')
    parser.add_argument('--quantity-fallback', type=Path, help='Validated writer used only after rejected quantity drafts')
    parser.add_argument('--quantity-fallback-decision', type=Path, help='Decision approving the quantity fallback')
    parser.add_argument('--procedure-fallback',type=Path,help='Validated procedural expert for rejected drafts')
    parser.add_argument('--procedure-fallback-decision',type=Path,help='Decision approving the procedural fallback')
    parser.add_argument('--compose', action='store_true', help='Join the verified item responses in document order')
    parser.add_argument('--stop-rejected', action='store_true', help='Stop decoding when an exact verified reply is no longer possible')
    parser.add_argument('--gps-ppu', type=Path, help='Compare an approved GPS ET export with this GPS PPU export')
    parser.add_argument('--et-revision', nargs=2, metavar=('DOCUMENT_ID', 'UPDATED_AT'))
    parser.add_argument('--ppu-revision', nargs=2, metavar=('DOCUMENT_ID', 'UPDATED_AT'))
    args = parser.parse_args()
    if args.evidence_checkpoint and args.evidence_archive is None:
        parser.error('--evidence-checkpoint requires --evidence-archive')
    if (args.quantity_correction is not None or args.quantity_decision is not None) and (
        args.quantity_correction is None or args.quantity_decision is None or args.evidence_archive is None
    ):
        parser.error('The quantity correction requires its checkpoint, decision and evidence archive')
    if args.quantity_fallback or args.quantity_fallback_decision:
        if not all((args.quantity_fallback, args.quantity_fallback_decision, args.quantity_correction)):
            parser.error('The quantity fallback requires its checkpoint, decision and primary quantity writer')
    if args.procedure_fallback or args.procedure_fallback_decision:
        if not all((args.procedure_fallback,args.procedure_fallback_decision,args.stop_rejected,
                    args.evidence_archive,args.quantity_correction)) or args.gps_ppu:
            parser.error('The procedural fallback uses the verified regular review profile and exact early stopping')
    gps_comparison = None
    if args.gps_ppu or args.et_revision or args.ppu_revision:
        if not all((args.gps_ppu, args.et_revision, args.ppu_revision, args.evidence_archive)):
            parser.error('GPS comparison requires both revisions, the PPU export and an evidence writer')

        def version(path, identity):
            return {'expected_id': identity[0], 'expected_updated_at': identity[1], 'source': str(path)}

        try:
            gps_comparison = compare_gps_quantity_pair(
                read_gps_export(args.document), read_gps_export(args.gps_ppu),
                et_version=version(args.document, args.et_revision),
                ppu_version=version(args.gps_ppu, args.ppu_revision),
            )
        except (OSError, DocumentReview) as error:
            print(json.dumps({'status': 'review', 'reason': str(error) if isinstance(error, DocumentReview)
                              else 'gps_invalid_document'}, ensure_ascii=False, indent=2))
            return
        if all(row['status'] != 'quantity_conflict' for row in gps_comparison['items']):
            if args.compose:
                gps_comparison['answer'] = None
            print(json.dumps(gps_comparison, ensure_ascii=False, indent=2))
            return
    else:
        document = json.loads(args.document.read_text(encoding='utf-8'), parse_float=Decimal)
    saved = torch.load(args.expert, map_location='cpu', weights_only=True)
    parent_sha = file_hash(args.parent)
    adapter_sha = file_hash(args.adapter)
    if 'rank' not in saved or ('gated' not in saved and len(saved.get('routes', ())) != len(VARIANTS)):
        parser.error('The fallback checkpoint must contain a procedural expert')
    if (saved['base_sha256'], saved['adapter_sha256']) != (parent_sha, adapter_sha):
        raise ValueError('The procedural writer requires its original model and adapter')
    torch.set_num_threads(4)
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    conditioned = 'gated' not in saved
    if conditioned:
        branch = ConditionedProcedure(model.norm, model.cfg.width, saved['rank'], saved['routes'])
    else:
        branch = ProcedureExpert(model.norm, model.cfg.width, saved['rank'], gated=saved['gated'])
    branch.load_state_dict(saved['state'], strict=True)
    model.norm = branch.eval()

    def generate(prompt, limit):
        return model.generate(prompt, limit, valid_utf8=True)

    def generate_checked(prompt, limit, wording):
        if not args.stop_rejected:
            return generate(prompt, limit)
        supplied = prompt.rpartition('Resposta:')[2]
        allowed = exact_reply_prefix(wording)
        result, = model.generate_many([prompt], limit, valid_utf8=True, prefix_ok=lambda draft: allowed(supplied + draft))
        return result

    def write_action(group, prompt, limit):
        with branch.activate(group) if conditioned else nullcontext():
            return generate_checked(prompt, limit, VARIANTS[group][3])

    write_evidence = write_fallback = alternate_action = None
    if args.evidence_archive is not None:
        archive = args.evidence_archive
        report = json.loads((archive/'report.json').read_text(encoding='utf-8'))
        if (report['base_sha256'], report['adapter_sha256']) != (parent_sha, adapter_sha):
            raise ValueError('The evidence writer requires the same model and adapter')

        def validation_order(arm):
            rows = arm['validation']
            return sum(row['technical_valid'] for row in rows), sum(row['exact_references'] for row in rows)

        if args.evidence_checkpoint:
            selected = args.evidence_checkpoint
            if Path(selected).name != selected or selected not in report['arms']:
                parser.error('The named writer is missing from the evidence archive')
        else:
            validated = {name: arm for name, arm in report['arms'].items() if 'validation' in arm}
            if not validated:
                parser.error('This archive requires an explicit --evidence-checkpoint')
            selected = max(validated, key=lambda name: validation_order(validated[name]))
        evidence_path = archive/f'{selected}.pt'
        evidence_state = torch.load(evidence_path, map_location='cpu', weights_only=True)
        evidence_branch = ConditionedProcedure(branch.norm, model.cfg.width, evidence_state['rank'],
                                               evidence_state['routes'])
        evidence_branch.load_state_dict(evidence_state['state'], strict=True)
        correction = None
        if args.quantity_correction is not None:
            correction = open_quantity_correction(args.quantity_correction, args.quantity_decision, evidence_branch,
                                                  evidence_path, parent_sha, adapter_sha, model.cfg.width)

        def write_with(writer, note):
            model.norm = writer
            try:
                with writer.activate(note.group):
                    return generate_checked(note.prompt, 145, EVIDENCE_WORDING[note.group])
            finally:
                model.norm = branch

        def write_evidence(note):
            writer = correction if correction is not None and note.group == 7 else evidence_branch
            return write_with(writer, note)

        if args.quantity_fallback is not None:
            alternative = open_quantity_correction(
                args.quantity_fallback, args.quantity_fallback_decision, evidence_branch, evidence_path,
                parent_sha, adapter_sha, model.cfg.width, fallback_to=args.quantity_correction,
            )
            write_fallback = partial(write_with, alternative)

        if args.procedure_fallback is not None:
            evaluation=require_verified_candidate(args.procedure_fallback,args.procedure_fallback_decision,
                                                  'procedure_fallback')
            if (evaluation['reference_sha256'],evaluation['evidence_sha256'],evaluation['quantity_sha256']) != (
                file_hash(args.expert),file_hash(evidence_path),file_hash(args.quantity_correction)
            ):
                raise ValueError('The procedural fallback requires the same primary review profile')
            alternate_state=torch.load(args.procedure_fallback,map_location='cpu',weights_only=True)
            if (alternate_state['base_sha256'],alternate_state['adapter_sha256']) != (parent_sha,adapter_sha):
                raise ValueError('The procedural fallback requires the same model and adapter')
            alternate_branch=ConditionedProcedure(deepcopy(branch.norm),model.cfg.width,alternate_state['rank'],
                                                  alternate_state['routes']).eval()
            alternate_branch.load_state_dict(alternate_state['state'],strict=True)
            alternate_branch.requires_grad_(False)

            def alternate_action(group,prompt,limit):
                model.norm=alternate_branch
                try:
                    with alternate_branch.activate(group):
                        return generate_checked(prompt,limit,VARIANTS[group][3])
                finally:
                    model.norm=branch

    with nullcontext() if conditioned else branch.activate():
        if gps_comparison is not None:
            result = review_gps_quantities(gps_comparison, write_evidence, write_fallback=write_fallback)
        else:
            result = review(document, generate, write_evidence=write_evidence,
                            write_action=write_action if conditioned or args.stop_rejected else None,
                            write_fallback=write_fallback,write_action_retry=alternate_action)
    if args.compose:
        if gps_comparison is not None:
            corrections = [row.get('answer') for row in result['items'] if row['status'] != 'matched_quantity']
            result['answer'] = ' '.join(corrections) if corrections and all(corrections) else None
        else:
            result['answer'] = combine_review(document, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
