# Continuação integrada da KUMA

## O que mudou

O módulo `kuma_native.continuation` conecta em uma mesma execução:

1. Carregamento dos pesos de `best-model.pt`, `model.pt` ou `latest.pt` do treino
   base. Não reinicializa os pesos e não modifica o checkpoint pai.
2. Adaptação de clones por família, em minibatches. O laço interno alterna
   tarefa atual, replay de outras famílias e linguagem pública. A atualização
   externa Reptile consolida a média dos deslocamentos dos clones.
3. Avaliação antes e depois de adaptação em contratos separados de validação.
   Os clones da avaliação são descartados; query não participa dos gradientes.
4. Seleção com ganho mínimo e sem regressão nas perdas de cada família e de
   linguagem, comparada à versão atual e à inicial. Isso protege as métricas
   medidas, não garante ausência de esquecimento de todo o conhecimento.
5. Em estagnação, expansão FFN limitada e comparação contra continuar treinando
   sem crescer, com os mesmos lotes aleatórios e quantidade de passos internos.
6. Checkpoint de rodada, histórico, RNG e versão selecionada recuperáveis.
   Candidata incompleta por limite de tempo é descartada; o ciclo retoma a rodada.

Este ciclo implementa analogias de plasticidade, consolidação, repetição e
seleção. Não simula um cérebro. Crescimento é condicionado, não obrigatório,
e não há autorreescrita de código ou publicação automática no GPS.

## Compatibilidade com os dados atuais

O currículo base possui 1.024 exemplos de treino e 256 de validação. A validação
base tem somente role=query. A continuação distribui contratos inteiros em dois
grupos por família (32 exemplos para adaptação e 32 para avaliação). Nenhum
contrato cruza esses grupos. Havendo roles explícitos, eles são preservados e
contratos sobrepostos são recusados.

Esses dados já participaram da validação do treino base. São calibração
reutilizada, não evidência independente de generalização. O teste reservado
permanece excluído. Parafraseados semanticamente equivalentes não são detectados
por comparação exata/hashes e exigem curadoria.

## Recursos e limites

- Modelo pai de 99.507.456 parâmetros; expansão padrão de 64 unidades FFN por
  camada acrescenta 1.769.472 parâmetros. Teto de 105 milhões, uma tentativa.
- Clones sequenciais, uma GPU CUDA; FP16 com gradient checkpointing. Deltas e
  modelos de referência em CPU. Não depende de inference API.
- Padrão: até 20 rodadas ou 3.600 segundos, lote 1, quatro tarefas por rodada,
  seis passos internos (dois tarefa, dois replay, dois linguagem).
- O limite é verificado entre operações; uma operação iniciada e a gravação
  do checkpoint podem ultrapassá-lo. Não agenda uma nova sessão automaticamente.
- Checkpoints entre rodadas preservam a versão aceita. Otimizadores SGD internos
  são novos em cada episódio por definição; não são continuação dos momentos
  AdamW do treino base. O estado AdamW original permanece no latest.pt original.
- Validação repetida pode produzir sobreajuste; não usar seleção por perda como
  aprovação de conteúdo técnico. Nenhuma candidata é marcada pronta para produção.

## Como executar após o treinamento base

`notebooks/KUMA_Continuacao_Integrada.ipynb` exige o output concluído das nove
horas, o dataset original e o pacote de código KUMA-CICLO-INTEGRADO.zip.
Ele verifica integridade, identifica exatamente um modelo pai e usa seus pesos.
Não deve ser submetido enquanto faltar o output completo do treinamento base.
A sessão de nove horas já em execução permanece intacta.

Alternativa local:

```sh
python -m kuma_native.continuation --parent /dados/base/best-model.pt --dataset /dados/curriculum/examples.jsonl --source-root /dados/curriculum --language-root /dados/language --output /dados/ciclo-001 --device cuda --rounds 20 --seconds 3600
```

Para retomar, manter os mesmos argumentos de dados, pai e configuração, usar
outro diretório de output e acrescentar `--resume /dados/ciclo-001/latest-cycle.pt`.
O número de rodadas é um destino absoluto, não uma quantidade adicional.

## Verificação executada em 09/12/2026

- Oito testes de integração passaram: Reptile altera pesos, replay/linguagem
  executam atualizações, pai preservado, retomada exata, limite de tempo,
  crescimento rejeitado, aceitação de melhoria real, integridade e isolamento de contratos/teste.
  A suíte nativa anterior com a integração passou em 57 testes; o teste adicional
  de aceitação de melhoria também passou, totalizando 58 casos verificados.
- Ensaio adicional executou uma rodada COMPLETA em CPU com a arquitetura de
  99.507.456 parâmetros, pesos aleatórios e exemplos artificiais curtos.
  Duração do ciclo: 24,55 segundos. Isso é teste de engenharia, não treinamento
  da KUMA em uso no Kaggle nem demonstração de competência em ET/PPU.
- O ensaio executou Reptile, replay, linguagem, avaliações, expansão e controle.
  O limiar de ganho foi elevado propositalmente a 90% para exercitar rejeição.
  A candidata maior também apresentou regressão na perda de linguagem.
  O modelo pai permaneceu selecionado, com 99.507.456 parâmetros.
- O caminho CUDA integrado e o desempenho sobre os pesos treinados no Kaggle
  ainda precisam ser executados após a conclusão da sessão base.

Evidência: `continuation-100m-engineering.json`. Pesos grandes do ensaio ficam
fora do Git em `/workspace/kuma-training/integration-100m-smoke`.
