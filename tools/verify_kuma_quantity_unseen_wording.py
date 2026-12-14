"""Measure constrained model drafting for verified novel ET/PPU discrepancies."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.unified import UnifiedKuma
from kuma_native.verified_quantities import quantity_label, read_quantity
from tools.benchmark_quantity_branching import ACTION, measure
from tools.kuma_gps_pilot import quantity_review
from tools.train_procedure_staircase import write_report
from tools.train_quantity_language_diversity import Case
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


PROMPTS = {
    'audit': ('Conferência do item [I] de {family}. A revisão aprovada fixa [E]. A proposta informa [P]. '
              'Qual correção deve ser registrada na PPU?\nResposta:'),
    'handoff': ('Devolução da linha [I] para a equipe de {family}. Na planilha ficou [P]. '
                'No escopo aprovado consta [E]. Escreva o próximo passo.\nResposta:'),
    'columns': ('Quadro de revisão de {family}\nIdentificador [I]\nProposta: [P]\nET aprovada: [E]\n'
                'Oriente como corrigir a quantidade.\nResposta:'),
}


def run(profile, previous, output):
    active, archive = map(read, (profile, previous))
    if (not archive['complete'] or not archive['fictional'] or archive['promoted']
            or archive['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the archived ET/PPU pair evaluated with the active model')
    documents = archive['documents']
    sources = {row['document_type']: row for row in documents.values()}
    runtime = UnifiedKuma.from_profile(profile, active)
    audit = quantity_review(runtime, lambda identity: (documents[identity], identity + '.json'),
                            {role: revision(sources[role.upper()]) for role in ('et', 'ppu')})
    cases = []
    evidence = {}
    for row in audit['items']:
        item = row['item']
        if row['status'] != 'quantity_conflict':
            if item in audit['learned_quantity_notes']:
                raise ValueError(f'A matched item unexpectedly received an instruction: {item}')
            continue
        archived = archive['cases'][f'pair-{item}']
        if not archived['exact']:
            raise ValueError(f'Unverified discrepancy: {item}')
        values = {'I': item}
        for role, marker, number_format in (('et', 'E', 'unknown'), ('ppu', 'P', 'pt-BR')):
            span = archived['result']['evidence'][role]
            if any(span[key] != row[role][key] for key in ('quantity', 'unit')):
                raise ValueError(f'Evidence changed for {item}')
            amount = read_quantity(span['quantity']['text'], number_format).value
            values[marker] = quantity_label(amount, span['unit']['text'])
        family = row['et']['service']['text']
        cases.append((item, values, family))
        evidence[item] = archived['result']['evidence']

    outcomes = {}
    for label, prompt in PROMPTS.items():
        inputs = [Case(ACTION, prompt.format(family=family), '', values, family) for _, values, family in cases]
        responses = runtime.write_quantities(inputs, measure)
        checks = {}
        for row in inputs:
            item = row.values['I']
            result = responses['final'][item]
            allowed = {render_reply(text, row.values) for text in WORDING[ACTION]}
            checks[item] = {'prompt': row.prompt, 'values': row.values, 'draft': result['draft'],
                            'answer': result['accepted'], 'exact': result['accepted'] in allowed}
        outcomes[label] = {'cases': checks, 'passed': sum(case['exact'] for case in checks.values()),
                           'attempted_writers': list(responses['attempts'])}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'scope': 'Constrained neural drafting with verified placeholders bound to the source after generation.',
              'source_sha256': file_hash(previous), 'benchmark_sha256': file_hash(Path(__file__)),
              'evidence': evidence, 'outcomes': outcomes, 'pilot_notes': audit['learned_quantity_notes'],
              'passed': sum(row['passed'] for row in outcomes.values()), 'cases': len(cases) * len(PROMPTS)}
    write_report(output, report)
    print(f"Verified quantity wording: {report['passed']}/{report['cases']}", flush=True)
    for label, group in outcomes.items():
        print(label, {item: row['answer'] for item, row in group['cases'].items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
