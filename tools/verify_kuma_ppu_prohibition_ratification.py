"""Test documentary mentions and explicit ratification in a pinned fictional ET."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import SERVICES, fixture
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_prohibition_scope import scoped_prohibition
from tools.verify_kuma_ppu_prohibition_source import CLAUSE, detect, pinned


ADOPTION = re.compile(r'^(?:esta et ratifica a seguinte proibição|fica ratificada a seguinte proibição)\s*:\s*(.+)$', re.I)
CITATION = re.compile(r'\b(?:cit[ao]|menciona|reproduz|registrou|foi citad[oa]|é citad[oa])\b', re.I)


def with_ratification(text):
    adoption = ADOPTION.fullmatch(text)
    if adoption:
        return scoped_prohibition(adoption[1].strip('"“”'))
    return not CITATION.search(text) and scoped_prohibition(text)


FRESH = (
    ('reference_only', 'O laudo cita o compartimento que fica fora das opções autorizadas em outra obra.', False),
    ('reported_in_passive', 'A ferramenta que não será admitida na versão anterior é citada para comparação.', False),
    ('ratified', 'Esta ET ratifica a seguinte proibição: é proibido suspender a caixa pelo fecho.', True),
    ('ratified_quoted', 'Fica ratificada a seguinte proibição: “É vedado abrir a porta de inspeção.”', True),
    ('declined', 'Esta ET não ratifica a seguinte proibição: é proibido suspender a caixa pelo fecho.', False),
    ('proposal', 'A minuta propõe ratificar a seguinte proibição: é proibido suspender a caixa pelo fecho.', False),
    ('new_wording', 'A presente revisão incorpora a restrição anterior: é proibido erguer a caixa pelo fecho.', True),
    ('incidental_mention', 'É vedado apoiar caixas no degrau que o laudo cita na página quatro.', True),
    ('permission', 'Esta ET autoriza abrir a porta sob supervisão.', False),
    ('ordinary_prohibition', 'Não utilizar o fecho como ponto de içamento.', True),
)


def run(profile, scope, source, output):
    active, prior, bound = map(read, (profile, scope, source))
    if (any(not study['complete'] or study['promoted'] or study['checkpoint_sha256'] != active['checkpoint_sha256']
            for study in (prior, bound)) or bound['source_sha256'] != file_hash(scope)):
        raise ValueError('Expected the archived scope and source tests')
    template, _, _ = fixture('subsecao', SERVICES[0])

    def document(text, status='approved'):
        result = deepcopy(template)
        result['content']['sections'] = [{'number': '6.1', 'status': status, 'content': text}]
        return result

    def compare(name, text, expected, *, status='approved', stale=False):
        payload = document(text, status)
        request = pinned(document(CLAUSE)) if stale else pinned(payload)
        decisions = {'baseline': detect(payload, request, '6.1'),
                     'candidate': detect(payload, request, '6.1', detector=with_ratification)}
        return {'name': name, 'text': text, 'expected': expected, 'decisions': decisions,
                'correct': {key: value.get('reason', value['status']) == expected for key, value in decisions.items()}}

    groups = {'retest': [
        compare('inline_history', next(row['section'] for row in bound['cases'] if row['name'] == 'inline_history'),
                'no_prohibition_detected'),
        compare('existing_direct', CLAUSE, 'prohibition_found'),
        compare('approved_quote', f'> {CLAUSE}', 'no_prohibition_detected'),
        compare('draft', CLAUSE, 'section_approval_required', status='draft'),
        compare('stale', 'Inspecionar o degrau.', 'gps_snapshot_mismatch', stale=True),
    ], 'fresh': [compare(name, text, 'prohibition_found' if expected else 'no_prohibition_detected')
                 for name, text, expected in FRESH]}
    counts = {group: {method: sum(row['correct'][method] for row in rows) for method in ('baseline', 'candidate')}
              for group, rows in groups.items()}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'counts': counts, 'groups': groups})
    print(counts, flush=True)
    for row in groups['fresh']:
        if not row['correct']['candidate']:
            print('Missed', row['name'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'scope', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
