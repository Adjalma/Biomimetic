"""Verify whether a prohibition cue belongs to the pinned approved ET section."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256, gps_evidence_lines, gps_sections, select_gps_snapshot
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import SERVICES, fixture
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_prohibition_scope import scoped_prohibition


CLAUSE = 'É proibido apoiar as caixas no degrau da estação.'
OTHER = 'Manter a bancada livre durante a conferência.'


def pinned(document):
    return {'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
            'expected_document_sha256': gps_document_sha256(document)}


def detect(payload, request, section_number, *, source='et-ficticia.json', detector=scoped_prohibition):
    try:
        document, snapshot = select_gps_snapshot(payload, source=source, **request)
    except DocumentReview as error:
        return {'status': 'review', 'reason': str(error)}
    if document['document_type'] != 'ET':
        return {'status': 'review', 'reason': 'wrong_document_type'}
    sections = [section for number, section in gps_sections(document['content']) if number == section_number]
    if len(sections) != 1:
        return {'status': 'review', 'reason': 'section_missing_or_ambiguous'}
    section = sections[0]
    if section.get('status') not in ('approved', 'published'):
        return {'status': 'review', 'reason': 'section_approval_required'}
    for line in gps_evidence_lines(section['content']):
        quote = line.strip()
        if not quote or quote.startswith('>'):
            continue
        if detector(quote):
            return {'status': 'prohibition_found', 'reference': section_number, 'quote': quote, 'document': snapshot}
    return {'status': 'no_prohibition_detected', 'reference': section_number, 'document': snapshot}


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['promoted'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the archived prohibition detector evaluation')
    template, _, _ = fixture('subsecao', SERVICES[0])

    def make(main, *, status='approved', history=None):
        document = deepcopy(template)
        document['content']['sections'] = [{'number': '6.1', 'status': status, 'content': main}]
        if history is not None:
            document['content']['sections'].append({'number': '6.2', 'status': 'approved', 'content': history})
        return document

    current = make(CLAUSE)
    cases = (
        ('active', current, pinned(current), 'prohibition_found'),
        ('neighbor', make(OTHER, history=CLAUSE), None, 'no_prohibition_detected'),
        ('quote', make(f'> {CLAUSE}\n{OTHER}'), None, 'no_prohibition_detected'),
        ('code_example', make(f'```text\n{CLAUSE}\n```\n{OTHER}'), None, 'no_prohibition_detected'),
        ('closed_draft', make(CLAUSE, status='draft'), None, 'section_approval_required'),
        ('published', make(CLAUSE, status='published'), None, 'prohibition_found'),
        ('conditional', make('Enquanto durar a pesagem, é proibido apoiar as caixas no degrau.'), None, 'prohibition_found'),
        ('question', make('É proibido apoiar as caixas no degrau?'), None, 'no_prohibition_detected'),
        ('condition_not_applied', make('A equipe pode apoiar as caixas no degrau após a pesagem.'), None,
         'no_prohibition_detected'),
        ('stale_hash', make(OTHER), pinned(current), 'gps_snapshot_mismatch'),
        ('same_active_and_quoted', make(f'> {CLAUSE}\n{CLAUSE}'), None, 'prohibition_found'),
        ('inline_history', make('O boletim cita uma área que fica fora das opções autorizadas de outro contrato.'), None,
         'no_prohibition_detected'),
    )
    results = []
    for name, document, request, expected in cases:
        outcome = detect(document, request or pinned(document), '6.1')
        actual = outcome.get('reason', outcome['status'])
        main = document['content']['sections'][0]['content']
        sourced = (outcome['reference'] == '6.1' and outcome['quote'] in main and
                   outcome['document']['document_sha256'] == gps_document_sha256(document)) if outcome['status'] == 'prohibition_found' else True
        results.append({'name': name, 'expected': expected, 'section': main, 'result': outcome,
                        'pass': actual == expected and sourced})
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'passed': sum(case['pass'] for case in results), 'total': len(results), 'cases': results})
    print(f"Source-scoped decisions: {sum(case['pass'] for case in results)}/{len(results)}", flush=True)
    for case in results:
        if not case['pass']:
            print(case['name'], case['expected'], case['result']['status'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
