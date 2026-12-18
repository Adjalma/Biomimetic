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

## Latência e conferência da primeira minuta

As medições abaixo usaram os pesos originais da 500M v3, duas threads
de CPU, uma rodada de aquecimento e a mediana de três repetições, com
orçamento de 32 tokens de saída. O buffer de atenção reaproveita a
mesma memória durante a geração. A API usa o buffer pré-alocado a partir
de 1.024 tokens de entrada. As sequências geradas foram idênticas nos
três tamanhos testados.

| Entrada | Processamento do contexto antes → depois | Geração antes → depois |
| ---: | ---: | ---: |
| 256 | 0,65 s → 0,71 s | 1,56 s → 1,53 s |
| 1.024 | 2,70 s → 2,69 s | 1,94 s → 1,83 s |
| 3.072 | 8,76 s → 8,84 s | 2,41 s → 2,01 s |

A leitura do contexto domina nos pedidos longos. A fila assíncrona de
inferência mantém as rotas de inspeção disponíveis e descarta pedidos
desconectados antes de começarem a inferência. As chamadas em execução
terminam normalmente. O teste de latência não mede o fluxo integral.
Mantivemos a precisão original. Uma tentativa com bfloat16 reduziu
o tempo inicial, mas mudou os tokens gerados no ensaio de 1.024 tokens.
O reteste de geração livre preservou exatamente as seis respostas do
ensaio anterior, que continuam sem acertar os três campos solicitados.

No GPS de homologação, **Esboçar cláusula** envia as seções 6 e 11 da
revisão selecionada. Para uma parcela com os três campos verificados,
a própria API da Kuma monta a frase em formato fixo, com os trechos de
origem. Ausência ou conflito retorna uma pendência. O teste via HTTP
usou 40 parcelas fictícias, com entrega, exclusão e aceite preenchidos
por item. Foram 40 minutas corretas e quatro controles de recusa ou
revisão. A minuta reutiliza o escopo já conferido e analisa a medição
apenas para o item selecionado. Na última execução, a mediana foi
7,47 ms e o percentil 95 foi 10,94 ms. O teste
usou sessão e banco simulados. Esses tempos não incluem o PostgreSQL,
a interface, a busca no acervo nem a geração livre do modelo.

[Medições do modelo](extracao-gps/latencia-cache-v3.json) ·
[Conferência das minutas](extracao-gps/minuta-clausula-api-gps.json)

As 165 verificações da bateria de retenção reproduziram os resultados
arquivados com o mesmo SHA-256 do checkpoint.
[Referência de retenção](liberacao-v3/retencao-pos-historico.json)

## Prévia da PPU com critérios de medição

No GPS de homologação, **Prévia da PPU** consulta a seção 6 e os critérios
da seção 11 em uma chamada local. Cada linha apresenta a origem do
quantitativo e o critério correspondente. A revisão selecionada fica
vinculada ao hash das duas seções. Mudanças no conteúdo exigem selecionar
a revisão atual. A prévia é de leitura.

O ensaio refez a prévia de 40 itens em uma ET fictícia estruturada a partir
da QSMS-40. Conferiu 416 UN e 12 TURMA em totais separados. Testou critérios
ausentes, divergentes, duplicados e sem parcela, além de atividades
incorporadas e acesso negado. Alterar a medição de uma parcela preservou
as outras 39. Em 20 chamadas aquecidas, a mediana foi 20,33 ms e o
percentil 95 foi 30,06 ms. O ensaio usou sessão e banco simulados, com
comunicação HTTP local entre os dois backends.

O teste pressupõe que as seções 6 e 11 já contenham os dados estruturados.
A etapa seguinte é obter esses dados no fluxo da demanda, gerar a ET e
a PPU completas e validar auditoria, revisões e exportação em conjunto.
[Resultado e controles](extracao-gps/previa-ppu-medicao.json)

## Pedido em linguagem natural, pareceres e documentos longos

O cenário fictício solicitou capacitação em Excel, Power BI e SQL. O
primeiro turno usou o prompt inicial construído pelo frontend do GPS,
a rota real de chat do backend e a API local com os pesos da v3. A
sessão de teste usou acervo vazio e nenhum provedor externo. A entrevista
parou com 18.484 tokens já formatados, em cerca de 50 ms. A execução de
controle chamou diretamente o gerador das 13 seções com as informações
do pedido. Todas as chamadas ultrapassaram a janela, com 8.059 a 12.276
tokens de entrada, e a tentativa retornou 0/13 seções em cerca de 139 ms.
Os tempos do fluxo integral medem rejeições antes da inferência.

A reprodução assistida do mesmo pedido usou transcrição específica
para o cenário, oito respostas fictícias confirmadas e aprovação simulada
da ET. As funções estruturadas da Kuma produziram 13/13 seções com
proveniência e 3/3 linhas técnicas de PPU vinculadas a critérios de
medição. Os quantitativos foram 8, 6 e 4 turmas, com 312 horas-aula.
A auditoria estrutural detectou a alteração de 6 para 7 turmas no item
6.2 e preservou os outros itens. As etapas do script somaram cerca de
5 ms, sem tempo humano. O GPS exportou a ET e a PPU como minutas e
conferiu Word, PDF de cinco páginas e Excel com os três quantitativos.

O teste separado dos cinco pareceres integrais do GPS usou essas minutas.
Todos foram recusados pelo contexto, com entradas entre 10.749 e 11.631
tokens. O tempo somado de recusa foi 115 ms. Em três ensaios curtos, com
160 a 614 tokens de entrada, os pesos da v3 geraram respostas, mas não
fizeram a pergunta pertinente da entrevista, não retornaram o total
de turmas e não identificaram a divergência de quantidade. Os tempos
dessas três inferências via HTTP foram 9,91 s, 1,93 s e 5,84 s.

