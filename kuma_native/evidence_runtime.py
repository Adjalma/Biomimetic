"""Research-only PPU inference on Kuma's source spans, with fail-closed verification.

No contract is certified; only the explicit supported source grammar is accepted.
The persistent ledger stores verified evidence, never unreviewed output for replay.
"""
import hashlib
import json
from pathlib import Path
import re
import sqlite3

import torch

from .continuation import load_parent
from .evidence_learning import SpanHead, features
from .evidence_ppu import extract_rows, render_ppu, UnsupportedEvidence, verify_ppu
from .long_training import file_hash

ACTIVE_198M_SHA = 'f9d65b593ad27e24ade95e202a089e803623cef97d0dc6a20ff7ace14d901fb6'
ACTIVE_198M_PARAMETERS = 198597888


class EvidenceMemory:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS evidence (
            source_sha256 TEXT NOT NULL, model_sha256 TEXT NOT NULL,
            head_sha256 TEXT NOT NULL, source TEXT NOT NULL, ppu TEXT NOT NULL,
            PRIMARY KEY(source_sha256, model_sha256, head_sha256))''')

    def remember(self, source, ppu, model_sha256, head_sha256):
        if not verify_ppu(source, ppu):
            raise UnsupportedEvidence('Unverified PPU must not enter memory')
        source_hash = hashlib.sha256(source.encode()).hexdigest()
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT OR IGNORE INTO evidence VALUES (?,?,?,?,?)',
                       (source_hash, model_sha256, head_sha256, source, ppu))
        return source_hash

    def recall(self, source, model_sha256, head_sha256):
        source_hash = hashlib.sha256(source.encode()).hexdigest()
        with sqlite3.connect(self.path) as db:
            row = db.execute('SELECT source,ppu FROM evidence WHERE source_sha256=? AND model_sha256=? AND head_sha256=?',
                             (source_hash, model_sha256, head_sha256)).fetchone()
        if row is None:
            return None
        if row[0] != source or not verify_ppu(source, row[1]):
            raise UnsupportedEvidence('Invalid persistent evidence')
        return row[1]


def neural_table(source, backbone, head):
    """Predict byte spans on candidate item lines, without gold labels."""
    rows = []
    for line in source.splitlines():
        if not re.match(r'^\s*Item\b', line, re.I):
            continue
        raw = line.encode()
        offsets = head.predict(features(backbone, line))
        try:
            cells = [raw[s:e+1].decode('utf-8', errors='strict')
                     for s, e in zip(offsets[::2], offsets[1::2])]
        except UnicodeDecodeError as error:
            raise UnsupportedEvidence('Invalid UTF-8 span') from error
        if not re.fullmatch(r'[1-9]\d*', cells[0]) or any(not c.strip() or '|' in c for c in cells):
            raise UnsupportedEvidence('Invalid predicted field')
        rows.append(cells)
    if not rows or len({r[0] for r in rows}) != len(rows):
        raise UnsupportedEvidence('No item rows or duplicate identifiers')
    return 'Item | Serviço | Unidade | Quantidade\n' + '\n'.join(
        ' | '.join(r) for r in sorted(rows, key=lambda r: int(r[0])))


class KumaEvidenceRuntime:
    def __init__(self, checkpoint, head_path, memory_path=None):
        self.model_hash = file_hash(checkpoint)
        if self.model_hash != ACTIVE_198M_SHA:
            raise ValueError('Only the verified 198M base is active')
        self.head_hash = file_hash(head_path)
        self.backbone = load_parent(checkpoint).eval().requires_grad_(False)
        if sum(p.numel() for p in self.backbone.parameters()) != ACTIVE_198M_PARAMETERS:
            raise ValueError('Unexpected backbone size')
        state = torch.load(head_path, map_location='cpu', weights_only=True)
        if state.get('format') != 'kuma-span-head-v1' or state.get('parent_sha256') != self.model_hash or state.get('width') != self.backbone.cfg.width:
            raise ValueError('Evidence head belongs to another model')
        self.head = SpanHead(self.backbone.cfg.width)
        self.head.load_state_dict(state['weights'], strict=True)
        self.head.eval()
        self.memory = EvidenceMemory(memory_path) if memory_path else None

    @torch.no_grad()
    def predict(self, source):
        # Validate source grammar first. The gold table is not used by the neural head.
        try:
            extract_rows(source)
            if self.memory:
                recalled = self.memory.recall(source, self.model_hash, self.head_hash)
                if recalled is not None:
                    return {'status': 'verified_memory', 'ppu': recalled}
            ppu = neural_table(source, self.backbone, self.head)
            if not verify_ppu(source, ppu):
                return {'status': 'abstained', 'reason': 'Predicted spans differ from verified source'}
            if self.memory:
                self.memory.remember(source, ppu, self.model_hash, self.head_hash)
            return {'status': 'verified_neural', 'ppu': ppu}
        except UnsupportedEvidence as error:
            return {'status': 'abstained', 'reason': str(error)}
