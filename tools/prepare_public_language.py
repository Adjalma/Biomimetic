"""Prepara texto público licenciado, com documentos separados por hash.

Não interpreta Wikipedia como autoridade normativa contratual. Não usa PDFs
corporativos nem APIs de inferência. Preserva IDs/URLs e atribuição do corpus.
"""
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np
import pyarrow.parquet as pq

REVISION = "b04c8d1ceb2f5cd4588862100d08de323dccfbaa"
SOURCE = f"https://huggingface.co/datasets/wikimedia/wikipedia/tree/{REVISION}/20231101.pt"


def digest(path):
    h = sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def prepare(parquet: Path, out: Path, target_bytes=128 * 1024**2):
    out.mkdir(parents=True, exist_ok=False)
    counts = {s: {'documents': 0, 'tokens': 0, 'text_bytes': 0} for s in ('train', 'validation')}
    seen, total = set(), 0
    with (out/'train.bin').open('wb') as train, (out/'validation.bin').open('wb') as val, (out/'sources.jsonl').open('w', encoding='utf-8') as refs:
        streams = {'train': train, 'validation': val}
        for batch in pq.ParquetFile(parquet).iter_batches(batch_size=256):
            for row in batch.to_pylist():
                raw = row['text'].encode('utf-8')
                if len(raw) < 512:
                    continue
                h = sha256(raw).hexdigest()
                if h in seen:
                    continue
                seen.add(h)
                # Same content => same split, independent of input order / ID.
                split = 'validation' if int(h[:8],16) % 100 < 5 else 'train'
                tokens = np.concatenate((np.array([1], dtype='<u2'), np.frombuffer(raw,dtype='u1').astype('<u2')+3, np.array([2],dtype='<u2')))
                streams[split].write(tokens.tobytes())
                refs.write(json.dumps({'id':str(row['id']), 'url':row['url'], 'title':row['title'],
                                      'text_sha256':h, 'split':split, 'text_bytes':len(raw)},ensure_ascii=False)+'\n')
                counts[split]['documents'] += 1
                counts[split]['tokens'] += len(tokens)
                counts[split]['text_bytes'] += len(raw)
                total += len(raw)
                if total >= target_bytes:
                    break
            if total >= target_bytes:
                break
    if min(c['tokens'] for c in counts.values()) < 4097:
        raise ValueError('Corpus insuficiente para separar treino/validação')
    manifest = {'source': SOURCE, 'source_revision': REVISION, 'source_parquet_sha256':digest(parquet),
                'license':['CC-BY-SA-3.0','GFDL'], 'use':'Portuguese language learning, not contractual normative evidence',
                'codec':'UTF-8 bytes + 3; BOS=1; EOS=2; little-endian uint16', 'counts':counts,
                'files':{n:digest(out/n) for n in ('train.bin','validation.bin','sources.jsonl')}}
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'ATTRIBUTION.md').write_text('# Portuguese Wikipedia corpus\n\nSource: '+SOURCE+'\n\nSnapshot: 2023-11-01, Wikimedia / Wikipedia contributors.\nDataset metadata declares CC-BY-SA-3.0 and GFDL. Article URLs and text hashes are in sources.jsonl.\nhttps://creativecommons.org/licenses/by-sa/3.0/\nhttps://www.gnu.org/licenses/fdl-1.3.html\n\nText is an attributed public language corpus, not a contractual normative source. No pretrained model weights are included.\n',encoding='utf-8')
    print(json.dumps(manifest,ensure_ascii=False))


if __name__ == '__main__':
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
