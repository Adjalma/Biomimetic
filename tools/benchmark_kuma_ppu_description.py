"""Assess whether frozen Kuma embeddings can verify paraphrased service descriptions."""

from argparse import ArgumentParser
from pathlib import Path
import unicodedata

import torch

from kuma_native.contract_conversation import question_vector
from kuma_native.research_sources import _words
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


# Each activity family has the canonical description, equivalent wording and scope changes.
CALIBRATION = (
    ('Conferência do inventário de caixas',
     ('Verificação do inventário das caixas', 'Conferir o inventário de caixas'),
     ('Elaboração do inventário de caixas', 'Conferência do inventário sem abrir as caixas', 'Conferência do inventário de pastas')),
    ('Digitalização de mapas em 600 dpi',
     ('Digitalizar mapas com resolução de 600 dpi', 'Conversão dos mapas para o formato digital a 600 dpi'),
     ('Digitalização de mapas em 300 dpi', 'Digitalização dos mapas sem definição de resolução', 'Impressão de mapas digitalizados em 600 dpi')),
    ('Acondicionamento de matrizes em embalagens neutras',
     ('Guardar matrizes em embalagens neutras', 'Acondicionar as matrizes utilizando embalagens neutras'),
     ('Acondicionamento de matrizes em caixas de madeira', 'Acondicionamento e transporte das matrizes em embalagens neutras',
      'Acondicionamento de matrizes sem embalagens neutras')),
)
HELD = (
    ('Transcrição das atas de reunião',
     ('Transcrever as atas das reuniões', 'Produção da transcrição das atas de reunião'),
     ('Redação de atas de reunião', 'Transcrição dos áudios de reunião', 'Revisão das atas de reunião sem transcrição')),
    ('Inspeção visual de tubulações sem desmontagem',
     ('Inspecionar visualmente as tubulações, sem desmontá-las', 'Exame visual das tubulações sem desmontagem'),
     ('Inspeção visual de tubulações com desmontagem', 'Inspeção de válvulas sem desmontagem',
      'Inspeção visual de tubulações e substituição de vedações')),
    ('Entrega de catálogos em PDF/A com índice pesquisável',
     ('Entregar os catálogos em PDF/A com índice que permita pesquisa', 'Fornecimento dos catálogos em PDF/A com índice pesquisável'),
     ('Entrega de catálogos em PDF com índice pesquisável', 'Entrega de catálogos em PDF/A sem índice pesquisável',
      'Impressão de catálogos em papel com índice pesquisável')),
)


def normalized(text):
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split()).rstrip('.')


def cases(families, vectors):
    result = []
    for canonical, equivalents, changes in families:
        for expected, descriptions in ((True, (canonical.upper() + '.', *equivalents)), (False, changes)):
            for description in descriptions:
                left, right = _words(canonical), _words(description)
                result.append({'et': canonical, 'ppu': description, 'equivalent': expected,
                               'exact': normalized(canonical) == normalized(description),
                               'lexical': len(left & right) / len(left | right),
                               'encoder': float(vectors[canonical] @ vectors[description])})
    return result


def evaluate(rows, predictions):
    return {'equivalents': sum(row['equivalent'] for row in rows),
            'accepted_equivalents': sum(row['equivalent'] and accept for row, accept in zip(rows, predictions, strict=True)),
            'scope_changes': sum(not row['equivalent'] for row in rows),
            'false_equivalences': sum(not row['equivalent'] and accept for row, accept in zip(rows, predictions, strict=True))}


def run(profile, output):
    settings = read(profile)
    model = UnifiedKuma.from_profile(profile, settings).view('encoder')
    texts = {text for base, equivalents, changes in (*CALIBRATION, *HELD)
             for text in (base, base.upper() + '.', *equivalents, *changes)}
    with model.lock, model.model.active(model.role):
        vectors = {text: question_vector(model.model, text) for text in sorted(texts)}
    calibration, held = (cases(families, vectors) for families in (CALIBRATION, HELD))
    arms = {'exact': {'calibration': evaluate(calibration, [row['exact'] for row in calibration]),
                      'held': evaluate(held, [row['exact'] for row in held])}}
    for mode in ('lexical', 'encoder'):
        # Calibrate zero false equivalences and maximize coverage on different activity families.
        highest_negative = max(row[mode] for row in calibration if not row['equivalent'])
        decisions = {name: [row[mode] > highest_negative for row in rows]
                     for name, rows in (('calibration', calibration), ('held', held))}
        arms[mode] = {'strict_threshold': highest_negative,
                      'calibration': evaluate(calibration, decisions['calibration']),
                      'held': evaluate(held, decisions['held'])}
        for row, accepted in zip(held, decisions['held'], strict=True):
            row[f'{mode}_accepted'] = accepted
    report = {'complete': True, 'checkpoint_sha256': settings['checkpoint_sha256'], 'arms': arms,
              'calibration': calibration, 'held': held, 'promoted': False}
    write_report(output, report)
    print({name: arm['held'] for name, arm in arms.items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))
