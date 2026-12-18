"""Compare draft adapters for clauses about verified quantities, exclusions, and acceptance."""

import json
from argparse import ArgumentParser
from dataclasses import dataclass
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.unified import UnifiedKuma
from tools.train_conditioned_procedures import cache, train


@dataclass(frozen=True)
class Sample:
    prompt: str
    target: str


WORDING = (
    'Execute [Q]. Exclua [S] do escopo e aceite a entrega mediante [A].',
    'O escopo prevê [Q], com exclusão de [S]. O aceite requer [A].',
)
TRAIN_FAMILIES = ('capacitação', 'instrumentação', 'saneamento', 'civil')
RESERVED_FAMILIES = ('armazém', 'patrimônio', 'geotecnia', 'laboratório', 'logística', 'inventário')
RESERVED_FACTS = (
    ('6 turmas', 'deslocamento dos alunos', 'lista de presença assinada'),
    ('9 relatórios', 'locação de equipamentos', 'laudo técnico homologado'),
    ('4 ensaios', 'substituição de bombas', 'certificado de calibração'),
    ('12 inspeções', 'reparo de juntas', 'ficha de verificação assinada'),
    ('8 coletas', 'transporte de reagentes', 'registro de cadeia de custódia'),
    ('3 vistorias', 'pintura das estruturas', 'ata de vistoria aprovada'),
)
INSTRUCTIONS = (
    'A contratada executará o quantitativo indicado, respeitará a exclusão e comprovará o aceite.',
    'Registre em cláusula os limites do serviço, a entrega e o comprovante de recebimento.',
    'Componha a cláusula da ET. Quantidade, exclusão e aceite são obrigatórios.',
    'Prepare o texto de execução, escopo excluído e condição de aceite.',
)
LAYOUTS = (
    'Quantidade: [Q]\nFora do escopo: [S]\nAceite: [A]',
    'Aceite confirmado: [A]\nQuantidade vigente: [Q]\nExclusão expressa: [S]',
    'Escopo excluído: [S]\nComprovação exigida: [A]\nEntrega mensurável: [Q]',
)


def prompt(family, instruction, layout):
    return f'Especificação técnica de {family}.\n{LAYOUTS[layout]}\n{instruction}\nResposta:'


def run(profile: Path, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    config = json.loads(profile.read_bytes())
    torch.set_num_threads(2)
    runtime = UnifiedKuma.from_profile(profile, config)
    model = runtime.model
    normal = model.norm
    families = [
        [Sample(prompt(family, rule, layout), WORDING[index % 2])
         for layout in (0, 1) for index, rule in enumerate(INSTRUCTIONS[:3])]
        for family in TRAIN_FAMILIES
    ]
    reserved = [prompt(family, INSTRUCTIONS[-1], 2) for family in RESERVED_FAMILIES]
    values = [dict(zip(('Q', 'S', 'A'), facts, strict=True)) for facts in RESERVED_FACTS]
    with runtime.lock, model.active('writer'):
        encoded = [cache(model, rows, 'cpu') for rows in families]
        family_batches = [[(0, features[:3]), (0, features[3:])] for features in encoded]
        episodes = [family_batches for _ in range(8)]
        prefix = exact_reply_prefix(WORDING)
        baseline = model.generate_many(reserved, 85, valid_utf8=True, prefix_ok=prefix)
        report = {
            'fictional': True, 'checkpoint_sha256': config['checkpoint_sha256'], 'train': 24,
            'holdout': 6, 'updates_per_candidate': 64, 'promoted': False,
            'baseline': baseline, 'candidates': {},
        }
        allowed = {text.casefold() for text in WORDING}
        for rank in (24, 48):
            for method in ('sequential', 'reptile'):
                torch.manual_seed(231)
                writer = ConditionedProcedure(normal, model.cfg.width, rank, (0,)).eval()
                history = train(writer, model, episodes, 'cpu', meta=method == 'reptile')
                model.norm = writer
                try:
                    with writer.activate(0):
                        raw = model.generate_many(reserved, 85, valid_utf8=True, prefix_ok=prefix)
                finally:
                    model.norm = normal
                accepted = [render_reply(draft, facts) if draft.strip().casefold() in allowed else None
                            for draft, facts in zip(raw, values, strict=True)]
                key = f'{rank}-{method}'
                report['candidates'][key] = {
                    'parameters': sum(p.numel() for p in writer.parameters() if p.requires_grad),
                    'loss': round(history[-1], 4), 'accepted': sum(bool(text) for text in accepted),
                    'drafts': raw, 'rendered': accepted,
                }
                torch.save(writer.state_dict(), output / f'{key}.pt')
                (output / 'result.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n',
                                                     encoding='utf-8')
                print(key, report['candidates'][key]['accepted'], '/', len(reserved), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    run(**vars(parser.parse_args()))
