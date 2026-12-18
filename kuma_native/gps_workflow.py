"""Audit aligned ET, PPU and measurement evidence in pinned research exports."""
import argparse
from collections import defaultdict
from dataclasses import asdict
import json
from pathlib import Path
import re
from unicodedata import normalize

from .contract_evaluation import inspect_answer
from .document_evidence import DocumentReview
from .gps_contract import (ET_SECTION_CODES, GPS_MEASUREMENT_FIELDS, _item_quantity, _key, confirmed_gps_unit,
                           format_gps_measurement_fields, gps_evidence_lines, gps_measurement_records, gps_ppu_rows, gps_sections,
                           measurement_value_pending, read_gps_export)
from .gps_quantity_pair import compare_gps_quantity_pair
from .public_procurement import SourceEvidence
from .verified_quantities import read_quantity


_FINANCIAL_FIELDS = {'price','unitprice','totalprice','currency','unitvalue','totalvalue','salary'}
_INCORPORATED_ACTIVITY = re.compile(
    r'^(?:(?:o|a|os|as)\s+)?(?P<activity>[^.;:]{3,110}?)\s+'
    r'(?:está|estão|fica|ficam|foi|foram)\s+incorporad[oa]s?\s+ao\s+item\s+'
    r'(?P<parent>[\d][\da-z]*(?:\.[\d][\da-z]*)*)\.?\s*$', re.I,
)
_ACTIONS = {
    'missing_et_section': 'Complete a seção com fatos confirmados da demanda.',
    'conflicting_et_section': 'Confirme qual redação da seção pertence a esta revisão.',
    'financial_text': 'Remova valores e colunas financeiras do documento técnico.',
    'financial_field': 'Encaminhe os valores à proposta comercial e preserve os dados de medição.',
    'missing_ppu_item': 'Localize na PPU a parcela prevista na seção 6 da ET e confirme sua inclusão.',
    'unanchored_item': 'Confirme se é uma entrega independente e localize a origem na seção 6.',
    'incorporated_activity_separate_ppu': 'Revise a parcela separada da atividade já incorporada ao item principal.',
    'incorporated_activity_conflicting_parents': 'Confirme o item principal da atividade antes de revisar a parcela separada.',
    'unit_conflict': 'Verifique a unidade de medição nas duas fontes antes de confrontar quantidades.',
    'quantity_conflict': 'Corrija a quantidade da PPU com base no quantitativo confirmado da ET.',
    'quantity_unconfirmed': 'Confirme a quantidade e a unidade nas fontes antes de continuar.',
    'missing_ppu_source': 'Vincule o trecho da seção 6 que sustenta esta parcela.',
    'unconfirmed_ppu_source': 'Confirme o trecho da seção 6 que identifica esta mesma parcela.',
    'ppu_description_mismatch': 'Confira a descrição da PPU com o serviço indicado na seção 6 da ET antes de validar esta parcela.',
    'missing_measurement': 'Defina o critério de medição e aceite da parcela na seção 11.',
    'unanchored_measurement': 'Confirme a correspondência desse critério com a linha técnica da PPU.',
    'duplicate_measurement': 'Confirme qual critério representa esta linha e retire a duplicidade.',
    'measurement_unit_conflict': 'Confronte a unidade do critério de medição com o escopo aprovado da ET e a PPU.',
    'incomplete_measurement': 'Confirme unidade, evento, evidência e condição de aceite.',
}
PPU_LINK_BLOCKERS = frozenset({'missing_ppu_source', 'unconfirmed_ppu_source', 'ppu_description_mismatch'})


def _confirmed_sections(content):
    for ref, row in gps_sections(content):
        value = row.get('content')
        if (row.get('status') in (None,'complete','approved','published')
                and isinstance(value,str) and value.strip()):
            yield ref,value


def _normalized(value):
    return ' '.join(value.split())


def _service_description(value):
    return _normalized(normalize('NFC', value)).casefold().rstrip('.')


