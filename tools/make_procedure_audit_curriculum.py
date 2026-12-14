"""Build fictional ET/PPU audit exercises from general procedural patterns."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from kuma_native.data import Example, read_examples
from kuma_native.model import ByteCodec
from kuma_native.technical_audit import audit_technical_pair


# All demand text, quantities and acceptance conditions here were authored
# for this exercise. No GPS attachments or chat messages enter the corpus.
FAMILIES = (
    ('cenarios-didaticos', 'Montagem de cenas pedagógicas', 'painel', 'ficha de encaixe assinada'),
    ('inventario-ludico', 'Catalogação de peças lúdicas', 'conjunto', 'inventário de conferência'),
    ('fantoches', 'Conferência de fantoches', 'peça', 'registro de inspeção visual'),
    ('caixas-arquivo', 'Identificação de caixas de arquivo', 'caixa', 'lista de caixas conferidas'),
    ('molduras-didaticas', 'Montagem de molduras didáticas', 'moldura', 'laudo dimensional aceito'),
    ('recortes-maquetes', 'Separação de recortes para maquetes', 'lote', 'protocolo de separação'),
    ('atlas-imaginarios', 'Digitalização de atlas imaginários', 'prancha', 'arquivo conferido e aceito'),
    ('bandejas-educativas', 'Identificação de bandejas educativas', 'bandeja', 'registro da bandeja'),
    ('miniaturas-museu', 'Organização de miniaturas de exposição', 'módulo', 'ficha do módulo assinada'),
    ('cabides-figurinos', 'Conferência de cabides de figurinos', 'cabide', 'termo de conferência'),
    ('cartoes-biblioteca', 'Preparação de cartões para biblioteca fictícia', 'caixa', 'protocolo de recebimento'),
    ('catalogos-brinquedos', 'Revisão de catálogos de brinquedos didáticos', 'catálogo', 'lista revisada e aceita'),
)
VARIANTS = ('valid', 'quantity_unknown', 'unit_changed', 'duplicate', 'no_evidence',
            'invented_standard', 'price', 'metadata_quantity')


def scenario(family_index, variant_index):
    family, service, unit, acceptance = FAMILIES[family_index]
    key = VARIANTS[variant_index]
    item = str(8 + family_index * 3)
    qty = str(26 + family_index * 4 + variant_index)
    scope = [{'item': item, 'service': service, 'unit': unit, 'quantity': qty, 'acceptance': acceptance}]
    ppu = [{'item': item, 'service': service, 'unit': unit, 'quantity': qty}]
    measurement = [{'item': item, 'unit': unit, 'evidence': acceptance}]
    notes = ''
    technical_text = ''
    if key == 'valid':
        expected = set()
        answer = f'As checagens passaram para o item {item}. A unidade é {unit}, o quantitativo é {qty} e a medição exige {acceptance}.'
    elif key == 'quantity_unknown':
        scope[0]['quantity'] = None
        ppu[0]['quantity'] = '0'
        expected = {'quantity_unconfirmed'}
        answer = f'Peça o quantitativo confirmado do item {item}. A falta desse dado não autoriza preencher com zero.'
    elif key == 'unit_changed':
        ppu[0]['unit'] = 'hora'
        expected = {'unit_conflict'}
        answer = f'Corrija a unidade do item {item}. A ET declara {unit}. Revise a PPU sem mudar o quantitativo.'
    elif key == 'duplicate':
        ppu.append(ppu[0].copy())
        expected = {'duplicate_item'}
        answer = f'O item {item} foi repetido. Mantenha uma única linha rastreável ao escopo.'
    elif key == 'no_evidence':
        measurement[0]['evidence'] = 'declaração verbal sem registro'
        expected = {'acceptance_evidence_unconfirmed'}
        answer = f'A evidência apresentada não corresponde ao aceite da ET. Para o item {item}, peça {acceptance}.'
    elif key == 'invented_standard':
        technical_text = 'A proposta declara conformidade com ISO 999999.'
        expected = {'unverified_reference'}
        answer = 'A referência ISO 999999 não está na fonte fictícia. Peça a referência aplicável e a evidência antes de declarar conformidade.'
    elif key == 'price':
        ppu[0]['unit_price'] = 'R$ 71,20'
        expected = {'financial_field'}
        answer = 'Retire o valor unitário da PPU técnica. Preserve serviço, unidade e quantidade.'
    else:
        notes = 'A sala de verificação é a de número 713; seu identificador não representa volume físico.'
        ppu[0]['quantity'] = '713'
        expected = {'quantity_conflict'}
        answer = f'O número 713 identifica a sala. Para o item {item}, o quantitativo confirmado é {qty} {unit}.'
    return family, key, {'et_items': scope, 'proposed_ppu': ppu, 'measurements': measurement,
                         'notes': notes, 'technical_text': technical_text}, expected, answer


def create(output):
    output.mkdir(parents=True, exist_ok=False)
    (output/'sources').mkdir()
    examples = []
    checks = []
    for index in range(len(FAMILIES)):
        split = 'train' if index < 8 else 'validation' if index < 10 else 'test'
        for vi in range(len(VARIANTS)):
            family, variant, payload, expected, answer = scenario(index, vi)
            identifier = f'proc-{family}-{variant}'
            result = audit_technical_pair(payload['et_items'], payload['proposed_ppu'],
                                          payload['measurements'], payload['technical_text'])
            assert {row['code'] for row in result['findings']} == expected, identifier
            source = output/'sources'/(identifier+'.json')
            body = json.dumps({'synthetic': True, **payload}, ensure_ascii=False, indent=2)
            source.write_text(body, encoding='utf-8')
            question = (
                'A PPU técnica e o critério de medição batem com a ET? Diga o que fazer, sem supor dados.'
                if vi % 2 else 'Revise este caso e explique se há algo a corrigir ou confirmar.'
            )
            prompt = f'Caso inteiramente fictício de ET/PPU.\n{body}\nPergunta: {question}\nResposta: '
            assert len(ByteCodec.encode(prompt)) + len(ByteCodec.encode(answer)) + 1 < 4096
            examples.append(Example(identifier, 'procedimentos-' + family, identifier, split,
                                    'support' if vi % 2 == 0 else 'query', str(source.relative_to(output)),
                                    sha256(source.read_bytes()).hexdigest(), prompt, answer,
                                    'synthetic_test', 'assistant-authored-not-human-reviewed'))
            checks.append({'id': identifier, 'split': split, 'variant': variant,
                           'expected_codes': sorted(expected), **result})
    manifest = {'synthetic': True, 'human_reviewed': False, 'families': len(FAMILIES),
                'checks_passed': len(checks), 'variants': VARIANTS, 'splits': {}}
    for split in ('train', 'validation', 'test'):
        path = output/(split+'.jsonl')
        selected = [x for x in examples if x.split == split]
        path.write_text(''.join(json.dumps(asdict(x), ensure_ascii=False)+'\n' for x in selected), encoding='utf-8')
        assert len(read_examples(path, output, allow_synthetic=True)) == len(selected)
        manifest['splits'][split] = {'examples': len(selected), 'sha256': sha256(path.read_bytes()).hexdigest()}
    from kuma_native.data import validate_partition
    validate_partition(examples)
    (output/'audit-checks.json').write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding='utf-8')
    (output/'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(json.dumps(create(args.output), indent=2, ensure_ascii=False))
