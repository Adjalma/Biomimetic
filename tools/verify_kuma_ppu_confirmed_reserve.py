"""Measure frozen service-local calibration on fresh PPU description families."""

from argparse import ArgumentParser
from pathlib import Path

import torch
from torch import nn

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_description import normalized
from tools.benchmark_kuma_ppu_description_meta import encode
from tools.benchmark_kuma_ppu_pairwise import RESERVE
from tools.benchmark_kuma_ppu_review_calibration import HOLDOUT, assess, family_texts, score_families
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FRESH = (
    ('Lavagem de mostruários com solução neutra antes da desmontagem',
     ('Lavar os mostruários com solução neutra antes de desmontá-los', 'Antes da desmontagem, lavar os mostruários com produto neutro'),
     ('Lavagem de mostruários com solução ácida antes da desmontagem', 'Lavagem de mostruários com solução neutra depois da desmontagem'),
     'Aplicar lavagem neutra nos mostruários previamente à desmontagem', 'Lavar os mostruários com solvente forte antes de desmontar'),
    ('Secagem de mapas por 36 horas sem calor direto',
     ('Secar os mapas durante 36 horas sem aplicar calor diretamente', 'Manter os mapas secando por 36 horas sem fonte de calor direto'),
     ('Secagem de mapas por 32 horas sem calor direto', 'Secagem de mapas por 36 horas sob calor direto'),
     'Deixar secar os mapas por 36 horas sem aquecimento direto', 'Usar soprador quente para secar os mapas por 36 horas'),
    ('Etiquetagem de gavetas com código de coleção e posição',
     ('Colar em cada gaveta uma etiqueta com código da coleção e posição', 'Etiquetar as gavetas informando a posição e o código da coleção'),
     ('Etiquetagem de gavetas só com código de coleção', 'Etiquetagem de caixas com código de coleção e posição'),
     'Identificar as gavetas com etiquetas que indiquem coleção e posição', 'Identificar as gavetas somente pelo nome do responsável'),
    ('Conferência tátil de amostras antes do lacre',
     ('Conferir pelo tato as amostras antes de lacrá-las', 'Antes do lacre, verificar as amostras por inspeção tátil'),
     ('Conferência visual de amostras antes do lacre', 'Conferência tátil de amostras depois do lacre'),
     'Realizar exame tátil das amostras previamente ao lacre', 'Examinar as amostras com lupa antes de lacrar'),
)


def run(profile, source, confirmed, output):
    active, previous, calibration = map(read, (profile, source, confirmed))
    if (not calibration['complete'] or calibration['promoted'] or calibration['source_sha256'] != file_hash(source)
            or calibration['checkpoint_sha256'] != active['checkpoint_sha256'] or set(calibration['arms']) != set(previous['arms'])):
        raise ValueError('Expected the confirmed calibration report for the active release')
    earlier = {normalized(text) for text in family_texts((*RESERVE, *HOLDOUT))}
    for arm in previous['arms'].values():
        earlier.update(normalized(row[key]) for row in arm['retention_before']['rows'] for key in ('et', 'ppu'))
    fresh = family_texts(FRESH)
    canonical = {normalized(text) for text in fresh}
    if len(canonical) != 7 * len(FRESH) or canonical & earlier:
        raise ValueError('Fresh descriptions overlap with earlier families')
    runtime = UnifiedKuma.from_profile(profile, active)
    with runtime.model.active('encoder'):
        vectors = {text: question_vector(runtime.model, text) for text in sorted(fresh)}

    def batch(rows):
        return encode(rows, vectors, True, requirements=True)

    arms = {}
    for name, original in calibration['arms'].items():
        weights = source.with_name(f'{name}.pt')
        if file_hash(weights) != previous['arms'][name]['weights_sha256']:
            raise ValueError(f'Invalid archived classifier: {name}')
        state = torch.load(weights, weights_only=True, map_location='cpu')
        model = nn.Linear(state['state']['weight'].shape[1], 1)
        model.load_state_dict(state['state'], strict=True)
        threshold = state['threshold']
        family_scores = score_families(model, FRESH, batch)
        baseline = assess(family_scores, threshold)
        local = assess(family_scores, threshold, original['fraction'])
        previous_rows = previous['arms'][name]['retention_before']['rows']
        previous_scores = {row['et'] for row in previous_rows}
        applied_references = {row['et'] for row in local['thresholds'] if row['used_local']}
        if previous_scores & applied_references:
            raise ValueError('A local threshold would modify an archived reference')
        arms[name] = {'baseline': baseline, 'local': local, 'fraction': original['fraction'],
                      'protected_references_affected': 0, 'protected_decisions': len(previous_rows)}
        print(name, [(row['accepted_equivalents'], row['false_equivalences']) for row in (baseline, local)], flush=True)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'calibration_sha256': file_hash(confirmed), 'families': FRESH, 'arms': arms})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'confirmed', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
