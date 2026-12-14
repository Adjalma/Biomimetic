"""Expand training on PPU quantity discrepancies while protecting the existing writer."""
import argparse
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from pickle import UnpicklingError
import random
from shutil import copyfile
from tempfile import NamedTemporaryFile
import time

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import CUES, WORDING
from kuma_native.procedure_growth import ProcedureGrowth
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import action_update, cache
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import exercise, write_report
from tools.train_quantity_language_diversity import assess, examples


ACTION = 7
OBSERVATIONS = (
    'A ET confirma [E] e a proposta preencheu [P]. Os dois valores são divergentes.',
    'O registro de referência tem [E]. A linha lançada na PPU contém [P].',
    'PPU: [P]. ET: [E]. A comparação do quantitativo indica divergência.',
    'ET, total aprovado [E]. PPU, total recebido [P]. Quantitativos incompatíveis.',
    'Total preenchido na planilha [P]. Total amparado pela especificação [E].',
    f'{CUES[ACTION]}.',
)
LAYOUTS = (
    ('Revisão de uma PPU de {subject}.\nContexto: {location}, {period}.\n{finding} para [I].',
     'Oriente a equipe com os dados das fontes.'),
    ('Nota de devolução para {subject}. Item [I] do quadro de {location}.\n{finding}\nReferência temporal: {period}.',
     'Que correção preciso registrar?'),
    ('Quadro de diferenças de {subject}, {period}.\nLocal: {location}\nItem [I]\n{finding}',
     'Redija a observação técnica.'),
    ('Na conferência de {subject} em {location}, no período {period}, encontramos o seguinte no item [I].\n{finding}',
     'Deixe explícito o que a equipe deve ajustar.'),
    ('Encaminhamento de revisão. Caderno de {subject} em {location}, {period}.\nLinha [I].\n{finding}',
     'Como corrigimos esse lançamento?'),
    ('A equipe de {location} está conferindo {subject}, {period}.\nRegistro [I]: {finding}',
     'Escreva a devolutiva com os quantitativos das duas fontes.'),
)
RESERVED = (
    ('Checagem da proposta de {subject}, item [I], em {location} ({period}).\n{finding}',
     'O quantitativo está correto? Informe o ajuste com as fontes.'),
    ('Leia o quadro da entrega de {subject}.\nCódigo [I]. Local {location}. Quando: {period}.\n{finding}',
     'Qual encaminhamento devo colocar na revisão da PPU?'),
    ('Revisão de uma PPU de {subject}.\n{finding} no item [I].\nUnidade de operação: {location}, {period}.',
     'Oriente a equipe com os dados das fontes.'),
)


def sample(seed, split, *, reserved=False):
    case = next(row for row in examples(seed, 1, split, layout=0) if row.group == ACTION)
    origin = exercise(seed*10 + ACTION, split, scenario=seed).source
    rng = random.Random(2813 + 23*seed)
    variants = RESERVED if reserved else LAYOUTS
    style = rng.randrange(len(variants))
    header, instruction = variants[style]
    fields = {'subject': case.family, 'location': origin['place'], 'period': origin['period'],
              'finding': rng.choice(OBSERVATIONS)}
    prompt = f'{header.format(**fields)}\n{instruction}\nResposta:'
    return style, replace(case, prompt=prompt, target=rng.choice(WORDING[ACTION]))


def progression(start, block_size, repeats):
    known = set()
    for _ in range(repeats):
        block = []
        while len(block) < block_size:
            genre, case = sample(start, 'train')
            start += 1
            key = case.prompt, case.target
            if key not in known:
                known.add(key)
                block.append((genre, case))
        yield block


def episodes(cases, encoded, seed):
    genres = defaultdict(list)
    for (genre, _), features in zip(cases, encoded, strict=True):
        genres[genre].append(features)
    rng = random.Random(seed)
    batches = []
    for rows in genres.values():
        rng.shuffle(rows)
        batches.extend([(ACTION, rows[start:start+8]) for start in range(0, len(rows), 8)])
    rng.shuffle(batches)
    return [batches[start:start+3] for start in range(0, len(batches), 3)]


def fit(model, writer, schedule, *, meta):
    parameters = [p for p in writer.parameters() if p.requires_grad]
    history = []
    for start in range(0, len(schedule), 2):
        origin = state(parameters) if meta else None
        fast = []
        for episode in schedule[start:start+2]:
            if meta:
                restore(parameters, origin)
            opt = torch.optim.AdamW(parameters, lr=.0010)
            for batch in episode:
                history.append(action_update(writer, model, opt, batch, 'cpu'))
            if meta:
                fast.append(state(parameters))
        if meta:
            restore(parameters, [weight.lerp(torch.stack(centers).mean(0), .75)
                                 for weight, centers in zip(origin, zip(*fast))])
    return len(history), sum(history)/len(history)


def measure(model, writer, rows):
    model.norm = writer
    result = assess(model, writer, rows)
    return {'correct': sum(row['technical_valid'] for row in result), 'total': len(result), 'rows': result}