def _incorporated_activities(sections, scope_items):
    by_activity = defaultdict(dict)
    for ref, texts in sections.items():
        if ref.split('.')[0] != '6' or len(texts) != 1:
            continue
        text, = texts
        for line in gps_evidence_lines(text):
            quote = line.strip()
            match = _INCORPORATED_ACTIVITY.fullmatch(quote)
            if match is None:
                continue
            parent = str(_key(match['parent']))
            if parent in scope_items:
                activity = _service_description(match['activity'])
                by_activity[activity].setdefault(parent, (ref, quote))
    return by_activity


def _quantity_format_review(source, proposal, ppu_source, item):
    issues = {}
    if source and read_quantity(source['text']).status == 'ambiguous_format':
        issues['et'] = {'raw': source['text'], 'status': 'ambiguous_format', 'ref': source['ref'],
                        'source': source['source'], 'quote': source['quote']}
    if proposal is not None:
        number = _item_quantity(proposal)
        if number.status == 'ambiguous_format':
            issues['ppu'] = {'raw': number.raw, 'status': number.status, 'ref': f'Item {item} / quantidade',
                             'source': ppu_source, 'quote': number.raw}
    return issues


def audit_gps_workflow(et_payload, ppu_payload, *, et_version, ppu_version):
    """Explain links and gaps in the three explicitly modeled parts of a technical review."""
    pair = compare_gps_quantity_pair(et_payload,ppu_payload,et_version=et_version,ppu_version=ppu_version)
    et = et_payload.get('document',et_payload)['content']
    ppu = ppu_payload.get('document',ppu_payload)['content']
    et_source, ppu_source = (pair['documents'][role]['source'] for role in ('et','ppu'))
    findings, measure, sections, present = [],defaultdict(list),defaultdict(list),set()
    conflicted_measurements = defaultdict(list)

    def add(code, source, ref, item=None, **details):
        findings.append({'code':code,'item':item,'source':source,'ref':ref,'action':_ACTIONS[code], **details})

    for ref,text in _confirmed_sections(et):
        if text not in sections[ref]:
            sections[ref].append(text)

    for ref, versions in sections.items():
        present.add(ref.split('.')[0])
        conflicting = len(versions) > 1
        if conflicting:
            add('conflicting_et_section',et_source,ref)
        inspections = [inspect_answer('', text, '') for text in versions]
        if any(result['monetary_amount_detected'] or result['price_column_detected'] for result in inspections):
            add('financial_text',et_source,ref)
        if ref.split('.')[0] != '11':
            continue
        for text in versions:
            for values, quote in gps_measurement_records(text):
                identifier = _key(values['item'])
                if not identifier:
                    continue
                item = str(identifier)
                if conflicting:
                    if ref not in conflicted_measurements[item]:
                        conflicted_measurements[item].append(ref)
                    continue
                measure[item].append({
                    name:asdict(SourceEvidence(_normalized(values[name]),quote,et_source,ref))
                    for name in GPS_MEASUREMENT_FIELDS})
    for number, _ in enumerate(ET_SECTION_CODES,1):
        if str(number) not in present:
            add('missing_et_section',et_source,str(number))

    proposal_rows={}
    for row in gps_ppu_rows(ppu):
        key=_key(row.get('itemNumber',row.get('item_number')))
        if not key:
            continue
        item=str(key)
        proposal_rows[item]=row
        if any(name.replace('_','').casefold() in _FINANCIAL_FIELDS and value not in (None,'')
               for name,value in row.items()):
            add('financial_field',ppu_source,f'Item {item}',item)
        description=row.get('description')
        if isinstance(description,str) and inspect_answer('',description,'')['monetary_amount_detected']:
            add('financial_text',ppu_source,f'Item {item} / descrição',item)
    rows=[]
    scope_items = {row['item'] for row in pair['items'] if row['et']}
    incorporated = _incorporated_activities(sections, scope_items)
    for item, proposals in measure.items():
        if item not in proposal_rows and item not in scope_items:
            add('unanchored_measurement',et_source,proposals[0]['unit']['ref'],item)
    for item, references in conflicted_measurements.items():
        for ref in references:
            add('conflicting_et_section',et_source,ref,item)
    for row in pair['items']:
        item, status, source = row['item'],row['status'],row['et'].get('quantity')
        proposal = proposal_rows.get(item)
        source_issue = None
        description_mismatch = False
        if source and proposal is not None:
            excerpt = proposal.get('sourceSection6Excerpt')
            if not isinstance(excerpt, str) or not excerpt.strip():
                source_issue = 'missing_ppu_source'
            elif _normalized(excerpt) != _normalized(source['quote']):
                source_issue = 'unconfirmed_ppu_source'
            description = proposal.get('description')
            service = row['et']['service']['text']
            description_mismatch = bool(isinstance(description, str) and description.strip()
                                        and _service_description(description) != _service_description(service))
        if status != 'matched_quantity':
            ref=source['ref'] if source else f'Item {item}'
            action = _ACTIONS[status]
            details = {}
            if status == 'quantity_conflict' and (source_issue or description_mismatch):
                action = 'Confirme o vínculo da PPU com a revisão da ET antes de corrigir o quantitativo.'
            if status == 'quantity_unconfirmed' and (issues := _quantity_format_review(source, proposal, ppu_source, item)):
                mentions = ' e '.join(f'“{entry["raw"]}” na {role.upper()}' for role, entry in issues.items())
                action = f'Confirme o separador decimal ou de milhar de {mentions} antes de comparar o quantitativo.'
                details['quantity_review'] = issues
            add(status,et_source if source else ppu_source,ref,item,action=action,**details)
        if proposal is not None and status == 'unanchored_item':
            description = proposal.get('description')
            if isinstance(description, str) and (match := incorporated.get(_service_description(description))):
                if len(match) == 1:
                    (parent, (ref, quote)), = match.items()
                    add('incorporated_activity_separate_ppu', et_source, ref, item, parent_item=parent, quote=quote,
                        action=f'A seção {ref} incorpora essa atividade ao item {parent}. Revise a parcela separada na PPU.')
                else:
                    candidates = [{'parent_item': parent, 'ref': ref, 'quote': quote, 'source': et_source}
                                  for parent, (ref, quote) in sorted(match.items())]
                    parents = ', '.join(f"{candidate['parent_item']} (seção {candidate['ref']})" for candidate in candidates)
                    add('incorporated_activity_conflicting_parents', et_source, '6', item, candidates=candidates,
                        action=f'A ET vincula essa atividade aos itens {parents}. '
                               'Confirme o item principal antes de revisar a parcela separada.')
        ppu_unit = row['ppu'].get('unit')
        confirmed_et_unit = confirmed_gps_unit(row['et'].get('unit', {}).get('text'))
        confirmed_ppu_unit = confirmed_gps_unit(ppu_unit['text']) if ppu_unit else None
        if (status == 'quantity_unconfirmed' and confirmed_et_unit and confirmed_ppu_unit
                and confirmed_et_unit != confirmed_ppu_unit):
            add('unit_conflict', ppu_source, ppu_unit['ref'], item)
        if source_issue:
            add(source_issue,ppu_source,f'Item {item} / trecho da ET',item)
        if description_mismatch:
            add('ppu_description_mismatch', ppu_source, f'Item {item} / descrição', item,
                et_service=row['et']['service'])
        if item in conflicted_measurements:
            rows.append(row)
            continue
        observations=measure[item]
        if item not in proposal_rows and not observations:
            rows.append(row)
            continue
        if len(observations)!=1:
            reason='duplicate_measurement' if observations else 'missing_measurement'
            add(reason,et_source,observations[0]['unit']['ref'] if observations else '11',item)
            rows.append(row)
            continue
        evidence=observations[0]
        pending = [field for field, span in evidence.items() if measurement_value_pending(span['text'])]
        if pending:
            add('incomplete_measurement',et_source,evidence['unit']['ref'],item,pending_fields=pending)
        criterion = evidence['unit']
        confirmed_criterion_unit = confirmed_gps_unit(criterion['text'])
        comparisons = {}
        for role, unit, span in (('et_scope', confirmed_et_unit, row['et'].get('unit')),
                                 ('ppu', confirmed_ppu_unit, ppu_unit)):
            if confirmed_criterion_unit and unit and unit != confirmed_criterion_unit:
                comparisons[role] = span
        if comparisons:
            add('measurement_unit_conflict', et_source, criterion['ref'], item,
                units={'measurement': criterion, **comparisons})
        rows.append({**row,'measurement':evidence})
    return {**pair,'scope':'et_ppu_measurement_checks','items':rows,'sections_present':sorted(present,key=int),
            'status':'review' if findings else 'checks_passed','findings':findings}


