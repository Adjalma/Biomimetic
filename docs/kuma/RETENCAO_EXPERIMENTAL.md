# Retenção longitudinal: o que a KUMA preserva ao aprender novamente

Data: 09/12/2026. Núcleo local real, pesos aleatórios próprios, sem APIs de IA.
Este ensaio amplia os testes de funcionamento com uma medição de esquecimento.

![Retenção do primeiro tema](retencao-sintetica.png)

## Procedimento

Três temas artificiais são apresentados na ordem A, B e C. Cada tema contém
duas associações curtas, como `finalidade → objeto` e `comprovar → evidencia`.
As perguntas de avaliação diferem por pontuação das perguntas treinadas.
Não são contratos reais, famílias do GPS ou avaliação de conhecimento técnico.

As condições começam dos mesmos pesos para cada seed (23, 37 e 53), com a
mesma configuração de 139.968 parâmetros e 160 passos de SGD por etapa:

- **Sequencial:** todos os passos usam o tema novo.
- **Replay:** após a primeira etapa, alterna um passo no tema novo e um em
  memória antiga; quando há dois temas antigos, alterna entre eles.

O número de atualizações é igual, mas o replay vê menos vezes o assunto novo.
O relatório registra passos novos/antigos e exposição a tokens-alvo. Os exemplos
query nunca entram no gradiente. Os alvos da avaliação só são consultados para
medir perda e comparar a resposta gerada. Não há adaptação adicional antes da
avaliação, pois isso esconderia parte do esquecimento.

A arquitetura e o orçamento foram exercitados primeiro num piloto com seed 11.
As três seeds do relatório foram rodadas depois, com a mesma configuração.
Isso é uma pequena avaliação de engenharia, não estudo com poder estatístico
para concluir superioridade geral. Não se trata de benchmark de meta-learning:
o ensaio mede treinamento sequencial supervisionado com e sem replay.

## Resultado

| Medida final, média de 3 execuções | Sequencial | Replay |
| --- | ---: | ---: |
| Acertos no primeiro tema A | 0% | 50% |
| Acertos nos três temas | 5,56% | 22,22% |
| Queda média em temas antigos, desde seu melhor desempenho | 50 pontos percentuais | 25 pontos percentuais |

Todas as execuções acertaram as duas perguntas de A após a primeira etapa.
Depois de aprender B e C, o sequencial perdeu todas essas respostas. O replay
preservou uma parte em média, mas na seed 53 também terminou sem acertar A.
Aprendizado dos novos temas permaneceu fraco em ambas as condições.

**Conclusão limitada:** a revisão de exemplos ajudou neste ensaio, mas não
eliminou o esquecimento nem tornou a KUMA competente. O resultado justifica
manter cópias das fontes, versões anteriores e rejeição de regressões, em vez
de confiar apenas nos pesos atualizados.

“Queda média” considera, para cada tema antigo, o maior acerto observado desde
que foi apresentado menos o acerto final. Um tema que nunca foi aprendido pode
ter queda zero; por isso essa medida deve sempre ser lida junto da acurácia.

## Execução e evidências

```sh
python tools/benchmark_retention.py --output kuma-runs/retention-v1 --seeds 23 37 53 --steps 160
```

O diretório deve ser novo. A execução grava as fontes artificiais e `report.json`,
com saídas geradas, métricas por etapa/tema, seeds, configuração e hash do dataset.
Não ativa nenhum modelo no GPS. Usa as operações reais de adaptação e geração
do núcleo; não usa respostas simuladas como saída do modelo.

Resultados desta execução: [relatório JSON completo](retention-v1.json).
Tempo do benchmark: aproximadamente 16,68 segundos em CPU. Esse tempo não
corresponde à geração de uma ET. Testes selecionados após esta mudança:
**56 passaram**, com dois avisos de depreciação de dependências.

## Próxima decisão técnica

Priorizar aprendizado inicial consistente e construção de exemplos técnicos
revisados. Avaliar retenção também com variação real de redação e contratos,
várias ordens de apresentação e mais seeds. Comparar estratégias de memória
antes de adicionar crescimento estrutural ou outras técnicas caras.

Não usar esse resultado como promessa de que aumentar o tempo, o tamanho ou
ativar meta-learning sozinho resolverá a perda de conhecimento.