`POST /v1/gps/context/plan` calcula os pedidos com a formatação exata
da API, preserva UTF-8 e mantém os deslocamentos de cada trecho. Ao
planejar uma fonte sintética de 1.715.932 bytes, cobriu todos os bytes
em 542 partes, com 600 tokens de saída reservados em cada chamada.
As fontes sintéticas do tamanho das seções 6 e 11 exigiram 264 e 219
partes, respectivamente. O teste executou o planejamento, sem realizar
centenas de inferências. Na integração, o GPS ainda precisa selecionar
evidências por parcela, executar as verificações em cada lote e combinar
os resultados com rastreabilidade. A janela ativa segue em 4.096 tokens.

Os resultados mantêm o trabalho em homologação. Falta passar pela
entrevista, geração integral e cinco pareceres com respostas corretas,
incluindo uma ET difícil e comparação de desempenho no mesmo hardware.

[Fluxo normal](extracao-gps/jornada-natural-fluxo-normal.json) ·
[Trilha estruturada](extracao-gps/jornada-natural-estruturada.json) ·
[Cinco pareceres](extracao-gps/jornada-natural-pareceres.json) ·
[Ensaios curtos](extracao-gps/jornada-natural-prompts-curtos.json) ·
[Planejamento de contexto longo](extracao-gps/jornada-contexto-longo.json)

## ET difícil de inspeção de dutos

O ensaio PIG-60 começou com pedido em linguagem natural e 60 entregas
fictícias anexadas no texto. O primeiro turno do GPS enviou 22.520 tokens
e foi recusado em 53 ms. As 13 tentativas diretas de geração também
excederam a janela, com 12.099 a 16.316 tokens, e terminaram em 118 ms.
O fluxo normal encerrou antes de produzir a ET e a PPU.

Na trilha assistida, a transcrição de teste e a aprovação simulada
permitiram gerar 13 seções, 60 linhas de PPU e 60 critérios vinculados,
com 1.074 KM e 48 UN em totais separados. A auditoria estrutural localizou
o erro introduzido no item 6.31 e preservou os outros 59. Essas etapas
levaram cerca de 11 ms de CPU, excluindo confirmação humana e inferência.
Os exportadores do GPS completaram Word, PDF e Excel em 445 ms. A
conferência reabriu o Excel e verificou as 60 linhas. O PDF tem 12 páginas.

Os cinco pareceres do GPS foram testados sobre essa minuta. Após a
recusa de contexto, o GPS acionou a divisão da Kuma, conferiu a cobertura
em bytes e enviou blocos com 384 tokens reservados para a resposta. Os
resultados ficam pendentes quando um bloco não tem conclusão válida ou
quando falta conferência transversal. A divisão preserva o texto original
e evita a recusa de entrada nos blocos, mas ainda não homologou a redação
nem a qualidade dos pareceres. A repetição com as instruções específicas
de cada parecer planejou de 9 a 13 blocos por parecer e executou o
primeiro de cada um. Quatro não entregaram conclusão válida e o parecer
especialista truncou. O total das cinco tentativas foi de 143 s, com
0/5 pareceres completos.

Com o backbone congelado, treinamos adaptadores para distinguir
quantidades coerentes, divergentes ou pendentes. Os métodos sequencial
e Reptile usaram 24 exemplos e 144 atualizações por candidata. Em 12
casos de famílias reservadas, a base fez 0/12 e cada candidata fez 4/12.
As duas devolveram COERENTE inclusive em divergências e pendências.
Fornecer o resultado do cálculo como entrada repetiu os 4/12. Nenhum
adaptador foi promovido.

[Fluxo normal](extracao-gps/pig60-fluxo-normal.json) ·
[Vínculos da trilha estruturada](extracao-gps/pig60-estrutural.json) ·
[Cinco pareceres](extracao-gps/pig60-pareceres.json) ·
[Treino](extracao-gps/pig60-treino-auditoria.json) ·
[Treino com conferência quantitativa](extracao-gps/pig60-treino-calculo.json)

### Reteste com cálculo e explicação do achado

Com os pesos da Kuma 500M v3 em CPU e os provedores externos desativados,
o fluxo normal recusou o pedido de 22.520 tokens em 82 ms. Uma tentativa
direta separada retornou 0/13 seções em 233 ms. A geração autônoma parou
antes da PPU e dos cinco pareceres.

Sobre a minuta assistida, a conferência por cálculo confirmou 60/60
quantidades e 60/60 vínculos de medição em 62 ms. No controle alterado,
confirmou 59/60 quantidades e manteve os 60 vínculos. A ET fixava 11 km
no item 6.31 e a PPU alterada registrava 999 km. A diferença calculada
foi de 988 km. A API devolveu a explicação e os dois trechos em 4,71 s.

O adaptador experimental aprendeu a redigir três tipos de achado com
campos reservados aos valores. Foram 24 exemplos fictícios e 192
atualizações por método. A avaliação reservada teve 12 casos de quatro
famílias e mediu correspondência exata da formulação. O treino sequencial
acertou 12/12. A base e o Reptile ficaram em 0/12. O teste fornece o tipo
do achado ao redator. A API usa a candidata apenas no ensaio de divergência
de quantidade e insere os valores após validar a formulação. Os pesos de
base e a configuração padrão do provedor foram preservados.

Nenhum dos cinco pareceres ficou completo na auditoria da minuta assistida.
O parecer quantitativo trouxe a divergência calculada com a evidência da
ET e da PPU em 4,55 s. A revisão normativa permaneceu pendente. Estrutura,
checklist e riscos de mão de obra pararam no primeiro bloco sem conclusão
verificável. A resposta do especialista atingiu o limite de saída. A soma
das cinco tentativas foi de 108,47 s em CPU, sem procedimentos internos
fornecidos para o cenário fictício. Os tempos medem as tentativas registradas.

[Fluxo normal](extracao-gps/pig60-fluxo-natural-reteste.json) ·
[Conferência com e sem divergência](extracao-gps/pig60-conferencia-aplicada.json) ·
[Cinco pareceres](extracao-gps/pig60-pareceres-com-calculo.json) ·
[Treino dos redatores](extracao-gps/pig60-treino-explicacoes.json)

