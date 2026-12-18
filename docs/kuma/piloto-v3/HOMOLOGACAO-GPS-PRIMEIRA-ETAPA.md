# Primeira etapa da homologação da Kuma no GPS

A ação **Conferir parcela com a Kuma** fica em **Repositório → Documentos**
na branch de teste baseada em `feat/gps-tunel-fixo-rhema`. A ação aparece
quando a Kuma está configurada como provedora local. O GPS lista as
revisões aprovadas ou publicadas que a sessão pode abrir. A seleção fica
vinculada ao identificador, à data e ao SHA-256 da seção 6 enviada à Kuma.
O backend confere se a evidência devolvida é uma linha literal da seção
informada. A conferência é de leitura e não salva linhas na PPU.

A API da Kuma extrai parcelas explicitamente identificadas em linhas
rotuladas ou tabelas reconhecidas. Se a quantidade estiver ausente,
ambígua ou a unidade estiver pendente, a resposta indica revisão. Também
encaminha para revisão uma parcela identificada como atividade incorporada
ou que venha de uma tabela de preços. A quantidade sai como texto decimal
para preservar seu valor. A presença de atividade, unidade e quantidade
na revisão aprovada sustenta a identificação inicial da parcela. O aceite
e a cobertura da seção 11 precisam de validação própria.

## Resultados

| Ensaio | Resultado |
| --- | --- |
| API do GPS → API local da Kuma, com ET estruturada a partir da lista fictícia QSMS-40 | 40/40 parcelas. Totais separados de 416 UN e 12 TURMA. Cinco recusas conferidas. |
| Recuperação livre do código atual em 512, 2.048 e 4.064 tokens de entrada, com 32 para saída | 0/12 acertos exatos e 8/12 saídas interrompidas no limite. Inclui três casos sem o código atual, com exigência literal de `AUSENTE`. Nenhum código histórico foi devolvido. |
| Primeiro classificador de origem da quantidade, 384 atualizações por método | Sequencial e Reptile fizeram 10/24 na reserva e 8/12 nos controles. Ambos deixaram passar os oito casos de quantidade atual confirmada na reserva. Após quatro atualizações com três exemplos da família, sequencial fez 13/24 e Reptile 8/24. |

A conferência recorre ao extrator de evidências do serviço e não passa a ET
pelo gerador de texto. Os 40 casos usam a lista de parcelas da QSMS-40
reescrita no formato de entrada do extrator. O teste exercitou os dois
backends por HTTP com uma revisão fictícia e uma sessão de teste. O
documento integral da QSMS-03B e o fluxo pela interface no Windows
ainda precisam de validação.

O classificador experimental usa o encoder congelado da 500M v3. Os dois
adaptadores foram avaliados com os mesmos exemplos e orçamento. A geração
livre e os pesos ativos continuaram na v3. Os resultados de retenção do
classificador se referem aos 12 controles dessa tarefa. A homologação de uma
nova versão requer também repetir a bateria ampla de 165 verificações.

[Saída da conferência por HTTP](extracao-gps/parcela-gps-homologacao.json) ·
[Casos da janela](extracao-gps/janela-gps-codigos-ficticios.json) ·
[Primeiro treino comparado](extracao-gps/primeiro-treino-classificacao-fonte-parcela.json)

## Contexto e próxima rodada

O checkpoint 500M v3 comporta 4.096 tokens de byte entre entrada e saída.
No modo texto, o serviço mede tokens de entrada, orçamento solicitado,
saída, motivo do término, espera pelo modelo e duração da inferência.
Os registros contêm contagens e identificação do checkpoint.

A próxima rodada deve usar exemplos com textos técnicos menos previsíveis,
fontes concorrentes e correções aprovadas. A medição deve distinguir
recuperar uma referência, copiar uma quantidade e redigir uma cláusula
com exclusão e aceite. O GPS pode enviar cada atividade ou subtópico com
suas evidências selecionadas e registrar a origem da revisão. A geração
livre das 13 seções, os cinco pareceres e a exportação ainda estão por
validar com a Kuma.

## Busca local e primeiro ensaio de cláusula

Em um acervo de 12 referências fictícias, a API do GPS indexou vetores
de 1.536 dimensões produzidos pelo encoder real da 500M v3. A busca
reabriu o índice após reiniciar a instância do indexador. As consultas
literais encontraram 12/12 referências em primeiro lugar. Nas paráfrases,
o resultado ficou em 3/12 em primeiro lugar e 6/12 entre os três primeiros.
O ensaio executou sem chamadas ao provedor corporativo de embeddings.

Em seis pedidos de redação livre com fontes curtas de 240 a 246 tokens,
nenhuma resposta preservou a quantidade, a exclusão e a evidência de
aceite pedidas. As seis respostas terminaram normalmente. Esse resultado
mede fidelidade da geração em uma tarefa curta. Cada caso permanece como
controle para uma candidata treinada com exemplos de cláusulas técnicas.
Os pesos da v3 não foram alterados.

[Busca local](extracao-gps/busca-local-referencias-ficticias.json) ·
[Redação de cláusula](extracao-gps/redacao-clausula-tres-fatos.json)

### Candidatas com redação vinculada à evidência

Com os pesos-base congelados, quatro adaptadores receberam 24 exemplos
fictícios e 64 atualizações cada. A comparação cruzou treinamento
sequencial e Reptile com duas capacidades do adaptador residual. O teste
usou seis famílias e uma ordem de campos reservadas. As variantes
sequenciais acertaram 6/6 com 56.064 e 111.360 parâmetros treináveis.
O modelo sem o adaptador e as duas variantes Reptile ficaram em 0/6.

O ensaio forneceu a quantidade, a exclusão e o aceite em campos já
verificados e limitou o resultado a duas formulações. Os valores entram
no texto por vínculo com a fonte. Esses resultados medem a composição
com evidência pronta. A candidata menor segue para avaliação com fontes
concorrentes e controles de retenção. O serviço do GPS continua com o
checkpoint aprovado no piloto.

[Resultados da comparação](extracao-gps/comparacao-redator-tres-fatos.json)
