"""Measure exact evidence recovered from fictional ET and PPU export layouts."""

import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from decimal import Decimal
import json
from pathlib import Path

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import ET_SECTION_CODES, canonical_gps_unit, gps_document_sha256
from kuma_native.gps_workflow import audit_gps_workflow
from tools.benchmark_public_procedure_overlay import NAMES, checked_contract
from tools.train_procedure_staircase import write_report

STAMP = '2026-12-13T15:00:00Z'
ITEM = '2.04'
SCOPE = ('Item', 'Serviço', 'Unidade', 'Quantidade')
MEASURE = ('Item', 'Unidade', 'Evento', 'Evidência', 'Aceite')
SERVICES = (
    ('transcrição de atas do acervo', 'turma', '8', 11, 'ata de entrega rubricada'),
    ('indexação de mapas históricos', 'unidade', '12', 12, 'planilha do catálogo validada'),
    ('restauração de suportes de exposição', 'lote', '5', 5, 'relatório de inspeção completo'),
    ('conservação de mosaicos didáticos', 'm²', '2,5', 2.5, 'mapa das áreas executadas'),
)
LAYOUTS = {
    'linha': (None, None),
    'tabela': (SCOPE, MEASURE),
    'reordenada': (('Quantitativo', 'Item', 'Descrição do serviço', 'Unidade'),
                   ('Evidência de medição', 'Unidade de medição', 'Evento de medição', 'Condição de aceite', 'Item')),
    'negrito': (tuple(f'**{name}**' for name in SCOPE), tuple(f'**{name}**' for name in MEASURE)),
    'abreviada': (('Nº do item', 'Descrição', 'Unid.', 'Qtd.'),
                  ('Nº do item', 'Unid.', 'Evento', 'Comprovante', 'Condição de aceite')),
    'rotulos_estendidos': (('Código do item', 'Atividade', 'Unidade de medida', 'Quantidade estimada'),
                           ('Código do item', 'Unidade de medida', 'Marco de medição',
                            'Documento comprobatório', 'Critério de aceite')),
    'sublinhado': (tuple(f'__{name}__' for name in SCOPE), tuple(f'__{name}__' for name in MEASURE)),
    'subsecao': (SCOPE, MEASURE),
}


def table(headers, values):
    def line(cells):
        return '| ' + ' | '.join(cells) + ' |'

    row = line(values)
    return '\n'.join((line(headers), line(['---'] * len(headers)), row)), row


def fixture(layout, service):
    label, unit, quantity, proposed, receipt = service
    scope_headers, measure_headers = LAYOUTS[layout]
    event = 'vistoria da entrega'
    acceptance = 'registro validado pela fiscalização'
    if scope_headers is None:
        scope = scope_quote = f'Item {ITEM}: Serviço: {label}; Unidade: {unit}; Quantidade: {quantity}'
        measure = measure_quote = (
            f'Medição do item {ITEM}: Unidade: {unit}; Evento: {event}; Evidência: {receipt}; Aceite: {acceptance}'
        )
    else:
        scope_values = (ITEM, label, unit, quantity)
        measure_values = (ITEM, unit, event, receipt, acceptance)
        if layout == 'reordenada':
            scope_values = quantity, ITEM, label, unit
            measure_values = receipt, unit, event, acceptance, ITEM
        scope, scope_quote = table(scope_headers, scope_values)
        measure, measure_quote = table(measure_headers, measure_values)
    sections = [{'number': str(i), 'status': 'complete', 'content': f'Seção fictícia de {name}.'}
                for i, name in enumerate(ET_SECTION_CODES, 1)]
    scope_ref, measure_ref = ('6.3', '11.4') if layout == 'subsecao' else ('6', '11')
    if layout == 'subsecao':
        sections.extend(({'number': scope_ref, 'status': 'approved', 'content': scope},
                         {'number': measure_ref, 'status': 'approved', 'content': measure}))
    else:
        sections[5]['content'] = scope
        sections[10]['content'] = measure
    et = {'id': 'et-ficticia', 'document_type': 'ET', 'updated_at': STAMP, 'status': 'approved',
          'content': {'contract_number': 'FICTICIO-ACERVO', 'sections': sections}}
    ppu = {'id': 'ppu-ficticia', 'document_type': 'PPU', 'updated_at': STAMP, 'status': 'review',
           'content': {'contract_number': 'FICTICIO-ACERVO', 'ppu_items': [
               {'itemNumber': ITEM, 'estimatedQuantity': proposed, 'unit': unit, 'sourceSection6Excerpt': scope_quote}
           ]}}
    expected = {'item': ITEM, 'status': 'quantity_conflict' if proposed == 11 else 'matched_quantity',
                'service': label, 'et_quantity': quantity, 'ppu_quantity': str(proposed).replace('.', ','),
                'scope_ref': scope_ref, 'scope_quote': scope_quote, 'measurement_ref': measure_ref,
                'measurement_quote': measure_quote, 'event': event, 'receipt': receipt, 'acceptance': acceptance,
                'findings': ['quantity_conflict'] if proposed == 11 else []}
    return et, ppu, expected


