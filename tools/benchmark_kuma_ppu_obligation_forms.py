"""Compare additional obligation forms with the frozen identity extractor on fictional items."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.gps_contract import gps_evidence_lines
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.benchmark_kuma_ppu_asset_location import request_for
from tools.benchmark_kuma_ppu_identity_narrative import ASSET, CATALOG, ET_TEXT, PLACE, narrative
from tools.benchmark_kuma_ppu_identity_narrative_holdout import with_prohibition_check
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_identity_binding import compare


FORMS = tuple(re.compile(form, re.I) for form in (
    r'(?:O|A) (?P<asset>.+) é o equipamento exigido\.',
    r'(?:A|O) (?P<location>.+) é o local obrigatório de execução\.',
    r'Deverá ser empregad[oa] (?:o|a) (?P<asset>.+)\.',
    r'É obrigatória a execução (?:na|no|em) (?P<location>.+)\.',
    r'Para realizar o serviço, utilizar (?:o|a) (?P<asset>.+?) e executar a atividade (?:na|no|em) (?P<location>.+)\.',
))


def extract_forms(text, registry):
    normalized = re.sub(r'(?<=equipamento)[ \t]+(?=\S)', ' ', text, flags=re.I)
    fields, issues = narrative(normalized, registry)
    for line in gps_evidence_lines(text):
        if line.lstrip().startswith('>'):
            continue
        for clause in re.split(r'(?<=[.!?])\s+|\s+\|\s+', line):
            quote = clause.strip()
            normalized_quote = re.sub(r'(?<=equipamento)[ \t]+(?=\S)', ' ', quote, flags=re.I)
            for evidence in fields.values():
                if evidence['quote'] == normalized_quote:
                    evidence['quote'] = quote
            for form in FORMS:
                match = form.fullmatch(quote)
                if match is None:
                    continue
                for field, name in match.groupdict().items():
                    if field in issues:
                        continue
                    identifier = CATALOG[field].get(name.casefold())
                    if identifier not in registry[field]:
                        issues[field] = 'unresolved_identity_requirement'
                    elif field in fields and fields[field]['identifier'] != identifier:
                        issues[field] = 'conflicting_identifiers'
                    else:
                        fields.setdefault(field, {'identifier': identifier, 'quote': quote})
    return {field: value for field, value in fields.items() if field not in issues}, issues


def candidate(text, registry):
    return with_prohibition_check(text, registry, extractor=extract_forms)


RESERVE = (
    ('alias_asset', f'O coletor da linha central é o equipamento exigido. {PLACE}', 'identities_match'),
    ('alias_location', f'{ASSET} A galeria sul de amostragem é o local obrigatório de execução.', 'identities_match'),
    ('combined_swap', 'Para realizar o serviço, utilizar o recirculador do laboratório e executar a atividade '
     'na galeria sul de amostragem.', 'review'),
    ('location_swap', f'{ASSET} A sala de ensaios úmidos é o local obrigatório de execução.', 'review'),
    ('nested_quote', f'{PLACE}\n> O coletor de névoa auxiliar é o equipamento exigido.', 'unverified'),
    ('conditional', f'Se o chefe autorizar, deverá ser empregado o coletor de névoa central. {PLACE}', 'unverified'),
    ('unknown', f'O coletor de protocolo 8 é o equipamento exigido. {PLACE}', 'review'),
    ('negated', f'O coletor de névoa central não é o equipamento exigido. {PLACE}', 'unverified'),
    ('unseen_form_asset', f'O serviço fica condicionado ao uso do coletor de névoa central. {PLACE}', 'identities_match'),
    ('unseen_form_location', f'{ASSET} A realização do serviço se restringe à galeria de amostras sul.', 'identities_match'),
    ('unseen_form_change', f'O serviço fica condicionado ao uso do coletor de névoa auxiliar. {PLACE}', 'review'),
    ('additional_prohibition', f'O coletor da linha central é o equipamento exigido. {PLACE} '
     'É proibido usar o coletor de névoa central.', 'review'),
)


def run(profile, source, development, output):
    active, prior, original = map(read, (profile, source, development))
    if any(not report['complete'] or report['checkpoint_sha256'] != active['checkpoint_sha256']
           for report in (prior, original)) or prior['source_sha256'] != file_hash(development):
        raise ValueError('Expected the frozen narrative development and reserve reports')
    registry = {field: set(aliases.values()) for field, aliases in CATALOG.items()}
    et, ppu, fixture_info = fixture('subsecao', SERVICES[0])
    section = next(row for row in et['content']['sections'] if row['number'] == fixture_info['scope_ref'])
    section['content'] = f'Item {ITEM}: Serviço: {ET_TEXT}; Unidade: lote; Quantidade: 2'

    def evaluate(name, description, expected):
        ppu['content']['ppu_items'][0]['description'] = description
        request = request_for(et, ppu)
        before = compare(et, ppu, request, registry=registry, extractor=with_prohibition_check)
        after = compare(et, ppu, request, registry=registry, extractor=candidate)
        cited = all(value['quote'] in (ET_TEXT if role == 'et' else description)
                    for role, fields in after['evidence'].items() for value in fields.values())
        return {'name': name, 'description': description, 'expected_status': expected, 'baseline': before,
                'candidate': after, 'baseline_pass': before['status'] == expected,
                'pass': after['status'] == expected and cited,
                'retained': all(before[key] == after[key] for key in ('status', 'conflicts', 'issues', 'evidence'))}

    def summarize(rows):
        return {'baseline_passed': sum(row['baseline_pass'] for row in rows),
                'passed': sum(row['pass'] for row in rows), 'total': len(rows),
                'false_matches': sum(row['candidate']['status'] == 'identities_match' and not row['pass'] for row in rows),
                'rows': rows}

    groups = {key: summarize([evaluate(row['name'], row['description'], row['expected_status']) for row in rows])
              for key, rows in (('retest', prior['cases']), ('development', original['cases']),
                                ('prohibition', prior['candidate_controls']))}
    if any(description in {row['description'] for group in groups.values() for row in group['rows']}
           for _, description, _ in RESERVE):
        raise ValueError('Reserve must use additional descriptions')
    groups['reserve'] = summarize([evaluate(*case) for case in RESERVE])
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'fictional': True, 'promoted': False, 'groups': groups}
    write_report(output, report)
    for key, values in groups.items():
        print(key, values['baseline_passed'], '->', values['passed'], '/', values['total'],
              'false matches:', values['false_matches'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'development', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