def _review_action(finding, *, unit_conflict):
    if finding['code'] == 'quantity_unconfirmed' and unit_conflict and 'quantity_review' not in finding:
        return 'Confirme a quantidade pendente nas fontes.'
    fields = finding.get('pending_fields')
    if not fields:
        return finding['action']
    description = format_gps_measurement_fields(fields)
    return f"Confirme {description} na seção {finding['ref']} da ET."


def format_gps_findings(audit):
    """Render the approved action for every finding, with the evidence references."""
    by_item = defaultdict(list)
    for finding in audit['findings']:
        by_item[finding['item']].append(finding)
    order = dict.fromkeys([None, *(row['item'] for row in audit['items']), *by_item])
    messages = []
    for item in order:
        findings = by_item.get(item)
        if not findings:
            continue
        label = 'Revisão do documento' if item is None else f'Item {item}'
        unit_conflict = any(row['code'] == 'unit_conflict' for row in findings)
        incorporated = any(row['code'] == 'incorporated_activity_separate_ppu' for row in findings)
        actions = ' '.join(dict.fromkeys(
            _review_action(row, unit_conflict=unit_conflict) for row in findings
            if not (incorporated and row['code'] in ('unanchored_item', 'missing_measurement'))
        ))
        references = [{key: row[key] for key in ('code', 'source', 'ref', 'pending_fields', 'units', 'parent_item', 'quote',
                                                'candidates', 'quantity_review', 'et_service')
                       if key in row}
                      for row in findings]
        messages.append({'item': item, 'answer': f'{label}. {actions}', 'references': references})
    return messages


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('et',type=Path)
    parser.add_argument('ppu',type=Path)
    parser.add_argument('--et-revision',nargs=2,required=True,metavar=('DOCUMENT_ID','UPDATED_AT'))
    parser.add_argument('--ppu-revision',nargs=2,required=True,metavar=('DOCUMENT_ID','UPDATED_AT'))
    parser.add_argument('--et-sha256', help='Expected fingerprint of the previously selected ET')
    parser.add_argument('--ppu-sha256', help='Expected fingerprint of the previously selected PPU')
    parser.add_argument('--parecer', action='store_true', help='Group the verified findings into item review notes')
    args=parser.parse_args()

    def version(path, revision, digest):
        return {'expected_id':revision[0],'expected_updated_at':revision[1],'source':str(path),
                'expected_document_sha256':digest}

    try:
        result=audit_gps_workflow(read_gps_export(args.et),read_gps_export(args.ppu),
                                  et_version=version(args.et,args.et_revision,args.et_sha256),
                                  ppu_version=version(args.ppu,args.ppu_revision,args.ppu_sha256))
        if args.parecer:
            result['review_notes'] = format_gps_findings(result)
    except (OSError, DocumentReview) as error:
        result={'status':'review','reason':str(error) if isinstance(error,DocumentReview) else 'gps_invalid_document'}
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
