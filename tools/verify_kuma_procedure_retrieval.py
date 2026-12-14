"""Compare lexical and neural retrieval of the local GPS procedure notes."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.research_sources import obsidian_passages, ranked_passages
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


RESERVED = (
    ('entrevista.md', 'O solicitante informou algo incompatível com o que já recebeu validação. Como resolvo antes de redigir?'),
    ('secoes.md', 'Em quais partes da especificação devo voltar a descrever o objeto?'),
    ('referencias.md', 'Achei a sigla de um padrão, mas desconheço se a versão ainda se aplica. Devo incluí-la?'),
    ('parcelas.md', 'A emissão do certificado precisa de uma linha própria ou fica dentro da capacitação?'),
    ('financeiro.md', 'No arquivo para a equipe técnica posso inserir as cifras e os vencimentos?'),
    ('medicao.md', 'A fiscalização recusou uma entrega. Onde encontro orientação para documentar essa situação?'),
    ('divergencias-quantitativos.md', 'A planilha e a especificação dizem coisas diferentes sobre quantos lotes contratar. Qual conferência faço?'),
    ('historico.md', 'Posso copiar o endereço de um serviço do ano anterior sem pedir validação ao solicitante atual?'),
    ('auditoria.md', 'Antes de corrigir um problema grave, como mantenho evidência do documento que recebi?'),
    ('quantidades.md', 'Tenho a duração das aulas em horas. Como mantenho as turmas como unidade do orçamento?'),
)


def ranking(scores, names):
    return sorted(names, key=lambda name: (-scores[name], name))


@torch.inference_mode()
def run(profile, notes, initial, output):
    active, original = map(read, (profile, initial))
    notes_sha = {path.name: file_hash(path) for path in sorted(notes.glob('*.md'))}
    if not original['complete'] or notes_sha != original['notes_sha256']:
        raise ValueError('Original note files do not match')
    runtime = UnifiedKuma.from_profile(profile, active)
    passages = tuple(obsidian_passages(notes))
    names = [passage.reference for passage in passages]
    if len(names) != len(set(names)) or set(names) != set(notes_sha):
        raise ValueError('Expected one citable passage per note')
    known = [(row['expected'][0], row['question']) for row in original['cases']
             if len(row['expected']) == 1 and row['expected'][0].endswith('.md')]
    if {question.strip().casefold() for _, question in known} & {question.strip().casefold() for _, question in RESERVED}:
        raise ValueError('Reserved questions overlap with previous questions')

    rows = []
    with runtime.model.active('encoder'):
        embedded = torch.stack([question_vector(runtime.model, f'{part.title}\n{part.text}') for part in passages])
        for split, cases in (('retest', known), ('reserved', RESERVED)):
            for expected, question in cases:
                lexical = dict.fromkeys(names, 0)
                lexical.update({passage.reference: score for score, passage in ranked_passages(question, passages)})
                neural = dict(zip(names, (embedded @ question_vector(runtime.model, question)).tolist(), strict=True))
                ordered = {'lexical': ranking(lexical, names), 'neural': ranking(neural, names)}
                ranks = {name: sum(1 / (6 + order.index(name)) for order in ordered.values()) for name in names}
                ordered['combined'] = ranking(ranks, names)
                row = {'split': split, 'expected': expected, 'question': question, 'ranks': {
                    mode: order.index(expected) + 1 for mode, order in ordered.items()}, 'rankings': ordered,
                    'lexical_scores': lexical, 'neural_scores': neural}
                rows.append(row)
                print(split, expected, row['ranks'], flush=True)
    metrics = {}
    for split in ('retest', 'reserved'):
        subset = [row for row in rows if row['split'] == split]
        metrics[split] = {'cases': len(subset), 'modes': {mode: {
            'top1': sum(row['ranks'][mode] == 1 for row in subset),
            'top3': sum(row['ranks'][mode] <= 3 for row in subset)} for mode in ('lexical', 'neural', 'combined')}}
    write_report(output, {'complete': True, 'promoted': False, 'fixed_notes': True, 'uses_model_inference': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(initial),
                          'notes_sha256': notes_sha, 'metrics': metrics, 'cases': rows})
    print(metrics, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'notes', 'initial', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
