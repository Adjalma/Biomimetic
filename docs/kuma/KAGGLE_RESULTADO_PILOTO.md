# KUMA — primeiro piloto real no Kaggle

Execução privada na conta autorizada `adjalmaaguiar`, observada em 09/12/2026
(America/Sao_Paulo). Código do pacote: commit `ead7954`.

## Evidência observada

- Notebook: `KUMA_Kaggle_Piloto`, versão 2, execução `380135198`.
- URL dos logs: https://www.kaggle.com/code/adjalmaaguiar/kuma-kaggle-piloto/log?scriptVersionId=380135198
- Dataset privado: `KUMA piloto codigo e testes sinteticos`.
- Kaggle confirmou 30 horas restantes antes da ativação.
- A execução salva terminou com `Successfully ran in 57.1s`.
- Acelerador: GPU T4 x2; o código detectou duas GPUs.
- PyTorch informado: `2.11.0+cu130`.
- Saídas salvas pela plataforma: 6,3 MB.
- Treino inicial: 8 passos, checkpoint `step-0000008.pt`.
- Retomada: `Retomada concluída: 8 → 10`; 10 atualizações acumuladas
  do otimizador, escala FP16 65536.
- Perda de validação após 8 passos: 4,223958333333333; após retomada:
  4,0263671875. São apenas dois exemplos, com 18 tokens-alvo.
- Treino inicial, incluindo avaliações e checkpoints: aproximadamente 1,283 s;
  média 0,160 s/passo. Os 57,1 s incluem preparação e exportação do notebook.

O teste usou a configuração padrão de 139.968 parâmetros e 16 exemplos
sintéticos mínimos. Não foram enviados documentos corporativos nem utilizados
modelos pré-treinados ou APIs externas de inferência.

## Alcance

Validou o caminho CUDA/FP16 com DataParallel, atualizações de pesos, salvamento
e carregamento do checkpoint para continuar o treino em duas GPUs. A execução
em lote foi concluída; a sessão interativa anterior foi cancelada ao mudar
o acelerador. Os outputs estão na versão salva no Kaggle; não foi confirmada
uma cópia local baixada desses outputs nesta etapa.

Não demonstra especialização em ET/PPU, retenção em contratos reais, igualdade
numérica entre retomada CUDA e execução ininterrupta, nem viabilidade de modelos
de bilhões de parâmetros. O corpus técnico revisado e a avaliação por contratos
não vistos continuam pendentes. A redução da perda neste teste minúsculo não
substitui essa avaliação.

A importação inicial iniciou uma versão sem o pacote anexado. A primeira
sessão interativa ainda estava em CPU; depois o acelerador foi efetivamente
ativado e a versão 2 executou em T4 x2. O sucesso reportado refere-se à versão 2.
