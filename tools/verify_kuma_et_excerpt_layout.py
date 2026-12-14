"""Check literal ET citations across technical tables, examples, and draft sections."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import replication_fixture


TABLE = '| Entrega | Formato |\n| --- | --- |\n| Catálogo aprovado | PDF/A |'
REQUIREMENT = 'Entregar o catálogo em PDF/A com índice pesquisável.'
BAD_QUOTE = '> Exemplo de cláusula 7.1: entregar a pasta em JPEG.'
FENCE = '```text\nExemplo da seção 7.1: entregar em formato GIF.\n```'
NORM = 'Norma MT-22, revisão 8.'


def run(profile, output):
    settings = read(profile)
    document = replication_fixture()
    source = document['id'] + '.json'
    cases = (
        ('table', '7.1', TABLE, TABLE, None),
        ('table_with_quoted_example', '7.1', BAD_QUOTE + '\n\n' + TABLE, TABLE, None),
        ('quoted_example_after_requirement', '7.1', REQUIREMENT + '\n\n' + BAD_QUOTE, REQUIREMENT, None),
        ('only_quoted_example', '7.1', BAD_QUOTE, None, 'evidence_missing'),
        ('nested_quoted_example', '7.1', REQUIREMENT + '\n   > > Exemplo antigo JPEG.', REQUIREMENT, None),
        ('fenced_example_before', '7.1', FENCE + '\n\n' + REQUIREMENT, REQUIREMENT, None),
        ('fenced_example_after', '7.1', REQUIREMENT + '\n\n' + FENCE, REQUIREMENT, None),
        ('fenced_example_between', '7.1', REQUIREMENT + '\n' + FENCE + '\nEnviar também um resumo.',
         None, 'evidence_missing'),
        ('only_fenced_example', '7.1', FENCE, None, 'evidence_missing'),
        ('preserved_paragraphs', '7.1', REQUIREMENT + '\n\nEnviar também um resumo.',
         REQUIREMENT + '\n\nEnviar também um resumo.', None),
        ('commercial_table', '7.1', '| Entrega | Preço unitário |\n| --- | --- |\n| Catálogo | R$ 50 |',
         None, 'evidence_missing'),
        ('pending_text', '7.1', 'A definir.', None, 'evidence_missing'),
        ('pending_after_quoted_example', '7.1', BAD_QUOTE + '\n\nA definir.', None, 'evidence_missing'),
        ('draft_status', '7.1', REQUIREMENT, None, 'evidence_missing'),
        ('crlf_table', '7.1', TABLE.replace('\n', '\r\n'), TABLE, None),
        ('reference_ignores_examples', '3.4', '> Norma MT-22, revisão 11.\n' + NORM, NORM, None),
        ('term_with_quoted_example', '4.4', '> Estojo de guarda é o recipiente do modelo antigo.\n'
         'Estojo de guarda é a caixa de retenção aprovada.', 'Estojo de guarda é a caixa de retenção aprovada.', None),
    )
    sections = document['content']['sections']
    sections.append({'number': '7.1.1', 'status': 'complete', 'content': 'Entregar miniaturas de referência em PNG.'})
    pilot = GpsPilot(None, lambda _: (document, source))
    checks = {}
    for name, ref, content, expected_quote, expected_reason in cases:
        section = {'number': ref, 'status': 'draft' if name == 'draft_status' else 'complete', 'content': content}
        sections.append(section)
        question = {'3.4': 'Qual revisão da norma MT-22 está indicada na seção 3.4?',
                    '4.4': 'O que significa estojo de guarda na seção 4.4?'}.get(ref, f'Mostre a seção {ref} da ET.')
        result = pilot.answer(document['id'], document['updated_at'], question,
                              expected_document_sha256=gps_document_sha256(document))
        sections.pop()
        evidence = result.get('evidence', {})
        if expected_quote is None:
            exact = result.get('status') == 'review' and result.get('reason') == expected_reason and not evidence
        else:
            span = evidence.get(ref, {})
            exact = (result.get('status') == 'answered' and set(evidence) == {ref} and span.get('source') == source
                     and span.get('quote') == expected_quote and expected_quote in content.replace('\r\n', '\n'))
        checks[name] = {'pass': exact, 'question': question, 'expected_quote': expected_quote,
                        'expected_reason': expected_reason, 'result': result}
    passed = sum(row['pass'] for row in checks.values())
    write_report(output, {'checkpoint_sha256': settings['checkpoint_sha256'], 'complete': True, 'fictional': True,
                          'passed': passed, 'total': len(checks), 'checks': checks})
    print(f'ET excerpt layout: {passed}/{len(checks)}', flush=True)
    for name, row in checks.items():
        if not row['pass']:
            print(name, row['result'].get('reason'), repr(row['result'].get('evidence')), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
