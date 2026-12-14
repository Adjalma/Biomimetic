"""Compare fixed ordering with the saved ranking of complete verified formulations."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from tools.train_gps_workflow_writer import WORDING
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(source, fixtures, output):
    ranked, archive = map(read, (source, fixtures))
    if (not ranked['complete'] or ranked['promoted'] or not ranked['fictional']
            or ranked['fixtures_sha256'] != file_hash(fixtures)):
        raise ValueError('Expected the archived complete formulation scores')
    known = {row['key']: row for row in archive['held']}
    rows = []
    for entry in ranked['cases']:
        fixture = known[entry['key']]
        candidates = WORDING[fixture['group']]
        options = [answer for text in candidates if (answer := render_reply(text, fixture['values'])) is not None]
        if not options:
            raise ValueError('No fixed candidate passed the evidence checks')
        decisions = {'fixed': options[0], **entry['validated']}
        evidence_controls = {
            'missing': sum(render_reply(text, {k: value for k, value in fixture['values'].items() if k != field}) is None
                           for text in candidates for field in fixture['values']),
            'extra': sum(render_reply(text, {**fixture['values'], 'X': 'fictício'}) is None for text in candidates),
        }
        rows.append({'key': entry['key'], 'decisions': decisions, 'accepted': {key: answer in options for key, answer in decisions.items()},
                     'matches_projection': {key: answer == entry['archived_projection']['answer']
                                            for key, answer in decisions.items()}, 'evidence_controls': evidence_controls})
    results = {method: {'accepted': sum(row['accepted'][method] for row in rows),
                        'matches_projection': sum(row['matches_projection'][method] for row in rows)}
               for method in ('fixed', 'base_writer', 'installed_projection')}
    controls = {key: sum(row['evidence_controls'][key] for row in rows) for key in ('missing', 'extra')}
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': ranked['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'fixtures_sha256': file_hash(fixtures), 'results': results, 'controls_rejected': controls,
                          'cases': rows})
    print(results, 'controls rejected', controls, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'fixtures', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
