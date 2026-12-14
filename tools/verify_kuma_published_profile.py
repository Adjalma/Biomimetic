"""Check the user-facing profile and comparison totals against the research archive."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile


def run(research, installer, output):
    with ZipFile(research) as bundle, ZipFile(installer) as installed:
        def data(name):
            return json.loads(bundle.read(name))

        profile = data('perfil-kuma-local.json')
        integrity = data('integridade-antecipada.json')
        promoted = data('liberacao-v3/verificacao.json')
        retention = data('liberacao-v3/retencao.json')
        paired = data('comparacao-metodos-pareados.json')
        lineage = data('liberacao-v3/linhagem-verificada.json')
        if (profile != json.loads(installed.read('perfil-kuma-local.json'))
                or profile['version'] != integrity['version']
                or profile['active_base_parameters'] != integrity['parameters']
                or profile['checkpoint_sha256'] != promoted['artifact']['sha256']
                or profile['checkpoint_sha256'] != retention['sha256']
                or lineage['checkpoint_sha256'] != profile['checkpoint_sha256']
                or integrity['lineage']['active_sha256'] != profile['checkpoint_sha256']
                or integrity['promotion']['method'] != promoted['winner']
                or integrity['promotion']['retention_gate'] != retention['retention_gate']):
            raise ValueError('The published profiles, promoted checkpoint and retention disagree')
        counts = retention['checks']
        retained = len(counts['conversation']) + counts['quantities']['cases'] + sum(
            counts[name][part]['cases'] for name in ('incorporated', 'conflict', 'interview') for part in ('protected', 'corrected'))
        if retained != integrity['installed_kaggle_projection']['paired_retention']['cases']:
            raise ValueError('Published retention count differs from the paired retest')
        ranks = []
        for item in paired['trials']:
            report = data(item['report'])
            rows = data(item['fixtures'])['held']
            if len(rows) != item['cases']:
                raise ValueError('Published reserve differs from the archived cases')
            control_key = 'retention' if 'reference' in report else 'controls'
            scores = {key: arm['held']['correct'] for key, arm in report['arms'].items()}
            if scores != item['correct'] or any(arm[control_key]['changes'] for arm in report['arms'].values()):
                raise ValueError('Published comparison scores or retention differ from the archived results')
            ranks.append({'version': item['version'], 'cases': len(rows), 'base': item['baseline'], **scores})
        result = {'complete': True, 'promoted': False, 'checkpoint_sha256': profile['checkpoint_sha256'],
                  'version': profile['version'], 'parameters': profile['active_base_parameters'],
                  'projection_method': promoted['winner'], 'inherited_tensors': lineage['inherited_exact'],
                  'retained': retained, 'reserve_cases': sum(row['cases'] for row in ranks), 'trials': ranks,
                  'source_digests': {name: sha256(bundle.read(name)).hexdigest() for name in (
                      'perfil-kuma-local.json', 'liberacao-v3/verificacao.json', 'liberacao-v3/retencao.json',
                      'comparacao-metodos-pareados.json', 'liberacao-v3/linhagem-verificada.json')}}
    temporary = output.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(output)
    print(result, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('research', 'installer', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
