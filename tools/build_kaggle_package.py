"""Empacota somente código e guias explícitos: sem corpus, chaves ou checkpoints."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED


def build(output: Path):
    root = Path(__file__).resolve().parents[1]
    paths = sorted((root / "kuma_native").glob("*.py"))
    paths += [root / name for name in (
        "tools/__init__.py", "tools/make_native_smoke_dataset.py", "notebooks/KUMA_Kaggle_Piloto.ipynb",
        "requirements/requirements_kuma_native.txt", "LICENSE",
        "docs/kuma/KAGGLE.md", "docs/kuma/ESPECIALIZACAO_ET_PPU.md",
        "docs/kuma/TREINAMENTO_LOCAL.md", "docs/kuma/EVOLUCAO.md", "docs/kuma/CRESCIMENTO.md",
        "docs/kuma/evolution-v1.json", "docs/kuma/retention-sgd-v2.json", "docs/kuma/retention-adamw-v2.json")]
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = {"model": "KUMA", "corpus_included": False, "weights_included": False,
                "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
                "files": {}}
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
        for path in paths:
            name = path.relative_to(root).as_posix()
            raw = path.read_bytes()
            manifest["files"][name] = sha256(raw).hexdigest()
            archive.writestr(name, raw)
        archive.writestr("MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps({"path": str(output), "files": len(paths), "bytes": output.stat().st_size,
                      "sha256": sha256(output.read_bytes()).hexdigest()}))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
