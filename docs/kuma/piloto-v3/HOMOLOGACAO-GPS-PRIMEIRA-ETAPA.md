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
