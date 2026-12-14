"""Draft clauses for a local ET/PPU from confirmed, structured facts and a tested writer."""
import argparse
from dataclasses import asdict, replace
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_draft import load_gps_draft
from kuma_native.long_training import file_hash
from kuma_native.public_procurement import pncp_items
from kuma_native.unified import UnifiedKuma
from kuma_native.verified_quantities import quantity_label, read_quantity
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_public_technical_draft import QUESTIONS
from tools.train_natural_contract_qa import load_adapted
from tools.train_technical_draft import Clause, WORDING, evaluate, scores


def clean(value):
    return ' '.join(value.split()) if isinstance(value, str) else ''


def bind_public_facts(document, directory):
    """Insert quantities directly from verified PNCP records and retain their provenance."""
    manifest = json.loads((directory/'manifest.json').read_bytes())
    registries, updated, evidence = {}, [], {}
    for facts in document['items']:
        ref = facts['public_item']
        notice, number = ref['notice'], ref['identifier']
        if not isinstance(notice, str) or Path(notice).name != notice or notice not in manifest or type(number) is not int:
            raise ValueError('Use a known PNCP notice and its explicit item number')
        if notice not in registries:
            metadata = manifest[notice]
            filename = f'{notice}-items.json'
            raw = (directory/filename).read_bytes()
            if sha256(raw).hexdigest() != metadata['files_sha256'][filename]:
                raise ValueError(f'The archived PNCP item list changed for {notice}')
            records = json.loads(raw, parse_float=Decimal)
            registries[notice] = pncp_items(records, metadata['sources']['items']), {
                row['numeroItem']: row['descricao'] for row in records
            }
        amounts, descriptions = registries[notice]
        if number not in amounts:
            raise ValueError(f'Item {number} does not exist in the archived notice {notice}')
        published = amounts[number]
        exact = Decimal(published['quantity'].text.replace(',', '.'))
        supplied = read_quantity(facts.get('quantity'), document.get('quantity_format', 'unknown'))
        unit = published['unit'].text
        proposed_unit = clean(facts.get('unit'))
        if proposed_unit.casefold() in ('un', 'und'):
            proposed_unit = 'unidade'
        conflict = ((supplied.status != 'missing' and supplied.value != exact)
                    or (bool(proposed_unit) and quantity_label(exact, proposed_unit).casefold() != quantity_label(exact, unit).casefold()))
        updated.append({**facts, 'service': clean(facts.get('service')) or clean(descriptions[number]),
                        'quantity': None if conflict else exact, 'unit': unit})
        evidence[facts['item']] = {'match': not conflict, 'notice': notice, 'public_item': number,
                                   'quantity': asdict(published['quantity']), 'unit': asdict(published['unit'])}
    return {**document, 'items': updated}, evidence


def clauses(document):
    tasks, issues = [], {}
    number_format = document.get('quantity_format', 'unknown')
    for fact in document['items']:
        item = fact['item']
        if not isinstance(item, str) or not re.fullmatch(r'[1-9]\d*(?:\.\d+)*', item) or item in issues:
            raise ValueError('Every drafting item needs a unique explicit identifier')
        needed = issues[item] = []
        scope = {'S': clean(fact.get('service')), 'L': clean(fact.get('location')), 'D': clean(fact.get('period'))}
        groups = []
        if all(scope.values()):
            groups.append((0, scope))
        else:
            fields = {'S': 'scope', 'L': 'location', 'D': 'period'}
            needed.extend(fields[key] for key, value in scope.items() if not value)
        quantity = read_quantity(fact.get('quantity'), number_format)
        unit = clean(fact.get('unit'))
        if quantity.value is not None and unit:
            groups.append((1, {'Q': quantity_label(quantity.value, unit)}))
        else:
            needed.append('quantity_or_unit')
            groups.append((2, {}))
        acceptance = clean(fact.get('acceptance'))
        if acceptance:
            groups.append((3, {'A': acceptance}))
        else:
            needed.append('measurement_evidence')
            groups.append((4, {}))
        subject = scope['S'][:88] or 'objeto em conferência'
        for group, values in groups:
            prompt = f'Quadro em análise. Item [I] de {subject}.\n{QUESTIONS[group]}\nResposta:'
            tasks.append(Clause(item, group, prompt, WORDING[group][0], {'I': item, **values}, fact))
    return tasks, issues


