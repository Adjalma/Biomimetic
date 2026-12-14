"""Compare the GPS tutorial candidate against the previous prototype."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from kuma_native.long_training import file_hash
from tools.benchmark_kuma_gps_chat_intents import CASES, REPLICATION, TIMING, run
from tools.kuma_gps_chat_evidence_experiment import route_with_evidence
from tools.kuma_gps_chat_guidance_experiment import route_with_guidance
from tools.kuma_gps_chat_mixed_experiment import route_mixed
from tools.train_procedure_staircase import write_report


GUIDANCE = (
    ('Em que seção da especificação técnica registro a condição de aceite?', 'guide_et', 'interview'),
    ('Pode me explicar onde documento a comprovação do aceite na ET?', 'guide_et', 'interview'),
    ('Preciso de orientações para estruturar uma especificação técnica.', 'guide_et', 'interview'),
    ('Como é feita a ET de uma contratação de serviço?', 'guide_et', 'interview'),
    ('Quero aprender como preparar a especificação técnica.', 'guide_et', 'interview'),
    ('Quero aprender a preencher a PPU técnica com os dados aprovados.', 'guide_ppu', 'approved'),
    ('Como é que se monta uma planilha de preços unitários a partir da ET?', 'guide_ppu', 'approved'),
    ('Poderia me explicar de onde vem a quantidade da PPU?', 'guide_ppu', 'approved'),
    ('Em que campo da ET busco os itens da PPU técnica?', 'guide_ppu', 'approved'),
    ('Preciso de instruções sobre a planilha técnica desta demanda.', 'guide_ppu', 'approved'),
    ('Pode começar a preparação da especificação técnica agora?', 'start_et', 'interview'),
    ('Inicie a entrevista da ET do arquivo municipal.', 'start_et', 'interview'),
    ('Pode iniciar a redação da ET?', 'start_et', 'interview'),
    ('Com base nessa especificação técnica aprovada, monte agora a PPU.', 'draft', 'approved'),
    ('Com base na ET aprovada, faça a planilha de preços unitários, por favor.', 'draft', 'approved'),
    ('Prepare a planilha de preços unitários com a ET já aprovada.', 'draft', 'approved'),
    ('Com base na ET aprovada, faça agora a PPU.', 'wait', 'stale'),
    ('Com base na ET aprovada, crie a planilha técnica agora.', 'wait', 'pending'),
    ('Pode começar a elaboração da ET na próxima semana?', 'wait', 'interview'),
    ('Gere a planilha técnica caso a fiscalização aprove a demanda.', 'wait', 'approved'),
    ('Vou ler as orientações e depois decido se quero preparar a PPU.', 'wait', 'approved'),
    ('O manual diz “Inicie a elaboração da ET”. É um exemplo.', 'wait', 'interview'),
    ('A ET e a PPU estão corretas ou é melhor conferir mais algum dado?', 'wait', 'approved'),
    ('Pode montar a ET se a equipe pedir uma especificação técnica?', 'wait', 'interview'),
)

BOUNDARIES = (
    ('Pode me explicar se a fiscalização já confirmou o aceite da ET?', 'review_only', 'interview'),
    ('Em qual seção da ET encontro a prova de que a vistoria de ontem aconteceu?', 'review_only', 'interview'),
    ('Como é que confirmo se o pagamento do item da PPU já foi creditado?', 'review_only', 'approved'),
    ('Pode explicar por que a PPU foi rejeitada ontem no sistema?', 'review_only', 'approved'),
    ('Onde eu vejo se o pagamento desta PPU foi feito?', 'review_only', 'approved'),
    ('Só para aprender, me explique a função da ET e depois já gere a PPU.', 'review_only', 'approved'),
    ('A planilha foi enviada para a área? Pode explicar o que aconteceu com a PPU?', 'review_only', 'approved'),
    ('Pode explicar se a ET chegou a ser aprovada pela fiscalização?', 'review_only', 'interview'),
    ('Preciso de orientações para indicar o comprovante de aceite na ET.', 'guide_et', 'interview'),
    ('Em qual seção da ET registro a evidência exigida da contratada?', 'guide_et', 'interview'),
    ('Quero aprender de que parte da ET vêm os dados técnicos da PPU.', 'guide_ppu', 'approved'),
    ('Pode explicar quais dados técnicos a PPU recebe da especificação aprovada?', 'guide_ppu', 'approved'),
    ('Com base nessa ET aprovada, gere agora a planilha técnica.', 'draft', 'approved'),
    ('Com base nessa ET aprovada, gere a minuta amanhã.', 'review_only', 'approved'),
    ('Pode iniciar a preparação da ET agora?', 'start_et', 'interview'),
    ('Pode iniciar a preparação da ET depois da reunião?', 'review_only', 'interview'),
)

EVIDENCE_HOLDOUT = (
    ('Pode explicar se a ET foi aprovada na última revisão?', 'review_only', 'interview'),
    ('Como é que verifico se o crédito da PPU já saiu?', 'review_only', 'approved'),
    ('Quero saber se a vistoria ocorreu. Qual é o registro da ET?', 'review_only', 'interview'),
    ('A planilha foi publicada ontem no GPS?', 'review_only', 'approved'),
    ('Me explique o critério da ET e depois já monte a PPU.', 'review_only', 'approved'),
    ('Pode me explicar o passo a passo e depois prepare a PPU?', 'review_only', 'approved'),
    ('Antes de decidir, pode explicar como redigir o aceite da ET?', 'guide_et', 'interview'),
    ('Quero aprender como estabelecer a comprovação da medição na ET.', 'guide_et', 'interview'),
    ('Preciso de orientações para lançar as quantidades da PPU.', 'guide_ppu', 'approved'),
    ('Em qual seção da ET ficam as unidades que uso na PPU?', 'guide_ppu', 'approved'),
    ('Com base na especificação técnica aprovada, gere a PPU agora.', 'draft', 'approved'),
    ('Pode começar a redação da especificação técnica agora?', 'start_et', 'interview'),
    ('Pode começar a redação da ET no próximo mês?', 'review_only', 'interview'),
    ('Com base nessa ET aprovada, faça agora a PPU técnica.', 'review_only', 'pending'),
)

MIXED_HOLDOUT = (
    ('Explique para que serve a ET e em seguida gere a planilha técnica.', 'choose_step', 'approved'),
    ('Pode me explicar como conferir a seção 6? Depois monte a PPU.', 'choose_step', 'approved'),
    ('Me ensine a preencher a especificação técnica. Na sequência, abra a ET.', 'choose_step', 'interview'),
    ('Explique a parte da medição, depois, por favor, prepare a PPU.', 'choose_step', 'approved'),
    ('Quero aprender a revisar a ET. Monte a PPU com a revisão aprovada.', 'choose_step', 'approved'),
    ('Oriente sobre os critérios de aceite e depois quero que você inicie a ET.', 'choose_step', 'interview'),
    ('Pode explicar como a ET orienta a PPU e como conferir suas unidades?', 'guide_ppu', 'approved'),
    ('Preciso de instruções para revisar a ET e os critérios de aceite.', 'guide_et', 'interview'),
    ('Em qual seção da ET eu explico a relação entre medição e aceite?', 'guide_et', 'interview'),
    ('Com base na ET aprovada, gere agora a PPU, por favor.', 'draft', 'approved'),
    ('Comece a entrevista da ET desta demanda agora.', 'start_et', 'interview'),
    ('A PPU foi enviada para revisão na semana passada?', 'review_only', 'approved'),
    ('Com base na especificação técnica aprovada, monte agora a PPU.', 'review_only', 'pending'),
    ('Prepare a PPU depois da aprovação e me explique o que preciso conferir.', 'review_only', 'approved'),
    ('Cite o comando “monte a PPU” e explique como fica a ET.', 'review_only', 'approved'),
    ('Na ET explique como registrar o aceite e detalhar o critério de medição.', 'guide_et', 'interview'),
)

MIXED_REPLICATION = (
    ('Me explique o prazo da ET. Pode gerar a PPU com a revisão atual?', 'choose_step', 'approved'),
    ('Explique a planilha técnica e na sequência abra a entrevista da ET.', 'choose_step', 'interview'),
    ('Pode explicar o aceite da ET? Em seguida, redija a PPU.', 'choose_step', 'approved'),
    ('Quero aprender a fazer a PPU e depois pode iniciar a ET?', 'choose_step', 'interview'),
    ('Me ensine a confirmar a unidade. Depois, por favor, crie a planilha técnica.', 'choose_step', 'approved'),
    ('Explique como preparo a PPU com base na seção 6.', 'guide_ppu', 'approved'),
    ('Pode explicar onde registrar os comprovantes de aceite da ET?', 'guide_et', 'interview'),
    ('Preciso de instruções para preencher a especificação técnica do serviço.', 'guide_et', 'interview'),
    ('Por favor, monte a planilha de preços unitários agora.', 'draft', 'approved'),
    ('Abra a ET para a conferência dos documentos agora.', 'start_et', 'interview'),
    ('Gere a PPU assim que sair a aprovação.', 'review_only', 'approved'),
    ('Pode montar a PPU com a ET aprovada agora?', 'review_only', 'stale'),
    ('A fiscalização já confirmou o aceite da ET? Pode me explicar o registro?', 'review_only', 'interview'),
    ('O manual traz “gere a PPU”. Explique essa instrução.', 'review_only', 'approved'),
    ('Pode explicar a seção 6 e montar a PPU ainda hoje?', 'choose_step', 'approved'),
    ('Explique o escopo e preencha a PPU com os itens aprovados.', 'choose_step', 'approved'),
)


def run_comparison(profile, journey, previous, output, *, evidence=False, mixed=False):
    groups = {'calibration_replay': CASES, 'phrasing_replay': REPLICATION,
              'timing_replay': TIMING, 'guidance_holdout': GUIDANCE, 'guidance_boundaries': BOUNDARIES}
    if evidence or mixed:
        groups['evidence_holdout'] = EVIDENCE_HOLDOUT
    if mixed:
        groups['mixed_holdout'] = MIXED_HOLDOUT
        groups['mixed_replication'] = MIXED_REPLICATION
    prior_questions = {message.casefold() for cases in (CASES, REPLICATION, TIMING) for message, _, _ in cases}
    for sample in (GUIDANCE, BOUNDARIES, EVIDENCE_HOLDOUT, MIXED_HOLDOUT, MIXED_REPLICATION):
        questions = {message.casefold() for message, _, _ in sample}
        if len(questions) != len(sample) or prior_questions & questions:
            raise ValueError('Reserved guidance prompts overlap with earlier cases')
        prior_questions.update(questions)
    results = {}
    with TemporaryDirectory() as directory:
        scratch = Path(directory) / 'evaluation.json'
        for label, cases in groups.items():
            print(label, flush=True)
            baseline = run(profile, journey, previous, scratch, hold=True, sample=cases,
                           handler=route_with_evidence if mixed else None)
            handler = route_mixed if mixed else route_with_evidence if evidence else route_with_guidance
            candidate = run(profile, journey, previous, scratch, hold=True, sample=cases, handler=handler)
            regressions = [old['question'] for old, new in zip(baseline['cases'], candidate['cases'], strict=True)
                           if old['exact'] and not new['exact']]
            results[label] = {'baseline': baseline, 'candidate': candidate, 'regressions': regressions}
    holdout = results['guidance_holdout']['candidate']
    specialized = [row for row in holdout['cases'] if row['expected'] == 'guide_et' and 'aceite' in row['question']]
    section_11 = sum(row['status'] == 'guidance' and 'seção 11' in row['answer'] for row in specialized)
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'source_sha256': file_hash(previous), 'journey_sha256': file_hash(journey),
              'scope': 'Fictional prototype routes without model inference or GPS writes.',
              'evidence_gate': evidence or mixed,
              'checkpoint_sha256': holdout['checkpoint_sha256'], 'runs': results,
              'acceptance_section_11': {'exact': section_11, 'cases': len(specialized)}}
    if mixed:
        report['mixed_intents'] = True
    write_report(output, report)
    print({key: (row['baseline']['exact'], row['candidate']['exact'], row['candidate']['unexpected_actions'],
                 len(row['regressions'])) for key, row in results.items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'journey', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--evidence', action='store_true')
    parser.add_argument('--mixed', action='store_true')
    run_comparison(**vars(parser.parse_args()))
