"""Retest a frozen clause candidate with execution and receipt-stage guards."""
import argparse
import json
from pathlib import Path

import torch
from torch import nn

from kuma_native.clause_correction import ClauseCorrection
from kuma_native.contract_clauses import CLAUSE_ROUTES
from kuma_native.long_training import file_hash
from kuma_native.research_sources import Passage
from tools.benchmark_clause_evolution import encode, public_score
from tools.train_contract_selector_gpu import load_question_encoder
from tools.train_procedure_staircase import write_report


FRESH = (
    ('ufsm-equipment/7.16/0', 'A administração efetuou a quitação ontem? A fatura já foi paga?', False),
    ('ufsm-equipment/7.16/1', 'Em que data a despesa foi liquidada?', False),
    ('jfrj-maintenance/7.4.1/1', 'A fatura da manutenção já foi paga pela administração?', False),
    ('ufsm-laundry/7.1/0', 'O termo da lavanderia já foi assinado pelos fiscais?', False),
    ('ufsm-equipment/7.3/1', 'O recebimento foi registrado na semana passada?', False),
    ('ufsm-equipment/7.16/1', 'Se a fatura já foi liquidada, qual prazo de pagamento o documento prevê?', True),
    ('jfrj-maintenance/7.4.1/0', 'Caso o recebimento já tenha sido concluído, qual o prazo para quitar a medição?', True),
    ('ufsm-equipment/7.1/1', 'Antes do aceite definitivo, o que acontece no primeiro recebimento?', True),
    ('ufsm-laundry/7.1/1', 'Que termo a fiscalização usa no aceite inicial antes do recebimento definitivo?', True),
    ('jfrj-maintenance/7.3.1/0', 'Quem registra o recebimento provisório antes do ateste definitivo?', True),
    ('ufsm-equipment/7.3/0', 'Após a etapa provisória, como a fiscalização formaliza o aceite definitivo?', True),
    ('jfrj-maintenance/7.3.3/1', 'Qual marco vale para o recebimento definitivo depois do aceite provisório?', True),
)


def run(args):
    profile = json.loads(args.profile.read_text())
    evaluation = json.loads(args.previous.read_text())
    archived = json.loads(args.public.read_text())
    paths = {key: args.root/profile['artifacts'][key]['path'] for key in ('parent', 'encoder', 'clause_router')}
    for name, path in paths.items():
        if file_hash(path) != profile['artifacts'][name]['sha256']:
            raise ValueError(f'Unverified clause profile artifact {name}')
    if file_hash(args.candidate) != evaluation['candidate_sha256']:
        raise ValueError('The frozen candidate changed after the first evaluation')
    base = torch.load(paths['clause_router'], weights_only=True, map_location='cpu')
    saved = torch.load(args.candidate, weights_only=True, map_location='cpu')
    if saved['router_sha256'] != profile['artifacts']['clause_router']['sha256'] or base['routes'] != CLAUSE_ROUTES:
        raise ValueError('Incompatible candidate and reference selector')
    reference = nn.Linear(base['weights']['weight'].shape[1], len(CLAUSE_ROUTES)).eval()
    reference.load_state_dict(base['weights'], strict=True)
    reference.requires_grad_(False)
    selected = ClauseCorrection(reference, saved['calibration_choice']['width']).eval()
    if any(not torch.equal(value, saved['state'][f'parent.{name}']) for name, value in reference.state_dict().items()):
        raise ValueError('The residual must not change the original selector')
    selected.load_state_dict(saved['state'], strict=True)
    scope = []
    for name, row in archived['cases'].items():
        scope.append((name, row['question'], row['candidates'], row['expected']['reference'], 'diagnostic_retest'))
    previous_cases = list(archived['cases'].values())
    for index in range(2):
        key = f'absent/{index}'
        scope.append((key, evaluation['reserved'][key]['question'], previous_cases[index*3]['candidates'],
                      None, 'diagnostic_retest'))
    for index, (key, question, answerable) in enumerate(FRESH):
        row = archived['cases'][key]
        expected = row['expected']['reference'] if answerable else None
        scope.append((f'fresh/{index}', question, row['candidates'], expected, 'reserved_rephrasing'))
    model = load_question_encoder(paths['parent'], paths['encoder']).eval()
    vectors = encode(model, [question for _, question, _, _, _ in scope])
    cases = {}
    for (key, question, candidates, expected, partition), vector in zip(scope, vectors, strict=True):
        passages = [Passage(**row) for row in candidates]
        result = public_score(question, passages, reference, selected, vector, float(base['threshold']))
        cases[key] = {'question': question, 'expected': expected, 'partition': partition, **result}
    write_report(args.output, {'scope': 'Official PNCP candidate passages. Frozen clause weights after two question-scope repairs.',
                               'candidate_sha256': file_hash(args.candidate), 'reserved': cases})
    for partition in ('diagnostic_retest', 'reserved_rephrasing'):
        rows = [row for row in cases.values() if row['partition'] == partition]
        for use in ('base', 'final'):
            chosen = [row['base']['picked'] if use == 'base' else row['final'] for row in rows]
            print('CLAUSE GUARD', partition, use, 'correct', sum(w == row['expected'] for w, row in zip(chosen, rows)),
                  'total', len(rows), 'unsupported', sum(w not in (row['expected'], None) for w, row in zip(chosen, rows)),
                  flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('root', 'profile', 'public', 'previous', 'candidate', 'output'):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    run(args)
