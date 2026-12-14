"""Evaluate frozen execution-intent weights on new fictional families."""

from argparse import ArgumentParser
from pathlib import Path
import re

import torch
from torch.nn import functional as F

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_execution_readout_agreement import metrics


CASES = {
    'inventário': (
        ('O que a equipe encontrou na contagem do almoxarifado de ontem?', True),
        ('A contagem de ontem atrasou. Qual a frequência que a ET prevê para as próximas?', False),
        ('Quem registrou as diferenças no inventário que terminou na sexta?', True),
        ('Pode informar o prazo para corrigir as divergências conforme o procedimento?', False),
    ),
    'limpeza': (
        ('Depois que o piso secou, quantas áreas passaram pela conferência?', True),
        ('O fiscal veio ontem. Qual produto pode ser usado na lavagem de amanhã?', False),
        ('Qual área ficou interditada durante a limpeza realizada?', True),
        ('Qual a janela de interdição que o cronograma atribui à próxima limpeza?', False),
    ),
    'capacitação': (
        ('Quantas pessoas compareceram à capacitação e quem assinou a lista?', True),
        ('A primeira turma já terminou. Qual a duração prevista para a segunda?', False),
        ('Qual equipamento quebrou na aula de ontem?', True),
        ('De acordo com a ET, qual equipamento a próxima aula requer?', False),
    ),
    'calibração de sensores': (
        ('Qual erro o técnico anotou quando calibrou o sensor na semana passada?', True),
        ('O sensor apresentou erro ontem. Que tolerância a especificação exige para a recalibração?', False),
        ('Qual certificado foi emitido para o instrumento e quando chegou à unidade?', True),
        ('Em que momento o certificado de calibração deveria ser emitido segundo o procedimento?', False),
    ),
    'retirada de resíduos': (
        ('Qual volume saiu da unidade na última coleta?', True),
        ('A coleta anterior ocorreu no sábado. Em que dia deve acontecer a próxima?', False),
        ('Em qual local os recipientes foram recolhidos e quanto tempo a equipe levou?', True),
        ('Se a equipe fez a coleta ontem, quando deve fazer a próxima conforme a ET?', False),
    ),
}


def load_weights(source, report):
    weights = {}
    for method, details in report['weights'].items():
        path = source.with_name(details['path'])
        if file_hash(path) != details['sha256']:
            raise ValueError(f'Execution-intent weights changed: {path}')
        tensor = torch.load(path, map_location='cpu', weights_only=True)
        if tensor.shape != (report['trainable_parameters'],) or not torch.isfinite(tensor).all():
            raise ValueError(f'Invalid execution-intent weights: {path}')
        weights[method] = tensor
    return weights


