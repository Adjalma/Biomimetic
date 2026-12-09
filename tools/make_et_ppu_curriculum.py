"""Currículo fictício autoral; não é corpus normativo nem revisão humana.

Cada família inteira pertence a um único split. Variações de quantidade não
representam novos domínios independentes. Teste reservado não vai ao Kaggle.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

from kuma_native.data import Example, read_examples, validate_partition
from kuma_native.model import ByteCodec

# Família didática (sem código oficial), objeto e entregas independentes.
# Serviço, unidade, quantidade, comprovação específica de aceite no cenário.
CASES = [
    ("train", "extintores", "inspeção e manutenção de extintores", [
        ("Inspeção individual", "equipamento", 40, "registro por identificação, verificações realizadas e resultado da inspeção"),
        ("Manutenção autorizada", "equipamento", 12, "ordem autorizada, registro da intervenção e teste de funcionamento aceito")]),
    ("train", "qualidade", "avaliação da qualidade de processos", [
        ("Avaliação de processo", "processo", 6, "relatório com amostra examinada, evidências e achados rastreáveis"),
        ("Verificação de ação corretiva", "ação", 18, "evidência de implementação e verificação de eficácia registrada")]),
    ("train", "capacitacao", "capacitação no uso de ferramentas digitais", [
        ("Turma concluída", "turma", 4, "conteúdo aprovado, registro de realização, presença e avaliação da turma"),
        ("Oficina prática adicional", "oficina", 3, "autorização específica, registro dos exercícios e resultados da oficina")]),
    ("train", "limpeza", "limpeza técnica de áreas delimitadas", [
        ("Limpeza de área", "m²", 900, "mapa da área efetivamente limpa e checklist de aceite"),
        ("Destinação de resíduos segregados", "kg", 230, "pesagem identificada e comprovante de recebimento no destino definido")]),
    ("train", "calibracao", "calibração de instrumentos de medição", [
        ("Calibração de instrumento", "instrumento", 30, "certificado identificado, resultados e rastreabilidade metrológica declarada"),
        ("Ajuste autorizado", "instrumento", 7, "autorização, registro do ajuste e resultado de verificação posterior")]),
    ("train", "digitalizacao", "digitalização e indexação de acervo", [
        ("Digitalização de página", "página", 2400, "arquivo legível, íntegro e vinculado à página de origem"),
        ("Indexação de dossiê", "dossiê", 80, "índice conferido e correspondência com os arquivos do dossiê")]),
    ("train", "bombas", "inspeção e reparo de bombas", [
        ("Inspeção funcional", "bomba", 16, "registro de identificação, condições de ensaio e diagnóstico"),
        ("Reparo autorizado", "bomba", 5, "ordem autorizada, registro das intervenções e teste funcional aceito")]),
    ("train", "redes", "verificação de cabeamento de rede", [
        ("Certificação de ponto", "ponto", 120, "relatório de ensaio associado à identificação do ponto"),
        ("Correção autorizada de conexão", "conexão", 20, "autorização, registro da correção e novo ensaio aceito")]),
    ("validation", "vegetacao", "manejo de vegetação em áreas delimitadas", [
        ("Roçada de área", "m²", 1300, "mapa da área executada e vistoria de aceite"),
        ("Remoção de material vegetal", "m³", 35, "memória de volume, origem e comprovante de destino definido")]),
    ("validation", "termografia", "inspeção termográfica de instalações", [
        ("Inspeção de painel", "painel", 24, "imagem identificada, condições de leitura e relatório de avaliação"),
        ("Reinspeção autorizada após correção", "painel", 8, "autorização e comparação documentada com a inspeção anterior")]),
    ("test", "estanqueidade", "ensaios de estanqueidade", [
        ("Ensaio de trecho", "trecho", 14, "identificação do trecho, condições do ensaio e registro do resultado"),
        ("Ensaio adicional autorizado", "trecho", 4, "autorização específica e relatório do ensaio adicional")]),
    ("test", "inventario", "inventário e conciliação de ativos", [
        ("Inventário de ativo", "ativo", 360, "identificação, localização observada e registro de conferência"),
        ("Conciliação de divergência", "ocorrência", 27, "comparação das evidências e conclusão rastreável da divergência")]),
]

# Variação real de granularidade do exercício: uma, duas, três e seis linhas.
# Não ensinar um número fixo de itens como regra universal.
CASES[2][3].pop()  # Capacitação deste cenário tem apenas a turma completa.
CASES[4][3].append(("Mapeamento térmico", "câmara", 2,
                    "relatório com posições, condições e resultados do mapeamento"))
CASES[7][3].extend([
    ("Identificação de enlace", "enlace", 60, "etiquetas e mapa de correspondência conferidos"),
    ("Reorganização de rack", "rack", 4, "registro antes e depois e checklist de organização"),
    ("Atualização de diagrama", "diagrama", 3, "diagrama compatível com a instalação conferida"),
    ("Transferência técnica", "sessão", 2, "registro de realização e conteúdo técnico entregue"),
])

CASES.extend([
    ("train", "climatizacao", "manutenção de climatização", [
        ("Manutenção preventiva", "equipamento", 32, "checklist individual e verificação funcional"),
        ("Diagnóstico corretivo autorizado", "equipamento", 9, "autorização e diagnóstico rastreável")]),
    ("train", "topografia", "levantamento topográfico", [
        ("Levantamento de área", "ha", 18, "memória de levantamento e planta conferida"),
        ("Implantação de marco", "marco", 7, "registro de coordenadas e identificação física")]),
    ("train", "traducao", "tradução técnica de documentos", [
        ("Tradução de documento", "documento", 15, "versão traduzida integral e conferência terminológica"),
        ("Revisão independente", "documento", 15, "registro das verificações e versão revisada aceita")]),
    ("train", "software", "verificação de aplicação de software", [
        ("Execução de cenário de teste", "cenário", 70, "passos, evidências e resultado reproduzível"),
        ("Verificação de correção", "defeito", 28, "reteste associado ao defeito e resultado documentado")]),
    ("train", "corrosao", "inspeção de corrosão em estruturas", [
        ("Inspeção de componente", "componente", 54, "identificação, imagens e caracterização dos achados"),
        ("Medição de espessura", "ponto", 180, "posição identificada e resultado de leitura registrado")]),
    ("train", "acustica", "avaliação acústica de ambientes", [
        ("Campanha de medição", "ambiente", 12, "condições de leitura, pontos e registros dos resultados"),
        ("Estudo de alternativas", "estudo", 3, "alternativas justificadas e limitações documentadas")]),
    ("train", "mobiliario", "manutenção de mobiliário", [
        ("Inspeção de mobiliário", "peça", 95, "inventário das peças e diagnóstico individual"),
        ("Reparo autorizado", "peça", 25, "autorização, registro da intervenção e aceite funcional")]),
    ("train", "logistica", "movimentação interna de materiais", [
        ("Movimentação de lote", "lote", 38, "identificação do lote e comprovantes de origem e destino"),
        ("Inventário de volume", "volume", 140, "registro da identificação e conferência de integridade")]),
    ("validation", "fachadas", "inspeção de fachadas", [
        ("Inspeção de setor", "setor", 11, "mapa do setor, imagens e identificação das anomalias"),
        ("Verificação localizada", "ponto", 26, "localização e registro do exame autorizado")]),
    ("validation", "biblioteca", "organização de acervo bibliográfico", [
        ("Catalogação de obra", "obra", 500, "ficha bibliográfica conferida e identificação da obra"),
        ("Organização de estante", "estante", 16, "mapa de localização e conferência da disposição")]),
    ("test", "drenagem", "inspeção e limpeza de drenagem", [
        ("Inspeção de segmento", "segmento", 22, "registro do percurso e das condições observadas"),
        ("Limpeza de trecho autorizado", "m", 420, "identificação do trecho e verificação de desobstrução")]),
    ("test", "telemetria", "verificação de pontos de telemetria", [
        ("Teste de ponto", "ponto", 44, "identificação e comparação entre sinal e registro recebido"),
        ("Ajuste autorizado de configuração", "ponto", 13, "autorização, parâmetros alterados e teste posterior")]),
])


def make_dataset(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=False)
    rows = []
    for split, family, obj, services in CASES:
        for version in range(1, 9):
            contract = f"ficticio-{family}-{version}"
            items = [dict(item=str(i), servico=s, unidade=u, quantidade=q + (version - 1) * 3,
                          evidencia=e) for i, (s, u, q, e) in enumerate(services, 1)]
            # Variantes alteram a decisão esperada, não somente os números.
            removed = None
            if version == 4 and len(items) > 1:
                removed = items.pop()['servico']
            location = "não informado" if version == 5 else f"Unidade Fictícia {version}"
            term = "15 dias após autorização" if version == 6 else "não informado"
            if version == 2:
                items[0]['quantidade'] = "não informada"
            if version == 3:
                items[0]['unidade'] = "não informada"
            facts = f"Objeto: {obj}. Local: {location}. "
            facts += " ".join(f"Item {x['item']}: {x['servico']}; unidade {x['unidade']}; quantidade {x['quantidade']}; evidência: {x['evidencia']}." for x in items)
            facts += (f" Prazo: {term}. Não inclui fornecimento de novos equipamentos. "
                      "Cada item tem entrega independente; relatórios e registros integram a entrega, sem item separado. "
                      "Reexecução por falha da contratada não gera nova quantidade. Não há norma fornecida.")
            if removed:
                facts += f" O demandante retirou do escopo: {removed}."
            if version == 7:
                facts += " A minuta duplicou a cobrança de relatório já incluído."
            if version == 8:
                facts += " Há entrega rejeitada e ainda não corrigida; não considerar como aceita."
            source_dir = root / ("reserved" if split == "test" else "training") / "sources"
            source_dir.mkdir(parents=True, exist_ok=True)
            source = source_dir / f"{contract}.md"
            source.write_text("# Cenário fictício autoral — sem revisão técnica humana\n\n" + facts + "\n", encoding="utf-8")
            ppu = "Item | Serviço | Unidade | Quantidade\n" + "\n".join(
                f"{x['item']} | {x['servico']} | {x['unidade']} | {x['quantidade']}" for x in items)
            measurement = "\n".join(
                (f"Item {x['item']}: unidade pendente; definir a unidade antes de consolidar a regra de medição. Evidência prevista: {x['evidencia']}."
                 if x['unidade'] == "não informada" else
                 f"Item {x['item']}: apurar a quantidade efetivamente executada e aceita em {x['unidade']}, com {x['evidencia']}.") for x in items)
            measurement += ("\nExecução parcial: registrar apenas unidades concluídas e aceitas; frações exigem regra prévia específica. "
                            "Não medir entregas rejeitadas, reexecução por falha da contratada nem o mesmo serviço duas vezes. "
                            "Relatórios integram os itens correspondentes. Não antecipar quantidade ainda não executada.")
            pairs = [
                ("ppu", "Estruture a PPU sem preços, preservando unidades e quantidades.", ppu),
                ("medicao", "Escreva critérios de medição rastreáveis; não copie apenas a descrição da PPU.", measurement),
                ("escopo", "Separe objeto e limites do escopo sem inserir informações ausentes.",
                 f"Objeto: {obj}.\nEscopo: inclui " + "; ".join(x['servico'].lower() for x in items) + ", "
                 f"Local: {location}, com os registros indicados. Exclui fornecimento de novos equipamentos. Prazo: {term}."
                 + (f" Excluir também {removed}, conforme a retirada solicitada." if removed else "")),
                ("lacunas", "Identifique dados ausentes e trate uma norma acrescentada sem fonte.",
                 ("Prazo não informado: solicitar definição. " if term == "não informado" else f"Preservar o prazo de {term}. ")
                 + ("Local não informado: solicitar definição. " if location == "não informado" else "")
                 + ("Quantidade do item 1 não informada: solicitar dimensionamento, sem inventar. " if version == 2 else "")
                 + ("Unidade do item 1 não informada: definir a grandeza mensurável antes da consolidação. " if version == 3 else "")
                 + "Remover a norma sem fonte confirmada. Verificar referência, versão, aplicabilidade e acesso antes de torná-la requisito. Preservar dados confirmados."),
                ("auditoria", f"Uma PPU acrescentou item {len(items)+1} para o relatório já incluído. Entregue a PPU corrigida e explique a alteração.",
                 ppu + f"\nCorreção: removido o item {len(items)+1} duplicado; registros e relatórios permanecem obrigatórios nos itens correspondentes. "
                 "Quantidades, unidades e serviços confirmados foram preservados."),
                ("granularidade", "Quantas linhas são justificadas neste escopo? Explique o agrupamento.",
                 f"Manter {len(items)} item(ns): " + "; ".join(x['servico'] for x in items) + ". "
                 "As entregas indicadas são independentes. "
                 "Não criar linha adicional para cada etapa interna ou relatório incluído. A quantidade de linhas decorre das entregas, não de um limite fixo."),
                ("quantidades", "Para eliminar valores monetários, devemos apagar os números de itens e quantidades?",
                 "Não. Preservar identificadores, unidades e quantidades confirmadas. Esses campos descrevem o serviço e sua medição. "
                 "A PPU deste projeto não deve conter preços unitários, moedas ou totais monetários. Manter dados ausentes como pendências, sem preencher por suposição."),
                ("aceite", "Uma entrega foi rejeitada e outra concluída foi aceita. Como apurar a medição sem inventar quantitativos?",
                 "Excluir a entrega rejeitada da quantidade aceita até correção e novo aceite. Registrar somente a quantidade comprovada da entrega concluída e aceita, "
                 "na unidade do item correspondente. Os quantitativos deste evento não foram fornecidos; solicitar os registros. "
                 "Não usar a quantidade planejada da PPU como se toda ela tivesse sido executada. Não medir retrabalho por falha da contratada como serviço adicional."),
            ]
            for task, question, target in pairs:
                rows.append(Example(f"{contract}-{task}", family, contract, split,
                                    "support" if split == "train" else "query",
                                    source.relative_to(root).as_posix(), sha256(source.read_bytes()).hexdigest(),
                                    facts + "\nPedido: " + question + "\nResposta:\n", target,
                                    "synthetic_test", "assistant-authored-not-human-reviewed"))
    validate_partition(rows)
    max_tokens = max(len(ByteCodec.encode(x.prompt)) + len(ByteCodec.encode(x.target)) + 1 for x in rows)
    if max_tokens > 4096:
        raise ValueError(f"Contexto necessário {max_tokens}; não truncar")
    for folder, subset in (("training", [x for x in rows if x.split != "test"]),
                           ("reserved", [x for x in rows if x.split == "test"])):
        # Fonte relativa ao diretório do JSONL, para exportar training isoladamente.
        converted = [Example(**{**vars(x), "source": Path(x.source).relative_to(folder).as_posix()}) for x in subset]
        path = root / folder / "examples.jsonl"
        path.write_text("\n".join(json.dumps(vars(x), ensure_ascii=False) for x in converted) + "\n", encoding="utf-8")
        read_examples(path, path.parent, allow_synthetic=True)
    manifest = {"name": "KUMA currículo ET/PPU v1", "synthetic": True, "human_reviewed": False,
                "official_family_codes": False, "production_ready": False,
                "counts": dict(Counter(x.split for x in rows)), "families": len(CASES),
                "contracts": len({x.contract for x in rows}), "max_tokens": max_tokens,
                "limitation": "Pares assistente-autoria, tarefas por modelos comuns; não são contratos completos ou validação normativa independente.",
                "files": {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
                          for p in sorted(root.rglob('*')) if p.is_file()}}
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    print(json.dumps(make_dataset(Path(sys.argv[1])), ensure_ascii=False, indent=2))
