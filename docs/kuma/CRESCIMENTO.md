# Crescimento autônomo limitado da KUMA

Data: 09/12/2026. Implementação de pesquisa: a decisão de tentar expandir e de
aceitar/rejeitar uma candidata é automática dentro de uma execução explícita.
Não é um serviço permanente, não reescreve código e não muda o GPS.

## O que cresce

A dimensão intermediária dos blocos feed-forward (FFN). A implementação copia
todos os pesos antigos, acrescenta novas linhas em `gate`/`up` e novas colunas
em `down`. As novas colunas de saída começam zeradas. Assim, a rede expandida
inicialmente realiza a mesma função, dentro da tolerância numérica testada.

As novas conexões recebem gradientes durante o treinamento seguinte. A expansão
não cria conhecimento por si só. Não altera tokenizer, limite de contexto,
largura da atenção ou quantidade de blocos. Não implementa poda nem evolução
arbitrária de arquitetura.

Na configuração padrão, acrescentar 64 unidades FFN por bloco elevaria a rede
de 139.968 para 164.544 parâmetros. A proposta é recusada antes da alocação se
ultrapassar o orçamento de parâmetros configurado.

## Decisão automática

1. Treinar uma candidata da mesma dimensão usando AdamW e exemplos support de
   treino. Avaliar em query de validação antes/depois de adaptação controlada.
2. Aceitar melhorias para a versão de pesquisa apenas com ganho mínimo e sem
   regressão nas métricas de cada família avaliada.
3. Observar o histórico: se ainda há melhora, se a perda já é baixa ou se falta
   histórico, continuar sem ampliar. Estagnação é apenas uma heurística; não
   comprova falta de capacidade.
4. Se houver estagnação e orçamento, criar uma rede maior e um controle menor.
   Ambos partem dos mesmos pesos preservados e recebem a mesma quantidade
   adicional de passos de treinamento com o mesmo otimizador e exemplos.
5. A rede maior só é escolhida se passar na comparação com a versão anterior
   **e** superar o controle menor sem regressões por família. Isso evita
   atribuir ao crescimento um ganho obtido apenas por treinar por mais tempo.
6. Se não passar, conservar a versão anterior ou o controle menor, caso ele
   tenha sido aprovado. Salvar relatórios, pesos iniciais e candidatos.

Limites padrão: histórico de três avaliações, melhora relativa mínima de 1%
para considerar que ainda há progresso, perda mínima de 0,05 para dispensar
expansão, incremento de 64 unidades, teto de 500.000 parâmetros e uma tentativa
de expansão. São parâmetros de engenharia iniciais, sem calibração para ETs.
Uma execução admite no máximo 20 rodadas e 200 passos por rodada.

O teste final reservado não entra na decisão. A validade da conclusão depende
da qualidade/diversidade da validação, que não deve ser reutilizada sem limite.
As perdas usadas ainda não substituem correção técnica contratual.

## Execução local

```sh
python -m kuma_native evolve --checkpoint kuma-runs/versao-anterior/model.pt --dataset meus-dados/examples.jsonl --source-root meus-dados --output kuma-runs/evolucao-v001 --rounds 4 --steps-per-round 20 --max-parameters 500000
```

Para dados de teste, acrescentar `--allow-synthetic-test`. A saída exige um
diretório novo e contém `initial.pt`, `selected.pt`, `report.json` e, se houver
tentativa, `growth-1.pt`. A candidata rejeitada é preservada para investigação;
não deve ser confundida com o checkpoint selecionado. Tudo continua marcado
como não pronto para produção.

## Resultado observado nesta etapa

- **61 testes selecionados passaram**, incluindo preservação das predições ao
  expandir, gradientes nas novas conexões, limites, rejeição e CLI.
- Num teste controlado com aprendizado insuficiente, o sistema detectou
  estagnação, tentou expansão e rejeitou a candidata por ausência de ganho,
  preservando integralmente o modelo inicial.
- Na execução com o dataset sintético anterior, o sistema melhorou a rede
  pequena e dispensou crescimento porque a perda ficou abaixo do limiar.
  Continuou com 139.968 parâmetros. Isso não indica competência técnica.
- Ainda não há resultado mostrando que expansão aceita melhora contratos
  reais. Não habilitar crescimento permanente com base apenas nesses testes.

Relatório da execução: [evolution-v1.json](evolution-v1.json).

## Aprendizado inicial: melhoria antes de aumentar a rede

Foi acrescentada a opção `--method supervised-adamw` ao comando `train`, com
taxa padrão de 0,001. Os momentos do otimizador persistem durante a execução.
O checkpoint continua armazenando pesos; `--resume` reinicia o otimizador.
Reptile e o baseline SGD permanecem disponíveis, sem mudança silenciosa do
método padrão.

Repetimos o ensaio sintético longitudinal com seeds 61, 73 e 89, 160 passos por
etapa e a mesma rede inicial para cada comparação pareada. Os dois métodos
recebem o mesmo número de passos, mas usam taxas diferentes: SGD 0,15 e AdamW
0,001. Portanto a comparação é de receitas de treinamento, não isola somente
o nome do otimizador. A configuração AdamW foi exercitada primeiro na seed 11.

| Receita | Média de acertos finais nos três temas | Queda média em temas antigos |
| --- | ---: | ---: |
| SGD sem replay | 11,11% | 50 pontos percentuais |
| SGD com replay | 38,89% | 16,67 pontos percentuais |
| AdamW sem replay | 22,22% | 83,33 pontos percentuais |
| AdamW com replay | 77,78% | 16,67 pontos percentuais |

AdamW sem memória aprendeu mais antes de perder esse aprendizado; isso pode
aumentar a queda medida. Por esse motivo, esquecimento isolado não basta para
comparar receitas. AdamW com replay melhorou a aquisição neste pequeno ensaio,
mas ainda errou e não mostrou esquecimento menor que SGD com replay nessa
métrica. Nenhum percentual é uma avaliação de ETs ou de domínio de português.

O benchmark alterna passos novos e antigos; o CLI `train` visita episódios
por família. Ambos usam o mesmo núcleo de otimização, mas os agendamentos
não são idênticos. O resultado do benchmark não deve ser apresentado como
medição direta de uma instalação GPS ou do pipeline contratual completo.

Reprodução:

```sh
python tools/benchmark_retention.py --output kuma-runs/sgd-v2 --seeds 61 73 89 --optimizer sgd
python tools/benchmark_retention.py --output kuma-runs/adamw-v2 --seeds 61 73 89 --optimizer adamw
```

Relatórios: [SGD](retention-sgd-v2.json) e [AdamW](retention-adamw-v2.json).
