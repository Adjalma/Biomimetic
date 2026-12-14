"""Research-only learned byte-span head on a frozen Kuma backbone.

Outputs literal source spans, not unconstrained text. The backbone stays intact.
The experiment evaluates only explicitly annotated item lines, not whole contracts.
"""
import argparse
import hashlib
import json
import random
import re
from pathlib import Path

import torch
from torch import nn
from torch.nn.functional import cross_entropy

from .continuation import load_parent
from .contract_evaluation import table_rows
from .data import read_examples
from .model import ByteCodec


def annotated_lines(examples):
    """Align explicit field labels to exact source byte spans; skip unsupported forms."""
    for e in examples:
        for row in table_rows(e.target):
            if len(row) != 4:
                continue
            ident = row[0]
            matching = [line for line in e.prompt.splitlines()
                        if re.match(rf"^(?:Item|Entrega|Identificador) {re.escape(ident)}(?:[.: ]|$)", line)]
            if len(matching) != 1:
                continue
            line = matching[0]
            patterns = (
                r"Item (?P<identifier>\d+): (?:serviço )?(?P<service>[^;]+); unidade (?P<unit>[^;]+); quantidade (?P<quantity>[^;]+); (?:aceite|evidência): .+",
                r"Entrega (?P<identifier>\d+) — quantidade: (?P<quantity>[^;]+); unidade: (?P<unit>[^;]+); serviço: (?P<service>[^;]+); conferência: .+",
                r"Identificador (?P<identifier>\d+)\. Serviço confirmado = (?P<service>.+?)\. Medida = (?P<unit>.+?)\. Quantitativo = (?P<quantity>.+?)\. Aceite: .+",
            )
            match = next((m for pattern in patterns if (m := re.fullmatch(pattern, line))), None)
            names = ("identifier", "service", "unit", "quantity")
            if match is None or [match[name] for name in names] != row:
                continue
            offsets = []
            for name in names:
                start, end = match.span(name)
                offsets.extend((len(line[:start].encode()), len(line[:end].encode()) - 1))
            yield line, offsets


class SpanHead(nn.Module):
    def __init__(self, width):
        super().__init__()
        self.projection = nn.Linear(width, 8)

    def forward(self, features):
        return self.projection(features).transpose(0, 1)

    def predict(self, features):
        logits = self(features)
        spans = []
        for start, end in zip(logits[::2], logits[1::2]):
            score = start[:, None] + end[None, :]
            score = score.masked_fill(torch.ones_like(score, dtype=torch.bool).tril(-1), -torch.inf)
            index = int(score.argmax())
            spans.extend(divmod(index, score.shape[1]))
        return spans


@torch.no_grad()
def features(backbone, text):
    ids = torch.tensor([[ByteCodec.bos, *ByteCodec.encode(text)]], device=backbone.embedding.weight.device)
    x = backbone.embedding(ids)
    for block in backbone.blocks:
        x = block(x)
    return backbone.norm(x)[0, 1:].float().cpu()


def measure(head, rows):
    exact = fields = 0
    for x, target in rows:
        predicted = head.predict(x)
        hits = sum(predicted[i:i+2] == target[i:i+2] for i in range(0, 8, 2))
        fields += hits
        exact += hits == 4
    return {'lines': len(rows), 'exact_lines': exact, 'exact_fields': fields, 'fields': 4 * len(rows)}


def run(parent, dataset, output, train_limit=128, valid_limit=64, epochs=15, seed=808):
    torch.manual_seed(seed)
    torch.set_num_threads(4)
    rng = random.Random(seed)
    examples = read_examples(dataset, dataset.parent, allow_synthetic=True)
    if any(e.split not in ('train', 'validation') for e in examples):
        raise ValueError('Test data excluded from training and selection')
    train = [e for e in examples if e.split == 'train']
    valid = [e for e in examples if e.split == 'validation']
    if {e.family for e in train} & {e.family for e in valid}:
        raise ValueError('Validation families must be separate')
    backbone = load_parent(parent).eval().requires_grad_(False)
    def collect(rows, limit):
        lines = list(annotated_lines(rows))
        rng.shuffle(lines)
        return [(features(backbone, text), offsets) for text, offsets in lines[:limit]]
    train_rows, valid_rows = collect(train, train_limit), collect(valid, valid_limit)
    if not train_rows or not valid_rows:
        raise ValueError('No usable annotated lines')
    head = SpanHead(backbone.cfg.width)
    before = measure(head, valid_rows)
    opt = torch.optim.AdamW(head.parameters(), lr=.003)
    history = []
    for epoch in range(epochs):
        rng.shuffle(train_rows)
        total = 0.
        for x, y in train_rows:
            opt.zero_grad()
            loss = cross_entropy(head(x), torch.tensor(y))
            loss.backward()
            opt.step()
            total += float(loss.detach())
        history.append(total / len(train_rows))
    after = measure(head, valid_rows)
    output.mkdir(parents=True, exist_ok=False)
    parent_hash = hashlib.sha256(parent.read_bytes()).hexdigest()
    torch.save({'format': 'kuma-span-head-v1', 'parent_sha256': parent_hash,
                'width': backbone.cfg.width, 'weights': head.state_dict()}, output / 'span-head.pt')
    report = {'parent_sha256': parent_hash, 'backbone_parameters': sum(p.numel() for p in backbone.parameters()),
              'trained_parameters': sum(p.numel() for p in head.parameters()), 'train_lines': len(train_rows),
              'validation_before': before, 'validation_after': after, 'training_loss': history,
              'synthetic': True, 'backbone_frozen': True, 'production_ready': False,
              'scope': 'annotated item lines only; not full PPU or ET generation'}
    (output / 'report.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--parent', type=Path, required=True)
    p.add_argument('--dataset', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--train-limit', type=int, default=128)
    p.add_argument('--valid-limit', type=int, default=64)
    p.add_argument('--epochs', type=int, default=15)
    a = p.parse_args()
    run(a.parent, a.dataset, a.output, a.train_limit, a.valid_limit, a.epochs)
