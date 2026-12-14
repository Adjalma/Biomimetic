"""Check omissions of explicit coordinated activities in ET/PPU descriptions."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_ppu_description_constraints import explicit_conflicts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_scope_guard_reserve import PATTERNS, action_conflict


HEADS = {**PATTERNS, 'inspection': re.compile(r'\b(?:inspeção|inspecionar|vistoriar|vistoria)\b', re.I),
         'washing': re.compile(r'\b(?:lavar|lavagem)\b', re.I),
         'drying': re.compile(r'\b(?:secar|secagem)\b', re.I),
         'labeling': re.compile(r'\b(?:etiquetar|etiquetagem|rotular|rotulagem)\b', re.I),
         'export': re.compile(r'\b(?:exportar|exportação)\b', re.I)}
COORDINATOR = re.compile(r'\s*(?:;|\be\b|\balém de\b)\s*', re.I)
OPTIONAL = re.compile(r'\b(?:opcional|facultativ[ao]|se solicitado|quando solicitad[ao])\b', re.I)

FRESH = (
    ('Inspecionar as molduras e etiquetar as caixas.', 'Etiquetagem das caixas.', True),
    ('Lavar as placas e depois secar as peças.', 'Lavagem das placas.', True),
    ('Converter os rolos para MP4 e catalogar os vídeos.', 'Catalogar os vídeos e converter os rolos para MP4.', False),
    ('Inspeção dos estojos e rotulagem das bandejas.', 'Vistoriar os estojos e etiquetar as bandejas.', False),
    ('Catalogação dos frascos e rotulagem das embalagens.', 'Catalogação dos frascos em embalagens.', True),
    ('Lavar e secar os suportes de exposição.', 'Secar os suportes de exposição.', True),
    ('Catalogar os rolos e etiquetar quando solicitado.', 'Catalogar os rolos.', False),
    ('Catalogar os rolos e etiquetar as bobinas, atividade opcional.', 'Catalogação dos rolos.', False),
    ('Lavar as placas, secar as peças e embalar o material.', 'Lavar as placas, secar as peças e embalar o material.', False),
    ('Lavar as placas, secar as peças e embalar o material.', 'Lavar as placas e secar as peças.', True),
    ('Fazer a transcrição e redigir uma nota técnica.', 'Registrar por escrito a fala e redigir uma nota técnica.', False),
    ('Converter os arquivos e exportar uma cópia de preservação.', 'Converter os arquivos e enviar uma cópia de preservação.', False),
)


def heads(text):
    required = set()
    for segment in COORDINATOR.split(text):
        if OPTIONAL.search(segment):
            continue
        matches = [(match.start(), key, match[0]) for key, pattern in HEADS.items() if (match := pattern.search(segment))]
        if matches:
            start, key, _ = min(matches)
            if start <= 24:
                required.add(key)
    return required


def assess(left, right, expected):
    plain = explicit_conflicts(left, right) + action_conflict(left, right)
    et, ppu = heads(left), heads(right)
    missing = et - ppu if len(et) > 1 and et & ppu else set()
    revised = plain + (['required_activity_missing'] if missing else [])
    return {'et': left, 'ppu': right, 'expected_conflict': expected, 'baseline': plain, 'candidate': revised,
            'et_activity': sorted(et), 'ppu_activity': sorted(ppu), 'possible_omissions': sorted(missing),
            'baseline_pass': bool(plain) == expected, 'pass': bool(revised) == expected}


def run(source, output):
    previous = read(source)
    if not previous['complete'] or not previous['fictional'] or previous['promoted']:
        raise ValueError('Expected the prior PPU scope reserve')
    original = [assess(row['et'], row['ppu'], row['expected_conflict']) for row in previous['reserve']]
    if [row['baseline_pass'] for row in original] != [row['pass'] for row in previous['reserve']]:
        raise ValueError('The previous scope decisions were not reproduced')
    fresh = [assess(*case) for case in FRESH]
    if {(row['et'], row['ppu']) for row in original} & {(row['et'], row['ppu']) for row in fresh}:
        raise ValueError('New descriptions overlap with the previous reserve')
    results = {'retest': original, 'fresh': fresh}
    totals = {key: {'cases': len(rows), 'baseline': sum(row['baseline_pass'] for row in rows),
                    'candidate': sum(row['pass'] for row in rows),
                    'false_alarms': sum(bool(row['candidate']) and not row['expected_conflict'] for row in rows),
                    'missed_changes': sum(not row['candidate'] and row['expected_conflict'] for row in rows)}
              for key, rows in results.items()}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'uses_model_inference': False,
              'checkpoint_sha256': previous['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'totals': totals, 'results': results}
    write_report(output, report)
    print(totals, flush=True)
    for row in fresh:
        if not row['pass']:
            print(row['et'], '|', row['ppu'], row['possible_omissions'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