def run_audit(et, ppu, *, et_hash=None):
    def version(doc, allowed_hash=None):
        return {'expected_id': doc['id'], 'expected_updated_at': STAMP, 'source': doc['id'] + '.json',
                'expected_document_sha256': allowed_hash or gps_document_sha256(doc)}
    return audit_gps_workflow(et, ppu, et_version=version(et, et_hash), ppu_version=version(ppu))


def summarize(result):
    row, = result['items']
    scope, proposal, measurement = row['et'], row['ppu'], row.get('measurement', {})
    trace = scope.get('quantity', {})
    event = measurement.get('event', {})
    return {'item': row['item'], 'status': row['status'], 'service': scope.get('service', {}).get('text'),
            'et_quantity': trace.get('text'), 'ppu_quantity': proposal.get('quantity', {}).get('text'),
            'scope_ref': trace.get('ref'), 'scope_quote': trace.get('quote'), 'measurement_ref': event.get('ref'),
            'measurement_quote': event.get('quote'), 'event': event.get('text'),
            'receipt': measurement.get('evidence', {}).get('text'),
            'acceptance': measurement.get('acceptance', {}).get('text'),
            'findings': sorted(finding['code'] for finding in result['findings'])}


def controls():
    original, proposal, expected = fixture('tabela', SERVICES[0])

    def edit(number, transform):
        doc = deepcopy(original)
        section = doc['content']['sections'][number - 1]
        section['content'] = transform(section['content'])
        return doc

    code = chr(96) * 3
    fenced = edit(6, lambda source: code + 'markdown\n' + source.replace('| 8 |', '| 799 |') + '\n' + code + '\n' + source)
    quoted = edit(11, lambda source: source + '\n> Medição do item 2.04: Unidade: turma; Evento: exemplo; Evidência: exemplo; Aceite: exemplo')
    repeated = edit(6, lambda source: source + '\n' + expected['scope_quote'])
    pending = edit(11, lambda source: source.replace(expected['receipt'], 'a confirmar'))
    duplicate = edit(6, lambda source: source.replace('Unidade | Quantidade', 'Quantidade | Qtd.'))
    price = edit(6, lambda source: source.replace('Quantidade |', 'Preço unitário |'))
    tampered = edit(6, lambda source: source.replace('| 8 |', '| 82 |'))
    yield 'exemplo_em_bloco', fenced, proposal, None, expected
    yield 'exemplo_citado', quoted, proposal, None, expected
    yield 'item_duplicado', repeated, proposal, None, 'gps_pair_conflicting_et_scope'
    yield 'evidencia_pendente', pending, proposal, None, lambda result: any(
        row['code'] == 'incomplete_measurement' and row['pending_fields'] == ['evidence'] for row in result['findings']
    )
    yield 'cabecalho_repetido', duplicate, proposal, None, 'gps_pair_et_scope_unavailable'
    yield 'preco_como_quantidade', price, proposal, None, 'gps_pair_et_scope_unavailable'
    yield 'mesma_revisao_conteudo_alterado', tampered, proposal, gps_document_sha256(original), 'gps_snapshot_mismatch'


