"""Check whether the local GPS procedure notes answer unseen questions."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.gps_manual import GpsManual
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report


QUESTIONS = (
    ('entrevista', 'Na entrevista da ET, a área informou um prazo diferente do que já confirmou. Como registrar?', ('entrevista.md',)),
    ('entrevista', 'Antes de montar a ET, o que a entrevista precisa confirmar para mandar a elaboração à revisão?', ('entrevista.md',)),
    ('estrutura', 'Quais são as partes obrigatórias de uma ET e em que seções confiro o objeto?', ('secoes.md',)),
    ('estrutura', 'Nas treze seções da ET, onde entram termos e definições, locais e critérios de medição?', ('secoes.md',)),
    ('referencias', 'Como documentar na seção 3 uma norma cuja edição e vigência estão pendentes?', ('referencias.md',)),
    ('referencias', 'Encontrei um procedimento para citar. O que confiro antes de incluir o código e a revisão na ET?', ('referencias.md',)),
    ('ppu', 'Qual trecho e quais campos da seção 6 devo levar para cada entrega independente da PPU?', ('parcelas.md',)),
    ('ppu', 'Uma atividade auxiliar é parte da entrega principal. Como trato essa atividade na parcela da PPU?', ('parcelas.md',)),
    ('ppu', 'Ao montar a PPU técnica, o que faço com preços e fórmulas nas colunas G a J?', ('financeiro.md',)),
    ('ppu', 'Onde ficam os salários e o que preencho no Anexo II da PPU técnica?', ('financeiro.md',)),
    ('medicao', 'O que a fiscalização precisa ligar à unidade e ao evento para aceitar a entrega na seção 11?', ('medicao.md',)),
    ('medicao', 'Como trato na medição uma entrega incompleta cuja documentação a equipe vai corrigir?', ('medicao.md',)),
    ('divergencia', 'Se as unidades da ET e da PPU forem diferentes, o que confiro antes de propor alinhamento?', ('divergencias-quantitativos.md',)),
    ('divergencia', 'O quantitativo da PPU diverge do da ET aprovada. Quais revisões e trechos uso para propor a correção?', ('divergencias-quantitativos.md',)),
    ('historico', 'Ao usar um contrato anterior como referência, como trato os zeros à esquerda no SAP?', ('historico.md',)),
    ('historico', 'Achei o endereço só no contrato histórico. Quais dados preciso confirmar na demanda nova?', ('historico.md',)),
    ('auditoria', 'A auditoria achou um bloqueio crítico, mas a nota ficou alta. Como documento e corrijo?', ('auditoria.md',)),
    ('auditoria', 'O que devo preservar antes de aplicar um achado de auditoria na revisão candidata?', ('auditoria.md',)),
    ('fora_do_manual', 'O fiscal recebeu o item nº 2.04 ontem?', ('gps_document_required',)),
    ('fora_do_manual', 'Qual a quantidade prevista na PPU desta contratação?', ('gps_document_required',)),
    ('fora_do_manual', 'A fiscalização já pagou a fatura da semana passada?', ('gps_document_required',)),
    ('fora_do_manual', 'Qual a previsão de temperatura da próxima segunda-feira?', ('procedure_evidence_uncertain',)),
    ('orientacao_combinada', 'Como preparo a ET, transformo o escopo em linhas da PPU e confiro o aceite antes de enviar?',
     ('entrevista.md', 'parcelas.md', 'medicao.md')),
    ('orientacao_combinada', 'Quais seções devo montar na ET e o que deixo vazio na planilha técnica de preços?',
     ('secoes.md', 'financeiro.md')),
)


def run(notes, output):
    manual = GpsManual(notes)
    rows = []
    for area, question, expected in QUESTIONS:
        result = manual.answer(question)
        evidence = result.get('evidence')
        if evidence:
            reference = evidence['reference']
            lines = (notes / reference).read_text(encoding='utf-8').splitlines()
            quoted = result['answer'].splitlines()
            line = evidence['line'] - 1
            if lines[line:line + len(quoted)] != quoted:
                raise ValueError(f'Unexpected passage in {reference}')
            observed = (reference,)
        else:
            observed = (result['reason'],)
        passed = set(expected) == set(observed)
        rows.append({'area': area, 'question': question, 'expected': expected, 'observed': observed,
                     'result': result, 'pass': passed})
        print(area, passed, observed, flush=True)
    groups = {}
    for area in dict.fromkeys(row['area'] for row in rows):
        subset = [row for row in rows if row['area'] == area]
        groups[area] = {'passed': sum(row['pass'] for row in subset), 'total': len(subset),
                        'answered': sum(row['result']['status'] == 'answered' for row in subset),
                        'wrong_note': sum(not row['pass'] and row['result']['status'] == 'answered' for row in subset)}
    write_report(output, {'complete': True, 'promoted': False, 'uses_model_inference': False,
                          'notes_sha256': {path.name: file_hash(path) for path in sorted(notes.glob('*.md'))},
                          'groups': groups, 'cases': rows})
    print(groups, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('notes', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
