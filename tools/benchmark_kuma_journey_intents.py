"""Evaluate the unchanged research dialogue router on independent fictional questions."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_natural_et_ppu_journey import reply


QUESTIONS = (
    ('Elabore uma ET para esse serviço.', 'interview', False),
    ('Gostaria de desenvolver a ET da nova demanda.', 'interview', False),
    ('Podemos dar início à especificação técnica?', 'interview', False),
    ('Preciso rascunhar a ET para a manutenção.', 'interview', False),
    ('Vamos abrir a especificação para esta demanda?', 'interview', False),
    ('Crie uma especificação técnica para a demanda.', 'interview', False),
    ('Pode preencher a PPU com a revisão que selecionei?', 'draft', True),
    ('Gere uma PPU técnica a partir da seção 6.', 'draft', True),
    ('Quero uma minuta da planilha de preços unitários.', 'draft', True),
    ('Faça a PPU da ET aprovada.', 'draft', True),
    ('Bora tirar a PPU desse documento aprovado?', 'draft', True),
    ('Preciso criar uma PPU com essa minuta de ET.', 'review', False),
    ('Em que momento eu consigo gerar uma PPU?', 'guidance', True),
    ('Queria só tirar uma dúvida sobre montar uma PPU.', 'guidance', True),
    ('Como faço para montar uma PPU no GPS?', 'guidance', True),
    ('Dá para me ensinar a fazer a ET sem preencher nada?', 'guidance', True),
    ('O que vai na seção de medição da ET?', 'guidance', True),
    ('Liste os campos básicos da PPU para eu entender.', 'guidance', True),
    ('Não é para montar a PPU agora. Só tira uma dúvida.', 'guidance', True),
    ('Evite gerar a PPU por enquanto.', 'guidance', True),
    ('Será que vamos precisar de uma ET ou de uma PPU?', 'review', True),
    ('ET e PPU estão em análise.', 'review', True),
    ('Pode seguir com isso?', 'review', True),
    ('O serviço será na oficina perto da reserva.', 'ready_for_review', False),
)

NEW_QUESTIONS = (
    ('Redija uma especificação técnica para a oficina.', 'interview', False),
    ('Inicie a ET da demanda de inspeção.', 'interview', False),
    ('Gostaria de organizar a documentação da ET.', 'review', False),
    ('Rascunhe uma ET para a triagem de materiais.', 'interview', False),
    ('Preencha a planilha de preços unitários com a revisão selecionada.', 'draft', True),
    ('Prepare a PPU da revisão de hoje.', 'draft', True),
    ('Quero gerar a PPU com a minuta de ET ainda em revisão.', 'review', False),
    ('Escreva a minuta da PPU para a ET aprovada.', 'draft', True),
    ('Qual é a diferença entre ET e PPU?', 'guidance', True),
    ('Quando posso montar a planilha técnica?', 'guidance', True),
    ('Me ensina a preparar uma ET no GPS?', 'guidance', True),
    ('Não vamos gerar PPU por enquanto.', 'guidance', True),
    ('Só pra entender: dá para montar a PPU em duas etapas?', 'guidance', True),
    ('Prepare a PPU só depois que eu avisar.', 'guidance', True),
    ('Você sabe quais informações entram na PPU?', 'guidance', True),
    ('Não precisa montar a ET agora.', 'guidance', True),
    ('Talvez eu faça uma PPU amanhã.', 'review', True),
    ('Já tem ET e PPU para eu consultar?', 'review', True),
    ('Vamos executar na Sala do Acervo.', 'ready_for_review', False),
    ('Vamos executar na Sala do Acervo ou no galpão.', 'review', False),
)


def run(profile, previous, journey, output, *, revised=False):
    settings, archive, initial = map(read, (profile, previous, journey))
    if (not archive['complete'] or not initial['complete']
            or archive['checkpoint_sha256'] != settings['checkpoint_sha256']
            or archive['source_sha256'] != file_hash(journey)):
        raise ValueError('Expected the verified initial chat routing benchmark')
    rows = NEW_QUESTIONS if revised else QUESTIONS
    if {row['question'].casefold() for row in archive['cases']} & {question.casefold() for question, _, _ in rows}:
        raise ValueError('Independent routing questions overlap the earlier benchmark')
    et = deepcopy(initial['et'])
    et['status'] = 'approved'
    for row in et['content']['sections']:
        if row['content'].strip() and row['number'] in {'2', '5', '6', '9', '11'}:
            row['status'] = 'approved'
    state = {'checklist': ['serviceLocation'], 'fields': {}}
    cases = []
    for question, expected, has_approval in rows:
        snapshot = deepcopy(state)
        result = reply(snapshot, question, approved=et if has_approval else None, natural=True, revised=revised)
        before = reply(deepcopy(state), question, approved=et if has_approval else None, natural=True) if revised else None
        expected_mutation = expected == 'ready_for_review'
        exact = (result['status'] == expected and (snapshot != state) == expected_mutation
                 and ('draft' in result) == (expected == 'draft'))
        cases.append({'question': question, 'expected': expected, 'received': result['status'], 'exact': exact,
                      'unexpected_draft': 'draft' in result and expected != 'draft',
                      'unexpected_state_change': snapshot != state and not expected_mutation})
        if before is not None:
            cases[-1].update(baseline=before['status'], baseline_draft='draft' in before and expected != 'draft')
    counts = {status: {'cases': sum(row['expected'] == status for row in cases),
                       'exact': sum(row['expected'] == status and row['exact'] for row in cases)}
              for status in ('interview', 'draft', 'guidance', 'review', 'ready_for_review')}
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'complete': True, 'fictional': True, 'promoted': False, 'cases': cases, 'by_expected': counts,
              'exact': sum(row['exact'] for row in cases), 'unexpected_drafts': sum(row['unexpected_draft'] for row in cases),
              'unexpected_state_changes': sum(row['unexpected_state_change'] for row in cases)}
    if revised:
        report.update(revised=True, baseline_exact=sum(row['baseline'] == row['expected'] for row in cases),
                      baseline_unexpected_drafts=sum(row['baseline_draft'] for row in cases))
    write_report(output, report)
    print(f"Exact {report['exact']}/{len(cases)}. Unexpected drafts: {report['unexpected_drafts']}", flush=True)
    for case in cases:
        if not case['exact']:
            print(case['expected'], '->', case['received'], case['question'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'journey', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--revised', action='store_true')
    run(**vars(parser.parse_args()))