def run(output):
    rows = {}
    for layout in LAYOUTS:
        for slot, service in enumerate(SERVICES, 1):
            et, ppu, expected = fixture(layout, service)
            try:
                actual = summarize(run_audit(et, ppu))
            except DocumentReview as error:
                actual = {'review_reason': str(error)}
            rows[f'{layout}-{slot}'] = {'layout': layout, 'exact': actual == expected,
                                        'expected': expected, 'actual': actual}
    tested_controls = {}
    for name, et, ppu, digest, expected in controls():
        try:
            result = run_audit(et, ppu, et_hash=digest)
            correct = expected(result) if callable(expected) else summarize(result) == expected
        except DocumentReview as error:
            correct = str(error) == expected
        tested_controls[name] = correct
    totals = Counter(rec['layout'] for rec in rows.values() if rec['exact'])
    result = {'scope': 'fictional GPS JSON exports and ET text or Markdown tables',
              'exact': sum(rec['exact'] for rec in rows.values()), 'cases': len(rows),
              'controls_passed': sum(tested_controls.values()), 'controls': tested_controls,
              'by_layout': {name: totals[name] for name in LAYOUTS}, 'results': rows}
    write_report(output, result)
    print({key: result[key] for key in ('exact', 'cases', 'controls_passed', 'by_layout')}, flush=True)
    return result