### Pedido em blocos e redação de pareceres com evidência

A rota local de homologação do GPS dividiu o PIG-60 em dois blocos de
3.712 e 1.268 tokens de entrada, reservando 384 tokens em cada bloco.
O ensaio reconstruiu os 4.540 bytes do pedido a partir dos intervalos.
A extração usa a lista explícita do demandante. Uma parcela com
quantidade sem confirmação bloqueou a PPU no caso de controle.

O pedido sozinho forneceu dados para 5 das 13 seções e a prévia de
60 linhas da PPU. A execução com oito respostas de entrevista já
confirmadas preencheu 13 seções. As duas execuções mantiveram 60/60
quantidades, 60/60 vínculos e totais separados de 1.074 KM e 48 UN.
A minuta permaneceu em rascunho. Os tempos HTTP em CPU foram de 11,64 s
e 12,69 s, respectivamente. Na execução com entrevista, a montagem e a
conferência levaram 16,24 ms e a inferência em lote, 12,65 s.

A base acertou 0/15 formulações reservadas. Os adaptadores sequencial e
Reptile acertaram 15/15 após 720 atualizações cada com 30 exemplos de
treino. O modelo recebeu o resultado da verificação e uma referência
curta. Os trechos literais foram vinculados após validar a formulação.
Com a entrevista preenchida, o adaptador sequencial produziu 5/5 notas
parciais aceitas. O ensaio mediu redação em tarefas de escopo restrito.
Validação normativa, análise trabalhista completa e veredito global
permaneceram pendentes. O redator continua experimental e o checkpoint
de base foi preservado.

Ao encaminhar a nova minuta aos cinco pareceres padrão do GPS, as cinco
tentativas somaram 96,72 s e 0/5 pareceres completos. Quantitativos
confirmou 60/60 em 31 ms e deixou a revisão normativa pendente. Estrutura,
checklist, riscos de mão de obra e especialista pararam no primeiro
bloco sem conclusão verificável. O serviço padrão ainda usa o provedor
de chat para redigir os pareceres integrais. O adaptador experimental
foi ensaiado pela rota de minuta local para a redação com referências
previamente conferidas.

[Medições do pedido e da minuta](extracao-gps/pig60-pedido-em-blocos.json) ·
[Treino dos pareceres](extracao-gps/pig60-treino-pareceres-evidencia.json) ·
[Reteste dos cinco pareceres padrão](extracao-gps/pig60-auditoria-nova-minuta.json)

### Entrevista no chat e redator na auditoria padrão

No PIG-60, o serviço de entrevista usado pelo chat recebeu o pedido e
oito respostas fictícias em nove turnos. O teste reidratou o contexto
entre os turnos. A minuta ficou com 13 seções preenchidas e 60 linhas
corretas na PPU, com 60 vínculos na seção 11. Os totais foram 1.074 km e
48 unidades. O processamento total da entrevista foi de 211 ms em CPU,
sem o tempo humano de resposta. O ensaio usou as rotas locais e os
serviços do cliente do GPS, com autenticação e procedimentos isolados.

A auditoria padrão do GPS acionou o redator em lote para os cinco
revisores. As cinco notas com citações foram aceitas. Sem procedimentos,
a execução ficou em 7,55 s e registrou os cinco pareceres como pendentes.
Com uma regra fictícia do PIG-60, a execução levou 106,68 s. O quantitativo
confirmou os 60 itens por cálculo e deixou a revisão normativa pendente.
Estrutura, checklist, riscos trabalhistas e especialista pararam no
primeiro bloco sem conclusão verificável, preservando as respectivas
notas com evidência. O resultado foi de 0/5 pareceres integrais e não
houve deliberação de liberação. A integração usa o redator sequencial
experimental e o checkpoint de base da Kuma 500M v3.

[Medições da entrevista e da auditoria](extracao-gps/pig60-entrevista-auditoria-integrada.json)

### Conferência por critério com evidência literal

Os cinco pareceres locais agora apresentam 43 verificações explícitas.
No PIG-60, a conferência confirmou 13 seções presentes, 60 quantidades e
60 vínculos de medição. O checklist confirmou a lista de entregáveis e os
campos de aceite e medição. Critérios que dependem de interpretação ou
fonte normativa continuam pendentes. Uma menção a um tema é um trecho
para revisar, sem aprovação automática daquele requisito.

Quatro controles passaram. A troca de 11 por 999 km produziu uma
divergência de 988 km. O critério de medição removido apareceu como
pendência na seção 11. Uma cláusula de controle de jornada pela
contratante foi citada como achado. A negação expressa do mesmo controle
permaneceu pendente para a análise trabalhista, sem falso achado.

A rodada com procedimento fictício, executada na primeira versão da
conferência por critério, levou cerca de 125 s em CPU e terminou com
0/5 pareceres integrais. A conferência quantitativa e os achados com
evidência continuam disponíveis na própria auditoria do GPS. Os cinco
pareceres mantêm o estado de revisão pendente. Os pesos de base e o
adaptador sequencial são os mesmos do ensaio anterior.

[Medições e controles do PIG-60](extracao-gps/pig60-criterios-auditoria.json)

### Homologação com procedimento vinculado à demanda

O GPS encaminha a identidade SHA-256 do conjunto de procedimentos usado na
auditoria. A Kuma só aplica a política instalada pelo operador quando o
hash, a família e a demanda coincidem. Cada critério concluído traz uma
regra literal. O GPS verifica a presença da regra e dos trechos da ET
antes de aceitar o parecer completo. Critérios desconhecidos, evidência
insuficiente e revisões divergentes mantêm pendências.

O PIG-60, com o protocolo fictício de homologação rev. 2 e oito respostas
de entrevista fornecidas ao chat, concluiu 13 seções, 60 linhas e 60
vínculos de medição. O processamento da entrevista levou 231 ms em CPU.
A auditoria levou 8,68 s, com 5/5 pareceres completos dentro do protocolo
do ensaio, 36 critérios conferidos e 7 inaplicáveis, sem pendências.
A conclusão foi encaminhar à decisão humana.

