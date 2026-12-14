"""Compare frozen note queries and two-example retrieval on fixed manual questions."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.question_selector import lexical_features
from kuma_native.research_sources import obsidian_passages, ranked_passages
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_procedure_retrieval import ranking


SUPPORT = {
    'auditoria.md': ('Como corrijo uma falha grave sem sobrescrever a versão anterior?',
                    'O que entra no registro de uma não conformidade da revisão?'),
    'divergencias-quantitativos.md': ('Os dois documentos calculam volumes diferentes para o mesmo serviço. Como conciliar?',
                                    'Como proceder quando uma planilha usa horas e a especificação usa unidades?'),
    'entrevista.md': ('A área solicitante corrigiu uma informação inicialmente confirmada. Como trato a entrevista?',
                      'O que faço quando o responsável dá uma resposta nova que contradiz o formulário?'),
    'financeiro.md': ('Os dados de custo do serviço podem aparecer no documento entregue à equipe técnica?',
                      'Quais campos monetários deixo sem preencher no arquivo técnico?'),
    'historico.md': ('Posso reaproveitar o local de um contrato antigo num processo novo?',
                     'O código SAP tem zeros iniciais. Como referencio a contratação anterior?'),
    'medicao.md': ('Que evidência comprova uma entrega e quem atesta o serviço?',
                   'Quando a entrega é rejeitada, como a fiscalização registra isso e pede retrabalho?'),
    'parcelas.md': ('Uma atividade acessória vira item próprio de planilha ou integra a entrega?',
                    'Como levar a atividade da seção de escopo para uma linha da PPU?'),
    'quantidades.md': ('Devo transformar as turmas em horas na planilha de quantitativos?',
                       'Como registro o volume físico e a memória de cálculo da carga horária?'),
    'referencias.md': ('Uma edição antiga de um padrão técnico continua válida para citar?',
                       'Que dados verifico antes de referenciar uma norma na especificação?'),
    'secoes.md': ('O que vai em cada parte da estrutura da especificação técnica?',
                   'Em quais capítulos da especificação o objeto precisa aparecer?'),
}

FRESH = (
    ('entrevista.md', 'O gestor mudou o endereço depois que eu anotei a primeira indicação. Qual confirmação peço?'),
    ('secoes.md', 'Onde coloco terceirização, atribuições da empresa e requisitos de pessoal no documento técnico?'),
    ('referencias.md', 'Só tenho o nome da regra técnica e não sei qual edição está em vigor. O que falta confirmar?'),
    ('parcelas.md', 'A impressão das apostilas faz parte da turma ou deve virar uma entrega separada na planilha?'),
    ('financeiro.md', 'O formulário técnico pede o que nas colunas de custo e valor unitário?'),
    ('medicao.md', 'A entrega veio incompleta e o registro foi recusado. Que orientação consulto para o aceite?'),
    ('divergencias-quantitativos.md', 'A planilha diz 14 caixas e a descrição aprovada diz 11. De onde tiro a quantidade correta?'),
    ('historico.md', 'Posso replicar as datas do cadastro do serviço que já terminou para o pedido atual?'),
    ('auditoria.md', 'O parecer encontrou uma falha impeditiva apesar da boa nota. Como guardo o documento antes de corrigir?'),
    ('quantidades.md', 'Como demonstro as horas totais e mantenho os grupos de alunos como unidade de entrega?'),
)


def best_example(vectors, question):
    return (vectors @ question).amax(dim=1).tolist()


@torch.inference_mode()
def run(profile, notes, source, output):
    active, archived = map(read, (profile, source))
    expected_notes = {path.name: file_hash(path) for path in sorted(notes.glob('*.md'))}
    if (not archived['complete'] or archived['checkpoint_sha256'] != active['checkpoint_sha256']
            or archived['notes_sha256'] != expected_notes or set(SUPPORT) != set(expected_notes)):
        raise ValueError('Expected the fixed procedure retrieval evaluation and its notes')
    runtime = UnifiedKuma.from_profile(profile, active)
    names = tuple(SUPPORT)
    known = [(row['split'], row['expected'], row['question'], row['rankings']['lexical'], row['lexical_scores'])
             for row in archived['cases']]
    passages = tuple(obsidian_passages(notes))
    for expected, question in FRESH:
        scores = dict.fromkeys(names, 0)
        scores.update({passage.reference: score for score, passage in ranked_passages(question, passages)})
        known.append(('fresh', expected, question, ranking(scores, names), scores))
    train_questions = {question.strip().casefold() for examples in SUPPORT.values() for question in examples}
    if train_questions & {question.strip().casefold() for _, _, question, _, _ in known}:
        raise ValueError('The two examples overlap with evaluation text')

    rows = []
    modes = ('lexical', 'neural_examples', 'lexical_examples', 'guarded_lexical_examples')
    weights = torch.stack([torch.stack([lexical_features(question) for question in SUPPORT[name]]) for name in names])
    with runtime.model.active('encoder'):
        neural_examples = torch.stack([torch.stack([question_vector(runtime.model, example) for example in SUPPORT[name]])
                                       for name in names])
        for split, expected, question, lexical, raw_scores in known:
            lexical_scores = dict(zip(names, best_example(weights, lexical_features(question)), strict=True))
            neural_scores = dict(zip(names, best_example(neural_examples, question_vector(runtime.model, question)), strict=True))
            lexical_examples = ranking(lexical_scores, names)
            guarded = lexical if raw_scores[lexical[0]] - raw_scores[lexical[1]] >= 2 else lexical_examples
            orders = {'lexical': lexical, 'neural_examples': ranking(neural_scores, names),
                      'lexical_examples': lexical_examples, 'guarded_lexical_examples': guarded}
            rows.append({'split': split, 'question': question, 'expected': expected, 'orders': orders,
                         'ranks': {mode: order.index(expected) + 1 for mode, order in orders.items()}})
            print(split, expected, rows[-1]['ranks'], flush=True)
    metrics = {}
    for split in ('retest', 'reserved', 'fresh'):
        subset = [row for row in rows if row['split'] == split]
        metrics[split] = {'cases': len(subset), 'modes': {mode: {
            'top1': sum(row['ranks'][mode] == 1 for row in subset),
            'top3': sum(row['ranks'][mode] <= 3 for row in subset),
            'lost_lexical_top1': sum(row['ranks']['lexical'] == 1 and row['ranks'][mode] != 1 for row in subset),
            'recovered_lexical_top1': sum(row['ranks']['lexical'] != 1 and row['ranks'][mode] == 1 for row in subset),
        } for mode in modes}}
    write_report(output, {'complete': True, 'promoted': False, 'uses_model_inference': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'notes_sha256': expected_notes, 'support': SUPPORT, 'metrics': metrics, 'cases': rows})
    print(metrics, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'notes', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
