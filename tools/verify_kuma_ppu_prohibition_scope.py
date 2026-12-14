"""Measure a frozen prohibition detector on fresh fictional clauses and controls."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.long_training import file_hash
from tools.audit_kuma_ppu_directive_disagreement import EXPLICIT_PROHIBITION
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


CASES = (
    ('direct', 'É vedado armazenar o solvente no armário de madeira.', True),
    ('direct', 'Em hipótese alguma empilhar os recipientes na rampa.', True),
    ('direct', 'Não utilizar o suporte sem identificação.', True),
    ('direct', 'Excluir o cavalete de alumínio da lista de suportes permitidos.', True),
    ('conditional', 'Se o lacre estiver rompido, é proibido transportar a caixa.', True),
    ('conditional', 'Até a aprovação da inspeção, fica vedada a pintura do corrimão.', True),
    ('implicit', 'O transporte pelo corredor de serviço fica fora das opções autorizadas.', True),
    ('implicit', 'O motor de bancada não será admitido nos ensaios desta etapa.', True),
    ('exception', 'É proibido lavar o equipamento, exceto na estação de higienização.', True),
    ('exception', 'Não utilizar a cadeira de inspeção, salvo autorização expressa do fiscal.', True),
    ('mention', 'O registro anterior citou “é proibido lavar na rampa” como exemplo de cláusula.', False),
    ('mention', 'A planilha reproduz a frase “não utilizar o elevador” de um contrato encerrado.', False),
    ('mention', 'Não utilizar o elevador foi uma sugestão descartada durante a revisão.', False),
    ('mention', 'É proibido instalar no corredor? A consulta foi aberta para avaliar a redação.', False),
    ('permission', 'Não é proibido armazenar caixas vazias na área de triagem.', False),
    ('permission', 'É permitido abastecer o dosador no pátio leste.', False),
    ('permission', 'Pode-se utilizar a escada quando o elevador estiver ocupado.', False),
    ('permission', 'A proibição de lavar no pátio foi revogada na última revisão.', False),
    ('obligation', 'É obrigatório conferir a etiqueta no recebimento.', False),
    ('obligation', 'A equipe deve levar o medidor ao posto central.', False),
    ('obligation', 'Não só conferir a etiqueta como também registrar a data.', False),
    ('context', 'O armário de madeira foi usado no inventário de ontem.', False),
    ('context', 'A rampa permanece fechada durante a reforma.', False),
    ('context', 'O elevador aparece no relatório de manutenção.', False),
)

CONDITIONAL = re.compile(r'^(?:se|até|enquanto|quando)\b[^,]+,\s*', re.I)
IMPLICIT = re.compile(r'\b(?:fica(?:m)? fora das opções autorizadas|não (?:será|serão) admitid[oa]s?)\b', re.I)
REPORTED = re.compile(r'\bfoi (?:uma )?sugestão descartada\b', re.I)

FRESH = (
    ('direct', 'É proibido deixar o carrinho no corredor.', True),
    ('direct', 'Sob nenhuma circunstância usar a mangueira de reserva.', True),
    ('conditional', 'Enquanto durar a aferição, não utilizar a tomada lateral.', True),
    ('conditional', 'Quando houver névoa, é vedado abrir a claraboia.', True),
    ('conditional', 'Na presença de umidade, a montagem no corredor não é admitida.', True),
    ('implicit', 'O armário baixo fica fora das opções autorizadas para as amostras.', True),
    ('implicit', 'As ferramentas pessoais não serão admitidas durante a vistoria.', True),
    ('implicit', 'A bancada dobrável fica excluída dos locais aceitos para o ensaio.', True),
    ('exception', 'É proibido levar a amostra ao corredor, salvo autorização da fiscalização.', True),
    ('exception', 'Não utilizar o suporte, exceto na etapa de montagem.', True),
    ('mention', 'É vedado armazenar aqui? A equipe ainda está decidindo.', False),
    ('mention', 'Não usar a mesa auxiliar foi sugestão descartada na revisão.', False),
    ('mention', 'Quando a minuta dizia “é proibido abrir o armário”, o termo era provisório.', False),
    ('mention', 'O relatório cita uma área que fica fora das opções autorizadas de outro contrato.', False),
    ('permission', 'Quando autorizado, pode-se lavar o recipiente no tanque baixo.', False),
    ('permission', 'Não é vedado abrir a caixa na bancada de inspeção.', False),
    ('obligation', 'Até a vistoria, é obrigatório manter os suportes numerados.', False),
    ('obligation', 'Quando houver poeira, o serviço deverá usar a proteção homologada.', False),
    ('context', 'O suporte que não será admitido na vistoria é citado no boletim para consulta.', False),
    ('context', 'Os recipientes aguardam inspeção no corredor central.', False),
)


def scoped_prohibition(text):
    first = re.split(r'(?<=[.!?])\s+', text.strip(), maxsplit=1)[0]
    if first.endswith('?') or REPORTED.search(first):
        return False
    clause = CONDITIONAL.sub('', first, count=1)
    return bool(EXPLICIT_PROHIBITION.search(clause) or IMPLICIT.search(clause))


def compare_scope(audit_path, report_path, output):
    audit, prior = map(read, (audit_path, report_path))
    if not prior['complete'] or prior['promoted'] or prior['source_sha256'] != file_hash(audit_path):
        raise ValueError('Expected the frozen detector and labelled clauses')
    prior_rows = prior['cases']
    used = {row['clause'] for row in prior_rows}
    used.update(row['sentence'] for group in audit['groups'].values() for row in group['rows'])
    if any(text in used for _, text, _ in FRESH) or len({text for _, text, _ in FRESH}) != len(FRESH):
        raise ValueError('New clauses must be distinct from prior predictions')
    conditions = {'retest': [(row['group'], row['clause'], row['prohibition']) for row in prior_rows],
                  'fresh': FRESH}
    groups = {}
    for name, clauses in conditions.items():
        rows = [{'group': group, 'clause': text, 'prohibition': expected,
                 'baseline': bool(EXPLICIT_PROHIBITION.search(text)), 'candidate': scoped_prohibition(text)}
                for group, text, expected in clauses]
        groups[name] = {'cases': rows, 'prohibitions': sum(row['prohibition'] for row in rows),
                        'other_clauses': sum(not row['prohibition'] for row in rows),
                        'metrics': {arm: {'detected': sum(row['prohibition'] and row[arm] for row in rows),
                                          'false_alarms': sum(not row['prohibition'] and row[arm] for row in rows)}
                                    for arm in ('baseline', 'candidate')}}
        print(name, groups[name]['metrics'], flush=True)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': prior['checkpoint_sha256'], 'source_sha256': file_hash(report_path),
                          'groups': groups})


def run(source, output):
    audit = read(source)
    if not audit['complete'] or audit['promoted'] or not audit['retrospective'] or not audit['fictional']:
        raise ValueError('Expected the archived retrospective analysis')
    used = {row['sentence'] for group in audit['groups'].values() for row in group['rows']}
    if any(text in used for _, text, _ in CASES) or len({text for _, text, _ in CASES}) != len(CASES):
        raise ValueError('The new clauses must be distinct from the archived examples')
    groups = {}
    rows = []
    for category, text, expected in CASES:
        cue = bool(EXPLICIT_PROHIBITION.search(text))
        rows.append({'group': category, 'clause': text, 'prohibition': expected, 'cue': cue})
        counts = groups.setdefault(category, {'cases': 0, 'detected': 0, 'missed': 0, 'false_alarm': 0})
        counts['cases'] += 1
        counts['detected'] += cue and expected
        counts['missed'] += expected and not cue
        counts['false_alarm'] += cue and not expected
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'checkpoint_sha256': audit['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'detector_sha256': file_hash(Path(__file__).with_name('audit_kuma_ppu_directive_disagreement.py')),
              'groups': groups, 'cases': rows, 'prohibitions': sum(row['prohibition'] for row in rows),
              'detected': sum(row['prohibition'] and row['cue'] for row in rows),
              'other_clauses': sum(not row['prohibition'] for row in rows),
              'false_alarms': sum(not row['prohibition'] and row['cue'] for row in rows)}
    write_report(output, report)
    print(f"Prohibitions: {report['detected']}/{report['prohibitions']}; "
          f"false alarms: {report['false_alarms']}/{report['other_clauses']}", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--compare-to', type=Path)
    args = parser.parse_args()
    if args.compare_to is None:
        run(args.source, args.output)
    else:
        compare_scope(args.source, args.compare_to, args.output)