Quatro controles passaram. A troca de 11 para 999 km reabriu o
quantitativo. A retirada de cláusula de SMS e a inserção de cláusula
contraditória de jornada foram registradas como achados. O hash de outra
revisão impediu a aplicação do protocolo. Esse resultado cobre o cenário
fictício e o formato de regras verificado, com o mesmo checkpoint e o
mesmo redator sequencial.

[Protocolo fictício e regras](extracao-gps/pig60-politica-ficticia.json) ·
[Resultados e tempos](extracao-gps/pig60-homologacao-politica.json)

### Demandas inéditas com os procedimentos fornecidos para o GPS

O extrator do GPS leu sete arquivos fornecidos para a homologação. O
checklist corresponde ao SHA-256 do catálogo 43-B. O endpoint de
procedimentos serviu o conteúdo integral do conjunto em um GPS isolado.
A política de calibração vinculou 18 critérios aos trechos aplicáveis,
incluindo estrutura, coerência ET/PPU, medição e ausência de preços na
planilha técnica. Os critérios abrangidos e as lacunas dependem da
modalidade e da demanda. O teste não transportou o conteúdo dos arquivos
para o Git.

Dois pedidos inéditos, de calibração e drenagem, passaram pela entrevista
do chat com respostas fictícias fornecidas a cada pergunta. Ambos exigiram
informar o comprovante de aceite durante a entrevista. O GPS montou as
13 seções de cada ET e conferiu as 157 linhas de PPU e seus 157 vínculos
de medição, preservando unidades e valores decimais. A auditoria dos
dois casos ainda ficou pendente. O relatório registra a cobertura de cada
parecer, latência em CPU e identidade das fontes utilizadas.

[Reteste com os materiais fornecidos](extracao-gps/demandas-ineditas-procedimentos-gps.json)

### Reteste por modalidade de calibração e drenagem

A API passou a aceitar mais de uma política local no mesmo processo. A
seleção exige coincidência do hash do texto integral dos procedimentos,
da família e do número da demanda. Cada regra pode identificar o item
específico que está sendo citado.

Nas duas demandas por entrega, o mapeamento vinculou 22 dos 43 critérios
aos materiais de homologação. O quantitativo ficou completo com base no
item 101.2 do Checklist 43-B e na checagem dos vínculos de medição. As
73 parcelas de calibração e 84 parcelas de drenagem conservaram suas
descrições, quantidades e unidades, com um critério de medição para cada
parcela. A disposição excepcional de contratação por postos foi
classificada como inaplicável aos casos testados, a partir das unidades
de entrega e da verificação das cláusulas da ET.

Em cada demanda, o parecer de estrutura ficou pendente da profundidade e
suficiência técnica. O checklist ficou pendente de indicadores, SMS,
qualificação, documentos aplicáveis, garantias e interfaces. O parecer
trabalhista depende da validação dos riscos e o especialista depende da
conferência transversal. O Checklist 43-B cita PP-1PBR-00230 no item
109.1 e PE-1PBR-00449 no item 99.1. Os textos integrais desses padrões e
as referências específicas de cada serviço não constavam do conjunto
carregado no ensaio. A publicação contém métricas e identificadores,
sem reproduzir os procedimentos.

[Medições e cobertura dos cinco pareceres](extracao-gps/calibracao-drenagem-pareceres.json)

### Retomada da homologação após reinício do ambiente

O perfil versionado identifica o checkpoint 500M v3 pelo SHA-256. A
execução local também usa o adaptador sequencial de pareceres. Esses
artefatos de execução precisam ser recuperados do armazenamento autorizado
quando o ambiente volta a um snapshot sem os arquivos locais. Preserve
as revisões de origem e confira o hash antes do reteste.

As regras de auditoria agora permitem registrar a fonte integral ainda
necessária para um critério. Uma citação ao padrão no Checklist 43-B
mantém o critério pendente até a validação da referência. O GPS mostra o
nome da fonte a conferir ao lado da citação comprovada.

Para retomar os dois casos, os pontos de partida são o PP-1PBR-00230
vigente e a categorização de risco da demanda para SMS, o PE-1PBR-00449
vigente e as cláusulas aplicáveis para riscos trabalhistas, e os
procedimentos técnicos da modalidade para método, conteúdo e critérios de
aceitação. Para calibração, confirmar a rastreabilidade, a faixa e as
tolerâncias aplicáveis. Para drenagem, confirmar o método de levantamento,
a referência geoespacial e o aceite por segmento. O checklist recebido é
fonte da referência citada. A completude dos cinco pareceres depende da
validação das fontes e da aplicação à revisão auditada.

Durante esta retomada, a verificação focada passou com cinco testes de
política e 72 de transporte da auditoria no GPS. A nova execução com
pesos reais não foi recuperada do ambiente anterior. O último reteste
integral registrado para as duas demandas permanece no relatório acima.

Para restaurar os pesos, execute na raiz da branch com Python 3.11 ou
mais recente. O segundo argumento aceita o instalador original ou o
arquivo `.pt` de uma origem autorizada. O comando confere o SHA-256
contra o perfil versionado antes de disponibilizar o arquivo e preserva
qualquer cópia existente.

```bash
python -m tools.restore_kuma_checkpoint perfil-kuma-local.json /caminho/kuma-500m-v3-local.zip
```

Também há uma rota de recuperação pelos artefatos privados do Kaggle. Use
`kuma-500m-inicial.pt` da saída 382007434 e `kuma-v3-reconstrucao.pt` da
versão 1 do complemento. A validação registra os SHA-256 de origem e os
111 tensores que a reconstrução deve conferir. O arquivo serializado
reconstruído pode ter outro SHA-256. Para o ensaio, registre esse hash em
um perfil local separado e associe o adaptador ao mesmo perfil.

