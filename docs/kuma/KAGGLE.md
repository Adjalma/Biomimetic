# KUMA no Kaggle: piloto recuperável

Use apenas documentos públicos ou exemplos fictícios, conforme a decisão do
usuário. O pacote não contém documentos corporativos, segredos ou pesos de terceiros.

## O que está preparado

- Notebook `notebooks/KUMA_Kaggle_Piloto.ipynb`.
- Minibatches com acumulação de gradientes e AdamW.
- FP16 com GradScaler em CUDA; FP32 para teste em CPU.
- Opção DataParallel para duas GPUs. O modelo é replicado: a memória não é somada.
- Checkpoints periódicos com pesos, otimizador, escala e estados aleatórios.
- Limite de duração por execução, parada ao fim do passo e salvamento final.
- Verificação de fontes e de separação dos exemplos; erro em excesso de contexto.

Ainda não há treinamento distribuído com fragmentação de parâmetros/otimizador,
processamento de corpus massivo em streaming ou pré-treinamento de linguagem
pronto neste notebook. O JSONL e suas fontes são verificados e carregados em RAM.
Começar com dataset pequeno e representativo, não centenas de GB de arquivos.

## Passos na sua conta

1. Criar um dataset privado com os arquivos extraídos do pacote ZIP de código.
2. Criar/importar o notebook `.ipynb` e anexar esse dataset.
3. Selecionar T4 ×2 se disponível. A célula inicial mostra dispositivos e memória.
4. Executar primeiro com `USE_DEMO=True`. Esse teste não exige chave de API nem
   dados corporativos; usa exemplos artificiais mínimos identificados como teste.
5. Conferir se treino, validação e retomada terminam. Em caso de falta de memória,
   reduzir lote/contexto/modelo; não desativar verificações para prosseguir.
6. Preparar o JSONL real/fictício revisado e anexá-lo com suas fontes. Definir
   `DATASET`, `SOURCE_ROOT` e `USE_DEMO=False`. PDFs brutos não são pares de treino.
7. Fazer uma primeira execução curta, analisar qualidade e tempo e então ampliar
   o orçamento. Preservar uma parte da cota para avaliação de retenção.

O ambiente Kaggle geralmente já fornece PyTorch; o notebook não instala pacotes
automaticamente. Dependências exigidas pelo núcleo constam no arquivo de
requirements. Não pressupor que a versão ou disponibilidade de GPU sejam fixas.

## Retomar em outra sessão

Salvar uma versão do notebook com os outputs e preservar/baixar os checkpoints
antes de encerrar. Anexar os outputs preservados na sessão seguinte. Usar em
`RESUME` o arquivo `step-XXXXXXX.pt`; `model.pt` contém somente pesos e não serve
para retomada completa do otimizador.

Manter dataset, arquitetura, PilotConfig, precisão e quantidade de GPUs. O
treinador rejeita retomada incompatível. `TOTAL_STEPS` é o destino absoluto:
para continuar de 100 até 200, informar 200. Ele não significa “mais 200”.
Usar diretório de saída novo; a execução anterior permanece intacta.

A igualdade exata entre treino contínuo e interrompido foi testada em CPU.
CUDA pode apresentar diferenças numéricas por hardware/bibliotecas. Um
checkpoint periódico limita o retrabalho após interrupção, mas arquivos em
disco temporário não são um backup permanente. O código não controla a cota
da conta nem garante que os outputs sejam preservados pela plataforma.

O diálogo do Kaggle confirmou 30 horas semanais e 30 horas restantes antes do
primeiro piloto. O limite de 12 horas por sessão foi informado pelo usuário.
Reservar tempo para salvar outputs,
sem configurar o processo para ocupar todo o limite da sessão. DataParallel
pode ser mais lento em redes pequenas; medir antes de consumir a cota inteira.

## Validação e limitação material

Os 66 testes selecionados passaram localmente, e todas as células de código
do notebook executaram em CPU, incluindo treino e retomada. Há teste de operações
com precisão reduzida em CPU. Depois, o piloto real com FP16/DataParallel em
duas T4 terminou com sucesso, incluindo retomada de checkpoint. Veja a
[evidência e os limites do piloto](KAGGLE_RESULTADO_PILOTO.md).

O objetivo é [especialização em ET e PPU](ESPECIALIZACAO_ET_PPU.md). O tamanho
do modelo será escolhido por evidência. A configuração do piloto maior tem
1.870.656 parâmetros; ela é ponto de partida de engenharia, não um limite ou
promessa de competência. Não há meta fixa de 100M: qualidade técnica e retenção
determinam a necessidade de aumentar ou reduzir a rede.
