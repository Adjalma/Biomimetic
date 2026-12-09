# Como a KUMA deve evoluir com o tempo

“Biomimética” descreve a inspiração de mecanismos de adaptação, memória,
consolidação e seleção. Não significa consciência nem inteligência biológica.

## Ciclo proposto

1. **Registrar experiência:** demanda, fontes, versão dos documentos, resposta,
   correção e justificativa. O Obsidian pode guardar conhecimento legível;
   o manifesto de treino guarda sua procedência e revisão.
2. **Aprender rapidamente em uma cópia:** adaptar o modelo a exemplos de uma
   família. A versão em uso permanece intacta durante esse experimento.
3. **Consolidar:** incorporar conhecimento útil ao candidato usando treinamento
   supervisionado ou meta-learning. Replay explícito já revisita episódios
   antigos durante cada iteração; não garante eliminar todo esquecimento.
4. **Confrontar com casos independentes:** comparar candidato e versão anterior,
   incluindo famílias antigas, difíceis e entradas incompletas.
5. **Selecionar:** só avançar se houver ganho relevante sem regressões proibidas.
   Uma nota média melhor não deve esconder piora em uma família crítica.
6. **Versionar e recuperar:** preservar pesos, fontes e resultados anteriores.
   A futura ativação no GPS precisará ser atômica e permitir retorno à versão
   anterior. Esse mecanismo de implantação ainda não existe no protótipo.

## Estado verificável

| Capacidade | Estado |
| --- | --- |
| Pesos próprios e execução local | Implementada no núcleo experimental |
| Adaptação rápida em clone | Implementada e testada |
| Consolidação por atualização Reptile | Implementada e testada |
| Baseline supervisionado | Implementado e comparado |
| Separação de fontes/famílias e integridade por hash | Implementada para duplicatas exatas; similaridade semântica ainda não |
| Inventário Obsidian | Somente leitura; não é RAG nem treinamento automático |
| Snapshot de fontes e exemplos | Implementado; cópia local verificável por hash, sem sobrescrita |
| Replay durante treino continuado | Implementado, com dados antigos explicitamente selecionados |
| Comparação por família e rejeição de regressões | Implementada para perda de tokens em validação |
| Avaliação técnica completa de ET/PPU | A construir com exemplos reais revisados |
| EWC, escolha automática da memória e memória episódica integrada | Planejados |
| Ampliação da FFN | Implementada em experimento limitado; ganho em contratos ainda não demonstrado |
| Poda, novos blocos de atenção ou crescimento permanente em segundo plano | Não implementados |
| Autorreescrita de código e publicação autônoma | Não implementada |
| Operação autônoma no GPS | Não habilitada |

## A avaliação atual

`kuma_native compare` mede perda de tokens em query antes e depois da adaptação
no support de cada família de **validação**. Por padrão exige configurações iguais, ganho
relativo mínimo de 1% na média após adaptação e, por padrão, nenhuma regressão
nas perdas antes ou depois da adaptação de qualquer família avaliada.

Os limiares são critérios iniciais de engenharia, não valores comprovadamente
ideais para contratação. O comando não usa o conjunto de teste para decidir,
não troca arquivos ativos e não marca um modelo como pronto para produção.

Um resultado `eligible_for_research=true` significa apenas que o candidato
passou nessa comparação numérica. Ainda é necessário avaliar conteúdo,
consistência, fontes e critérios de medição. Perda baixa não exclui invenções.

A proteção contra esquecimento só alcança famílias representadas na avaliação.
Reutilizar continuamente a mesma validação também pode induzir sobreajuste:
preservar teste final reservado, limitar tentativas e revisar os conjuntos
será parte do procedimento de promoção futuro.

## Reter conhecimento em três lugares

**Fontes documentais:** `snapshot` conserva uma cópia dos documentos usados e
dos exemplos, com hashes. Alterar ou remover uma nota original não destrói essa
cópia. Ainda é necessário backup em outro dispositivo: hash detecta alteração,
mas não recupera um arquivo perdido, e cópia no mesmo disco não protege contra
falha desse disco.

**Pesos:** `train --resume` cria um candidato em outro diretório e registra o
hash do checkpoint pai. Não modifica o pai. Voltar à versão anterior no executor
experimental consiste em indicar o checkpoint anterior; não há ainda troca
automática de versão dentro do GPS.

**Exemplos:** `--replay-dataset` revisita dados antigos junto com os novos em
cada iteração. Todos os episódios têm o mesmo peso no Reptile; o baseline
supervisionado percorre o conjunto combinado por ordem de família. A quantidade de famílias
de cada grupo influencia sua participação. Não há amostragem adaptativa ou
promessa de que essa proporção seja ideal para todos os domínios.

A memória de replay aceita somente `split=train`; support entra no gradiente,
query continua reservado para avaliação. A validação cruzada dos conjuntos
rejeita IDs duplicados e vazamentos por família, contrato, fonte e conteúdo
idêntico. Parafraseados e rotulagem incorreta ainda exigem curadoria.

## Regras para especialização em ET e PPU

- Sem preços, moedas ou valores monetários nas saídas contratuais. Quantidades,
  unidades e regras de medição continuam necessárias; não são preços.
- PPU dimensionada pelo escopo, sem número arbitrário fixo de itens.
- Critérios de medição com evidências, aceitação, exclusões, tratamento de
  execução parcial e prevenção de duplicidade, vinculados à PPU.
- Referências normativas apenas com fonte verificável e aplicabilidade; ausência
  de confirmação deve permanecer explícita, não ser preenchida por invenção.
- Auditoria avaliada pela melhoria do documento final e pela preservação dos
  dados confirmados, não pelo número de sugestões ou pelo tamanho do texto.
- Conteúdo produzido pela própria KUMA não vira exemplo aprovado automaticamente.

Essas regras definem o futuro benchmark técnico; não há afirmação de que o
modelo atual já as cumpra em geração livre.

O comando experimental `evolve` pode comparar arquiteturas diferentes, mantendo
tokenizer e contexto iguais, para testar expansão com um controle menor sob
orçamento de treino equivalente. Leia os limites em [crescimento](CRESCIMENTO.md).
