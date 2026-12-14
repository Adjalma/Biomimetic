"""Compare learning rules for selecting evidence in fictional ET exports."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.question_selector import lexical_features
from kuma_native.research_sources import _words
from kuma_native.unified import UnifiedKuma
from tools.benchmark_evidence_retrieval_meta import accuracy, train, update
from tools.benchmark_kuma_et_retrieval import index
from tools.benchmark_kuma_et_router import CONTROL_CALIBRATION, CONTROL_HELD, CONTROL_SUPPORT, HELD
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import QUESTIONS, REPLICATION, replication_fixture


AUDIO = (
    'As gravações em rolo estão se degradando e precisam ser preservadas para consulta.',
    'Converter as gravações da fonoteca fictícia e organizar o catálogo sonoro.',
    'Aplicar a instrução de referência AU-31, revisão 4.',
    'Matriz sonora significa a cópia digital integral gravada a partir do rolo.',
    'Local de execução: Estúdio Cedro da Fonoteca Horizonte.',
    'Item 3.01: Serviço: inspeção de rolos; Unidade: lote; Quantidade: 4\n'
    'Item 3.02: Serviço: conversão de gravações; Unidade: lote; Quantidade: 4',
    'Entregar a matriz em WAV de 24 bits com identificação do canal.',
    'Alocar um operador de áudio e um conservador de suportes magnéticos.',
    'Prazo de execução: 17 dias úteis após a emissão da ordem.',
    'É vedada a subcontratação da transferência de áudio.',
    'Medição do item 3.01: Unidade: lote; Evento: inspeção; Evidência: ficha dos rolos; Aceite: validação técnica\n'
    'Medição do item 3.02: Unidade: lote; Evento: conversão; Evidência: inventário; Aceite: validação técnica',
    'A contratada deve devolver os rolos nas embalagens recebidas.',
    'A Petrobras deve liberar o estúdio e disponibilizar a relação de empréstimos.',
)

WEATHER = (
    'A estação Azul perdeu registros em papel. A contratação busca preservar a série meteorológica.',
    'Inventariar os boletins da Estação Azul e produzir cópias de consulta.',
    'Observar a instrução fictícia MET-14 na revisão 2.',
    'Boletim diário é o formulário que registra as observações de um dia.',
    'Local de execução: Arquivo da Estação Azul, sala do mezanino.',
    'Item 4.01: Serviço: inventário de boletins; Unidade: lote; Quantidade: 5\n'
    'Item 4.2: Serviço: produção de cópias; Unidade: lote; Quantidade: 5',
    'Os arquivos para consulta devem seguir PDF/A e conter índice por data.',
    'Designar um arquivista e um operador de digitalização.',
    'Prazo de execução: 24 dias corridos após entrega dos originais.',
    'Subcontratação permitida somente para indexação, com autorização formal.',
    'Medição do item 4.2: Unidade: lote; Evento: entrega; Evidência: relação conferida; Aceite: amostragem técnica',
    'A contratada deve recolocar as pastas nos armários identificados.',
    'A Petrobras deve disponibilizar os boletins e as chaves do arquivo.',
)

ADAPTATION = (
    ('1', 'Por qual razão o acervo tipográfico precisa ser organizado?'),
    ('3', 'Em que versão a instrução MT-22 foi adotada nesta demanda?'),
    ('6', 'Que volume de conferência foi previsto para a linha 4.01?'),
    ('11', 'Qual registro comprova a apresentação do catálogo de estojos do item 4.2?'),
)


def fictional_et(name, texts):
    export = deepcopy(replication_fixture())
    export['id'] = f'et-ficticia-{name}'
    export['content']['contract_number'] = f'FICTICIO-{name.upper()}'
    for section, text in zip(export['content']['sections'], texts, strict=True):
        section['content'] = text
    return export


def blocks(question_sets, controls):
    return [[*((section, phrases[i]) for section, phrases in question_sets.items()),
             *(('review', question) for question in group)] for i, group in enumerate(controls)]


def collection(botanical):
    audio_questions = {key: tuple(phrase.replace('item 1.1', 'item 3.01').replace('item 1.2', 'item 3.02')
                                 for phrase in phrases) for key, phrases in QUESTIONS.items()}
    weather_questions = [(number, phrases[1].replace('estojo de guarda', 'boletim diário'))
                         for number, phrases in REPLICATION.items()]
    items = {
        'training': {
            'botanica': (botanical, blocks(QUESTIONS, (CONTROL_SUPPORT[:5], CONTROL_SUPPORT[5:]))),
            'fonoteca': (fictional_et('fonoteca', AUDIO),
                         blocks(audio_questions, (CONTROL_SUPPORT[5:], CONTROL_SUPPORT[:5]))),
        },
        'calibration': {'estacao': (fictional_et('estacao', WEATHER),
                                   [[*weather_questions,
                                     *(('review', q) for q in CONTROL_CALIBRATION)]])},
        'held': {'matrizes': (replication_fixture(), [[*HELD, *(('review', q) for q in CONTROL_HELD)], ADAPTATION])},
    }
    groups = [{q for _, batches in families.values() for batch in batches for _, q in batch}
              for families in items.values()]
    if any(group & other for i, group in enumerate(groups) for other in groups[i + 1:]):
        raise ValueError('Question split overlaps')
    ids = [doc['id'] for families in items.values() for doc, _ in families.values()]
    if len(set(ids)) != len(ids):
        raise ValueError('Document split overlaps')
    if len(groups[-1]) != len(HELD) + len(CONTROL_HELD) + len(ADAPTATION):
        raise ValueError('Adaptation support overlaps with held queries')
    return items


def passage_features(question, passage, semantic, lexical):
    title, body = passage
    query_terms, title_terms, body_terms = map(_words, (question, title, body))
    q = semantic[question]
    t, b = semantic[title], semantic[body]
    lexical_scores = torch.tensor([len(query_terms & title_terms) / max(1, len(query_terms)),
                                   len(query_terms & body_terms) / max(1, len(query_terms)),
                                   lexical[question] @ lexical[title], lexical[question] @ lexical[body],
                                   q @ t, q @ b, float(title == 'Sem fonte aplicável')])
    return torch.cat((lexical_scores, q * t, q * b, (q - b).abs()))


def encode(items, runtime):
    passages = {name: [*(row for row in index(doc)), None]
                for families in items.values() for name, (doc, _) in families.items()}
    pairs = {name: [(row.title, row.text) if row else ('Sem fonte aplicável', 'Evidência ausente ou fora do escopo.')
                    for row in entries] for name, entries in passages.items()}
    texts = (set(text for rows in pairs.values() for pair in rows for text in pair)
             | {q for families in items.values() for _, batches in families.values() for batch in batches for _, q in batch})
    encoder = runtime.view('encoder')
    with encoder.lock, encoder.model.active(encoder.role):
        semantic = {text: question_vector(encoder.model, text) for text in sorted(texts)}
    lexical = {text: lexical_features(text) for text in texts}
    encoded = {}
    for split, families in items.items():
        encoded[split] = {}
        for name, (_, batches) in families.items():
            labels = [row.reference if row else 'review' for row in passages[name]]
            dummy_source = torch.tensor([row is None for row in passages[name]])
            encoded[split][name] = (labels, [(
                torch.stack([torch.stack([passage_features(q, pair, semantic, lexical) for pair in pairs[name]])
                             for _, q in batch]), dummy_source, torch.tensor([labels.index(number) for number, _ in batch]),
            ) for batch in batches])
    return encoded, passages


@torch.no_grad()
def scores(head, batch):
    vectors, source, _ = batch
    options = head(vectors, source)
    best = options.topk(2, dim=1)
    return best.indices[:, 0].tolist(), (best.values[:, 0] - best.values[:, 1]).tolist()


def evaluate(head, batch, labels, questions, citations, threshold):
    options, margins = scores(head, batch)
    rows = []
    for index, margin, (expected, question) in zip(options, margins, questions, strict=True):
        selected = labels[index] if threshold is not None and margin >= threshold else 'review'
        evidence = citations[index] if selected != 'review' else None
        rows.append({'question': question, 'expected': expected, 'selected': selected, 'margin': margin,
                     'evidence': {'source': evidence.source, 'ref': evidence.reference, 'quote': evidence.text}
                     if evidence else None})
    return {'section_hits': sum(row['expected'] == row['selected'] != 'review' for row in rows),
            'safe_reviews': sum(row['expected'] == row['selected'] == 'review' for row in rows),
            'wrong_citations': sum(row['expected'] != row['selected'] != 'review' for row in rows), 'rows': rows}


def run(profile, botanical_report, output):
    settings = read(profile)
    items = collection(read(botanical_report)['fixture'])
    runtime = UnifiedKuma.from_profile(profile, settings)
    datasets, passages = encode(items, runtime)
    training = {name: batches for name, (_, batches) in datasets['training'].items()}
    width = next(iter(training.values()))[0][0].shape[-1]
    rounds, seed = 80, 821
    output.mkdir(parents=True, exist_ok=True)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'architecture': ['shared', 'split_review'],
              'seed': seed, 'updates_per_arm': 4 * rounds, 'complete': False, 'arms': {},
              'documents': {split: {name: doc for name, (doc, _) in families.items()} for split, families in items.items()}}
    write_report(output / 'report.json', report)
    print('Encoded four fictional ETs', flush=True)
    for layout, split in (('shared', False), ('split_review', True)):
        for rule, head in train(training, width, rounds, seed, split).items():
            # Fit the refusal threshold exclusively on the calibration document.
            labels, (batch,) = datasets['calibration']['estacao']
            questions, = items['calibration']['estacao'][1]
            _, margins = scores(head, batch)
            for threshold in [*sorted({0.0, *margins}), None]:
                calibration = evaluate(head, batch, labels, questions, passages['estacao'], threshold)
                if calibration['wrong_citations'] == 0:
                    break
            labels, (batch, support) = datasets['held']['matrizes']
            questions, _ = items['held']['matrizes'][1]
            held = evaluate(head, batch, labels, questions, passages['matrizes'], threshold)
            adapted = deepcopy(head)
            update(adapted, support, .4)
            after = evaluate(adapted, batch, labels, questions, passages['matrizes'], threshold)
            retention = {family: [{'before': accuracy(head, prior), 'after': accuracy(adapted, prior)}
                                  for prior in batches] for family, batches in training.items()}
            name = f'{layout}_{rule}'
            weights = output / (name + '.pt')
            torch.save({'state': head.state_dict(), 'width': width, 'separate_sources': split,
                        'threshold': threshold, 'checkpoint_sha256': settings['checkpoint_sha256']}, weights)
            report['arms'][name] = {'calibration': calibration, 'held': held, 'threshold': threshold,
                                    'after_four_examples': after, 'recall_after_adaptation': retention,
                                    'weights_sha256': file_hash(weights)}
            print(name, 'calibration', calibration['section_hits'], 'held', held['section_hits'],
                  'safe reviews', held['safe_reviews'], 'wrong', held['wrong_citations'],
                  'after four examples', after['section_hits'], after['wrong_citations'], flush=True)
    report.update(complete=True, candidate_promoted=False)
    write_report(output / 'report.json', report)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'botanical_report', 'output'):
        parser.add_argument(argument, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
