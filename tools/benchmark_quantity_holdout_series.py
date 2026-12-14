"""Evaluate newly completed curriculum stages on a fixed independent comparison."""
import argparse
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import time

import torch

from kuma_native.long_training import file_hash
from kuma_native.promotion import compare_results
from tools.benchmark_quantity_branching import measure, new_writer
from tools.benchmark_quantity_curriculum import ACTION, load_parent, validation_cases
from tools.train_procedure_staircase import write_report


FORMATS = (
    'Controle de versões do item [I] de {family}.\n'
    'A PPU na versão em revisão contém [P]. A ET na versão aprovada confirma [E].\n'
    'Descreva a mudança necessária antes de devolver a planilha.',
    'Retorno de homologação para {family}. A base prevê [E]. '
    'A coluna de quantidades da PPU do item [I] está preenchida com [P]. '
    'Redija a exigência de correção com os dois registros.',
    'Quadro consolidado {family}.\nRef. [I] | ET verificada [E] | proposta protocolada [P]\n'
    'Qual é a orientação a registrar para o quantitativo apresentado?',
    'Conferência após divergência. Para {family}, o registro [I] foi lançado na PPU com [P]. '
    'A quantidade exigida no descritivo de execução da ET é [E]. Qual providência cabe à equipe?',
    'Validação da versão eletrônica para {family}. Quantidade prescrita [E]. Quantidade enviada [P]. '
    'A linha em questão é [I]. Redija o encaminhamento da revisão.',
    'Ajuste de preenchimento solicitado. Na PPU de {family} aparecem [P] em [I]. '
    'A fonte de escopo fixa [E] para a mesma linha. Informe como a planilha deve ficar.',
)
HARD = (
    'Solicitação para saneamento.\nA especificação técnica confirma [E].\n'
    'Na planilha da empresa a mesma linha registra [P].\n'
    'O registro a corrigir é [I]. O que a equipe deve fazer com o lançamento?',
    'Solicitação para saneamento.\nA especificação técnica confirma [E].\n'
    'Na planilha da empresa a mesma linha registra [P].\n'
    'Identificador: [I]. O que o fiscal deve orientar com o lançamento?',
    'Solicitação para saneamento.\nA especificação técnica confirma [E].\n'
    'Na planilha da empresa a mesma linha registra [P].\n'
    'Identificador: [I]. O que a equipe deve fazer para corrigir o lançamento?',
)


def reshape(seed, amount, layouts):
    return [replace(row, prompt=layouts[index % len(layouts)].format(family=row.family) + '\nResposta:')
            for index,row in enumerate(validation_cases(seed,'test',amount))]


def evaluate(model, writer, cases):
    return {partition:measure(model,writer,rows) for partition,rows in cases.items()}


def compare(reference, current):
    baseline, candidate = {}, {}
    wording = 0
    for name, old in reference.items():
        for key,row in old.items():
            identity = f'{name}/{key}'
            proposal = current[name][key]
            baseline[identity] = 'verified' if row['accepted'] is not None else 'review'
            candidate[identity] = 'verified' if proposal['accepted'] is not None else 'review'
            if row['accepted'] is not None and row['accepted'] == proposal['accepted']:
                wording += 1
    previous_verified = sum(value == 'verified' for value in baseline.values())
    result = compare_results(baseline,candidate,historical_outputs_preserved=wording == previous_verified)
    return {**result,'previous_answers_identical':wording}


def load_candidate(args, model, fixed, checksums, checkpoint):
    payload = torch.load(checkpoint,weights_only=True,map_location='cpu')
    if (payload['base_sha256'],payload['adapter_sha256'],payload['parent_writer_sha256'],payload['route']) != (
        *checksums,file_hash(args.initial),ACTION
    ):
        raise ValueError(f'Unexpected curriculum basis for {checkpoint}')
    writer = new_writer(fixed,payload['inserted_width'],model)
    writer.load_state_dict(payload['state'],strict=True)
    return writer.requires_grad_(False)


def run(args):
    args.output.mkdir(parents=True,exist_ok=True)
    started = time.monotonic()
    model,fixed,checksums = load_parent(args)
    cases = {'new_technical_layouts':reshape(8024000,24,FORMATS),
             'hard_saneamento':reshape(8028000,9,HARD),
             'protected':validation_cases(7630000,'test',12)}
    cases_digest = sha256(json.dumps({name:[asdict(row) for row in rows] for name,rows in cases.items()},
                                    sort_keys=True).encode()).hexdigest()
    basis = {'base_sha256':checksums[0], 'adapter_sha256':checksums[1],
             'parent_writer_sha256':file_hash(args.initial), 'validated_writer_sha256':file_hash(args.validated),
             'cases_sha256':cases_digest}
    target=args.output/'report.json'
    if args.resume:
        report = json.loads(target.read_bytes())
        if any(report.get(key) != value for key,value in basis.items()):
            raise ValueError('The prior report uses other model weights or evaluation cases')
        reference = report['reference']
        for stage in report['stages'].values():
            stage['decision'] = compare(reference,stage['outputs'])
    else:
        writer=load_candidate(args,model,fixed,checksums,args.validated)
        reference=evaluate(model,writer,cases)
        report = {'scope':'Fixed fictional independent wording. Candidates are never trained on these probes.',
                  **basis,'cases':{k:len(v) for k,v in cases.items()},'reference':reference,'stages':{}}
    write_report(target,report)
    print('VALIDATED', {k:sum(bool(r['accepted']) for r in v.values()) for k,v in reference.items()},flush=True)
    verified = set()
    while True:
        archive=json.loads((args.curriculum/'report.json').read_bytes())
        for block in archive['stages']:
            if block['stage'] < args.min_stage or set(block['arms']) != {'sequential','reptile'}:
                continue
            for arm, record in block['arms'].items():
                key=f"{arm}-{block['stage']}"
                path=args.curriculum/record['checkpoint']
                if key in report['stages']:
                    if report['stages'][key]['checkpoint_sha256'] != record['sha256']:
                        raise ValueError(f'Previously evaluated checkpoint changed {path}')
                    if key not in verified and file_hash(path) != record['sha256']:
                        raise ValueError(f'Changed checkpoint {path}')
                    verified.add(key)
                    continue
                if file_hash(path)!=record['sha256']:
                    raise ValueError(f'Changed checkpoint {path}')
                writer=load_candidate(args,model,fixed,checksums,path)
                verified.add(key)
                outputs=evaluate(model,writer,cases)
                decision=compare(reference,outputs)
                report['stages'][key]={'checkpoint_sha256':record['sha256'],
                                       'examples':block['cumulative_cases'],'decision':decision,'outputs':outputs}
                write_report(target,report)
                print(key,decision['candidate_correct'],decision['baseline_correct'],
                      len(decision['regressions']),decision['previous_answers_identical'],flush=True)
        if 'reserved_selected' in archive or time.monotonic()-started > args.max_seconds:
            return
        time.sleep(25)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for option in ('parent','adapter','initial','validated','curriculum','output'):
        parser.add_argument(option,type=Path)
    parser.add_argument('--min-stage',type=int,default=3)
    parser.add_argument('--max-seconds',type=int,default=9000)
    parser.add_argument('--threads',type=int,default=2)
    parser.add_argument('--resume',action='store_true',help='Reuse the same completed reference and stage evaluations')
    args=parser.parse_args()
    if min(args.min_stage,args.max_seconds,args.threads)<1:
        parser.error('Choose positive limits')
    torch.set_num_threads(args.threads)
    run(args)
