"""Exporta núcleo + treino/validação fictícios. Não exporta teste nem gerador."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED


def build(dataset_root: Path, output: Path):
    root = Path(__file__).resolve().parents[1]
    data = dataset_root / "training"
    # Lista fechada de tipos; evita copiar checkpoints/segredos por acidente.
    sources = [(p, "kuma_native/" + p.name) for p in sorted((root / "kuma_native").glob("*.py"))]
    sources += [(data / "examples.jsonl", "curriculum/examples.jsonl")]
    sources += [(p, "curriculum/sources/" + p.name) for p in sorted((data / "sources").glob("*.md"))]
    sources += [(root / "LICENSE", "LICENSE")]
    manifest = {"model": "KUMA", "synthetic": True, "human_reviewed": False,
                "reserved_test_included": False, "production_ready": False,
                "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
                "files": {}}
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
        for path, name in sources:
            raw = path.read_bytes()
            manifest["files"][name] = sha256(raw).hexdigest()
            archive.writestr(name, raw)
        archive.writestr("MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return {"path": str(output), "files": len(sources), "sha256": sha256(output.read_bytes()).hexdigest()}


if __name__ == "__main__":
    print(json.dumps(build(Path(sys.argv[1]), Path(sys.argv[2]))))