def encode_chunk(model, rows, directory, basis):
    if directory is None:
        return cache(model, rows, 'cpu'), False
    inputs = [(row.prompt, row.target) for row in rows]
    key = sha256(json.dumps([basis, inputs], ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    path = directory/f'{key}.pt'
    if path.is_file():
        try:
            saved = torch.load(path, weights_only=True, map_location='cpu')
            features = saved['features']
            if saved['key'] == key and len(features) == len(rows) and all(
                hidden.ndim == 2 and hidden.shape == (len(labels), model.cfg.width)
                and hidden.dtype == torch.float16 and labels.ndim == 1 and labels.dtype == torch.long
                for hidden, labels in features
            ):
                return features, True
        except (OSError, EOFError, KeyError, ValueError, TypeError, AttributeError, RuntimeError, UnpicklingError):
            # An incomplete local cache is recoverable from the verified frozen weights.
            pass
    features = cache(model, rows, 'cpu')
    with NamedTemporaryFile(dir=directory, suffix='.tmp', delete=False) as stream:
        temporary = Path(stream.name)
    try:
        torch.save({'key': key, 'features': features}, temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return features, False


def load_parent(args):
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    checksums = file_hash(args.parent), file_hash(args.adapter)
    checkpoint = torch.load(args.initial, weights_only=True, map_location='cpu')
    if checksums != (checkpoint['base_sha256'], checkpoint['adapter_sha256']):
        raise ValueError('The quantity writer requires the base and adapter used in its original run')
    writer = ConditionedProcedure(model.norm, model.cfg.width, checkpoint['rank'], checkpoint['routes'])
    writer.load_state_dict(checkpoint['state'], strict=True)
    return model, writer.requires_grad_(False).eval(), checksums


def validation_cases(start, split, count):
    return [sample(seed, split, reserved=True)[1] for seed in range(start, start + count)]


def save(path, corresponding, rank, checksums, initial):
    torch.save({'state': corresponding.state_dict(), 'route': ACTION, 'inserted_width': rank,
                'base_sha256': checksums[0], 'adapter_sha256': checksums[1], 'parent_writer_sha256': initial}, path)
    return file_hash(path)


def resume_stages(source, destination, basis, candidates, *, block_size, blocks, rank):
    """Restore completed paired stages into a separate archive."""
    manifest = source/'report.json'
    report_bytes = manifest.read_bytes()
    previous = json.loads(report_bytes)
    keys = ('base_sha256', 'adapter_sha256', 'parent_writer_sha256')
    if tuple(previous[key] for key in keys) != basis:
        raise ValueError('The earlier curriculum must use the same base, adapter and writer')
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise ValueError('Copy the earlier curriculum into an empty output directory')
    stages = []
    selected = None
    best = previous['calibration_baseline']['correct']
    verified = []
    for number, record in enumerate(previous['stages'], 1):
        if record['stage'] != number or record['new_cases'] != block_size or record['cumulative_cases'] != number*block_size:
            raise ValueError('The earlier stages must use the same block size and contiguous numbering')
        arms = record['arms']
        if arms.keys() != candidates.keys():
            if number == len(previous['stages']) and arms.keys() < candidates.keys():
                break
            raise ValueError('Only the last stage may be incomplete')
        for name in candidates:
            row = arms[name]
            filename = f'{name}-{number}.pt'
            path = source/filename
            if row['checkpoint'] != filename or file_hash(path) != row['sha256']:
                raise ValueError(f'The earlier checkpoint changed: {filename}')
            verified.append((path, row['sha256']))
            if row['calibration']['correct'] > best and row['old_active_identical']:
                best = row['calibration']['correct']
                selected = {'name': name, 'stage': number, 'checkpoint': filename,
                            'sha256': row['sha256']}
        stages.append(record)
    if not stages:
        raise ValueError('At least one paired stage must be complete')
    if blocks < len(stages):
        raise ValueError('The total number of stages cannot be lower than the completed number')
    for name, writer in candidates.items():
        path = source/stages[-1]['arms'][name]['checkpoint']
        payload = torch.load(path, map_location='cpu', weights_only=True)
        if (tuple(payload[key] for key in keys), payload['route'], payload['inserted_width']) != (basis, ACTION, rank):
            raise ValueError(f'The earlier checkpoint is incompatible: {path.name}')
        writer.load_state_dict(payload['state'], strict=True)
    for path, expected_hash in verified:
        target = destination/path.name
        copyfile(path, target)
        if file_hash(target) != expected_hash:
            raise ValueError(f'The copied checkpoint differs from the earlier report: {path.name}')
    report = {key: previous[key] for key in (*keys, 'scope', 'calibration_baseline', 'old_active_baseline')}
    return {**report, 'stages': stages, 'selected': selected,
            'resumed_from': {'archive': str(source), 'report_sha256': sha256(report_bytes).hexdigest(),
                             'stages': len(stages)}}


def run(args):
    started = time.monotonic()
    args.output.mkdir(parents=True, exist_ok=True)
    model, stable, checksums = load_parent(args)
    initial = file_hash(args.initial)
    calibration = validation_cases(7150000, 'validation', 20)
    heldout = validation_cases(7170000, 'test', 28)
    old = [row for row in examples(7160000, 4, 'validation', layout=5) if row.group != ACTION]
    candidates = {}
    for name in ('sequential', 'reptile'):
        torch.manual_seed(84681)
        candidates[name] = ProcedureGrowth(stable, model.cfg.width, args.rank, (ACTION,)).eval()
    if args.resume_from is None:
        retained = measure(model, stable, old)
        baseline = measure(model, stable, calibration)
        report = {'base_sha256': checksums[0], 'adapter_sha256': checksums[1], 'parent_writer_sha256': initial,
                  'scope': 'Fictional contextual variations of verified quantity discrepancies. Frozen production-free study.',
                  'calibration_baseline': baseline, 'old_active_baseline': retained, 'stages': [], 'selected': None}
    else:
        report = resume_stages(args.resume_from, args.output, (*checksums, initial), candidates,
                               block_size=args.block_size, blocks=args.blocks, rank=args.rank)
    write_report(args.output/'report.json', report)
    feature_cache = getattr(args, 'feature_cache', None)
    cache_basis = None
    if feature_cache is not None:
        cache_basis = ('kuma-quantity-hidden-cpu-v1', *checksums,
                       file_hash(Path(__file__).with_name('train_conditioned_procedures.py')),
                       file_hash(Path(__file__).resolve().parents[1]/'kuma_native/model.py'))
        feature_cache.mkdir(parents=True, exist_ok=True)
        report['feature_cache'] = {'path': str(feature_cache), 'rows_reused': 0, 'rows_encoded': 0}
    complete = len(report['stages'])
    retained = report['old_active_baseline']
    selected = report['selected']
    best = (report['stages'][selected['stage']-1]['arms'][selected['name']]['calibration']['correct']
            if selected else report['calibration_baseline']['correct'])
    for step, block in enumerate(progression(7080000, args.block_size, args.blocks), 1):
        if step <= complete:
            continue
        encoded = []
        for begin in range(0, len(block), 96):
            if time.monotonic() - started > args.max_seconds:
                break
            rows = [row for _, row in block[begin:begin+96]]
            chunk, reused = encode_chunk(model, rows, feature_cache, cache_basis)
            encoded.extend(chunk)
            if feature_cache is not None:
                report['feature_cache']['rows_reused' if reused else 'rows_encoded'] += len(chunk)
                report['encoding'] = {'stage': step, 'prepared': len(encoded), 'total': len(block)}
                write_report(args.output/'report.json', report)
            if begin % 384 == 0:
                print('QUANTITY CACHE', step, len(encoded), len(block), flush=True)
        if len(encoded) != len(block):
            report['interrupted_stage'] = {'number': step, 'encoded_without_training': len(encoded)}
            break
        report.pop('encoding', None)
        schedule = episodes(block, encoded, 6231 + step)
        block_report = {'stage': step, 'new_cases': len(block), 'cumulative_cases': step*len(block), 'arms': {}}
        report['stages'].append(block_report)
        for name, writer in candidates.items():
            updates, loss = fit(model, writer, schedule, meta=name == 'reptile')
            observed = measure(model, writer, calibration)
            # Both new paths are disabled for these unrelated, previously supported cases.
            identical = measure(model, writer, old)['rows'] == retained['rows']
            filename = f'{name}-{step}.pt'
            digest = save(args.output/filename, writer, args.rank, checksums, initial)
            block_report['arms'][name] = {'calibration': observed, 'old_active_identical': identical,
                                          'updates': updates, 'loss': loss, 'checkpoint': filename, 'sha256': digest}
            if observed['correct'] > best and identical:
                best = observed['correct']
                report['selected'] = {'name': name, 'stage': step, 'checkpoint': filename, 'sha256': digest}
            print('QUANTITY STAGE', step, name, observed['correct'], observed['total'], identical, flush=True)
            write_report(args.output/'report.json', report)
    report['reserved_baseline'] = measure(model, stable, heldout)
    if picked := report['selected']:
        writer = candidates[picked['name']]
        payload = torch.load(args.output/picked['checkpoint'], weights_only=True)
        writer.load_state_dict(payload['state'], strict=True)
        report['reserved_selected'] = measure(model, writer, heldout)
    report['seconds'] = round(time.monotonic() - started, 2)
    write_report(args.output/'report.json', report)
    print('QUANTITY COMPLETE', report['selected'], report['seconds'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'initial', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--resume-from', type=Path, help='Continue completed paired stages in a separate output directory')
    parser.add_argument('--feature-cache', type=Path, help='Persist encoded chunks of the frozen model, including partial stages')
    parser.add_argument('--block-size', type=int, default=1536)
    parser.add_argument('--blocks', type=int, default=4)
    parser.add_argument('--rank', type=int, default=32)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--max-seconds', type=int, default=9000)
    args = parser.parse_args()
    if min(args.block_size, args.blocks, args.rank, args.threads, args.max_seconds) < 1:
        parser.error('Choose positive compute budgets')
    torch.set_num_threads(args.threads)
    run(args)