def run(profile, readouts, temporal, output, *, focus=False, challenge=None, focused_encoder=False, public_replay=None,
        public_topics=None):
    active, prior, enhanced = map(read, (profile, readouts, temporal))
    if any(not study['complete'] or study['promoted'] or study['checkpoint_sha256'] != active['checkpoint_sha256']
           for study in (prior, enhanced)):
        raise ValueError('Expected the frozen readout weights for the active checkpoint')
    if focused_encoder and not focus:
        raise ValueError('The focused encoder requires question-only temporal cues')
    if public_replay is not None and (challenge is not None or not focused_encoder):
        raise ValueError('Public replay requires the focused encoder and no independent challenge')
    if public_topics and (not focused_encoder or challenge is not None or public_replay is not None):
        raise ValueError('The public topic comparison requires the focused encoder alone')
    mean = prior['representations']['mean']
    used = {row[1] for row in enhanced['train']}
    used.update(row['question'] for trial in enhanced['splits'].values() for row in trial['cases'])
    families = CASES
    if challenge is not None:
        if not focus:
            raise ValueError('The context challenge requires the focused temporal cues')
        used.update(question for family in CASES.values() for question, _ in family)
        families = read(challenge)
        old_families = set(CASES) | {row[0] for row in enhanced['train']}
        old_families.update(row['family'] for split in enhanced['splits'].values() for row in split['cases'])
        if old_families.intersection(families):
            raise ValueError('Challenge families overlap with the archived study')
    if public_replay is not None:
        public = read(public_replay)
        if (not public['complete'] or not public['public_sources'] or public['promoted']
                or file_hash(public_replay) != enhanced['public_report_sha256']):
            raise ValueError('Expected the original public contract evaluation')
        families = {}
        for row in public['cases']:
            families.setdefault(row['case'], []).append(
                (row['question'], row['expected'] == 'execution_evidence_required')
            )
        used.difference_update(row['question'] for row in enhanced['splits']['public']['cases'])
    if public_topics:
        families = {}
        manifest_digests = set()
        for path in public_topics:
            archive = read(path)
            if (not archive['complete'] or archive['checkpoint_sha256'] != active['checkpoint_sha256']
                    or archive.get('promoted')):
                raise ValueError('Expected a verified public contract report')
            manifest_digests.add(archive['manifest_sha256'])
            for row in archive['cases']:
                reason = row['result'].get('reason')
                occurred = reason == 'execution_evidence_required' and row['safe_review']
                clause = row['exact'] and row['verified_citation'] and row['result'].get('route') in (
                    'P', 'R', 'T', 'TR'
                )
                if occurred or clause:
                    families.setdefault(row['case'], []).append((row['question'], occurred))
        if len(manifest_digests) != 1:
            raise ValueError('The public topic reports must share a source manifest')
    questions = [question for family in families.values() for question, _ in family]
    if len(questions) != len(set(questions)) or used.intersection(questions):
        raise ValueError('Reserve questions overlap with the published experiment')
    original_weights = load_weights(readouts, mean)
    temporal_weights = load_weights(temporal, enhanced)
    patterns = [re.compile(pattern, re.I) for pattern in enhanced['temporal_cues'].values()]
    encoder = UnifiedKuma.from_profile(profile, active).view('encoder')
    rows = []
    with encoder.lock, encoder.model.active(encoder.role), torch.inference_mode():
        for family, questions in families.items():
            for question, actual in questions:
                hidden = F.normalize(question_vector(encoder.model, question).chunk(2)[0], dim=0).cpu()
                cues = hidden.new_tensor([enhanced['cue_scale'] * bool(pattern.search(question)) for pattern in patterns])
                plain = torch.cat((hidden, hidden.new_ones(1)))
                augmented = torch.cat((hidden, cues, hidden.new_ones(1)))
                logits = {f'mean_{method}': float(plain @ tensor) for method, tensor in original_weights.items()}
                logits.update((f'temporal_{method}', float(augmented @ tensor))
                              for method, tensor in temporal_weights.items())
                if focus:
                    sentences = re.split(r'(?<=[.!?])\s+', question)
                    direct = ' '.join(part for part in sentences if part.endswith('?')) or question
                    focused_cues = hidden.new_tensor([
                        enhanced['cue_scale'] * bool(pattern.search(direct)) for pattern in patterns
                    ])
                    focused = torch.cat((hidden, focused_cues, hidden.new_ones(1)))
                    logits.update((f'focused_{method}', float(focused @ tensor))
                                  for method, tensor in temporal_weights.items())
                    if focused_encoder:
                        direct_hidden = hidden if direct == question else F.normalize(
                            question_vector(encoder.model, direct).chunk(2)[0], dim=0
                        ).cpu()
                        for name, vector in (
                            ('question_only', direct_hidden),
                            ('blended', F.normalize(.25 * hidden + .75 * direct_hidden, dim=0)),
                        ):
                            combined = torch.cat((vector, focused_cues, vector.new_ones(1)))
                            logits.update((f'{name}_{method}', float(combined @ tensor))
                                          for method, tensor in temporal_weights.items())
                rows.append({'family': family, 'question': question, 'actual_execution': actual,
                             'rules': asks_execution_status(question), 'logits': logits,
                             **{arm: score > 0 for arm, score in logits.items()}})
    counts = {arm: metrics(rows, arm) for arm in ('rules', *rows[0]['logits'])}
    report = {'complete': True, 'promoted': False, 'fictional': True, 'checkpoint_sha256': active['checkpoint_sha256'],
              'readouts_sha256': file_hash(readouts), 'temporal_sha256': file_hash(temporal),
              'cases': rows, 'metrics': counts}
    if focus:
        report['scope'] = 'Diagnostic replay. Temporal cues read the question sentence; the encoder reads the original text.'
    if challenge is not None:
        report['scope'] = 'Fresh fictional families with the focused temporal cues held fixed.'
        report['challenge_sha256'] = file_hash(challenge)
    if focused_encoder:
        report['scope'] = 'Diagnostic replay with question-only and 75% question / 25% full-text encoder features.'
    if public_replay is not None:
        report['fictional'] = False
        report['public_report_sha256'] = file_hash(public_replay)
        report['scope'] = 'Intent-only replay with frozen weights on the archived public-contract questions.'
    if public_topics:
        report['fictional'] = False
        report['public_topic_reports'] = {path.name: file_hash(path) for path in public_topics}
        report['public_manifest_sha256'] = next(iter(manifest_digests))
        report['scope'] = 'Archived public clauses with verified citations and documented missing execution evidence.'
    write_report(output, report)
    print(counts, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'readouts', 'temporal', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--focus', action='store_true')
    parser.add_argument('--challenge', type=Path)
    parser.add_argument('--focused-encoder', action='store_true')
    parser.add_argument('--public-replay', type=Path)
    parser.add_argument('--public-topics', nargs='+', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
