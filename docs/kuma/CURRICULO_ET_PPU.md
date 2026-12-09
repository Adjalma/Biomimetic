# Currículo fictício ET/PPU — primeira etapa técnica

O gerador `tools/make_et_ppu_curriculum.py` produz 1.536 pares supervisionados:
1.024 de treino, 256 de validação e 256 de teste reservado. São 24 famílias
didáticas, sem códigos oficiais, com oito cenários por família e oito tarefas
por cenário. Dezesseis famílias são de treino, quatro de validação e quatro de
teste. Não são 1.536 contratos independentes: existem 192 cenários, com padrões
textuais compartilhados. Os exemplos são autoria do assistente, não revisão
técnica humana nem fontes normativas públicas verificadas.

## Conteúdo

- PPU sem preços, preservando quantidades e unidades confirmadas.
- Critérios de medição com evidências e vínculo aos itens.
- Separação entre objeto, escopo, local e prazo.
- Dados ausentes, referências sem fonte e proibição de inventar preenchimentos.
- Correção efetiva da PPU quando um relatório incluído foi cobrado novamente.
- Granularidade variável, incluindo uma, duas, três e seis linhas.
- Diferença entre quantidades físicas e valores monetários.
- Aceite parcial, rejeição e retrabalho, sem assumir execução de toda a PPU.

Variações: cenário completo, quantidade ausente, unidade ausente, retirada de
serviço, local ausente, prazo expressamente definido, duplicação de relatório
e entrega rejeitada. As quantidades e localidades são inteiramente fictícias.
O prazo de 15 dias em alguns exercícios é um dado sintético explícito, não uma
recomendação para contratos reais.

## Reproduzir

```bash
python -m tools.make_et_ppu_curriculum /caminho/novo/curriculo
python -m tools.build_curriculum_package /caminho/novo/curriculo /caminho/novo/pacote.zip
```

Diretórios e ZIP existentes não são sobrescritos. O manifesto registra hashes.
O pacote contém apenas o núcleo e `training` (treino/validação); o teste reservado
e o gerador que revela suas respostas ficam fora do pacote Kaggle.

Importar `notebooks/KUMA_Curriculo_ET_PPU.ipynb`, anexar o pacote e selecionar
T4 x2. A primeira janela é de até 1.000 passos ou 1.800 segundos de treinamento,
com checkpoints a cada 100 passos. Avaliações e geração final acrescentam tempo;
não é um desligamento rígido aos 30 minutos. Usar execução em lote salva para
que os resultados persistam. O modelo tem 1.870.656 parâmetros e contexto de
4.096 bytes/tokens; o maior par deste conjunto usa 2.407. Não há truncamento
silencioso dos exemplos.

## Limites e critério para ampliar

Esta etapa é aprendizado supervisionado do zero, sem pesos externos. O replay
ocorre como mistura dos exemplos das famílias de treino, não como demonstração
de meta-learning. Não integra automaticamente KUMA ao GPS nem altera produção.

O notebook salva seis gerações livres pré-selecionadas de treino/validação,
além dos checkpoints e perdas. Inspecionar preservação de dados, medição e
correção das duplicidades. Uma queda de perda não autoriza uso contratual.
Gerações têm limite de 700 tokens e podem estar incompletas.

Não ampliar cegamente para 30 horas repetindo este conjunto. Se aprender treino
e falhar em validação, diversificar fontes/casos e linguagem. Se falhar nos dois,
investigar capacidade, tokenização e otimização. O teste reservado só deve ser
usado depois de escolher o candidato. É necessária revisão técnica independente
e uma base muito mais variada antes de produzir ETs completas confiáveis.

## Verificações locais antes do envio

Sete testes passaram (currículo e piloto), incluindo hashes, separação por
família, dados ausentes, retirada de serviço e retomada. O ZIP foi conferido
contra o manifesto e não contém exemplos de teste. Um passo de engenharia
em CPU com o par mais longo e a arquitetura de 1.870.656 parâmetros também
concluiu sem truncamento; esse passo não é o treinamento técnico no Kaggle.
