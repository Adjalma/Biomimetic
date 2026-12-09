# Meta da KUMA: competência em ET e PPU, não quantidade de parâmetros

A rede atual é um protótipo. Nenhum teste sintético anterior comprova capacidade
de redigir contratos. O critério de sucesso passa a ser qualidade de documentos
em demandas não vistas no treinamento, com fontes públicas ou exemplos fictícios.

## Currículo de treinamento

1. **Linguagem técnica:** compreender instruções, unidades, condições, tabelas e
   diferenças entre objeto, contexto, escopo, atividade, obrigação e medição.
   Treinar linguagem do zero pode demandar muito mais texto do que os exemplos
   de contratação disponíveis; o piloto supervisionado não substitui essa etapa.
2. **Decisões pequenas verificáveis:** classificar informações por seção,
   identificar dados ausentes, distinguir quantidade de preço, vincular atividade
   à PPU e apontar cobranças duplicadas. Fontes e respostas precisam ser revisadas.
3. **Composição:** construir itens de PPU e critérios de medição coerentes a
   partir de um escopo, depois integrar seções completas e documentos.
4. **Revisão:** aprender com pares antes/depois cuja correção foi conferida,
   preservando dados confirmados e registrando informações que faltam.
5. **Retenção:** revisitar exemplos anteriores ao introduzir tipos novos de
   contratação; medir desempenho antigo e novo a cada ciclo.

O notebook entregue cobre infraestrutura de treino supervisionado com exemplos
preparados. Não inclui automaticamente um corpus revisado, pré-treinamento de
linguagem em escala, gerador contratual ou auditoria especializada já pronta.

## Conjunto inicial de avaliação

Usar diferentes dificuldades e tipos de serviço. Sugestões de cenários fictícios:
manutenção de extintores com atividades/unidades distintas; inspeções de qualidade;
capacitação com entregas e evidências; limpeza industrial com limites de área e
tratamento de resíduos. Esses nomes não são códigos oficiais de famílias.

Preparar pelo menos uma versão completa e uma com lacunas em cada cenário.
Separar contratos e famílias inteiros entre treino, validação e teste. Versões
do mesmo contrato e suas paráfrases não podem entrar em lados diferentes.
O código detecta duplicatas exatas, mas não detecta todas as paráfrases.

## Critérios para aceitar uma ET/PPU

| Critério | Evidência a avaliar | Gravidade |
| --- | --- | --- |
| Dados do demandante preservados | Comparação entre entradas confirmadas e documento final | Crítica |
| Ausência de valores monetários | Preços, moedas e totais ausentes; quantidades/unidades preservadas | Crítica |
| Cobertura do escopo | Cada serviço necessário incluído, exclusões explícitas | Crítica |
| PPU proporcional ao escopo | Agrupamentos justificados, sem duplicação nem cortes arbitrários | Alta |
| Medição substantiva | Evidências, aceitação, execução parcial, exclusões e antidupla cobrança | Crítica |
| Rastreabilidade ET ↔ PPU | Identificadores e unidades coerentes por item | Crítica |
| Referências confiáveis | Fonte, versão e aplicabilidade verificadas; sem normas inventadas | Crítica |
| Auditoria que melhora | Documento revisado com defeitos resolvidos e sem novas regressões | Crítica |
| Tratamento de lacunas | Perguntas objetivas ou pendências explícitas, sem dados fabricados | Alta |
| Estabilidade do diálogo | Dados adicionados/removidos corretamente e histórico preservado | Alta |

Não declarar prontidão pela média de uma nota se restar falha crítica. A auditoria
não deve julgar apenas o próprio texto sem referência independente. Revisores
técnicos precisam conferir uma amostra reservada antes de uso contratual.

Não há proibição de números em geral: quantidades, dimensões e referências de
itens são necessárias. A restrição do projeto é contra preços e valores monetários.

## Como escolher o tamanho da rede

Medir custo, precisão por tarefa, generalização e esquecimento. Se a rede não
aprende nem os exemplos de treino, investigar otimização, tokenização, contexto
e capacidade. Se aprende treino e falha no teste, investigar sobreajuste e dados.
Se aprende o novo e perde o antigo, investigar memória/replay e seleção.

Não ampliar a rede automaticamente para corrigir qualquer erro. O mecanismo
experimental `evolve` só explora uma expansão limitada de FFN e usa validação;
ainda não diagnostica todos esses casos nem comprova ganho técnico.

## Plano da primeira janela de GPU

- Começar com teste curto de hardware, FP16, duas GPUs e recuperação de checkpoint.
- Medir tokens/passos por segundo com exemplos representativos, não apenas o demo.
- Treinar um candidato inicial e avaliar em demandas reservadas.
- Ajustar os dados ou método conforme os erros observados; reservar tempo para
  retenção e validação em vez de gastar toda a cota em uma única execução.
- Preservar fontes, configuração, checkpoints e resultados de cada etapa.

As 30 horas informadas para a conta são um orçamento experimental. Não são
garantia de especialização, nem prazo de treinamento suficiente para 3B do zero.
