"""Check the coordinated request prototype on replay and a fresh fictional reserve."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_gps_chat_intents import run
from tools.kuma_gps_chat_coordinated_experiment import route_coordinated
from tools.kuma_gps_chat_mixed_experiment import route_mixed
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


RESERVE = (
    ('Poderia me explicar os campos da seção 6 e preparar a planilha técnica desta revisão?', 'choose_step', 'approved'),
    ('Pode explicar o critério de aceite e abrir a ET para a contratação do acervo?', 'choose_step', 'interview'),
    ('Explique os critérios de medição e elabore a PPU com a revisão aprovada.', 'choose_step', 'approved'),
    ('Explique a unidade de medição. Em seguida, rascunhe a PPU técnica.', 'choose_step', 'approved'),
    ('Poderia explicar como listar as unidades e preencher a planilha técnica corretamente?', 'guide_ppu', 'approved'),
    ('Pode explicar o escopo e o prazo da ET antes da entrevista?', 'guide_et', 'interview'),
    ('Pode explicar o aceite e montar a PPU amanhã?', 'review_only', 'approved'),
    ('Pode explicar o escopo e preparar a PPU quando houver liberação?', 'review_only', 'approved'),
    ('Pode explicar a seção 6 e não monte a PPU por ora?', 'review_only', 'approved'),
    ('O guia diz “preencha a PPU”. Pode explicar essa etapa da ET?', 'review_only', 'approved'),
    ('Gere a PPU com a ET aprovada agora.', 'review_only', 'pending'),
    ('Abra a entrevista da ET da demanda de restauração agora.', 'start_et', 'interview'),
)


def run_comparison(profile, journey, previous, frozen, output):
    archived = read(frozen)
    if (not archived['complete'] or not archived['fictional'] or archived['promoted']
            or archived['source_sha256'] != file_hash(previous) or archived['journey_sha256'] != file_hash(journey)):
        raise ValueError('Expected the archived mixed-intent comparison')
    known = {case['question'].casefold() for row in archived['runs'].values() for case in row['candidate']['cases']}
    held = {question.casefold() for question, _, _ in RESERVE}
    if len(held) != len(RESERVE) or known & held:
        raise ValueError('The reserve must use new questions')
    groups = {label: tuple((case['question'], case['expected'], case['context']) for case in row['candidate']['cases'])
              for label, row in archived['runs'].items()}
    groups['coordinated_reserve'] = RESERVE
    reports = {}
    with TemporaryDirectory() as directory:
        scratch = Path(directory) / 'scratch.json'
        for label, cases in groups.items():
            baseline = run(profile, journey, previous, scratch, hold=True, sample=cases, handler=route_mixed)
            candidate = run(profile, journey, previous, scratch, hold=True, sample=cases, handler=route_coordinated)
            if label in archived['runs'] and baseline != archived['runs'][label]['candidate']:
                raise ValueError(f'The original results changed in {label}')
            paired = zip(baseline['cases'], candidate['cases'], strict=True)
            regressions = [old['question'] for old, new in paired if old['exact'] and not new['exact']]
            reports[label] = {'baseline': baseline, 'candidate': candidate, 'regressions': regressions}
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'scope': 'GPS dialogue prototype without model inference or GPS writes.',
              'checkpoint_sha256': archived['checkpoint_sha256'], 'frozen_sha256': file_hash(frozen), 'runs': reports}
    write_report(output, report)
    print({label: (row['baseline']['exact'], row['candidate']['exact'], len(row['regressions']),
                   row['candidate']['unexpected_actions']) for label, row in reports.items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'frozen', 'output'):
        parser.add_argument(name, type=Path)
    run_comparison(**vars(parser.parse_args()))
