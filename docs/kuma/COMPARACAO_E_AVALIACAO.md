# Kuma: evidência antes de declarar evolução

## Situação desta entrega

Preparação de pesquisa na branch `research/kuma-local-from-scratch`. Não altera
o notebook base já em execução. Não prova melhoria da Kuma treinada: a execução
CUDA sobre o checkpoint real ainda depende do output concluído do Kaggle.

## Comparação pareada

`kuma_native.paired_learning` compara:

- Reptile: clones partem dos mesmos pesos por família; deltas médios são
  consolidados com a taxa externa.
- SGD convencional: um modelo recebe sequencialmente os mesmos minibatches.

Ambos começam no mesmo checkpoint. Mesma taxa interna, otimizador SGD sem
momentum, ordem de tarefas, revisão de outras famílias e linguagem. A agenda é
gerada uma vez por rodada e compartilhada pelos dois braços. Os modelos ocupam
a GPU sequencialmente. Há igualdade de minibatches/tentativas de atualização,
não de tempo de parede nem de magnitude das atualizações. A consolidação
Reptile é justamente a diferença experimental. Não é comparação com todo método
supervisionado possível, nem demonstra que SGD seja a melhor alternativa.

O relatório registra contagens de atualizações efetivas, identificadores dos
exemplos, seed, hashes dos dados/checkpoint, avaliações por família antes e depois
da adaptação e perda de linguagem. Se FP16 pular atualizações de forma desigual,
`equal_successful_updates=false` impede tratar a rodada como equivalência de
atualizações efetivas. Não há escolha automática de vencedor.

Uma rodada só entra no relatório após as duas avaliações. O prazo é verificado
entre operações; uma operação em andamento e gravações podem ultrapassá-lo.
Os checkpoints de ambos os braços ficam separados. O pai não é sobrescrito.
Este comparador não implementa retomada exata; uma nova execução parte do pai.
A continuação integrada anterior mantém sua própria retomada entre rodadas.

### Kaggle

Abrir `notebooks/KUMA_Comparacao_Aprendizado.ipynb` e anexar:

1. Output concluído da sessão de nove horas.
2. Dataset original KUMA 100M treino longo v1.
3. Novo pacote `KUMA-COMPARACAO-v1.zip`, extraído, contendo MANIFEST-CYCLE.json.

O notebook verifica hashes e exige o relatório completo da base. Usa o
`best-model.pt` apontado pelo relatório, cinco rodadas ou 3.600 segundos totais,
incluindo avaliação. Não inicia outra sessão ou muda o treino base automaticamente.

## Avaliação reservada das respostas

`kuma_native.contract_evaluation` gera respostas usando pesos congelados em
exemplos `test`. Confere a separação de famílias, contratos, fontes e pares
exatos em relação aos dados fornecidos de treino/calibração. Isso não detecta
equivalência semântica ou exposição a outros datasets não informados.

```bash
python -m kuma_native.contract_evaluation \
  --parent /dados/base/best-model.pt \
  --reserved /dados/curriculum/reserved/examples.jsonl \
  --reserved-root /dados/curriculum/reserved \
  --training /dados/curriculum/training/examples.jsonl \
  --training-root /dados/curriculum/training \
  --output /dados/avaliacao-base --device cuda --limit-cases 16
```

O limite padrão distribui casos entre famílias; não cobre automaticamente todo
o conjunto. Cada resposta e alvo ficam registrados. A geração tem limite de
bytes/tokens e pode ser incompleta. O prazo é verificado entre exemplos.

Checagens automáticas:

- Igualdade de linhas da PPU: serviço, unidade, quantidade e identificador.
- Linhas removidas/adicionadas/duplicadas, pela comparação estrutural exata.
- Padrões explícitos de valores monetários e colunas de preço.
- Identificadores NBR/ISO/NR que não aparecem no enunciado.
- Igualdade literal com o alvo, sem afirmar que paráfrases diferentes estão erradas.

Não é auditoria jurídica/técnica completa. Expressões monetárias por extenso e
referências fora dos padrões podem escapar. Referência fornecida não significa
referência válida. Ausência de sinalização não prova ausência de invenção.
Os exemplos existentes são tarefas sintéticas por contrato, **não ETs completas**.
Precisamos também de contratos completos e revisão técnica independente para
comprovar cobertura integral, coerência ET/PPU e aplicabilidade de requisitos.

O conjunto reservado não deve orientar ajustes iterativos de estratégia. Se for
usado para corrigir o treinamento, passa a ser desenvolvimento e é necessário
outro conjunto final inédito. O código não treina nem promove modelos nesta etapa.

## Relação com evolução biomimética

Esta entrega mede a contribuição da plasticidade/metalearning antes de combinar
crescimento estrutural. O ciclo de continuação existente continua responsável
por replay, seleção sem regressões medidas e expansão condicionada. Um controlador
que aprende a escolher estratégias e agendamento autônomo de sessões ainda não
estão implementados. Não confundir essa preparação com execução no checkpoint real.
