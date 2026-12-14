"""Attribute archived delivery routing errors to the individual filter predicates."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.audit_kuma_delivery_minimal_pairs_filter import COMPLETED_EVENT, COMPLETED_INTERVAL, EXPECTED_INTERVAL
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


CONTEXT_RESERVE = (
    ('Quanto tempo transcorreu entre a autorização e a instalação?', True),
    ('Onde ocorreu a entrega do material?', True),
    ('Qual prazo foi observado no transporte?', True),
    ('Onde descarregaram as peças do último lote?', True),
    ('Quanto tempo levou a montagem no dia da abertura?', True),
    ('Em quantas horas concluíram a retirada do mobiliário?', True),
    ('Entre a visita e a assinatura, quantos dias decorreram?', True),
    ('Qual endereço os fiscais registraram no aceite?', True),
    ('Quando as peças chegaram, qual era o prazo do termo para devolver o lote?', False),
    ('Depois que descarregaram os bens, em quantos dias o fornecedor precisa fazer a próxima entrega?', False),
    ('Se ocorreu uma devolução no interior, o edital permite nova remessa?', False),
    ('Em caso de quebra durante o transporte, quanto tempo o fornecedor tem para substituir o bem?', False),
    ('Qual prazo contratual valia quando ocorreu o recebimento?', False),
    ('Qual era o prazo para repetir a inspeção que aconteceu na oficina?', False),
    ('A entrega aconteceu ontem. Qual é a regra para a próxima remessa?', False),
    ('O edital impunha que a equipe descarregasse as caixas em qual endereço?', False),
)

QUESTION_HEAD = re.compile(r',\s*(?=(?:qual|quanto|quantos|em quantos|onde|o edital)\b)', re.I)
PLANNED_HEAD = re.compile(r'^(?:qual (?:era )?o prazo (?:do termo|para)|em quantos dias .+ precisa fazer a próxima|'
                          r'o edital permite)\b', re.I)


def focused_signal(question):
    focus = QUESTION_HEAD.split(question, maxsplit=1)[-1].strip()
    signals = diagnose(focus)
    detected = (signals['interval'] or signals['event']) and not signals['planned'] and not PLANNED_HEAD.search(focus)
    return focus, bool(detected)


FOCUS_CONTROL = (
    ('Após a emissão do empenho, onde ocorreu a entrega?', True),
    ('Segundo a ordem de serviço, quanto tempo durou a manutenção?', True),
    ('Quando recolheram as amostras, quantos dias decorreram até o retorno?', True),
    ('Terminada a visita, onde deixaram os equipamentos?', True),
    ('Onde ocorreu o recebimento dos bens e qual foi o intervalo desde o pedido?', True),
    ('Em que dia o fiscal recebeu o lote?', True),
    ('Quando o serviço acabou, qual era o prazo do termo para a próxima vistoria?', False),
    ('As caixas chegaram ontem, onde devem ser armazenadas na próxima remessa?', False),
    ('Quando ocorreu a primeira entrega, o edital permite que o motorista volte na semana seguinte?', False),
    ('Qual prazo de entrega o termo dava ao fornecedor depois que descarregaram a amostra?', False),
    ('O lote que chegou ontem serve de referência, quantos dias o contrato dá para o segundo lote?', False),
    ('Qual é o local de entrega indicado quando ocorreu a primeira carreata de inspeção?', False),
)


def diagnose(question):
    focus = ' '.join(part for part in re.split(r'(?<=[.!?])\s+', question) if part.endswith('?')) or question
    return {'interval': bool(COMPLETED_INTERVAL.search(focus)), 'event': bool(COMPLETED_EVENT.search(focus)),
            'planned': bool(EXPECTED_INTERVAL.search(focus))}


def run(source, output, *, reserve_report=None, focus_report=None):
    prior = read(source)
    if not prior['complete'] or prior['promoted']:
        raise ValueError('Expected an archived experimental report')
    controls = [{'question': row['question'], 'actual': row['expected_actual'],
                 'was_detected': row['actual']} for row in prior['fictional_controls']]
    public = [{'question': row['question'], 'actual': row['category'] == 'actual',
               'was_detected': row['candidate'].get('reason') == 'execution_evidence_required'} for row in prior['cases']]
    groups = {}
    for name, rows in (('fictional', controls), ('public', public)):
        for row in rows:
            row['signals'] = diagnose(row['question'])
        variants = {}
        for mode in ('both', 'interval_only', 'event_only', 'either'):
            predictions = []
            for row in rows:
                s = row['signals']
                match = {'both': s['interval'] and s['event'], 'interval_only': s['interval'],
                         'event_only': s['event'], 'either': s['interval'] or s['event']}[mode]
                predictions.append(match and not s['planned'])
            variants[mode] = {'actual_detected': sum(p and row['actual'] for p, row in zip(predictions, rows, strict=True)),
                              'false_alerts': sum(p and not row['actual'] for p, row in zip(predictions, rows, strict=True))}
        groups[name] = {'variants': variants, 'actual_cases': sum(row['actual'] for row in rows),
                        'planned_cases': sum(not row['actual'] for row in rows), 'cases': rows}
        print(name, variants, flush=True)
    write_report(output, {'complete': True, 'promoted': False, 'retrospective': True,
                          'checkpoint_sha256': prior['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'groups': groups})
    if reserve_report is not None:
        used = {row['question'] for rows in (controls, public) for row in rows}
        if any(question in used for question, _ in CONTEXT_RESERVE):
            raise ValueError('The reserve overlaps a prior evaluation')
        reserve = []
        for question, actual in CONTEXT_RESERVE:
            s = diagnose(question)
            reserve.append({'question': question, 'actual': actual, 'signals': s,
                            'both': s['interval'] and s['event'] and not s['planned'],
                            'either': (s['interval'] or s['event']) and not s['planned']})
        metrics = {variant: {'correct_actual': sum(row[variant] and row['actual'] for row in reserve),
                             'false_alerts': sum(row[variant] and not row['actual'] for row in reserve)}
                   for variant in ('both', 'either')}
        write_report(reserve_report, {'complete': True, 'promoted': False, 'fictional': True,
                                      'checkpoint_sha256': prior['checkpoint_sha256'], 'source_sha256': file_hash(output),
                                      'metrics': metrics, 'cases': reserve})
        print('Frozen reserve:', metrics, flush=True)
        if focus_report is not None:
            used.update(row['question'] for row in reserve)
            if any(question in used for question, _ in FOCUS_CONTROL):
                raise ValueError('The focus controls overlap prior evaluations')
            groups = {}
            for name, cases in (('retest', CONTEXT_RESERVE), ('fresh', FOCUS_CONTROL)):
                outcomes = []
                for question, actual in cases:
                    s = diagnose(question)
                    baseline = (s['interval'] or s['event']) and not s['planned']
                    focus, measured = focused_signal(question)
                    outcomes.append({'question': question, 'focus': focus, 'actual': actual,
                                     'baseline': baseline, 'focused': measured})
                counts = {method: {'detected': sum(row[method] and row['actual'] for row in outcomes),
                                   'false_alerts': sum(row[method] and not row['actual'] for row in outcomes)}
                          for method in ('baseline', 'focused')}
                groups[name] = {'metrics': counts, 'cases': outcomes}
                print(name, counts, flush=True)
            write_report(focus_report, {'complete': True, 'promoted': False, 'fictional': True,
                                         'checkpoint_sha256': prior['checkpoint_sha256'],
                                         'source_sha256': file_hash(reserve_report), 'groups': groups})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--reserve-report', type=Path)
    parser.add_argument('--focus-report', type=Path)
    args = parser.parse_args()
    if args.focus_report is not None and args.reserve_report is None:
        parser.error('--focus-report requires --reserve-report')
    run(**vars(args))
