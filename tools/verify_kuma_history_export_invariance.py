"""Compare the active writer over two exports of the same verified references."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.gps_interview import FIELDS
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_history_header_experiment import select_history_by_header
from tools.kuma_gps_interview_writer import write_unified_interviews
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_history_header_selection import LABELS, table
from tools.verify_kuma_history_source_selection import raw_line


REFERENCES = (
    ('objeto', 'objectDescription', 'triagem de componentes de calibração', 'reinventário do acervo antigo'),
    ('local', 'serviceLocation', 'Sala Basalto', 'Sala Báltica'),
    ('prazo', 'serviceDuration', '17 dias após a ordem', '19 dias úteis'),
    ('contrato', 'sapContractNumber', '00007132-A', '00007123-A'),
    ('medição', 'measurement', 'recibo T-030 com rubrica', 'ficha T-003'),
    ('referência', 'references', 'ATA-040-2, revisão B', 'ATA-004-2, revisão A'),
)


def run(profile, previous, output):
    active, archive = read(profile), read(previous)
    sha = active['checkpoint_sha256']
    if not archive['complete'] or not archive['fictional'] or archive['promoted'] or archive['checkpoint_sha256'] != sha:
        raise ValueError('Expected the verified header comparison')
    tool = Path(__file__).with_name('kuma_gps_history_header_experiment.py')
    if file_hash(tool) != archive['tool_sha256']:
        raise ValueError('The header selector differs from the archived results')
    demand = 'DEMANDA-FICTICIA-510'
    revision = 'R-016'
    pairs = []
    jobs = []
    for name, field, value, distractor in REFERENCES:
        explicit = [raw_line(demand, 'histórico', revision, field, value, table=False),
                    raw_line(demand, 'histórico', 'R-013', field, distractor, table=False)]
        reordered = table((3, 4, 2, 1, 0), ((demand, 'histórica', revision, FIELDS[field][0], value),
                                                  ('OUTRA-DEMANDA-FICTICIA', 'histórica', revision, FIELDS[field][0], distractor)),
                          LABELS, extra=True)
        pair = {'name': name, 'expected': value, 'distractor': distractor, 'formats': {}}
        for format_name, lines in (('labeled', explicit), ('table', reordered)):
            result = select_history_by_header('\n'.join(lines), field, demand, revision)
            selected = result.get('action', {}).get('historical', {})
            record = {'document': '\n'.join(lines), 'selection': result,
                      'source_preserved': (selected.get('value') == value and selected.get('demand') == demand
                                           and selected.get('revision') == revision and selected.get('quote') in lines)}
            if result.get('status') == 'selected' and result['action']['action'] == 'confirm_historical_reference':
                jobs.append((record, result['action']))
            pair['formats'][format_name] = record
        pairs.append(pair)
    runtime = UnifiedKuma.from_profile(profile, active)
    outputs = write_unified_interviews(runtime, [(action, {'family': 'auditoria de contratação fictícia'})
                                                for _, action in jobs], sha, normalize_history=True)
    for (record, action), result in zip(jobs, outputs, strict=True):
        record['writing'] = result
        record['writing_preserved'] = (result['historical'] == action['historical']
                                       and result['writing'] == 'verified_learned_writer' and 'confirmed' not in result)
    for pair in pairs:
        first, second = pair['formats'].values()
        a, b = (row.get('writing', {}).get('question') for row in (first, second))
        pair['exact'] = (a is not None and a == b and pair['expected'] in a and pair['distractor'] not in a
                         and all(record['source_preserved'] and record.get('writing_preserved')
                                 for record in (first, second)))
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous), 'tool_sha256': file_hash(tool),
              'passed': sum(row['exact'] for row in pairs), 'written': len(outputs), 'pairs': pairs}
    write_report(output, report)
    print(f"Export invariance: {report['passed']}/{len(pairs)} pairs; {len(outputs)} learned responses", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
