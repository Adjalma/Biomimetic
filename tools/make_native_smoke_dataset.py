"""Exemplos sintéticos mínimos para testar engenharia, não competência contratual."""
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kuma_native.data import Example

def make_dataset(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    rows = []
    for split, families in (("train", ["toy-a", "toy-b"]),
                            ("validation", ["toy-c"]), ("test", ["toy-d"])):
        for family in families:
            for role in ("support", "query"):
                for index, (prompt, target) in enumerate((
                    ("Campo que identifica a unidade de medição?", "unidade"),
                    ("Campo para comprovar execução?", "evidencia"),
                )):
                    id_ = f"{family}-{role}-{index}"
                    text = f"TESTE SINTÉTICO {id_}. {prompt} Resposta: {target}."
                    source = root / (id_ + ".txt")
                    source.write_text(text, encoding="utf-8")
                    rows.append(Example(id_, family, family, split, role, source.name,
                                        hashlib.sha256(source.read_bytes()).hexdigest(),
                                        f"{id_}: {prompt}\n", target, "synthetic_test",
                                        "engineering-fixture-not-domain-review"))
    path = root / "examples.jsonl"
    path.write_text("\n".join(json.dumps(vars(row), ensure_ascii=False) for row in rows),
                    encoding="utf-8")
    return path


if __name__ == "__main__":
    print(make_dataset(Path(sys.argv[1])))