def evaluate_public_items(directory, output):
    """Use verified public quantities and units with explicitly fictional ET/PPU text."""
    manifest = json.loads((directory / 'manifest.json').read_bytes())
    rows = []
    layouts = ('negrito', 'abreviada', 'rotulos_estendidos', 'sublinhado')
    for notice in NAMES:
        published = checked_contract(directory, notice, manifest[notice])
        keys = sorted(published)
        for slot, index in enumerate(dict.fromkeys((0, len(keys) // 2, len(keys) - 1))):
            identifier = keys[index]
            evidence = published[identifier]
            amount = evidence['quantity'].text
            unit = evidence['unit'].text
            decimal = Decimal(amount.replace(',', '.'))
            for change, delta in (('equivalente', Decimal(0)), ('proposta_alterada', Decimal('0.5'))):
                proposal = decimal + delta
                layout = layouts[(slot + len(rows) // 2) % len(layouts)]
                scope = ('conferência fictícia de itens publicados', unit, amount, proposal, 'registro fictício de vistoria')
                et, ppu, expected = fixture(layout, scope)
                expected['status'] = 'quantity_conflict' if delta else 'matched_quantity'
                expected['findings'] = ['quantity_conflict'] if delta else []
                item = ppu['content']['ppu_items'][0]
                item['estimatedQuantity'] = int(proposal) if proposal == int(proposal) else float(proposal)
                expected['ppu_quantity'] = str(item['estimatedQuantity']).replace('.', ',')
                measured = summarize(run_audit(et, ppu))
                rows.append({'notice': notice, 'published_item': identifier, 'change': change, 'layout': layout,
                             'sources': {key: asdict(value) for key, value in evidence.items()},
                             'exact': expected == measured, 'measured': measured, 'expected': expected})
    result = {'scope': 'Official PNCP amounts and units in fictional ET/PPU overlays',
              'notices': len(NAMES), 'cases': len(rows), 'exact': sum(item['exact'] for item in rows), 'records': rows}
    write_report(output, result)
    print({key: result[key] for key in ('cases', 'exact', 'notices')}, flush=True)
    return result


def evaluate_linked_items(output):
    """Exercise coexistence of ambiguous amounts, nearby identifiers and missing acceptance."""
    cases = []
    for layout in ('negrito', 'abreviada', 'rotulos_estendidos', 'sublinhado'):
        case_scope, case_measure = LAYOUTS[layout]
        et, ppu, _ = fixture(layout, SERVICES[0])
        rows = (
            ('2.04', 'cartografia de campo', 'lote', '7', 7, 'lote', 'relatório de campo', 'matched_quantity'),
            ('2.4', 'inventário de suprimentos', 'turma', '8', 11, 'turma', 'registro de execução', 'quantity_conflict'),
            ('2.40', 'restauro de peças', 'unidade', '1.250', 1250, 'unidades', 'ata de vistoria', 'quantity_unconfirmed'),
            ('20.4', 'inspeção de estruturas', 'm²', '2,5', 2.5, 'm^2', 'registro fotográfico', 'matched_quantity'),
            ('20.04', 'conferência de instrumentos', 'hora', '4', 4, 'lote', 'a confirmar', 'unit_conflict'),
        )
        by_item = {}
        scope_rows, measurement_rows, proposals = [], [], []
        for code, label, unit, amount, proposed, propose_unit, evidence, status in rows:
            _, scope_quote = table(case_scope, (code, label, unit, amount))
            _, measure_quote = table(case_measure, (code, unit, 'entrega', evidence, 'vistoria validada'))
            scope_rows.append(scope_quote)
            measurement_rows.append(measure_quote)
            proposals.append({'itemNumber': code, 'estimatedQuantity': proposed, 'unit': propose_unit,
                              'sourceSection6Excerpt': scope_quote})
            by_item[code] = {'status': status, 'unit': canonical_gps_unit(unit),
                             'scope_quote': scope_quote, 'measurement_quote': measure_quote}
        sections = et['content']['sections']
        sc, _ = table(case_scope, ('',) * len(case_scope))
        me, _ = table(case_measure, ('',) * len(case_measure))
        sections[5]['content'] = '\n'.join([*sc.splitlines()[:2], *scope_rows])
        sections[10]['content'] = '\n'.join([*me.splitlines()[:2], *reversed(measurement_rows)])
        ppu['content']['ppu_items'] = list(reversed(proposals))
        report = run_audit(et, ppu)
        actual = {row['item']: {'status': row['status'], 'unit': row['et']['unit']['text'],
                                'scope_quote': row['et']['quantity']['quote'],
                                'measurement_quote': row['measurement']['evidence']['quote']}
                  for row in report['items']}
        codes = {(row['item'], row['code']) for row in report['findings']}
        expected_flags = {('2.4', 'quantity_conflict'), ('2.40', 'quantity_unconfirmed'),
                          ('20.04', 'unit_conflict'), ('20.04', 'incomplete_measurement'),
                          ('20.04', 'measurement_unit_conflict')}
        cases.append({'layout': layout, 'exact': actual == by_item and codes == expected_flags,
                      'exact_item_count': sum(actual.get(key) == value for key, value in by_item.items()),
                      'expected': by_item, 'actual': actual, 'findings': report['findings']})
    result = {'cases': len(cases), 'exact': sum(row['exact'] for row in cases),
              'items': sum(len(row['expected']) for row in cases),
              'exact_items': sum(row['exact_item_count'] for row in cases), 'records': cases}
    write_report(output, result)
    print({key: result[key] for key in ('cases', 'exact', 'items', 'exact_items')}, flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--public-items', type=Path)
    mode.add_argument('--linked-items', action='store_true')
    args = parser.parse_args()
    if args.public_items:
        evaluate_public_items(args.public_items, args.output)
    elif args.linked_items:
        evaluate_linked_items(args.output)
    else:
        run(args.output)


if __name__ == '__main__':
    main()