[Checkpoint-base no Kaggle](https://www.kaggle.com/code/adjalmaaguiar/kuma-mvp-500m-gpu/output) ·
[Complemento privado](https://www.kaggle.com/datasets/adjalmaaguiar/kuma-500m-v3-complemento-de-pesquisa) ·
[Validação da reconstrução](transferencia-familias/validacao-reconstrucao.json)

No reteste de recuperação de 18/12, os dois arquivos recuperados
coincidiram com seus hashes de origem e a reconstrução em CPU conferiu
os 111 tensores em 6,45 s. O SHA-256 da cópia serializada ficou em
`c265aabc208db5e296d969b893a8f860a8f893c6efdced3bc8bcf9f5477e0986`.

Se só o checkpoint for recuperado, o experimento abaixo recria um
adaptador sequencial e um Reptile sobre a mesma base. A reserva é comum
aos dois métodos. Guarde os resultados e os pesos no armazenamento
autorizado e registre suas somas SHA-256 junto com a revisão executada.

```bash
python -m tools.train_kuma_evidence_opinions perfil-kuma-local.json /caminho/pareceres
```

### Reteste após reconstrução dos pesos

O cliente de entrevista do GPS completou dez turnos por demanda e enviou
as minutas às rotas de auditoria em um ambiente local isolado. Cada ET
ficou com 13 seções. A calibração preservou 73 parcelas e 146 unidades.
A drenagem preservou 84 parcelas e 3.242 m. Todos os itens conservaram
os vínculos de medição. O cliente levou 400 ms na entrevista e 13,21 s na
auditoria de calibração. Na drenagem, levou 284 ms e 13,22 s. Os tempos
de processamento da entrevista excluem a espera pelas respostas.

As cinco explicações de cada demanda citaram evidências literais, com
um parecer completo em cada caso, o quantitativo. A auditoria manteve
21 dos 43 critérios pendentes. Em 17 deles, a política indica a fonte
integral que precisa de conferência. O redator respondeu por 11,72 a
12,85 s nas medições da API. Os controles detectaram divergências de
996 unidades e 967,5 m com duas fontes cada e rejeitaram a política de
revisão divergente em ambos os casos.

A reserva de redação curta ficou em 0/15 para a base e 15/15 para cada
adaptador, sequencial e Reptile. O ensaio usou o sequencial para manter
o método da rodada anterior. A reserva mede a capacidade de explicar
um resultado em uma frase com uma referência, enquanto a homologação
dos cinco pareceres depende das verificações técnicas e documentais.

[Resultados do reteste](extracao-gps/calibracao-drenagem-pesos-reconstruidos.json) ·
[Medições e hashes dos adaptadores](extracao-gps/recuperacao-kaggle-redator.json)

No ensaio de desempenho do redator local, a opção `--threads 4` reduziu
o tempo por lote de cinco explicações de 12,73 para 9,21 s na calibração
e de 11,60 para 8,38 s na drenagem. As saídas foram idênticas com uma,
duas e quatro threads. Houve uma amostra por configuração e demanda.
O tempo e a configuração devem ser medidos no computador de destino.

[Medições de inferência em CPU](extracao-gps/calibracao-drenagem-threads-cpu.json)

### Vincular uma citação ao documento de origem

Em políticas montadas com o contexto de Repositório → Procedimentos,
informe `document_title` na regra para conferir a citação dentro do
documento identificado pelo título do GPS. O campo `source` pode
identificar também a revisão e o item. Uma citação localizada apenas em
outro documento, ou um título que identifica mais de um documento, é
rejeitada. O hash do contexto continua vinculando a execução à revisão
de origem. A aplicabilidade do procedimento à demanda precisa ser
confirmada antes de autorizar a política.

### Busca de procedimentos no GPS

A cópia local do GPS continha 268 arquivos nas pastas de dados das duas
instalações examinadas. A deduplicação por SHA-256 deixou 69 arquivos
distintos nos formatos TXT, PDF, DOCX, XLSX e XLSM. O catálogo local
continha o Checklist 43-B. A busca pelo PP-1PBR-00230 encontrou dois
anexos de SMS em pacotes de outros contratos. Eles têm escopos próprios.
O PE-1PBR-00449 aparece como referência em três arquivos, sem o texto
integral do padrão. As ocorrências de calibração e drenagem estavam em
especificações, respostas de ensaio ou no catálogo de famílias. Faltam
os procedimentos técnicos aplicáveis aos dois casos e a confirmação de
sua vigência. A consulta ao catálogo remoto redirecionou para o acesso
autenticado da homologação.

Em cada demanda, 22 de 43 critérios foram resolvidos no ensaio com as
fontes atuais. Para os demais, o quadro indica o que falta conferir.

| Parecer | Critérios pendentes | Evidência necessária |
|---|---:|---|
| Estrutura | 1 | Procedimento técnico aplicável e conteúdo mínimo da modalidade |
| Quantitativos | 0 | ET, PPU e medição conferidas por cálculo |
| Checklist | 6 | Indicadores, categorização de risco e requisitos de SMS, qualificações, documentos aplicáveis, garantias e interfaces confirmadas |
| Riscos trabalhistas | 13 | Revisão vigente do PE-1PBR-00449 e condições de execução da demanda |
| Especialista | 1 | Consolidação das verificações técnicas e documentais anteriores |

Na calibração, o procedimento precisa sustentar a rastreabilidade, a
faixa, as tolerâncias e o aceite. Na drenagem, deve sustentar o método,
a referência geoespacial e o aceite por segmento. Para SMS, a fonte
aplicável é a revisão vigente do PP-1PBR-00230 com a categorização da
demanda. Os anexos históricos servem para localizar as referências.

### Verificação integral com procedimentos fictícios

A consolidação do especialista agora aguarda a avaliação de todos os
critérios, independentemente da ordem dos pareceres. A suíte nativa
passou com 361 testes. Em um ensaio separado, cada uma das duas demandas
recebeu um procedimento fictício completo para verificar o fluxo da
entrevista, da ET, da PPU e dos cinco pareceres na API local.

O cliente do GPS concluiu cinco pareceres com citações em cada caso.
Calibração teve 73 parcelas e auditoria em 15,54 s. Drenagem teve 84
parcelas e auditoria em 13,06 s. Em ambos, retirar a cláusula de SMS
produziu um achado no checklist e bloqueou o encaminhamento. Alterar
a revisão do procedimento deixou os pareceres sem verificação normativa.
A homologação com os procedimentos vigentes do GPS continua pendente.

[Relatório do ensaio](extracao-gps/calibracao-drenagem-auditoria-integral-ficticia.json)

### Conferência do catálogo no banco local

A consulta somente leitura ao PostgreSQL da cópia local encontrou um
registro no catálogo de procedimentos, sem texto integral persistido.
No repositório de referências havia 32 registros, todos classificados
como ET. A busca encontrou menções aos códigos PP-1PBR-00230 e
PE-1PBR-00449 em texto de ET, sem registro identificado como o próprio
procedimento ou como procedimento técnico de calibração ou drenagem.
A consulta documenta a cobertura desta cópia. O catálogo de homologação
remoto continuou direcionando o navegador compartilhado à autenticação.

### Conferência na sessão autenticada de homologação

A sessão autenticada exibiu 56 arquivos em Repositório → Procedimentos,
com dois arquivos protegidos sem texto de auditoria. A busca por `00230`,
`00449`, `calibra`, `drenagem`, `trabalhist` e `SMS` não encontrou registros
no catálogo. Também foram conferidos os nomes dos arquivos dos oito grupos.

Em Documentos de Referência, a busca pelo código completo PP-1PBR-00230
retornou seis registros de ET ou contrato. A busca por `00449` retornou
uma justificativa para contratação por postos. `Calibração` trouxe 60
resultados, com ETs e pacotes contratuais na primeira página. `Drenagem`
não retornou documentos. Essas buscas não confirmaram as revisões dos
procedimentos aplicáveis aos dois casos.

As diretrizes gerais de elaboração de ET e PPU para serviços estavam
legíveis na biblioteca. Elas fundamentam verificações gerais de escopo,
correspondência de itens e medição e pedem complementação conforme o
objeto. Permanecem pendentes a revisão vigente de SMS com a categorização
da demanda, a revisão do padrão de riscos trabalhistas e os procedimentos
técnicos específicos de calibração e drenagem.

O último reteste com as fontes disponíveis permanece em um parecer
completo de cinco por caso. O ensaio completo com protocolos fictícios
continua registrado separadamente neste histórico.

[Reteste com as fontes disponíveis](extracao-gps/calibracao-drenagem-conferencia-catalogo.json)

### Busca complementar em fontes oficiais

A busca de 18/12/2026 complementou a consulta ao GPS com os códigos
exatos e os objetos das demandas. A pesquisa pelos códigos no acervo
conectado também ficou sem resultados. O Canal Fornecedor da Petrobras
indexou referências ao PP-1PBR-00230 em especificações de embarcações
RSV e PLSV e ao PE-1PBR-00449 no documento de acostamento de plataformas
em descomissionamento. Os trechos identificam os padrões citados. A
revisão vigente e sua aplicação a calibração e drenagem ficaram sem
confirmação. [Busca por PP-1PBR-00230](https://canalfornecedor.petrobras.com.br/resultado-da-busca?q=PP-1PBR-00230) ·
[Busca por PE-1PBR-00449](https://canalfornecedor.petrobras.com.br/resultado-da-busca?q=PE-1PBR-00449)

| Fonte pública consultada | Verificação que sustenta | Evidência que falta na demanda |
|---|---|---|
| Inmetro, Rede Brasileira de Calibração | Consultar o escopo e a faixa de acreditação de um laboratório identificado | Procedimento de calibração de pressão e temperatura que fixe rastreabilidade, faixas, tolerâncias e aceite da contratação |
| DNIT, IPR-724, Manual de Drenagem de Rodovias, 2ª edição | Consultar métodos de drenagem rodoviária, objeto do manual listado na coleção vigente | Procedimento de levantamento na unidade industrial que fixe método, referência geoespacial, precisão e aceite por segmento |
| MTE, NR-1, itens 1.5.8.1 a 1.5.8.4, redação vigente desde 26/05/2026 | Conferir a troca de informações sobre riscos e as medidas de prevenção entre contratante e contratada | Revisão aplicável do PP-1PBR-00230, categorização de SMS e condições de execução da demanda |
| Lei 6.019/1974, arts. 4º-A e 5º-A | Conferir regras gerais de direção dos empregados da prestadora e obrigações da contratante | Revisão aplicável do PE-1PBR-00449 e cláusulas sobre a organização do trabalho na demanda |

[Inmetro](http://www.inmetro.gov.br/laboratorios/rbc/) ·
[Coleção vigente do DNIT](https://www.gov.br/dnit/pt-br/assuntos/planejamento-e-pesquisa/ipr/coletanea-de-manuais/vigentes) ·
[IPR-724](https://www.gov.br/dnit/pt-br/assuntos/planejamento-e-pesquisa/ipr/coletanea-de-manuais/vigentes/724_manual_drenagem_rodovias.pdf) ·
[NR-1](https://www.gov.br/trabalho-e-emprego/pt-br/acesso-a-informacao/participacao-social/conselhos-e-orgaos-colegiados/comissao-tripartite-partitaria-permanente/normas-regulamentadora/normas-regulamentadoras-vigentes/nr-1) ·
[Lei 6.019/1974, texto atualizado na Câmara](https://www2.camara.leg.br/legin/fed/lei/1970-1979/lei-6019-3-janeiro-1974-357401-normaatualizada-pl.html)

A conferência para homologação requer o texto integral, o identificador
da revisão e o vínculo de cada procedimento com a demanda. Para uma
contratação real, o edital e seus anexos permitem conferir esse vínculo.
As duas demandas de ensaio têm identificadores fictícios. Para usá-las em
homologação com fontes reais, é preciso receber os procedimentos vigentes
e as condições autorizadas de aplicação para cada cenário.
[Conteúdo do edital no Canal Fornecedor](https://canalfornecedor.petrobras.com.br/regras-de-contratacao/o-funcionamento-de-uma-licitacao/conteudo-do-edital)

### Reteste local após a busca complementar

O cliente do GPS executou a entrevista de dez turnos, montou a ET e a
PPU e solicitou os cinco pareceres à Kuma em CPU. O ensaio usou os pesos
reconstruídos, o adaptador sequencial e as sete fontes autorizadas da
rodada anterior. As referências públicas desta busca ficaram como apoio
documental. Nenhuma sustentou a inclusão de uma nova regra aplicável.

| Demanda | Seções da ET | Vínculos ET–PPU–medição | Critérios resolvidos | Pareceres completos | Entrevista e minutas | Auditoria | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| Calibração | 13/13 | 73/73 | 22/43 | 1/5 | 0,41 s | 17,14 s | 17,55 s |
| Drenagem | 13/13 | 84/84 | 22/43 | 1/5 | 0,34 s | 13,89 s | 14,22 s |

Os tempos são de processamento em uma execução por demanda, excluindo
a espera pelas respostas e a inicialização da API. Na checagem separada
das rotas HTTP, as dez explicações tiveram citações literais conferidas.
Os controles detectaram divergências de 996 unidades e 967,5 m e
rejeitaram a revisão divergente da política nos dois casos. Estrutura,
checklist, riscos trabalhistas e especialista ficaram sem verificação
integral. O quantitativo encerrou sem achados nas duas demandas.
[Relatório do reteste](extracao-gps/calibracao-drenagem-reteste-fontes-oficiais.json)

### Busca de editais com anexos vigentes no GPS

A consulta autenticada de 18/12/2026 cobriu Repositório → Contratos e
Repositório → Documentos. A base indicava 4.078 contratos com documento
e 4.200 registros de referência. Os números abaixo descrevem os filtros
consultados nessa sessão.

| Consulta | Resultado observado |
|---|---|
| Contratos por título ou número | `calibra` e `drenagem` retornaram zero. Os filtros das famílias de calibração de instrumentos e de obras de drenagem também retornaram zero. |
| Busca semântica de contratos | As duas descrições de edital com anexos retornaram zero resultados. A biblioteca indicava índice semântico pendente. |
| Documentos com `edital` no nome, título ou texto | 68 registros em seis páginas. Os quatro registros com `Edital` no nome tinham o mesmo nome de arquivo. O objeto do edital consultado era inspeção de equipamentos e estruturas com ensaios não destrutivos. |
| Documentos com `calibração` | 60 registros em cinco páginas. Foram lidos os 12 resultados da primeira página e conferidos os títulos das demais, com leitura adicional de uma ET/PPU e de um contrato assinado. Os anexos técnicos identificados eram de inspeção. `Calibração de instrumentos` e `serviços de calibração` retornaram zero. `Metrologia` retornou dez registros, ligados à contratação de inspeção. |
| Documentos com `drenagem` | Zero na consulta exata, assim como em `microdrenagem`, `rede pluvial` e `levantamento topográfico`. `Águas pluviais` retornou um instrumento de manejo de flora que menciona contenção de sedimentos. As consultas parciais `dren` e `drenag` retornaram HTTP 502 naquela sessão. |

Nenhum edital de calibração de instrumentos ou de levantamento de
drenagem com os anexos vigentes foi confirmado pelas consultas. O
reteste com editais reais ficou pendente nos dois casos. Os tempos e
os resultados de 1/5 da seção anterior pertencem às demandas fictícias
executadas com as sete fontes autorizadas. Para iniciar a auditoria de
uma contratação real, usar o vínculo da oportunidade com o edital, a ET,
a PPU e os anexos aplicáveis, incluindo as revisões que regem o serviço.

### Reteste com dois editais públicos do PNCP

O ensaio isolado de 18/12/2026 usou o edital final 083/2026 da UEPG e a
Concorrência 008/2026 republicada de Tremembé. Foram conferidos os
documentos ativos no PNCP e o efeito da errata e do esclarecimento
sobre o escopo. As rotas HTTP do GPS enviaram o pedido e as respostas
da entrevista à Kuma 500M v3, com os pesos reconstruídos e o adaptador
sequencial. As respostas da entrevista e as regras da auditoria foram
preparadas a partir dos documentos para este ensaio. A extração
autônoma dos anexos e a redação integral livre precisam de avaliação
própria. O GPS de homologação permaneceu fora da execução.

- **Calibração.** O recorte é o Grupo 1 do edital da UEPG. As páginas
  19 a 21 do Anexo I e os itens do PNCP coincidem em 12 linhas e 13
  unidades. Os itens 8.2.1 e 8.2.3 fundamentam o prazo de 15 dias úteis
  após o agendamento e o aceite com os laudos e certificados RBC/Cgcre
  aplicáveis. A errata modifica condições do item 23, fora do Grupo 1.
  [Edital final e Anexo I](https://pncp.gov.br/pncp-api/v1/orgaos/80257355000108/compras/2026/498/arquivos/8) ·
  [Errata 01](https://pncp.gov.br/pncp-api/v1/orgaos/80257355000108/compras/2026/498/arquivos/7)
- **Drenagem.** A seção 8.2 do termo de referência estabelece UTM,
  meridiano central 45º W e SIRGAS 2000. O Quadro 2 identifica sete
  produtos do levantamento e da revisão do plano. O PNCP registra uma
  única parcela de serviço. O esclarecimento 01/2026 exclui a execução
  de obras civis e o fornecimento de materiais. Os produtos foram
  mantidos como entregáveis internos à parcela publicada.
  [Edital republicado](https://pncp.gov.br/pncp-api/v1/orgaos/46638714000120/compras/2026/387/arquivos/1) ·
  [Termo de referência](https://pncp.gov.br/pncp-api/v1/orgaos/46638714000120/compras/2026/387/arquivos/2) ·
  [Esclarecimento 01/2026](https://pncp.gov.br/pncp-api/v1/orgaos/46638714000120/compras/2026/387/arquivos/5)

| Demanda | Seções da ET | Vínculos ET–PPU–medição | Critérios resolvidos | Pareceres completos | Entrevista e minutas | Auditoria | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| Calibração | 13/13 | 12/12 | 31/43 | 2/5 | 0,29 s | 15,11 s | 15,40 s |
| Drenagem | 13/13 | 1/1 | 33/43 | 2/5 | 0,15 s | 15,71 s | 15,86 s |

A calibração concluiu estrutura e quantitativos. A drenagem concluiu
estrutura e checklist. O quantitativo de drenagem conferiu a parcela,
mas deixou pendente a plausibilidade da unidade `Serviço`. O motor
classifica a unidade genérica como não confirmada para fins de prazo.
A regra futura precisa verificar o serviço contra os marcos e a
memória de medição da contratação antes de concluir esse critério.
Permanecem pendentes riscos trabalhistas nos dois casos, SMS na
calibração e a consolidação do especialista.

As dez explicações citaram trechos literais das minutas, conferidos
contra a revisão enviada. As regras foram vinculadas aos documentos de
origem. Nos dois casos, mudar a quantidade da PPU gerou divergência
com duas evidências, remover a condição técnica gerou achado e enviar
uma revisão desconhecida deixou os cinco pareceres pendentes. A
redação das explicações levou de 15,04 a 15,68 s. As verificações do
provedor levaram de 2,23 a 9,82 ms. Os tempos são de uma execução por
demanda, excluindo a leitura dos anexos, a espera pelas respostas e o
carregamento do modelo. Os resultados referem-se a esses dois editais
públicos e a uma ET/PPU preparada pelo fluxo assistido.
[Relatório por parecer e revisões consultadas](extracao-gps/calibracao-drenagem-editais-pncp.json)

### Leitura automatizada dos anexos dos dois editais

A API local da Kuma passa a expor `POST /v1/gps/demand/public-tender`.
O leitor implementa os layouts publicados da UEPG e de Tremembé. Ele
localiza cláusulas e tabelas no texto extraído dos PDFs, prepara as
seções da ET, monta a PPU e vincula cada verificação às fontes. O
reteste extrai os PDFs com Poppler, abre a resposta oficial no ZIP e
verifica as somas SHA-256 registradas no ensaio anterior. A operação usa
as fontes como dados e trabalha com a revisão fornecida pelo cliente.

O roteiro de reteste recebe um diretório com os PDFs e os itens oficiais
descritos em `tools/audit_public_gps_tenders.py`. Com o provedor 500M v3
e o adaptador de pareceres em execução, rode
`python -m tools.audit_public_gps_tenders DIRETORIO resultado.json`. O roteiro mede
da leitura dos arquivos locais até a resposta da API. A transferência
dos arquivos do PNCP e o carregamento dos pesos ficam fora da medição.

A rota foi exercitada diretamente na API local. A chamada automática
pelo cliente do GPS depende da ligação dessa rota ao fluxo de anexos.
O leitor usa extração e verificações determinísticas para os dois
formatos e o adaptador treinado para redigir as explicações. A leitura
de outros editais e a redação livre da ET requerem avaliação própria.

| Edital | ET | PPU | Critérios resolvidos | Pareceres completos | Extração dos PDFs | Total em CPU |
|---|---:|---:|---:|---:|---:|---:|
| UEPG, calibração | 13/13 seções | 12 linhas, 13 unidades | 33/43 | 2/5 | 278 ms | 12,07 s |
| Tremembé, macrodrenagem | 13/13 seções | 1 serviço | 38/43 | 3/5 | 422 ms | 12,30 s |

Os dois casos concluíram estrutura e quantitativos. Tremembé também
concluiu checklist. Na calibração, o checklist mantém SMS em aberto. Os
pareceres trabalhistas dos dois casos mantêm critérios pendentes, entre
eles jornada, treinamentos exclusivos e responsabilidade solidária. A
consolidação do especialista aguarda esses critérios. Cada uma das dez
explicações citou um trecho verificado da minuta. Os controles recusaram
a ausência da revisão e a divergência proposital na quantidade oficial
em ambos os casos. A redação levou de 11,75 a 11,86 s.
[Resultados e pendências por parecer](extracao-gps/calibracao-drenagem-leitura-automatica.json)

### Envio dos arquivos pelo cliente do GPS

A branch de homologação do GPS usa a rota `/api/v1/chat/kuma-public-tender`
para enviar o pacote completo, por multipart, ao provedor local. A
Kuma identifica os PDFs e o ZIP pelas somas SHA-256 das revisões
conferidas e o JSON pelo conteúdo canonizado. O extrator usa Poppler.
A resposta inclui a minuta e os cinco pareceres com seus estados. O
cliente recusa substituir uma minuta que já tenha conteúdo. A
aprovação do editor continua sujeita às verificações da revisão.

| Edital | Seções ET | Linhas PPU | Critérios resolvidos | Pareceres concluídos | Tempo do cliente local |
|---|---:|---:|---:|---:|---:|
| UEPG | 13/13 | 12/12 | 33/43 | 2/5 | 12,57 s |
| Tremembé | 13/13 | 1/1 | 38/43 | 3/5 | 12,75 s |

O ensaio executou o serviço TypeScript usado pelo chat, o backend
FastAPI em homologação isolada e a Kuma em CPU. Ele verificou a
recusa de itens adulterados e a preservação de uma minuta existente.
A validação visual da interface e a persistência com autenticação
real ficaram fora deste ensaio. Pendem SMS para a UEPG, verificações
trabalhistas para os dois editais e o parecer do especialista em ambos.
[Relatório do envio pelo GPS](extracao-gps/calibracao-drenagem-upload-gps.json) ·
[Integração do GPS](https://github.com/Adjalma/gps-data-pilot/commit/6ec7b350253d8f1e9978bbd88ece7ebb837fcd5e)
