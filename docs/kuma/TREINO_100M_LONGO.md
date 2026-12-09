# KUMA: correção do treinamento curto

O currículo anterior (Kaggle versão 380143317) executou em 153,6 segundos,
com 1.870.656 parâmetros e 1.000 passos. Não cumpriu o pedido de treino
prolongado com aproximadamente 100 milhões de parâmetros.
A melhor perda técnica ocorreu no passo 400 (0,42725), piorando até 0,48283
no passo 1000. Das seis gerações inspecionadas, somente uma preservou a
resposta esperada integralmente; houve alteração de quantidade, confusão de
família e texto incoerente. O modelo não está apto para produção.

## Nova configuração

- 99.507.456 parâmetros aleatórios; decoder causal PyTorch.
- 12 camadas, largura 768, 12 cabeças, SwiGLU 2560, contexto máximo 4096 bytes.
- T4 ×2, FP16, gradient checkpointing; lote 2, acumulação 2.
- Primeira sessão com orçamento de 9 horas após avaliação inicial. Não há
  encerramento aos 1.000 passos: limite absoluto de 1.000.000 passos.
- Checkpoints a cada 500 passos ou 300 segundos, após o passo atual.
- latest.pt e previous.pt recuperáveis; best-model.pt e model.pt separados.
- Não agenda sessões seguintes: anexar o output, indicar RESUME e submeter
  nova sessão dentro da cota efetivamente disponível. 30 horas solicitadas
  não equivalem a 30 horas já executadas nem garantem qualidade.

## Dados

Wikipedia pt de 2023-11-01, revisão fixa do dataset Wikimedia:
13.280 documentos de treino / 655 validação. 128.358.691 tokens-byte de treino.
Hash de documento determina separação; textos idênticos são eliminados.
Licenças CC-BY-SA-3.0/GFDL; atribuição por documento no pacote.
Serve à linguagem portuguesa, nunca como comprovação de norma contratual.

Currículo técnico: 1.024 exemplos fictícios de treino e 256 de validação,
com famílias distintas por partição. Os 256 testes reservados ficam fora
do Kaggle. Exemplos sintéticos não revisados por especialista humano.
A cada cinco passos, um usa tarefa técnica; outros quatro usam linguagem.
Isso é proporção de passos, não de tokens. A base técnica ainda é limitada.

## Evidência exigida

Testes CPU verificam retomada exata de pesos/estado, checkpoint rotativo,
limite temporal, isolamento do teste, hashes e equivalência de gradientes
com checkpointing. A execução 100M em CUDA requer confirmação no Kaggle.
Não promover ao GPS por redução de perda: avaliar casos inéditos, dados
preservados, correspondência PPU/medição, cobertura do escopo e ausência de
preços. Treino longo não comprova metalearning ou crescimento autônomo.