def open_writer(parent, adapter, archive, device, selected=None):
    report = json.loads((archive/'report.json').read_text(encoding='utf-8'))
    if (report['base_sha256'], report['adapter_sha256']) != (file_hash(parent), file_hash(adapter)):
        raise ValueError('The selected writer requires the original weights and adapter')
    if selected is None:
        leaders = report['selected_on_validation']
        selected = max(leaders, key=lambda name: scores(report['arms'][name]['validation']))
    if Path(selected).name != selected or selected not in report['arms']:
        raise ValueError('The selected writer is missing from the experiment archive')
    path = archive/f'{selected}.pt'
    saved = torch.load(path, map_location=device, weights_only=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    branch = ConditionedProcedure(model.norm, model.cfg.width, saved['rank'], saved['routes']).to(device)
    branch.load_state_dict(saved['state'], strict=True)
    model.norm = branch
    return model, branch, selected, file_hash(path)


def retry_pending_quantity(model, branch, tasks, results):
    rejected = {row['item']: part for row in results for part in row['parts']
                if part['group'] == 2 and not part['technical_valid']}
    if not rejected:
        return
    prompt = f'Quadro em análise. Item [I].\n{QUESTIONS[2]}\nResposta:'
    retries = [replace(task, prompt=prompt) for task in tasks if task.group == 2 and task.item in rejected]
    for attempt in evaluate(model, branch, retries):
        part, = attempt['parts']
        if part['technical_valid']:
            rejected[attempt['item']].update(part, input_layout='without_subject')


def evaluate_with_retry(model, branch, tasks):
    results = evaluate(model, branch, tasks)
    retry_pending_quantity(model, branch, tasks, results)
    return results


def unified_draft(runtime, tasks):
    selected = runtime.metadata['technical_draft']
    writer = runtime.conditioned_writer(selected['writer'])

    def draft_with_writer(model, branch, rows):
        model.norm = branch
        return evaluate_with_retry(model, branch, rows)

    return runtime.evaluate_writer(tasks, draft_with_writer, writer=writer)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('document', type=Path)
    for arg in ('parent', 'adapter', 'experiment'):
        parser.add_argument(arg, type=Path, nargs='?')
    parser.add_argument('--profile', type=Path, help='Use the unified research checkpoint')
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    parser.add_argument('--threads', type=int, help='CPU threads for inference')
    parser.add_argument('--writer', help='Select a named writer from the verified experiment archive')
    input_modes = parser.add_mutually_exclusive_group()
    input_modes.add_argument('--pncp-directory', type=Path, help='Resolve quantities from verified archived PNCP items')
    input_modes.add_argument('--gps-revision', nargs=2, metavar=('DOCUMENT_ID', 'UPDATED_AT'),
                             help='Resolve draft evidence from an approved GPS ET snapshot')
    parser.add_argument('--gps-sha256', help='Expected document fingerprint of the selected GPS ET')
    args = parser.parse_args()
    legacy_paths = (args.parent, args.adapter, args.experiment)
    if args.profile and (any(legacy_paths) or args.writer):
        parser.error('--profile requires only the document and unified checkpoint')
    if not args.profile and not all(legacy_paths):
        parser.error('Pass --profile or all three previous writer paths')
    if args.gps_sha256 is not None and not args.gps_revision:
        parser.error('--gps-sha256 requires --gps-revision')
    if args.threads is not None and args.threads < 1:
        parser.error('--threads must be positive')
    torch.set_num_threads(args.threads if args.threads is not None else (4 if args.device == 'cpu' else 2))
    evidence, snapshot, gps_evidence = {}, None, {}
    if args.gps_revision:
        try:
            identifier, updated_at = args.gps_revision
            document, snapshot, gps_evidence = load_gps_draft(
                args.document, expected_id=identifier, expected_updated_at=updated_at,
                expected_document_sha256=args.gps_sha256)
        except (OSError, DocumentReview) as error:
            print(json.dumps({'status': 'review', 'reason': str(error) if isinstance(error, DocumentReview)
                              else 'gps_invalid_document'}, ensure_ascii=False, indent=2))
            return
    else:
        document = json.loads(args.document.read_text(encoding='utf-8'), parse_float=Decimal)
    if args.pncp_directory is not None:
        document, evidence = bind_public_facts(document, args.pncp_directory)
    tasks, issues = clauses(document)
    if args.profile:
        settings = json.loads(args.profile.read_bytes())
        runtime = UnifiedKuma.from_profile(args.profile, settings, device=args.device)
        selection = runtime.metadata['technical_draft']
        selected, checkpoint = selection['name'], settings['checkpoint_sha256']
        results = unified_draft(runtime, tasks)
    else:
        model, branch, selected, checkpoint = open_writer(args.parent, args.adapter, args.experiment, args.device, args.writer)
        results = evaluate_with_retry(model, branch, tasks)
    for result in results:
        pending = issues[result['item']]
        result['complete'] = len(result['parts']) == 3 and all(
            part['technical_valid'] for part in result['parts'])
        result['fields_pending_confirmation'] = pending
        result['status'] = 'complete_draft' if result['complete'] and not pending else 'review'
        if result['item'] in evidence:
            result['public_quantity_evidence'] = evidence[result['item']]
        if result['item'] in gps_evidence:
            result['gps_evidence'] = gps_evidence[result['item']]
        for part in result['parts']:
            part.pop('draft')
    output = {'writer': selected, 'checkpoint_sha256': checkpoint, 'items': results}
    if snapshot is not None:
        output['document'] = snapshot
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
