# Kuma unificada de 500 milhões

Para criar minutas a partir de uma demanda e uma referência do GPS, siga o [guia de instalação e criação de ET e PPU](GUIA-CRIAR-ET-PPU-LOCAL.md). Os relatórios desta pasta registram os ensaios da v3. Alguns comandos de reprodução usam a estrutura do ZIP de pesquisa e dependem dos pesos ou dos arquivos públicos de origem. Os endereços e as somas dessas fontes estão no [manifesto do PNCP](fontes-publicas-pncp/manifest.json).

A **Kuma 500M v3** é o único modelo ativo da pesquisa na branch `research/kuma-local-from-scratch`. O manifesto registra a localização e o SHA-256 do checkpoint. As verificações usaram ETs e PPUs fictícias e dados públicos do PNCP. O GPS de produção ficou intacto. [Perfil local](../../../perfil-kuma-local.json) · [Retenção revalidada](liberacao-v3/retencao-revalidada.json)

Para consultar ETs e PPUs no piloto local, basta extrair `kuma-500m-v3-local.zip` e seguir o `LEIA-PRIMEIRO.md` que acompanha o instalador. Ele inclui os pesos, o perfil, o código de consulta pela API local e o comando de comparação de quantitativos. A consulta ao acervo usa uma sessão autorizada do GPS. Em um teste isolado com a ET fictícia da bateria, o código do instalador carregou os pesos e respondeu que o prazo era de **36 dias corridos a partir da ordem de serviço**, com evidência da seção 9. [Verificação HTTP com sessão simulada](teste-pacote-gps-http.json)

Use `codigo-kuma-unificada.zip` para reproduzir as avaliações e recalcular os resultados arquivados. Os testes de retenção, as consultas públicas e a verificação da projeção ativa usam o arquivo de pesos do instalador. A suíte nativa e o recálculo das métricas do Kaggle rodam com os arquivos do ZIP de pesquisa. Os comandos desta página indicam os dados necessários a cada ensaio.

O instalador e o ZIP de pesquisa apontam para o mesmo checkpoint. Dos **184 arquivos Python** presentes nos dois pacotes, **176** são idênticos. O ZIP de pesquisa inclui revisões no reconhecimento de perguntas sobre execução, na consulta de subseções da ET, no redator de entrevista, na auditoria de quantitativos e na identificação da unidade pedida em uma consulta. Os testes do instalador exercitam a versão de código contida no próprio instalador. [Comparação dos arquivos](extracao-gps/paridade-codigo-instalador-pesquisa.json) · [Consulta pelo instalador](extracao-gps/instalador-consulta-par-et-ppu.json)

Em seis consultas sobre a mesma ET fictícia, ambos acertaram objeto, prazo, conflito de revisões e duas consultas à seção 3.4. Para “O serviço terminou?”, o instalador informou falta de evidência e o código de pesquisa pediu o registro de execução. Os resultados foram **5/6** no instalador e **6/6** no ZIP de pesquisa, com os mesmos pesos. [Comparação das respostas](extracao-gps/instalador-pesquisa-comportamento.json)

O ZIP de pesquisa inclui `consultar-gps-local.py`. Com `kuma-unificada-500m-v3.pt` na pasta extraída, use o mesmo comando para abrir a consulta local com o código de pesquisa.

```bash
python consultar-gps-local.py --gps-url http://127.0.0.1:8000
```

Acrescente `--comparar-quantidade` para comparar itens entre duas revisões selecionadas. A consulta usa o endereço local da sua instalação do GPS e solicita o token da sessão no terminal.

Com o código de pesquisa extraído, o comando passou em **8/8** verificações usando o checkpoint da v3 e uma API fictícia em `localhost`. Citou a quantidade prevista, pediu o registro de execução quando perguntado se o serviço terminou e manteve os resultados da comparação das duas fontes. [Consulta local pelo ZIP de pesquisa](extracao-gps/pesquisa-consulta-local-http.json)

Na pasta de pesquisa extraída, os comandos abaixo reproduzem os testes de quantitativos decimais. O primeiro testa **15** comparações e controles com dados fictícios. O segundo carrega os pesos da v3 e verifica **5** instruções de ajuste e **11** situações em que o piloto deve evitar sugerir uma correção. [Comparação entre pacotes](extracao-gps/et-ppu-quantidades-decimais-pacotes.json) · [Redação da v3](extracao-gps/et-ppu-redacao-quantidades-decimais.json)

```bash
python -m tools.verify_kuma_decimal_et_ppu decimais-reproduzidos.json
python -m tools.verify_kuma_decimal_guidance perfil-kuma-local.json redacao-decimal-reproduzida.json
```

O código de pesquisa reconhece solicitações em unidades como gramas, litros e centímetros quadrados. Quando a ET registra outra unidade, a resposta cita o quantitativo original e pede a equivalência documentada. O resultado passou de **7/11 para 11/11** no reteste e de **3/6 para 6/6** nas perguntas reservadas. O instalador contém o código anterior e o mesmo checkpoint. [Respostas antes e depois](extracao-gps/et-ppu-unidades-soma-reserva.json)

```bash
python -m tools.verify_kuma_quantity_metric_units perfil-kuma-local.json unidades-reproduzidas.json
```

Em um AMD EPYC 9V74 com duas threads, a carga do perfil e dos pesos levou **16,04 s**, com pico de **4,06 GiB** de memória do processo. Com os pesos carregados, a mediana foi de **1,94 s** para consultar o quantitativo com citação e **3,90 s** para redigir a correção da PPU. A medição usa documentos fictícios em memória. [Resultados com uma e duas threads](extracao-gps/piloto-cpu-latencia.json)

```bash
python -m tools.benchmark_kuma_local_cpu perfil-kuma-local.json latencia-local.json --threads 2
```

| Tarefa | Arquivos necessários |
| --- | --- |
| Consultar ET ou PPU no GPS local e comparar quantitativos | ZIP de instalação e sessão autorizada no GPS local |
| Repetir o teste de retenção e as consultas arquivadas do PNCP | ZIP de pesquisa e pesos da v3 do instalador |
| Rodar a suíte nativa ou recalcular a comparação entre os métodos | ZIP de pesquisa |

O instalador contém o checkpoint ativo da **500M v3**. O ZIP de pesquisa inclui os relatórios, os exemplos e as projeções das rodadas pareadas. O inventário também registra arquivos mantidos na pesquisa local, entre eles os checkpoints originais de **198,6M**, **500M** e da v2. A conferência direta entre a base original e a rota expandida exige também o checkpoint original de **198,6M**. [Inventário verificado](integridade-antecipada.json) · [Origem dos pesos de 198,6M](manifesto-198m-historico.json)

## Reproduzir a retenção em outra pasta

Extraia `codigo-kuma-unificada.zip`, deixe `kuma-unificada-500m-v3.pt` na pasta extraída e instale as dependências em `requirements/requirements_kuma_native.txt`. Os pesos ativos já estão no ZIP de instalação `kuma-500m-v3-local.zip`. Se você já extraiu o ZIP de instalação, reutilize o mesmo arquivo de pesos. O conteúdo de `avaliacao-retencao` reúne os exemplos fictícios e as respostas arquivadas usadas na bateria.

```bash
python -m tools.validate_kuma_unified kuma-unificada-500m-v3.pt avaliacao-retencao retencao-reproduzida.json
```

O relatório reproduzido deve ter `retention_gate` igual a `true` e os mesmos campos `sha256` e `checks` de `liberacao-v3/retencao.json`. O caminho do checkpoint reflete a pasta usada na execução. A decisão de promoção, os resultados de cada rodada e a verificação dos tensores herdados estão nos relatórios do pacote. [Decisão sobre a v3](liberacao-v3/verificacao.json) · [Histórico do Kaggle](kaggle-execucoes.json) · [Linhagem](liberacao-v3/linhagem-verificada.json)

Para comparar a retenção das projeções sequencial e Reptile da rodada que forneceu os pesos ativos, use o comando abaixo. Ele alterna as projeções em memória. A comparação arquivada manteve as mesmas respostas nas **165/165 verificações**.

```bash
python -m tools.verify_kuma_sequential_retention perfil-kuma-local.json avaliacao-retencao \
  liberacao-v3/projecao-kaggle-verificada.json retencao-pareada-reproduzida.json
```

Na pasta extraída, o comando reproduziu o relatório byte a byte. [Comparação das projeções na retenção](extracao-gps/retencao-projecoes-pareadas.json) · [Reprodução pelo ZIP](extracao-gps/retencao-pareada-pacote.json)

Na mesma pasta, o ensaio abaixo repete os 160 casos da rodada Kaggle com o acionamento da projeção desativado e depois ativado. Ele confere o SHA-256 do checkpoint, o relatório da rodada e a linhagem da projeção antes da inferência. O resultado esperado é de 55 para 72 acertos nos 72 casos reservados, com 40 respostas protegidas idênticas.

```bash
python -m tools.verify_kuma_promoted_projection_effect perfil-kuma-local.json kaggle-execucoes.json efeito-reproduzido.json \
  --promotion-report liberacao-v3/verificacao.json \
  --gpu-report kaggle-382236607/kuma-unificada/casos-dificeis/report.json
```

O pacote de pesquisa inclui os dois arquivos das projeções treinadas nessa rodada, junto com o relatório e os casos da comparação. Para verificar a projeção instalada com os arquivos extraídos, compare os pesos no checkpoint ativo com a faixa registrada no relatório de linhagem. [Projeção instalada e somas SHA-256](liberacao-v3/projecao-kaggle-verificada.json)

Para recalcular as métricas das três rodadas a partir dos registros do Kaggle, execute o comando abaixo na pasta extraída. Ele atualiza `comparacao-metodos-pareados.json` nessa pasta. A reprodução gerou um arquivo idêntico ao arquivado, com **184 casos reservados**, **144 enunciados** e **14 famílias**. O comando usa somente os relatórios e enunciados do ZIP. [Comparação por caso](comparacao-metodos-pareados.json)

```bash
python comparar-metodos-pareados.py
```

Com os pesos da v3 na pasta extraída, os comandos abaixo carregam as duas projeções arquivadas de cada rodada e conferem as respostas de calibração, reserva e controle em CPU.

```bash
python -m tools.verify_kuma_kaggle_round_replay perfil-kuma-local.json \
  kaggle-382271103/report.json reproducao-kaggle-transferencia.json
python -m tools.verify_kuma_kaggle_round_replay perfil-kuma-local.json \
  redacao-identidade-gpu/report.json reproducao-kaggle-redacao-identidade.json
```

Os dois comandos reproduziram byte a byte os relatórios arquivados em `extracao-gps`, executados a partir do ZIP extraído. Confira `baseline_differences` e `different` em cada conjunto. Ambos devem estar vazios. [Rodada de transferência](extracao-gps/reproducao-kaggle-transferencia.json) · [Rodada de redação](extracao-gps/reproducao-kaggle-redacao-identidade.json) · [Reprodução a partir do ZIP](extracao-gps/reproducao-pacote-kaggle.json)

Para repetir as 31 consultas dos quatro contratos públicos, use o mesmo checkpoint e o `pdftotext` do Poppler. A bateria confere os arquivos públicos arquivados antes de executar a inferência e usa somente as fontes incluídas no pacote.

```bash
python -m tools.verify_kuma_public_contracts perfil-kuma-local.json fontes-publicas-pncp pncp-reproduzido.json
```

Para reproduzir o teste de redução do peso lexical, use o checkpoint da v3 e os quatro classificadores, incluídos em `ppu-descricao-requisitos/perda-contrastiva` no ZIP de pesquisa. Com os resultados da calibração arquivados, o comando deve reproduzir o arquivo `extracao-gps/ppu-calibracao-peso-lexical.json`.

```bash
python -m tools.verify_kuma_ppu_lexical_scaling perfil-kuma-local.json \
  extracao-gps/ppu-calibracao-confirmada-reserva.json \
  ppu-descricao-requisitos/perda-contrastiva/report.json peso-reproduzido.json
```

As duas conferências abaixo usam os relatórios do ZIP de pesquisa. Elas reproduzem a auditoria das 192 propostas de adaptação e a comparação de equivalências em atividades compostas.

```bash
python -m tools.audit_kuma_continual_rejections \
  ppu-descricao-requisitos/retencao-controlada/report.json rejeicoes-reproduzidas.json
python -m tools.verify_kuma_ppu_compound_aliases \
  extracao-gps/ppu-calibracao-atividades-compostas.json atividades-reproduzidas.json
```

Para repetir a avaliação experimental de pedidos coordenados no chat do GPS, rode o comando abaixo. O teste usa os casos fictícios arquivados e uma reserva de 12 frases. Ele usa o perfil como referência de versão e executa o roteamento local sem carregar os pesos. O resultado esperado é **16/16** no reteste dos pedidos mistos e **12/12** na reserva, preservando os acertos anteriores.

```bash
python -m tools.verify_kuma_gps_chat_coordinated perfil-kuma-local.json \
  extracao-gps/chat-jornada-et-ppu.json \
  extracao-gps/chat-jornada-correcao-quantidade-intencoes.json \
  extracao-gps/chat-jornada-orientacao-pedidos-mistos.json \
  chat-coordenado-reproduzido.json
```

## Pesos e arquitetura

A conferência dos redatores de quantitativos compara os tensores instalados com os três arquivos originais incluídos em `redatores-quantidades`. Com os pesos da v3 na pasta extraída, execute:

```bash
python -m tools.verify_kuma_quantity_writer_lineage perfil-kuma-local.json \
  redatores-quantidades/origem.json \
  extracao-gps/et-ppu-redacao-sem-restricao.json \
  linhagem-redatores-reproduzida.json
```

O resultado esperado é de seis tensores idênticos em cada estágio. O relatório reproduzido registra os caminhos relativos e a soma do manifesto incluído no pacote.

A base é um Transformer causal com doze blocos, doze cabeças por bloco, largura de atenção 768, contexto de 4.096 bytes e camadas feed-forward de largura 17.045. O backbone contém 499.988.736 parâmetros. A versão anterior tinha largura feed-forward 6.144 e 198.597.888 parâmetros. A arquitetura expandida preserva os tensores anteriores. Incorpora ainda roteadores, adaptadores e redatores especializados dentro de um checkpoint.

Foi verificado o arquivo original do Kaggle, versão 382007434. Seu SHA-256 é `d54bb1fdd57ede80589b8c8a0843ec0496a5038ed209af17aefc8538b00bafca`. A cópia reconstruída em CPU carrega exatamente os mesmos 111 tensores, configuração e metadados. O formato de serialização registra o dispositivo de origem, portanto as somas dos dois arquivos diferem. [Comparação](paridade-tensores-kaggle.json)

A rede usa dois grupos disjuntos de 2.048 neurônios na última camada feed-forward para recuperar, após recusa, respostas sobre atividade incorporada e divergência entre registros. As respostas já verificadas permanecem intactas. A configuração deixa grupos de neurônios disponíveis para candidatos novos, com promoção condicionada à retenção e à transferência.

Uma comparação direta dos checkpoints confirmou os 111 tensores herdados de 198,6M na v3. Para tensores cuja dimensão cresceu, a conferência examinou a faixa original de 6.144 posições. Entre a 500M v2 e a v3, a única diferença no backbone ficou em 1.179.648 pesos de projeção do último bloco. Os módulos de conversa, redação, quantitativos, redação técnica e adaptadores permaneceram idênticos. [Conferência dos tensores](liberacao-v3/linhagem-verificada.json)

Para confrontar as previsões da rota base com a versão de 198,6M em uma pasta extraída, coloque também `expanded-1023.pt` nessa pasta. O comando confere os pesos históricos e ativos com os manifestos antes de comparar a inferência.

```bash
python -m tools.verify_kuma_inherited_forward perfil-kuma-local.json \
  liberacao-v3/linhagem-verificada.json paridade-base-reproduzida.json \
  --archived-manifest manifesto-198m-historico.json --archived-checkpoint expanded-1023.pt
```

A execução em pasta separada, com os arquivos do ZIP e os dois checkpoints, reproduziu o relatório byte a byte. [Resultado da rota base](extracao-gps/paridade-inferencia-base.json) · [Reprodução pelo ZIP](extracao-gps/paridade-inferencia-pacote.json)

Os 1.179.648 valores da projeção instalada na v3 coincidiram exatamente com o arquivo Reptile da rodada Kaggle 382236607. O arquivo sequencial da mesma rodada apresentou valores diferentes. Os dois arquivos passaram na conferência de SHA-256 e a comparação preservou todos os pesos. [Verificação da projeção instalada](liberacao-v3/projecao-kaggle-verificada.json)

A reexecução dos 160 casos arquivados desativou em memória somente o acionamento da projeção. Ao reativá-lo, o resultado na reserva passou de 55/72 para 72/72 e o da calibração passou de 40/48 para 48/48. As 40 respostas protegidas permaneceram idênticas. Na reserva, a projeção recuperou 14 perguntas de confirmação de dados históricos e três orientações sobre atividades incorporadas. O treinamento sequencial empatou com o Reptile na rodada original. A reexecução mede o efeito da projeção ativa na redação dos casos arquivados. [Relatório](liberacao-v3/efeito-projecao-kaggle.json)

## Evidência reproduzida no modelo unificado

| Verificação | Resultado |
| --- | ---: |
| Consultas sobre revisão fictícia de ET | 5/5 iguais ao histórico |
| Respostas de controle de redação | 40/40 preservadas |
| Atividades incorporadas | 12/24 → 24/24 |
| Divergências de entrevista em casos reservados | 40/40 reproduzidas |
| Nova formulação em entrevistas arquivadas | 24/24 reproduzidas |
| Correções de quantitativo de PPU | 32/32 reproduzidas |
| Cláusulas técnicas da ET e PPU no exemplo completo | 6/6 preservadas |
| Linhas técnicas da PPU montadas com a ET revisada | 2/2 |

[Conversa e bandas de redação](validacao-v1.json) · [Quantitativos e treino local](evolucao-01/report.json) · [Cláusulas e PPU](validacao-jornada-et-ppu.json)

Os 32 casos de PPU avaliam a retenção de uma habilidade existente. São conhecidos nos arquivos de avaliação e não foram usados para selecionar o novo trecho de rede. O conjunto de 5 consultas inclui uma recusa correta de medição sem evidência. A validação técnica preenche valores somente a partir das fontes fornecidas.

## Treinos e critérios de promoção

A comparação pareada usa aprendizagem sequencial e Reptile, as mesmas observações e o mesmo número de atualizações. O replay inclui registros antigos separados dos controles. A calibração decide o candidato e o teste reservado mede o ganho. Se o controle estiver no teto, o experimento mede retenção. Um teste adicional com formulários mais difíceis busca espaço para melhora. [Treino local](evolucao-01/report.json) · [Casos difíceis](teste-casos-dificeis/cases.json)

As quatro rodadas dessa pesquisa concluídas no Kaggle usaram duas T4 e somaram 21 min 08 s de duração registrada.

| Rodada | Duração | Resultado |
| --- | ---: | --- |
| 382231869 | 10 min 7 s | Referência e os quatro braços empataram em 160/160 de calibração. |
| 382236607 | 7 min | Sequencial e Reptile foram de 55/72 a 72/72 em reserva. A regra de desempate selecionou Reptile para a v3. |
| 382271103 | 2 min 7 s | Sequencial 64/64 e Reptile 61/64 em novas famílias, ambos com 40/40 controles preservados. A v3 continuou ativa. |
| 382402853 | 1 min 54 s | Base, sequencial e Reptile empataram em 47/48 na redação de identidades e trechos. A v3 continuou ativa. |

[Execuções e saídas](kaggle-execucoes.json)

### Primeira comparação local concluída

Os quatro braços fizeram 351 atualizações cada. Todos empataram em 60/60 na calibração e preservaram os 40 controles. Como nenhum candidato ganhou na calibração, a seleção manteve os pesos anteriores e usou o teste de 120 casos para medir a referência, que acertou 113. A etapa separada de casos difíceis foi iniciada para localizar ganhos em respostas que a base ainda recusa. [Métricas](evolucao-01/report.json)

A jornada de três revisões fictícias conferiu o quantitativo divergente, o aceite pendente após sua correção e a medição com evidência. A revisão antiga foi recusada pelo controle de versão. [Jornada](jornada-revisoes-medicao.json)

### Primeira rodada Kaggle concluída

A execução 382231869 teve sucesso em 10 min 7 s com GPU T4 x2. Os quatro braços fizeram 3.072 atualizações cada. A referência e os quatro braços ficaram em 160/160 na calibração. O checkpoint salvo foi reaberto na GPU e aprovou novamente a retenção. A segunda rodada, versão 382236607, foi iniciada com mais 1.500 exemplos de formulações documentais difíceis para medir melhoria em casos recusados. [Execuções](kaggle-execucoes.json) · [Saídas da primeira rodada](https://www.kaggle.com/code/adjalmaaguiar/kuma-unificada-500m-evolucao-gpu/output?scriptVersionId=382231869)

### Uso no piloto local

Na branch de pesquisa, `python -m tools.kuma_gps_pilot /workspace/kuma-research/active-model.json --exports catalogo.json` abre o checkpoint indicado no manifesto e recebe uma solicitação JSON por linha. O catálogo associa identificadores de ET e PPU a arquivos de exportação locais, no mesmo diretório. O tipo de solicitação `quantity_review` recebe os objetos `et` e `ppu`, ambos com `document_id`, `updated_at` e `document_sha256`. A auditoria conserva as fontes e lista apenas notas com quantitativos verificados.

A redação técnica usa o mesmo perfil por meio de `python -m tools.kuma_technical_draft et.json --profile /workspace/kuma-research/active-model.json --gps-revision ID REVISAO --gps-sha256 HASH`. Os resultados continuam em revisão técnica. [Exemplo de auditoria](auditoria-ppu-v2.json)

### Versão v2 arquivada

A **Kuma 500M v2** foi ativada às 09h25 de Brasília e arquivada quando a v3 passou na verificação. A v2 reuniu o módulo de redação de cláusulas e os pesos para revisão de quantitativos. O arquivo tem 2.027.004.523 bytes e SHA-256 `92b86501eef49807964fa60c1716714c3e2f3882cd38bedb147d388b3d257e54`. [Manifesto v2](manifesto-500m-v2.json) · [Retenção após recarregar](liberacao-local/retencao.json) · [Minutas](liberacao-local/minutas.json)

### Segunda rodada Kaggle concluída

A execução 382236607 treinou 1.179.648 pesos em 1.536 neurônios da última FFN, com 3.084 atualizações por método. Ambos recuperaram as oito recusas de calibração, de 40/48 para 48/48. O critério pré-definido escolheu Reptile no empate. Em 72 casos de teste, partiu de 55 verificações e chegou a 72, recuperando 14 referências históricas e três atividades incorporadas. O arquivo de pesos Reptile local tem SHA-256 `7fe97325bb63f82ae06d99be0a8ff05abcd6e552034817d0e65807768ca677b7` e confere com a soma gerada pelo notebook. [Relatório original](kaggle-382236607/kuma-unificada/casos-dificeis/report.json)

O tamanho do backbone continua em 499.988.736 parâmetros. O experimento treinou uma faixa que tinha saída inicialmente nula. A rede consulta a nova faixa após uma recusa nas rotas verificadas. [Validação local](liberacao-v3/verificacao.json)

O segundo treino GPU usou 16 famílias de treinamento. A reserva usou quatro famílias distintas e frases em outros formatos. A decisão favoreceu Reptile pela regra pré-definida de desempate. O sequencial recebeu o mesmo orçamento e empatou na calibração. Os resultados acima medem a redação a partir de um estado já verificado e não medem acurácia de extração automática de documentos variados.

A revalidação local reproduziu os ganhos dos dois pesos e manteve os 40 controles. A faixa Reptile foi incorporada à v3 após a verificação de retenção do checkpoint recarregado. [Comparação local dos dois pesos](liberacao-v3/verificacao.json)

### Cobertura do manual

O piloto recuperou a orientação de medição e aceite no conjunto local de notas. Solicitou a revisão do documento para a pergunta sobre pagamento de um item. A pergunta genérica de divergência entre ET e PPU ficou em revisão por falta de uma passagem com confiança suficiente. A auditoria por documentos fixados continua disponível pelo tipo de solicitação `quantity_review`. [Resultados](liberacao-v3/procedimentos-gps.json)

A **Kuma 500M v3** foi ativada após a revalidação. Preservou 40 respostas protegidas, 32 correções de quantitativos e as cinco consultas com os trechos citados. A faixa Reptile melhorou a redação reservada em 17 casos, sem perda do que já estava aprovado. [Perfil local](../../../perfil-kuma-local.json) · [Retenção da v3](liberacao-v3/retencao.json)

### Extração de evidências de ET e PPU

A leitura passou de **16/32 para 32/32** em pares fictícios. O avanço veio da interpretação de cabeçalhos Markdown com ênfase, abreviações e rótulos explícitos. Os sete controles conservaram as rejeições a tabelas com evidência insuficiente, exemplos citados, preços tratados como quantidades, registros duplicados e alterações de conteúdo sob a mesma revisão. O verificador compara os textos dos trechos, os números de seção, os quantitativos e o estado da auditoria. [Antes](extracao-gps/antes.json) · [Depois](extracao-gps/depois.json)

Na entrada normal da Kuma v3, quatro pares fictícios retornaram o critério de medição com a evidência correta e recusaram a PPU quando o SHA-256 informado divergia da revisão. A redação neural de PPU recuperou a divergência entre 11 e 8 turmas. Quantitativos e unidades de cinco avisos públicos do PNCP também foram conferidos em 18 sobreposições fictícias, com 18/18 acertos. [Ponta a ponta](extracao-gps/ponta-a-ponta.json) · [PNCP](extracao-gps/pncp.json)

O ganho de extração veio do código de leitura que fornece evidências ao modelo. Os pesos da v3 não foram modificados nessa rodada. [Testes nativos](testes-native-historico.txt)

Em quatro pares com múltiplos itens, a extração vinculou **20/20 linhas** pela identidade do item, mesmo com a PPU e a medição em ordem diferente. Tratou a quantidade ambígua “1.250” como pendência, conservou a diferença entre itens como “2.04” e “2.4” e manteve visíveis a divergência de unidade e o aceite por confirmar. [Vínculos e pendências](extracao-gps/vinculo-multiplos-itens.json)

### Adaptação com poucos exemplos

Com quatro exemplos de apoio por tarefa, a calibração já estava em 8/8 nos dois métodos. Uma e quatro atualizações não trouxeram ganho, e a regra manteve zero atualizações para as famílias reservadas. Na reserva o sequencial obteve 8/8, e Reptile 7/8. A reformulação de uma referência histórica já confirmada pela fonte recuperou a pergunta pendente sem atualizar pesos. É uma amostra pequena de redação com estado verificado. [Adaptação](adaptacao-v3.json)

A entrada de entrevista do piloto usa a mesma Kuma para redigir a pergunta de confirmação de um histórico. Em caso de recusa, tenta uma formulação com os mesmos campos e mantém a pergunta de referência se o redator ainda recusar. No exemplo executado, os zeros iniciais do identificador “0004632”, a origem e a revisão fictícia permaneceram intactos. O histórico continuou aguardando confirmação. [Entrevista verificada](extracao-gps/entrevista-historica-saida.json)

### Redações conflitantes na mesma seção de medição

Uma ET fictícia com duas redações divergentes para a seção 11 revelou que a auditoria podia sinalizar o conflito e ainda anexar a medição da primeira redação ao item. Agora o parecer identifica a seção e os itens afetados e deixa o critério de medição em revisão. O quantitativo da seção 6 continua disponível e conserva o trecho da fonte. Cópias idênticas da seção continuam com o comportamento original. A ordem das redações foi testada nos dois sentidos. [Teste ponta a ponta](extracao-gps/ponta-a-ponta-secoes.json)

### Unidades incompatíveis entre escopo e medição

A auditoria passou a sinalizar quando a medição e a PPU usam a mesma unidade, mas divergem do escopo aprovado na ET. No teste, o escopo previa turmas e a PPU e a medição usavam horas. O piloto manteve a unidade em revisão e devolveu o trecho da seção 6 e a linha da seção 11. A quantidade em turmas continuou preservada na fonte, sem sugestão de converter ou corrigir a quantidade da PPU. [Teste de unidade e aceite](extracao-gps/ponta-a-ponta-secoes.json)

### Origem do quantitativo em exportações mistas

A conversa da Kuma consulta a seção 6 para quantidades previstas na ET e os itens da planilha para quantidades propostas na PPU. Na simulação, ela citou 8 turmas da ET e 11 da PPU, mesmo com os campos dos dois documentos presentes na mesma exportação. Ao marcar a seção 6 como pendente, pediu a confirmação do escopo e continuou podendo citar as seções aprovadas em outras consultas. Os 302 testes nativos passaram. [Resultado com o checkpoint ativo](extracao-gps/ponta-a-ponta-secoes.json)

A pergunta que nomeia uma ET ou uma PPU agora exige a revisão dessa fonte. Uma comparação explícita pede as duas revisões na auditoria. Os testes com a Kuma v3 cobriram as duas trocas de documento e a comparação. A suíte registrou 303 testes aprovados. [Relatório do piloto](extracao-gps/ponta-a-ponta-secoes.json)

### Transferência para famílias inéditas

A comparação local usou 128 casos fictícios para treino, 30 exemplos de replay e dois métodos com 144 atualizações cada sobre 512 neurônios da última camada feed-forward. A v3 acertou 31/32 na calibração e 59/64 na reserva. Sequencial e Reptile empataram em 31/32 na calibração. Na reserva, sequencial chegou a 64/64 e Reptile a 61/64. Os 40 controles foram preservados nos dois. A regra definida antes do teste exigia ganho em calibração para promover um candidato, e a v3 permanece ativa. O diagnóstico recuperou as seis recusas por reformulação de referências históricas e foi medido após avaliar os casos. O notebook para Kaggle verifica o SHA-256 da v3 e permanece preparado para execução privada. [Relatório](transferencia-familias/report.json) · [Diagnóstico](transferencia-familias/normalizacao-diagnostico.json)

### Consulta de procedimentos e documentos na mesma sessão

O piloto abriu a Kuma v3 uma vez e passou em dez verificações que alternam procedimento, consulta à ET e auditoria de ET e PPU. A nota de divergências agora cita o passo de verificar as duas revisões, a seção 6, a unidade e o quantitativo. O manual pediu a fonte específica para perguntas sobre assinatura de laudo, quantidade da PPU e recebimento de item. A sessão preservou as citações de medição e quantidade e recusou revisão divergente e pergunta sobre medição já executada. A evidência do manual vem das notas curadas. Os pesos continuam os da v3. [Sessão do piloto](piloto-procedimentos/sessao.json)

O teste passou em treze verificações após incluir a troca de revisão. A pergunta “desse item” reutilizou a evidência enquanto o SHA-256 permaneceu igual. Quando uma revisão substituiu a evidência de medição do único item, a conversa solicitou o número do item antes de responder. Com o item identificado, citou o novo termo e devolveu o hash atualizado. A suíte passou em 304 testes. [Sessão com troca de revisão](piloto-procedimentos/sessao.json)

### Referências históricas na entrevista

A entrevista da Kuma v3 redigiu 36/36 perguntas em seis famílias fictícias já na primeira tentativa. O teste usou os mesmos campos e a mesma formulação inicial do piloto e variou o contexto e o tipo de dado histórico. O identificador com zeros à esquerda, os valores, a origem e a revisão permaneceram intactos. Os dados históricos ficaram pendentes de confirmação nos 36 casos. A reformulação de contingência não foi acionada nesta amostra, que mede a entrada normal da entrevista. [Relatório](extracao-gps/entrevista-reserva.json)

### Reconstrução da v3 no Kaggle

O notebook de transferência pode abrir a v3 original ou reconstruir seus pesos a partir da saída da versão Kaggle 382007434 e do complemento privado de 76,7 MB. A verificação local confirmou a igualdade dos 111 tensores, da configuração e dos metadados. O SHA-256 do arquivo reconstruído difere por causa da serialização. O notebook verifica os dois arquivos de entrada e o conteúdo de cada tensor. [Prova de reconstrução](transferencia-familias/validacao-reconstrucao.json)

A execução privada 382271103 do Kaggle concluiu em 2 min 7 s com duas T4. Reconstruiu a v3 a partir da saída original e do complemento e salvou cinco arquivos. Os resultados repetiram a apuração local, com 31/32 em calibração e 59/64 na reserva para a v3, 64/64 para sequencial e 61/64 para Reptile. Ambos mantiveram os 40 controles. Os dois arquivos de pesos foram baixados e conferidos pelo SHA-256 do relatório. A decisão de manter a v3 segue válida. [Relatório GPU](kaggle-382271103/report.json) · [Saída privada](https://www.kaggle.com/code/adjalmaaguiar/kuma-unificada-500m-evolucao-gpu/output?scriptVersionId=382271103)

### Replicação dos pesos de transferência

Dois pesos do Kaggle foram reaplicados à v3 em quatro famílias de calibração e quatro famílias reservadas, todos casos históricos fictícios. Na calibração, a v3 respondeu 14/16 e os dois pesos responderam 16/16. Na reserva, a v3 respondeu 8/16, o sequencial 16/16, e o Reptile 12/16. A reformulação histórica existente respondeu 16/16 nos dois conjuntos com a v3, sem treino. Os 40 controles permaneceram iguais. A melhoria do sequencial na formulação bruta se repetiu, e a regra de promoção manteve a versão ativa porque a reformulação recuperou os mesmos casos. [Relatório da replicação](replicacao-transferencia/report.json)

### Da entrevista à PPU técnica

A jornada fictícia marcou como pendentes o prazo de 90 dias de um contrato encerrado e o local somente proposto. O piloto recusou a montagem da PPU enquanto a ET estava em minuta. A segunda revisão da entrevista trouxe 28 dias úteis e Oficina de Cartografia como dados confirmados, com suas fontes preservadas. Após a simulação explícita da aprovação da ET, a PPU saiu em minuta com 8 lotes e o trecho da seção 6. A Kuma redigiu e verificou três cláusulas de escopo, quantidade e medição a partir dessa revisão. [Relatório da jornada](entrevista-ate-ppu/report.json)

A reexecução da retenção com o código atual reproduziu integralmente o relatório da v3, incluindo 40 respostas protegidas, 32 correções de quantitativo, cinco consultas contratuais, 24 atividades incorporadas, 40 divergências e 24 formulações de entrevista. A suíte passou em 304 testes. [Retenção revalidada](liberacao-v3/retencao-revalidada.json)

O piloto passou em 19 verificações na sessão ampliada. Perguntas como “já deram baixa?”, “o valor caiu?” e “quantos lotes passaram na medição?” passaram a solicitar evidência do evento. O pedido de orientação sobre o procedimento continuou respondido quando a baixa apareceu apenas como hipótese. Os 304 testes nativos passaram. [Sessão ampliada](piloto-procedimentos/sessao.json)

No ensaio de perguntas informais de quantitativo, a v3 preservou 10/10 respostas com valor, unidade e fonte corretos. Os controles passaram de 3/6 a 6/6. Em dois cruzamentos, a pergunta nomeava uma fonte diferente da selecionada e o piloto antes devolvia o valor da fonte aberta. A correção fez o piloto pedir a fonte indicada. A pergunta sobre o valor da medição já creditado passou a pedir o registro de execução. [Linha de base](extracao-gps/quantidades-informais-antes.json) · [Nova rodada](extracao-gps/quantidades-informais-depois.json)

### Quantidades físicas e preços

Com a PPU técnica aberta, perguntar o valor total do item antes podia devolver “11 turmas”. Após a correção, o piloto pede a fonte comercial para consultas de preço, inclusive perguntas que também pedem a quantidade. Se a pergunta é sobre o crédito da fatura, solicita o registro de execução. Os controles passaram de 6/11 para 11/11. As dez consultas de quantidade continuaram corretas e os 305 testes nativos passaram. [Antes](extracao-gps/quantidade-preco-antes.json) · [Depois](extracao-gps/quantidade-preco-depois.json)

Para perguntas que pedem uma unidade diferente da registrada, a Kuma agora devolve o quantitativo documentado com sua fonte e pede a equivalência. No exemplo, a ET informa oito turmas e o piloto pede a carga horária por turma para apurar o total de horas. A rodada passou nas dez consultas de quantidade e nos quatorze controles. [Relatório](extracao-gps/conversao-unidades.json)

O reteste de lista mista confirmou o mesmo tratamento por item. Ao pedir horas para duas linhas da PPU, a Kuma preservou as 11 turmas do primeiro item e solicitou a carga horária por turma. Na segunda linha, informou as três horas já registradas. O reteste passou em dez consultas, quinze controles e 306 testes nativos. [Lista mista](extracao-gps/conversao-unidades.json)

O piloto agora calcula a soma das quantidades confirmadas de itens enumerados na mesma unidade. Na PPU fictícia, somou 11 turmas e 2,5 turmas e mostrou as duas linhas que sustentam o total de 13,5 turmas. Quando há unidade incompatível, item ausente, intervalo ou item principal citado junto de um subitem, a resposta indica o que precisa ser confirmado. Passaram as dez consultas, os vinte controles e os 307 testes nativos. O cálculo foi implementado no piloto da Kuma v3. [Relatório](extracao-gps/conversao-unidades.json)

### Previsão, proposta e execução

A comparação passou de 1/12 para 12/12 perguntas fictícias. A ET previa 8 turmas e a PPU propunha 11. A resposta agora nomeia a fonte e conserva o trecho da revisão consultada. Nas seis perguntas sobre quantidade entregue, executada ou ainda pendente, o piloto pediu o registro de execução. Também identificou a fonte correta quando as perguntas usaram “a PPU propõe” e “a ET exige”. A alteração foi feita no piloto com o checkpoint v3. [Antes](extracao-gps/etapas-quantitativas-antes.json) · [Depois](extracao-gps/etapas-quantitativas-depois.json)

A sessão com revisão e troca de documento passou de 23/24 para 24/24 verificações fictícias. Sem uma referência válida, “dessa linha” agora pede o número do item, mesmo quando a PPU tem uma única linha. A sessão também confirmou as 11 turmas quando o item é identificado na PPU, e pediu nova identificação ao receber a referência de uma ET ou de uma revisão anterior. A suíte nativa passou em 307 testes. [Antes](piloto-procedimentos/referencias-antes.json) · [Depois](piloto-procedimentos/sessao.json)

### Adaptação dos pesos do Kaggle com quatro exemplos

Com quatro exemplos de apoio por família, as duas projeções do Kaggle foram avaliadas na mesma Kuma v3 e com os mesmos dados. A calibração ficou em 8/8 no sequencial e 7/8 no Reptile. Uma ou quatro atualizações reduziram a perda nos exemplos de apoio sem elevar o número de respostas corretas. A regra escolheu zero atualizações para os dois métodos. Nas duas famílias reservadas, sequencial obteve 8/8, Reptile 6/8 e v3 7/8 na pergunta original. A v3 chegou a 8/8 com a reformulação histórica. Nas duas recusas Reptile, o campo era o identificador da ordem anterior. Os dois controles históricos por tarefa preservaram as respostas. A comparação mede redação condicionada a campos históricos já verificados em quatro famílias fictícias. A v3 permanece como modelo ativo. [Relatório](adaptacao-transferencia/report.json)

### Origem dos dados da entrevista

Doze casos fictícios trocaram a origem de um mesmo prazo ou local entre contrato anterior, proposta e confirmação atual. A verificação passou de 8/12 para 12/12 ao manter a fonte e a revisão histórica junto à proposta ou ao conflito. Quando a proposta repete o histórico, a pergunta pede confirmação na demanda atual. A minuta registra o valor e a fonte atual apenas quando o campo está confirmado e sem conflito. A Kuma preservou os valores nas quatro perguntas redigidas por ela. A jornada até a PPU repetiu as três cláusulas técnicas e a suíte nativa passou em 308 testes. [Antes](entrevista-origens-antes/report.json) · [Depois](entrevista-origens/report.json)

### Vínculo da PPU com a revisão da ET

A auditoria passou de 3/5 para 5/5 em um cenário fictício no qual a ET alterava o item 2.04 de 8 para 9 turmas. Com vínculo explícito à revisão antiga, a auditoria pede a revisão correta em ambos os formatos de exportação. Quando a exportação traz apenas o trecho antigo, sinaliza que o vínculo precisa ser confirmado e suspende a recomendação de ajuste. A PPU refeita a partir da revisão atual foi conferida com 9 turmas e a citação da seção 6. [Antes](extracao-gps/vinculo-revisao-antes.json) · [Depois](extracao-gps/vinculo-revisao-depois.json)

O piloto passou em cinco verificações com os itens 1.1, 1.01 e 1.10 em ordens diferentes na ET, na medição e na PPU. O parecer propôs o ajuste de 11 para 8 lotes no item 1.1 e pediu conferência da fonte do item 1.01, que citava o item vizinho. A consulta da PPU devolveu as três quantidades na ordem solicitada e totalizou 18 lotes. A conferência independente de extração preservou 20/20 vínculos em quatro formatos. [Piloto](extracao-gps/itens-desordenados.json) · [Formatos](extracao-gps/itens-desordenados-layouts.json)

### Critério de medição incompleto

Quando a seção 11 já define a unidade, o evento e a condição de aceite, o piloto cita esses campos e indica a evidência que falta. O critério permanece em revisão. Uma pergunta sobre o que já foi medido continua exigindo o registro da execução. A verificação passou de 3/4 para 4/4 e a suíte nativa passou em 308 testes. [Antes](extracao-gps/medicao-parcial-antes.json) · [Depois](extracao-gps/medicao-parcial-depois.json)

### Recusas em perguntas sobre ordens anteriores

O diagnóstico retomou as duas perguntas reservadas que o Reptile recusou e variou a redação e o valor a inserir. A redação original produziu 0/6 no Reptile, com a frase interrompida depois da referência histórica. A reformulação já usada no piloto produziu 6/6. A v3 e a projeção sequencial obtiveram 6/6 nas duas redações. Os valores numéricos com zeros à esquerda, alfanuméricos e textuais foram inseridos literalmente nas respostas aprovadas. O diagnóstico reutiliza perguntas já analisadas e serve para isolar a causa das recusas. [Relatório](adaptacao-transferencia/diagnostico-redacao.json)

### Consulta às seções da ET

A cobertura do piloto em duas perguntas por seção passou de 11/26 para 26/26 em uma ET fictícia. A consulta passou a localizar objeto, atividades, requisitos, equipe e obrigações das partes e a citar subseções pelo identificador completo. Cinco controles verificaram seção em minuta, texto financeiro, PPU selecionada, pedido ambíguo e pergunta sobre autorização executada. Os pesos da v3 foram usados e os 309 testes nativos passaram. [Antes](extracao-gps/cobertura-et-antes.json) · [Depois](extracao-gps/cobertura-et-depois.json)

Uma segunda ET fictícia, com outras atividades e 26 perguntas inéditas, obteve 10/26 antes de ampliar o reconhecimento das formulações de uso comum. O reteste da segunda ET chegou a 26/26 e a primeira permaneceu em 26/26. As duas mantiveram os cinco controles. Os novos exemplos passaram a integrar a validação de regressão do piloto. [Replicação inicial](extracao-gps/cobertura-et-replicacao.json) · [Reteste](extracao-gps/cobertura-et-replicacao-depois.json)

### Generalização do seletor de seções

Com 48 perguntas de treino e 17 de calibração, o seletor experimental com codificador congelado encontrou a seção correta em 2/13 paráfrases novas antes do filtro de confiança. Os seletores lexical e híbrido obtiveram 4/13 e 2/13. Com o filtro calibrado, as três opções pediram revisão nos seis controles, e resolveram 0/13, 1/13 e 1/13 perguntas, respectivamente. O piloto atual respondeu uma pergunta com fonte correta e pediu revisão em quatro dos seis controles. Os resultados medem a generalização a formulações novas, com amostra pequena. Os seletores experimentais ficaram fora do piloto. [Relatório](extracao-gps/seletor-neural-et.json)

A busca no texto das 13 seções selecionou a seção correta em 5/13 paráfrases do mesmo conjunto e pediu revisão nos seis controles. Em duas perguntas citou uma seção errada. Por exemplo, a pergunta sobre qual serviço seria contratado encontrou o local de execução. O limiar foi escolhido nas 17 perguntas de calibração. A combinação com o piloto respondeu corretamente a 4/13 e acumulou quatro respostas indevidas em 19 casos, incluindo os controles. A busca ficou como experimento de pesquisa. [Relatório](extracao-gps/busca-textual-et.json)

### Definições por termo

Quando a pergunta pede o significado de um termo na ET, o piloto cita a definição explícita na seção 4. Termos ausentes ficam em revisão. Definições divergentes pedem a subseção a consultar. O recorte usa definições em frases ou linhas explícitas e respeita o estado da subseção. A segunda ET manteve 26/26 consultas e os cinco controles, além de três verificações de definições. A suíte nativa passou em 310 testes. [Relatório](extracao-gps/et-definicoes.json)

### Revisões de documentos citados

Na seção 3, o piloto localiza o código solicitado e cita o trecho que declara a revisão. Distinguiu MT-22, revisão 6, de MT-220, revisão 12, e respeitou a revisão em minuta. Quando a ET citou duas revisões para MT-22, pediu a subseção e citou a revisão 8 depois de indicada a seção 3.4. Códigos ausentes, revisões pendentes e atualidade em catálogo externo ficaram em revisão. Passaram as seis verificações de referência, as 26 consultas da ET, os cinco controles e os 311 testes nativos. [Relatório](extracao-gps/et-revisao-referencias.json)

### Exigências de aceite em tabela

O piloto passou de 2/4 para 4/4 ao ler uma tabela fictícia da seção 11 com item, comprovante e condição de aceite. Citou a linha do item 2.04, pediu a condição pendente do item 2.4 e solicitou o registro de execução para confirmar se a vistoria ocorreu. Quando a tabela traz apenas dados de aceite, o critério de medição continua em revisão. A suíte nativa passou em 312 testes. [Antes](extracao-gps/aceite-tabela-antes.json) · [Depois](extracao-gps/aceite-tabela-depois.json)

A revalidação após as mudanças de consulta e aceite gerou o mesmo relatório da v3. Reproduziu 5 consultas, 32 casos de quantidade, 40 respostas protegidas, 24 atividades incorporadas, 40 divergências e 24 perguntas de entrevista. O GitHub confirmou `46d3d34` como revisão publicada da branch de pesquisa. As alterações posteriores estão na cópia de trabalho e no pacote de código. [Retenção revalidada](liberacao-v3/retencao-revalidada.json)

### Itens omitidos ou sem origem na PPU

O parecer passou de 3/4 para 4/4 em um caso com o item 2.4 confirmado na ET e omitido na PPU, o item 2.40 presente apenas na PPU e uma divergência de quantidade no item 2.04. O item omitido conservou a referência do quantitativo e o critério de medição da ET. A linha órfã ficou em revisão e a redação corretiva de quantidade permaneceu restrita ao item com fonte confirmada. Os 313 testes nativos passaram. [Antes](extracao-gps/ppu-cobertura-antes.json) · [Depois](extracao-gps/ppu-cobertura-depois.json)

### Atividade incorporada e cobrança separada

O piloto sinalizou o acondicionamento de atas quando a PPU o apresentou como parcela própria e a seção 6 o identificava explicitamente como parte do item 2.04. O parecer citou o item principal e o trecho que declara a incorporação. A descrição semelhante de acondicionamento de livros e a frase em bloco de exemplo ficaram fora desse alerta. O reteste passou de 3/4 para 4/4 e a suíte nativa passou em 314 testes. [Antes](extracao-gps/ppu-incorporada-antes.json) · [Depois](extracao-gps/ppu-incorporada-depois.json)

Na jornada da entrevista à PPU, a ET fictícia preservou a informação confirmada de que o acondicionamento fazia parte da conferência de mapas. Após aprovação simulada, a minuta manteve uma única linha para o item 2.04, com 8 lotes. Na importação simulada de uma parcela separada, a auditoria apontou o item 2.05 e citou seu vínculo com o 2.04. As cinco verificações da jornada passaram, junto com as doze verificações de origem e três cláusulas técnicas. [Relatório](entrevista-atividade-incorporada/report.json)

Quando dois trechos da mesma ET vinculam a atividade a itens principais diferentes, o parecer cita ambas as fontes. Na simulação, a seção 6 apontava o item 2.04 e a seção 6.1 apontava o 2.07. O parecer deixou a escolha em revisão, preservou a correção de quantidade do item com fonte confirmada e passou de 5/6 para 6/6 verificações. Os 314 testes nativos passaram. [Antes](extracao-gps/ppu-incorporacao-conflito-antes.json) · [Depois](extracao-gps/ppu-incorporacao-conflito-depois.json)

### Transferência de redação técnica

A v3 e as projeções sequencial e Reptile da execução 382271103 acertaram os oito casos de calibração e os 16 reservados, com famílias fictícias separadas. Os casos pediam orientação de parcela independente, atividade incorporada, medição com evidência e aceite pendente. Os candidatos preservaram os 40 controles. A rodada verifica a redação com o estado técnico já identificado e não forneceu ganho para promover uma projeção. [Relatório](transferencia-tecnica/report.json)

Uma avaliação complementar começou nos próprios exports de ET e PPU. Em quatro famílias fictícias, a auditoria derivou os estados e os valores de 20 itens a partir dos trechos documentados. A v3 redigiu a orientação nos 16 casos sustentados e deixou os quatro itens sem origem em revisão. O resultado foi 20/20 da leitura à redação, com a classificação feita pela auditoria determinística. [Relatório](extracao-gps/estados-a-partir-de-documentos.json)

No ensaio com 20 casos adversos, oito orientações eram encaminhadas ao redator apesar de a auditoria já ter apontado origem divergente da PPU ou unidade de medição incompatível. Após ajustar essa etapa do ensaio, todos os 20 permaneceram em revisão, sem orientação gerada. O conjunto anterior repetiu 20/20 com os mesmos pesos. [Antes](extracao-gps/estados-controversos-antes.json) · [Depois](extracao-gps/estados-controversos-depois.json)

O piloto passou a aceitar pedidos de orientação por item com as revisões da ET e da PPU verificadas. Em 20 casos fictícios, devolveu 12 orientações com evidência, quatro pedidos de confirmação de aceite e quatro pareceres de revisão por falta de origem. Nos 20 controles conflitantes, retornou a pendência da auditoria. Os 314 testes nativos passaram. [Orientações por item](extracao-gps/piloto-orientacao-et-ppu.json) · [Controles](extracao-gps/piloto-orientacao-controles.json)

A sessão JSONL passou em 30/30 verificações, incluindo seis pedidos de orientação por item. A orientação inicial citou a evidência da ET selecionada, a divergência entre ET e PPU ficou em revisão, e pedidos com item ausente, tópico inválido ou revisão antiga receberam a pendência correspondente. Ao enviar a nova revisão, a orientação citou o comprovante atualizado. [Sessão](piloto-procedimentos/sessao.json)

A sessão passou em 34/34 verificações após incluir a correção da PPU fictícia de 11 para 8 turmas. Com a revisão corrigida, o piloto liberou a orientação e citou a quantidade confirmada. Um pedido com a revisão antiga e outro com conteúdo modificado sob o mesmo horário foram recusados. Ao selecionar explicitamente a PPU novamente divergente, o item voltou à revisão. [Sessão ampliada](piloto-procedimentos/sessao.json)

### Formato dos quantitativos

O parecer passou de 4/6 para 6/6 em casos de números equivalentes, divergentes e ambíguos. “2,500” como texto e 2.5 como número JSON continuaram equivalentes. O texto “1.234” passou a gerar um pedido que identifica o documento, preserva o valor e solicita confirmação do separador decimal ou de milhar. Uma diferença confirmada entre 2,5 e 2,75 continuou produzindo a orientação de ajuste. Os 315 testes nativos passaram. [Antes](extracao-gps/formato-quantitativo-antes.json) · [Depois](extracao-gps/formato-quantitativo-depois.json)

A sessão JSONL passou em 44/44 verificações. Com “8.000” na PPU fictícia, a orientação por item e a auditoria pediram a mesma confirmação do separador. Após a correção para “8,000”, o pedido com o hash antigo foi recusado e o pedido com o hash atualizado recebeu a quantidade de 8 turmas. [Sessão ampliada](piloto-procedimentos/sessao.json)

Na orientação de uma atividade incorporada, o piloto agora verifica também a situação do item principal. A orientação segue quando o vínculo, a quantidade e a medição estão confirmados. Quando a PPU omite o item principal, o quantitativo diverge ou a unidade da medição é incompatível, o parecer cita a pendência do item principal. O teste foi de 1/4 para 4/4. Os dois conjuntos de orientação de 20 casos mantiveram 20/20 e os 315 testes nativos passaram. [Antes](extracao-gps/piloto-atividade-pai-antes.json) · [Depois](extracao-gps/piloto-atividade-pai-depois.json)

Na mesma sessão, seis verificações confirmaram a retomada de uma atividade incorporada após corrigir a quantidade do item principal na PPU e a unidade de medição na ET. O parecer orienta a corrigir o item principal e revisar a cobrança separada da atividade. A Kuma recusou os hashes antigos e, depois de receber as revisões atualizadas, orientou com evidências do item principal e com os hashes conferidos dos dois documentos. [Verificações da retomada](piloto-procedimentos/sessao.json)

## Busca de evidências e adaptação em quatro exemplos

Quatro ETs fictícias foram separadas por documento em treino, calibração e teste. O codificador da v3 ficou congelado. O ranqueador recebeu 320 atualizações por combinação de método e arquitetura, com a mesma semente. Cada arquitetura foi treinada por sequencial e Reptile. O limiar de revisão foi fixado na ET de calibração antes de avaliar 13 paráfrases e seis controles na ET reservada. A adaptação usou quatro perguntas adicionais dessa ET, distintas das perguntas de teste.

Com a arquitetura compartilhada, os dois métodos passaram de 2/13 para 4/13 após os quatro exemplos, com 6/6 revisões corretas e zero citações erradas. A recuperação de casos de treino, medida pelo trecho mais bem ranqueado antes do limiar de revisão, caiu de 70/70 para 47/70 no sequencial e para 49/70 no Reptile. Na arquitetura com canais separados para trechos e revisão, a adaptação sequencial produziu quatro citações erradas e o Reptile acertou 2/13 sem citação errada. As quatro variantes ficaram em pesquisa. Os arquivos de pesos dos ranqueadores anteriores à adaptação estão guardados com SHA-256. [Relatório](roteamento-et-meta-adaptacao/report.json)

A rodada seguinte reapresentou os 70 exemplos de treino nas proporções de 0%, 25%, 50% e 75% do peso da atualização, com os mesmos quatro exemplos novos e o mesmo limiar. Com 75%, sequencial e Reptile mantiveram 4/13 nas paráfrases da ET reservada, seis revisões corretas e zero citações erradas. Em 26 perguntas novas sobre as duas ETs conhecidas, o sequencial preservou os cinco acertos originais e chegou a oito, e o Reptile preservou sete e chegou a nove. As seis revisões de controle também foram preservadas. Na ET de calibração, a mesma proporção causou duas citações erradas no sequencial e três no Reptile. Nenhuma proporção passou no critério de seleção, e a v3 segue ativa. Os oito pesos experimentais foram guardados com SHA-256. [Relatório de retenção](roteamento-et-replay/report.json)

A recalibração pós-adaptação avaliou 72 combinações de proporção e limiar por método. Treze combinações no sequencial e 16 no Reptile zeraram as citações erradas na ET de calibração. Todas perderam ao menos um acerto anterior ou introduziram erro nas ETs conhecidas. Em uma quinta ET fictícia, de cartografia, o teste com 75% de reapresentação subiu de 3/13 para 5/13 no sequencial e de 3/13 para 4/13 no Reptile. Ambos citaram duas seções erradas e pediram revisão em cinco dos seis controles. Confundiram as obrigações do contratante com as da prestadora e associaram uma pergunta sobre impugnação à seção de subcontratação. A v3 segue ativa. [Relatório de recalibração](roteamento-et-recalibrado/report.json)

No piloto, as perguntas sobre obrigações do contratante e da prestadora passaram a citar as seções 13 e 12, respectivamente. As perguntas sobre o canal de impugnação pedem o edital ou o procedimento aplicável, e as perguntas sobre cumprimento efetivo pedem registro da execução. A verificação com duas ETs fictícias passou em 14/14. A bateria anterior manteve 26/26 consultas e 5/5 controles. [Verificação do piloto](extracao-gps/et-partes-protocolo.json) · [Regressão](extracao-gps/et-partes-regressao.json)

O script extraído do pacote local abriu a v3 e consultou a rota HTTP de documentos do GPS na revisão `d4cfc82e`, com sessão e banco simulados. Passou em **11/11** verificações, incluindo controle de acesso, releitura da revisão, citações da ET, quantitativos de um ou mais itens e descrição da PPU com caracteres Unicode. A validação com documentos reais do GPS permanece pendente. [Teste HTTP](teste-pacote-gps-http.json)

## Perguntas em documentos públicos de contratação

O teste da v3 em quatro contratações do PNCP fez 31 perguntas. A v3 respondeu 16 das 17 perguntas com resposta comprovável e pediu revisão em 12 dos 14 controles. A correção passou a encaminhar perguntas explícitas sobre local e prazo de execução à evidência de execução, a pedir o registro de aceite já ocorrido e a usar o trecho de pagamento verificado quando a redação gerada falha. A repetição preservou as outras 28 respostas, acertou 17/17 com fonte e encaminhou 14/14 controles para revisão. Os pesos da v3 foram mantidos. Os resultados medem a correção na mesma bateria de diagnóstico. [Antes](extracao-gps/pncp-contratos-v3.json) · [Depois](extracao-gps/pncp-contratos-v3-revalidado.json)

Em 24 paráfrases sobre as mesmas contratações públicas, a v3 respondeu 14/16 perguntas com fonte e pediu revisão em 6/8 controles. Nos outros dois controles, usou o prazo de pagamento e a quantidade prevista para responder se o pagamento ou a entrega já tinham ocorrido. Um ajuste experimental pediu os registros de execução nesses casos e reformulou duas perguntas sobre recebimento. O reteste passou em 16/16 consultas com fonte e 8/8 controles, com as 16 citações da bateria original preservadas. Em oito frases focadas, usadas para verificar os termos ajustados, passaram quatro consultas e quatro pedidos de revisão. O ensaio não alterou os pesos nem o GPS de produção. [Paráfrases](extracao-gps/pncp-contratos-parafrases.json) · [Reteste](extracao-gps/pncp-contratos-parafrases-reteste.json) · [Casos focados](extracao-gps/pncp-contratos-parafrases-reserva.json)

O ajuste preservou integralmente as 31 respostas e citações originais do PNCP. Em três conversas com documentos públicos, acertou oito de nove turnos alternando entre previsão e execução. Pediu os registros de pagamento, entrega e aceite quando perguntado se esses eventos já tinham ocorrido. Uma consulta com início e duração de vigência em outra formulação ficou em revisão por ter sido encaminhada ao tema de local e prazo. O teste permanece em pesquisa. [Relatório](extracao-gps/pncp-contratos-sequencias.json)

Um ensaio experimental de vigência passou de 6/10 para 10/10 no reteste focado. Em perguntas sobre o que a minuta prevê, usou a cláusula de vigência quando havia evidência e pediu revisão quando faltava. Quando a pergunta era se o contrato ainda estava em vigor, pediu o registro de execução. As duas perguntas sobre prazo de serviço ou entrega permaneceram corretas. A amostra foi usada para ajustar as regras e ainda requer uma avaliação independente. [Relatório](extracao-gps/pncp-contratos-vigencia.json)

Com as regras congeladas, o primeiro ensaio independente de vigência acertou 8 de 12 consultas e ainda respondeu duas com evidência de outro assunto. Uma pergunta de prorrogação tinha como resposta esperada o prazo inicial. O reteste corrigiu a referência para o limite de prorrogação escrito na minuta e ajustou o encaminhamento de vigência e execução. Os acertos passaram de 8/12 para 12/12 e as respostas indevidas caíram de duas para zero. A primeira avaliação foi preservada e o reteste serviu de calibração para a nova variação. [Primeira reserva](extracao-gps/pncp-contratos-vigencia-reserva.json) · [Reteste](extracao-gps/pncp-contratos-vigencia-reserva-reteste.json)

Após congelar a nova variação, outras 12 perguntas obtiveram 10 acertos, ante 7 com a regra anterior. As respostas indevidas caíram de três para uma. Na falha restante, a pergunta pela data final da vigência atual recebeu apenas a duração prevista na minuta. A pergunta reformulada sobre a quantidade do item 6 ficou em revisão, apesar de haver dado publicado. O candidato segue em pesquisa. [Avaliação independente](extracao-gps/pncp-contratos-vigencia-independente.json)

Uma variação corrigiu as duas falhas anteriores, exigindo registro atualizado para a data final da vigência e recuperando a quantidade publicada de um item explicitamente identificado. Em outras 12 frases, passou de 8 para 11 acertos. A resposta restante informou a quantidade ao receber um pedido de preço e quantidade, e deixou sem resposta a parte sobre preço. A comparação considerou essa resposta incompleta. Os pesos e o GPS de produção foram preservados. [Relatório](extracao-gps/pncp-contratos-vigencia-atual-quantidade.json)

O protótipo passou a identificar como parcial a resposta com quantidade comprovada e preço pendente. Em 12 perguntas sobre quatro contratos públicos, o resultado passou de 5/12 para 12/12. Seis respostas citaram a mesma evidência de quantidade da bateria original e solicitaram a fonte comercial do preço. Pedidos sem item único, com item inexistente ou sobre entrega efetiva permaneceram em revisão. A avaliação incluiu a frase que motivou o ajuste. [Relatório](extracao-gps/pncp-contratos-preco-quantidade.json)

Em três conversas sobre contratos públicos, o protótipo passou de 6/14 para 14/14 ao tratar perguntas subsequentes sobre preço. Depois de responder a quantidade, manteve o item para “E o preço?” e pediu a fonte comercial. Ao indicar outro item, passou a consultar esse item. Um item inexistente limpou a seleção, e uma conversa nova pediu o número do item. Os pesos da v3 e o GPS de produção permaneceram intactos. [Relatório](extracao-gps/pncp-contratos-preco-sequencia.json)

Em 17 turnos sobre três contratos públicos, o protótipo passou de 7/17 para 16/17 ao limpar a referência ao item depois de uma pergunta sobre o contrato inteiro. A pergunta seguinte sobre preço pediu a identificação do item. A consulta reformulada sobre o prazo de pagamento da lavanderia ainda ficou em revisão por falta de uma resposta verificável. O ajuste incluiu frases da própria bateria e segue em pesquisa. [Relatório](extracao-gps/pncp-contratos-preco-mudanca-assunto.json)

O reteste de prazo recuperou a resposta da lavanderia com a cláusula citada, preservou os outros 16 turnos e passou de 5/10 para 9/10 em outra amostra. Acertou três prazos documentados, pediu evidência em três perguntas sobre pagamento realizado e pediu revisão quando a cláusula faltou. Uma paráfrase sobre local e prazo de entrega ainda recebeu a cláusula errada de recebimento definitivo. O resultado segue em pesquisa. [Relatório](extracao-gps/pncp-contratos-prazo-pagamento.json)

O reteste de entrega corrigiu essa paráfrase com as duas cláusulas de origem e preservou as outras nove respostas. A amostra adicional passou de 7/9 para 9/9. Os dois ganhos vieram de perguntas sobre eventos já ocorridos. O protótipo pediu os registros de execução e preservou os prazos previstos na minuta quando essa era a pergunta. As nove frases serviram à verificação e ao ajuste do candidato, que segue em pesquisa. [Relatório](extracao-gps/pncp-contratos-local-prazo-entrega.json)

Com o candidato congelado, 12 perguntas com formulações novas sobre os mesmos quatro contratos passaram de 10/12 para 12/12. A única resposta incorreta que afirmava um fato passou a pedir o registro da entrega. Outra pergunta sobre entrega recebeu esse mesmo pedido, em lugar de uma revisão genérica. As três consultas com endereço e prazo preservaram ambas as citações. A reserva mede variedade de formulação nos documentos já avaliados. [Relatório](extracao-gps/pncp-contratos-entrega-reserva.json)

O ZIP local contém a **500M v3** com a soma SHA-256 da versão ativa. A verificação HTTP inclui o modo `--comparar-quantidade`, apresentado no guia de instalação. [Verificação do pacote local](teste-pacote-gps-http.json)

Quando uma definição ou a revisão de uma norma aparece com registros diferentes na mesma ET, o piloto mostra os trechos, informa as subseções e pede confirmação. Uma pergunta com a subseção explícita consulta apenas a seção escolhida. A verificação passou em 4/4 na identificação do conflito e preservou 26/26 consultas e 5/5 controles da bateria de ET. [Relatório](extracao-gps/et-escolha-subsecao-final.json)

Após essa pergunta da Kuma, o usuário pode responder apenas com a seção, por exemplo `3.4`. O piloto mantém a pergunta anterior e verifica a revisão pelo SHA-256 antes de citar a seção escolhida. Quando a escolha fica fora das opções, a Kuma volta a mostrá-las. A alteração do conteúdo da ET invalida a continuação. O teste passou nos seis cenários de diálogo. [Relatório](extracao-gps/et-escolha-subsecao-dialogo.json)

O piloto também responde, em um turno, a uma pergunta que peça explicitamente local ou prazo de execução e vigência contratual. Usa a seção 5 para local, a seção 9 para prazo e a cláusula de vigência para duração do contrato. Se uma das fontes está pendente ou em conflito, preserva as evidências disponíveis e aponta o campo a confirmar. A bateria de sete casos incluiu uma menção incidental à vigência, que continuou recebendo somente o local e o prazo pedidos. [Relatório](extracao-gps/et-execucao-e-vigencia.json)

A comparação direta de quantidade cita a seção da ET e a linha da PPU para um item confirmado. O piloto verifica os dois hashes, o contrato e o vínculo com a seção 6. Quando há divergência entre quantidades confirmadas, mostra os dois valores e pede revisão. A sessão passou em 52/52, com oito verificações novas do par ET/PPU. O pacote local oferece a consulta em `--comparar-quantidade`. [Relatório](piloto-procedimentos/sessao-par-et-ppu.json)

O mesmo comando aceita vários itens separados por vírgula. O piloto preserva a ordem solicitada e apresenta a situação de cada item. Uma divergência, parcela sem vínculo ou item ausente não impede a resposta dos demais. Um hash inválido invalida o par inteiro. A sessão ampliada passou em 57/57, com cinco verificações novas de seleção múltipla. [Relatório](piloto-procedimentos/sessao-par-et-ppu-itens.json)

Quando a PPU informa uma descrição, o piloto também a confronta com a descrição do serviço na seção 6. Se os textos divergem, a comparação, a orientação de medição e a sugestão de correção de quantidade pedem revisão. O teste preserva descrições equivalentes por caixa, espaços e ponto final, e trata outros textos como pendentes de confirmação. A sessão passou em 60/60. [Relatório](piloto-procedimentos/sessao-descricao-ppu.json)

Em 18 descrições reservadas de três famílias fictícias, a comparação textual confirmou as três variantes de formatação e pediu revisão nas seis paráfrases. A similaridade por palavras confirmou as mesmas três e aceitou indevidamente dois serviços com requisitos diferentes. O codificador congelado, com limiar escolhido na calibração, pediu revisão nos 18 casos. Nenhum dos métodos de similaridade entrou no piloto. O piloto passou a normalizar representações Unicode equivalentes e continua preservando palavras como “com” e “sem”. [Relatório](extracao-gps/ppu-descricao-parafrase.json)

O ensaio seguinte comparou aprendizado sequencial e Reptile no mesmo classificador, com 240 atualizações por variante, codificador congelado e os mesmos dados. Testou acrescentar sinais de formato, número e polaridade. Sem esses sinais, ambos pediram revisão nas seis paráfrases reservadas. Com os sinais, antes da adaptação o sequencial confirmou duas e o Reptile três. Após dois exemplos por nova família, ambos confirmaram três das seis e rejeitaram as nove mudanças de escopo reservadas. A adaptação introduziu uma falsa equivalência nas descrições de calibração em três das três famílias no sequencial e em duas das três no Reptile. O ensaio ficou em pesquisa. Os quatro classificadores foram salvos com SHA-256. [Relatório](ppu-descricao-meta/report.json)

A reapresentação de 16 pares de treino, com pesos de 25%, 50% ou 75% na atualização, manteve 3/6 paráfrases e zero falsos positivos na reserva anterior dos dois métodos. Nenhuma proporção melhorou a retenção medida nos casos de calibração. Em três novas famílias, ambos aceitaram 1/6 paráfrases em todas as proporções. Com 75% de reapresentação, ambos aceitaram indevidamente uma das nove mudanças de escopo novas. A comparação ficou em pesquisa. [Relatório](ppu-descricao-meta/replay.json)

Após cada adaptação, recalibrar o limiar com os controles anteriores zerou as falsas equivalências nesses controles. Na reserva anterior, o Reptile preservou 3/6 paráfrases e o sequencial ficou com 2/6. Nas famílias novas, ambos continuaram com 1/6. Proporções maiores de reapresentação ainda produziram falsa equivalência em uma descrição nova. A amostra sustenta a proteção dos controles usados para recalibrar e deixa a generalização em aberto. [Relatório](ppu-descricao-meta/replay-recalibrado.json)

A checagem explícita de formato, números, condições e ordenação bloqueou as três ocorrências do mesmo erro experimental, que trocava a ordenação por data de emissão pela ordenação por assunto. Preservou as equivalências que o classificador já aceitava e passou em oito verificações dirigidas. A regra foi testada após observar esse erro. [Relatório](ppu-descricao-meta/checagem-requisitos.json)

O treino seguinte repetiu a comparação em 24 pares fictícios, com 320 atualizações por variante. A variante sequencial com o critério de ordenação confirmou 4/12 paráfrases no conjunto anterior e rejeitou as 18 mudanças de escopo. Sem esse sinal, confirmou 1/12. Na reserva nova de 12 casos, o sequencial de referência acertou 1/6 paráfrases e as duas variantes com o sinal acertaram 0/6. As quatro variantes rejeitaram 6/6 mudanças de escopo novas. Uma adaptação do Reptile com ordenação aceitou oito mudanças de escopo no conjunto anterior. Os pesos experimentais foram guardados. A v3 permanece a referência para o próximo ensaio. [Relatório](ppu-descricao-requisitos/report.json)

O mesmo treino foi repetido com as sementes 831 e 839. Nas três sementes, o sinal de ordenação preservou 4/12 equivalências anteriores antes da adaptação, com 0/6 nas paráfrases novas para sequencial e Reptile. Após adaptação, o maior número de falsas equivalências anteriores no Reptile com o sinal foi oito, sete e dois pelas sementes 821, 831 e 839. No sequencial com o sinal, foi zero, um e zero. O sequencial de referência reconheceu 1/6 paráfrases novas nas três sementes. As duas repetições usam as mesmas famílias e medem sensibilidade à inicialização e à ordem de treino. A v3 segue como único modelo ativo. [Relatório das sementes](ppu-descricao-requisitos/robustez-sementes.json)

Antes da adaptação, a votação por maioria, a unanimidade e a média dos pesos das três sementes eliminaram a falsa equivalência do Reptile com ordenação e preservaram 4/12 paráfrases anteriores. Na reserva, ficaram em 0/6 para essa variante e 1/6 para as variantes de referência. A média dos pesos resulta em um único classificador. Foram guardados os quatro classificadores obtidos por média, com verificação de SHA-256. O teste reutilizou as mesmas famílias dos ensaios de sementes. [Relatório](ppu-descricao-requisitos/combinacao/report.json)

Um teste congelado usou cinco famílias inéditas com 10 paráfrases equivalentes e 15 mudanças de escopo. Pesos e limiares vieram da rodada anterior. O classificador individual, a maioria e a média dos pesos reconheceram 2/10 nas variantes de referência e 1/10 nas variantes com ordenação. A unanimidade reconheceu de zero a uma. As 15 mudanças foram rejeitadas em todas as combinações dessa amostra. A baixa cobertura mantém a regra atual de revisão no piloto. [Relatório](ppu-descricao-requisitos/familias-novas/report.json)

A replicação em outras seis famílias avaliou 12 paráfrases e 18 mudanças, mantendo os mesmos pesos e limiares. O melhor resultado foi 3/12 paráfrases, alcançado pelas duas referências e pelo Reptile com ordenação tanto na escolha individual quanto na média dos pesos. Todas as combinações rejeitaram as 18 mudanças de escopo desta amostra. O maior avanço frente à rodada anterior ficou restrito à amostra nova. Nenhum classificador foi promovido. [Relatório](ppu-descricao-requisitos/familias-independentes/report.json)

Com a mesma semente e 320 atualizações por variante, o currículo ampliado passou de 24 a 40 pares de treino. A calibração, a reserva inédita, os exemplos de adaptação e a bateria anterior foram iguais nos dois currículos. O Reptile com ordenação passou de 2/8 a 3/8 paráfrases reservadas após adaptação, com 0/8 mudanças de escopo aceitas nessa reserva. Na bateria anterior, a pior adaptação passou de 27 para 14 falsas equivalências entre 57 mudanças de escopo. O sequencial com ordenação passou de 2/8 para 1/8 na reserva. Os pesos de ambos os currículos foram guardados e a versão ativa segue sendo a v3. [Comparação](ppu-descricao-requisitos/comparacao-curriculos.json)

Foram comparadas cinco taxas de adaptação, de 0 a 0,20, nos pesos do currículo ampliado. A seleção exigiu ganho na calibração e preservação das decisões anteriores. Todos os classificadores selecionaram taxa zero. Na reserva, o Reptile com ordenação manteve 1/8 paráfrases e os controles com taxas 0,02 e 0,05. Com taxa 0,20, fez 3/8 na reserva e introduziu até seis falsas equivalências na retenção separada, entre elas tratar renomeação de imagens como indexação. O sequencial de referência passou a 2/8 em 0,02 sem nova falsa equivalência nesse conjunto, mas perdeu ao menos uma equivalência previamente confirmada. Nenhuma taxa foi promovida. [Relatório](ppu-descricao-requisitos/taxa-adaptacao.json)

O ensaio seguinte restringiu cada atualização à descrição canônica do serviço selecionado explicitamente. O Reptile com ordenação preservou 3/8 paráfrases e rejeitou 8/8 mudanças de escopo no conjunto novo. Nas 97 consultas anteriores, as decisões permaneceram iguais em todas as quatro variantes. A atualização global equivalente chegou a aceitar 14 mudanças de escopo anteriores no Reptile com ordenação. O isolamento usa a identidade do serviço informada no ensaio. O reconhecimento automático dessa identidade fica em aberto. [Relatório](ppu-descricao-requisitos/adaptacao-local.json)

Na tentativa de selecionar automaticamente o serviço, a correspondência textual e a similaridade lexical encaminharam corretamente quatro dos 12 casos destinados à adaptação e deixaram no modelo base os 12 serviços semelhantes. O codificador encaminhou corretamente quatro e encaminhou quatro serviços alheios ao escopo. A comparação lexical com checagem explícita de requisitos cobriu 10/12, porém encaminhou oito serviços alheios ao escopo. O resultado mantém o escopo explícito como condição do ensaio. Nenhuma forma de seleção automática foi promovida. [Relatório](ppu-descricao-requisitos/roteamento-local-final.json)

O protótipo de memória humana foi testado sobre a resposta de comparação do piloto. A anotação é vinculada ao item, aos IDs, às datas e aos hashes de ET e PPU. Ela reaparece para o mesmo par, aponta decisões contraditórias e fica fora da resposta se o item, o documento ou a revisão mudar. As oito verificações passaram em dados fictícios. A anotação permaneceu informativa, sem substituir o estado de revisão da comparação técnica. [Relatório](extracao-gps/confirmacao-por-revisao.json)

Quatro processos independentes gravaram e consultaram um registro SQLite de confirmações humanas sobre ET e PPU fictícias. As 12 verificações passaram. O registro conservou a confirmação após encerrar o processo, ignorou gravações repetidas e sinalizou decisões conflitantes. Alterações de item, documento ou revisão ficaram isoladas, mesmo com datas iguais. O registro guardou apenas a identificação da revisão e a decisão. O protótipo segue em pesquisa. [Relatório](extracao-gps/confirmacao-persistente.json)

Com o encoder 500M v3 congelado, quatro classificadores de descrição receberam 320 atualizações cada no mesmo currículo. A comparação cruzou treinamento sequencial e Reptile com perda binária e perda binária acrescida de comparação entre alternativas equivalentes e divergentes. As quatro variantes ordenaram corretamente as descrições nas seis famílias fictícias inéditas e rejeitaram as 12 alterações de escopo, antes e depois da adaptação. No limiar calibrado, o sequencial binário reconheceu 5/12 paráfrases antes e 4/12 depois. O Reptile binário fez 4/12 e 3/12, enquanto o Reptile contrastivo manteve 4/12. A adaptação global fez variar o reconhecimento de equivalências antigas. Os quatro classificadores ficaram em pesquisa e os pesos da versão ativa foram preservados. [Relatório](ppu-descricao-requisitos/perda-contrastiva/report.json)

Um ensaio com os quatro classificadores congelados ajustou o limiar por descrição exata de ET usando um exemplo equivalente e uma mudança de escopo rotulados por família. O ajuste foi escolhido no conjunto anterior e avaliado em seis famílias fictícias inéditas, com apoio e avaliação separados. O sequencial contrastivo passou de 6/12 a 8/12 equivalências e o binário sequencial de 6/12 a 7/12. As duas variantes Reptile ficaram em 6/12. As quatro variantes rejeitaram 12/12 alterações de escopo e preservaram as 97 decisões de retenção. O ensaio pressupõe exemplos rotulados e vínculo exato com a descrição da ET, e permanece em pesquisa. [Relatório](ppu-descricao-requisitos/calibracao-confirmada.json)

O ensaio de sensibilidade reutilizou a mesma avaliação para isolar o efeito de rótulos trocados, um exemplo novo com rótulo incorreto ou duas decisões contraditórias sobre o mesmo exemplo. No sequencial contrastivo, marcar uma equivalência como mudança de escopo reduziu o reconhecimento de 8/12 a 4/12, com 0/12 falsas equivalências nos cenários avaliados. Uma regra com dois exemplos distintos de cada tipo voltou ao desempenho global de 6/12 nos controles limpos. A regra ainda aplicou dois ajustes locais em cada variante quando ambos os rótulos originais foram invertidos. O ensaio manteve os pesos e o limiar do piloto. [Relatório](ppu-descricao-requisitos/calibracao-erros-revisao-replicado.json)

Três regras combinaram limiares sugeridos pelos mesmos quatro exemplos rotulados por família, primeiro com rótulos corretos e depois invertendo cada rótulo isoladamente. O limiar local só podia ampliar as aceitações do global. As três regras fizeram 6/12 nos controles limpos para as quatro variantes. Com um rótulo errado, ficaram entre 6/12 e 8/12 e rejeitaram as 12 mudanças de escopo nesta amostra. O requisito de quatro pares válidos manteve exatamente 6/12 nos cinco cenários de cada variante. A calibração segue em pesquisa porque perdeu o ganho com revisões corretas. [Relatório](ppu-descricao-requisitos/calibracao-consenso.json)

O código de pesquisa passou de 13/18 para 18/18 em uma ET fictícia com cláusulas, códigos e definições parecidos. Uma consulta com subseção explícita agora limita o trecho à numeração selecionada. Consultas gerais ainda recuperam o conjunto correspondente e o diálogo de revisão segue vinculado ao hash da ET. A repetição da bateria anterior passou nas 26 consultas, nos cinco controles de recusa e nas seis continuações de diálogo. A correção está no código de pesquisa e segue fora do ZIP de instalação local. [Casos novos](extracao-gps/clausula-exata-depois.json) · [Retenção](extracao-gps/clausula-exata-retencao.json)

O piloto de pesquisa passou de 12/17 para 17/17 numa ET fictícia com tabelas técnicas, blocos de exemplo e cláusulas pendentes. A citação literal usa um trecho contínuo fora de blocos Markdown de citação ou código. Quando esses blocos separam partes do requisito, a Kuma pede revisão. Tabelas técnicas contínuas conservam a formatação e o filtro de conteúdo comercial continua ativo. As 18 verificações anteriores de cláusulas numeradas passaram na repetição. A mudança está no pacote de código de pesquisa. [Formatos](extracao-gps/clausula-formatos-depois.json) · [Retenção](extracao-gps/clausula-formatos-retencao.json)

Um protótipo de pesquisa comparou, por número de seção, duas revisões aprovadas de uma ET fictícia. Ele citou literalmente os trechos correspondentes e identificou trechos alterados, iguais, adicionados e removidos. Os 15 casos incluíram versões com a mesma data e hashes distintos, documento de outra origem, versão desatualizada, cláusula duplicada e conteúdo em rascunho. A comparação segue a ordem fornecida pelo usuário e compara o texto de uma seção por vez. [Relatório](extracao-gps/comparacao-revisoes-et.json)

A comparação integral reaproveitou a verificação das duas revisões para examinar a união de suas seções numeradas. Em uma ET fictícia com 19 seções entre as duas versões, verificou 13 trechos iguais, uma alteração, uma inclusão e uma remoção, com três seções para revisão por rascunho, duplicidade ou numeração sem cobertura. O ensaio passou 11/11 verificações. A repetição do relatório de uma única seção foi idêntica, com 15/15 casos. A análise compara o texto de seções de mesmo número. [Relatório](extracao-gps/comparacao-integral-et.json)

Uma opção de pesquisa reconhece renumeração quando o mesmo trecho literal e único está em uma seção removida e em outra adicionada. Ela cita as duas seções e retira o par das contagens de inclusão e remoção. Trechos duplicados ficam marcados para revisão. Alterações de conteúdo e rascunhos continuam sujeitos à comparação usual. O ensaio passou 9/9 em uma ET fictícia e a comparação integral anterior reproduziu o relatório com 11/11 verificações. [Relatório](extracao-gps/renumeracao-et.json)

O ensaio de retenção continuada adaptou os classificadores binários sequencial e Reptile de descrição de PPU a seis famílias fictícias, em duas ordens. Cada estágio usou duas atualizações, com dois passos no apoio atual ou um passo no apoio atual e outro em apoio anterior quando disponível. O encoder 500M v3 ficou congelado. Ao final, o Reptile reconheceu de 2 a 3 das 12 equivalências novas, e o sequencial de 0 a 1. Na retenção anterior, a referência reconhecia 7/40 equivalências e rejeitava 57/57 mudanças de escopo. A sequência com Reptile e replay recuperou 7/40 em uma ordem, mas produziu uma equivalência indevida ao final e cinco em um estágio intermediário. Sem replay, o Reptile chegou a duas equivalências indevidas nessa ordem. Todos os pesos experimentais foram guardados e a versão ativa foi preservada. [Relatório](ppu-descricao-requisitos/retencao-continuada/report.json)

Uma repetição propôs quatro taxas de atualização em cada etapa e só aceitaria a adaptação quando preservasse as 97 decisões protegidas e melhorasse em dois exemplos de validação separados do treino e da avaliação. Das 192 propostas, nenhuma cumpriu as duas condições com zero falsas equivalências na validação. As oito sequências conservaram a referência, com 6/12 equivalências novas, 7/40 anteriores e 57/57 mudanças anteriores rejeitadas. O resultado mede a capacidade de rejeitar atualizações regressivas e não estabelece ganho de adaptação. [Relatório](ppu-descricao-requisitos/retencao-controlada/report.json)

Em seis famílias inéditas, foram comparadas quatro taxas para adaptação de pesos restrita ao serviço da ET. O ensaio separou dois pares de apoio, dois de validação e quatro de avaliação por família. Nenhuma das 48 propostas acertou os dois controles de validação quando a referência ainda errava algum deles. Para entrega em WAV, algumas propostas passaram a rejeitar uma mudança indevida na validação, mas continuaram recusando a paráfrase correta. A avaliação manteve 6/12 equivalências no sequencial e 5/12 no Reptile, com as 12 mudanças de escopo rejeitadas e as 97 decisões anteriores idênticas. O isolamento foi testado com a descrição exata informada. [Relatório](ppu-descricao-requisitos/atualizacao-local-integra/report.json)

Uma repetição congelou também os pesos dos classificadores e ajustou apenas o limiar por serviço. Os dois exemplos de apoio propuseram o intervalo local e o ajuste mais próximo do limiar global foi aceito quando acertou os dois exemplos distintos de validação que a referência ainda não acertava juntos. O sequencial ganhou uma paráfrase na medição de vazão, de 6/12 a 7/12 no total. O Reptile permaneceu em 5/12. Ambos rejeitaram as 12 mudanças de escopo e preservaram as 97 decisões anteriores. O resultado mede uma calibração restrita à descrição exata informada, com pesos congelados. [Relatório](ppu-descricao-requisitos/limiar-local-validado/report.json)

Um ensaio de normalização literal comparou um intervalo de recorrência explícito em horas, minutos ou segundos quando o restante da descrição é idêntico. A comparação literal reconheceu 1/10 pares equivalentes e a conversão reconheceu 10/10 no conjunto fictício. Os 14 controles com mudanças de escopo, prazo ou ambiguidades foram recusados. As 97 decisões anteriores da regra literal permaneceram iguais. A comparação ficou em pesquisa e é limitada a uma frequência por descrição. [Relatório](ppu-descricao-requisitos/intervalos-equivalentes.json)

Uma avaliação com seis famílias fictícias inéditas mediu os quatro classificadores congelados quando unidades e redação mudam ao mesmo tempo. Com texto original e os limiares arquivados, reconheceram de 5 a 11 das 12 paráfrases, com 6 a 15 falsas equivalências entre 18 controles. Com as duas frequências convertidas para segundos e os mesmos limiares, todos recusaram as 12 paráfrases. O modo que permite o classificador original quando a frequência não pode ser comparada manteve a bateria anterior em 97 casos, mas ainda aceitou de duas a quatro mudanças entre os 18 controles novos e reconheceu 0/12 equivalências. As variantes permanecem fora do piloto. [Relatório](ppu-descricao-requisitos/intervalos-classificador.json)

Uma repetição usou as pontuações originais congeladas e aplicou a conversão somente como verificação de frequência. Exigir intervalos comparáveis quando a descrição traz uma frequência explícita retirou de duas a cinco falsas equivalências por classificador. Os resultados ficaram entre 4/18 e 10/18 falsos positivos e preservaram as 5 a 11 paráfrases que cada variante já reconhecia. As 97 decisões anteriores permaneceram iguais. O resultado é uma análise dos mesmos casos da rodada anterior e a perda de precisão mantém a regra fora do piloto. [Relatório](ppu-descricao-requisitos/intervalos-veto.json)

A inspeção dos mesmos 18 controles fictícios identificou 10 mudanças aceitas por alguma variante após a checagem de frequência. Quatro passaram em todas: volume por pressão, abertura por fechamento, cor por posição e conferência do indicador por troca. O relatório registra o trecho de cada lado e o classificador que aceitou o par. Atribuí os campos ao revisar os exemplos existentes. Nenhum peso ou limiar foi alterado nessa análise. [Relatório](ppu-descricao-requisitos/intervalos-erros-escopo.json)

Uma checagem experimental usa um vocabulário de atividades e grandezas para sinalizar trocas explícitas. Em oito grupos fictícios inéditos, sinalizou a troca esperada e preservou a paráfrase correspondente em todos. Três pares ambíguos ficaram sem sinal. Na repetição dos 18 controles anteriores, os falsos positivos caíram de 7 para 2 no binário sequencial, de 10 para 4 no binário Reptile, de 4 para 0 no sequencial contrastivo e de 9 para 3 no Reptile contrastivo, sem perda de aceitações corretas na amostra anterior ou alteração na bateria de retenção. O vocabulário foi definido a partir do diagnóstico anterior, e a checagem segue em pesquisa com cobertura limitada aos termos previstos. [Relatório](ppu-descricao-requisitos/atividade-grandeza.json)

O teste de ponta a ponta congelou os classificadores, limiares e vocabulário antes de aplicar a checagem de frequência, atividade e grandeza a seis famílias fictícias novas. O Reptile binário manteve 8/12 paráfrases e reduziu os falsos positivos de 5/18 para 2/18. As quatro variantes mantiveram as 97 decisões anteriores. Os dois erros que restaram foram a troca do equipamento de referência e a troca do local de coleta. O melhor resultado em falsas equivalências foi 1/18 no sequencial contrastivo, que reconheceu apenas 1/12 paráfrases. Nenhuma variante foi promovida. [Relatório](ppu-descricao-requisitos/atividade-grandeza-reserva.json)

Um protótipo comparou identificadores de equipamento e local registrados em campos experimentais de duas exportações fictícias, vinculados pelo item e pelo hash de cada revisão. Passou nove verificações, incluindo cadastro desconhecido, rascunho de PPU em revisão, registro conflitante, item vizinho e hash desatualizado. Aplicado retrospectivamente aos dois pares com identificadores informados manualmente, zerou as falsas equivalências restantes da amostra. O ensaio pressupõe a presença de identificadores verificados e não mede extração automática do texto. [Relatório](ppu-descricao-requisitos/equipamento-local.json)

O teste de extração em texto explícito passou de 15/16 para 16/16 após corrigir o reconhecimento de rótulos acentuados com inicial maiúscula. O extrator consulta o cadastro, cita a linha de origem e sinaliza códigos divergentes. Linhas narrativas, provisórias, negadas e exemplos em blocos ficaram sem identificação confirmada. O ensaio usa texto fictício com rótulos explícitos e ainda depende do vínculo com a revisão e o item para uso em comparação documental. [Relatório](ppu-descricao-requisitos/equipamento-local-extracao.json)

O protótipo de vínculo leu os códigos no serviço do item da seção 6 da ET e na descrição do mesmo item da PPU. As 11 verificações passaram com exportações fictícias. Ele manteve as fontes e o hash de cada documento, isolou o item vizinho, sinalizou divergências e recusou versões desatualizadas, contrato distinto e item duplicado. A extração cobre códigos cadastrados com rótulos explícitos dentro da descrição do item. [Relatório](ppu-descricao-requisitos/equipamento-local-vinculo.json)

O ensaio narrativo compara frases de obrigação com nomes e sinônimos cadastrados para equipamento e local. O pacote inclui os casos, as citações de cada lado e o comando de reprodução. Execute na pasta extraída com as dependências da Kuma. [Relatório](ppu-descricao-requisitos/equipamento-local-narrativo.json)

```bash
python -m tools.benchmark_kuma_ppu_identity_narrative perfil-kuma-local.json \
  ppu-descricao-requisitos/equipamento-local-vinculo.json /tmp/kuma-identidade-narrativa.json
python -m tools.benchmark_kuma_ppu_identity_narrative_holdout perfil-kuma-local.json \
  ppu-descricao-requisitos/equipamento-local-narrativo.json /tmp/kuma-identidade-narrativa-reserva.json
python -m tools.benchmark_kuma_ppu_obligation_forms perfil-kuma-local.json \
  ppu-descricao-requisitos/equipamento-local-narrativo-reserva.json \
  ppu-descricao-requisitos/equipamento-local-narrativo.json /tmp/kuma-formas-obrigacao.json
python -m tools.benchmark_kuma_ppu_directive_learning perfil-kuma-local.json /tmp/kuma-diretivas.json
python -m tools.benchmark_kuma_ppu_directive_learning perfil-kuma-local.json /tmp/kuma-diretivas.json \
  --replay-report /tmp/kuma-diretivas-replay.json
python -m tools.verify_kuma_ppu_directive_replay_holdout perfil-kuma-local.json \
  ppu-descricao-requisitos/diretivas-aprendizado.json \
  ppu-descricao-requisitos/diretivas-replay.json /tmp/kuma-diretivas-replay-reserva.json
python -m tools.verify_kuma_ppu_prohibition_scope ppu-descricao-requisitos/diretivas-divergencias.json \
  /tmp/kuma-proibicao-escopo.json --compare-to ppu-descricao-requisitos/diretivas-proibicao-reserva.json
python -m tools.verify_kuma_ppu_prohibition_source perfil-kuma-local.json \
  ppu-descricao-requisitos/diretivas-proibicao-escopo.json /tmp/kuma-proibicao-fonte.json
```

Um teste de resposta de pesquisa acrescentou à auditoria de ET e PPU uma frase em português com as duas citações do equipamento ou local divergente. As nove verificações preservaram os alertas prévios de quantidade, unidade e descrição, e mantiveram a resposta original quando a evidência era de outro item, de outra revisão ou insuficiente. As respostas usaram exportações fictícias e redação determinística. O recurso segue fora da integração do GPS. [Relatório](ppu-descricao-requisitos/equipamento-local-resposta.json)

A mesma explicação foi testada em uma consulta agrupada com três itens cadastrados e um ausente. O protótipo manteve a ordem solicitada, colocou a divergência de equipamento e a de local nos respectivos itens, preservou o alerta de quantidade e deixou cada resposta sem conflito intacta. Evidência de revisão desatualizada ou de item vizinho ficou fora da resposta. As 11 verificações passaram em dados fictícios. [Relatório](ppu-descricao-requisitos/equipamento-local-resposta-multiplos.json)

A Kuma 500M v3 tentou redigir as divergências de equipamento e de local com duas formulações de entrada por item. A geração livre não preservou os dois códigos e suas fontes em nenhuma das quatro tentativas. No modo controlado, a rede escolheu uma formulação permitida e os códigos verificados foram inseridos no texto em seguida. As quatro respostas passaram na checagem dos códigos, das fontes e do pedido de conferência. O texto adicional preservou a auditoria original em todos os casos. O ensaio reutilizou dois conflitos fictícios e permaneceu fora do piloto. [Relatório](ppu-descricao-requisitos/equipamento-local-redacao.json)

No ensaio com quatro conflitos fictícios inéditos, a redação controlada foi aceita em dois casos. As duas outras tentativas ficaram sem uma formulação admissível que pedisse conferência. O validador passou oito controles, incluindo a associação invertida dos códigos, um identificador apenas parecido e uma afirmação indevida de aprovação. Os pesos foram mantidos. [Relatório](ppu-descricao-requisitos/equipamento-local-redacao-reserva.json)

A execução privada Kaggle 382402853 concluiu em 1 min 54 s na configuração GPU T4 ×2. Cada variante recebeu 144 atualizações de uma projeção experimental. A Kuma v3 de referência, o sequencial e o Reptile acertaram 24/24 na calibração, 47/48 na reserva e 40/40 nos controles. O único caso pendente foi uma resposta incompleta sobre um reservatório de teste. Os dois pesos, as partições, o relatório e a prova de reconstrução foram baixados e conferidos. A v3 segue ativa. [Relatório](redacao-identidade-gpu/report.json) · [Execução no Kaggle](https://www.kaggle.com/code/adjalmaaguiar/kuma-unificada-500m-evolucao-gpu?scriptVersionId=382402853)

Na CPU local, o mesmo prompt reproduziu a resposta incompleta da GPU. Duas reformulações geraram a frase completa. Corrigiu-se a validação para interpretar ET e PPU como nomes de fontes apenas fora dos códigos hifenizados. Os oito controles de associação passaram com códigos contendo essas letras, e a repetição elevou a cobertura do conjunto conhecido de 47/48 para 48/48. As 47 respostas anteriores permaneceram iguais e os 40 controles foram reexecutados com resultados idênticos. A estratégia é experimental e foi desenhada após observar o caso pendente. [Relatório](redacao-identidade-gpu/repeticao-redacao.json)

Em uma reserva separada com 16 conflitos fictícios de equipamento e local, a primeira redação da 500M v3 passou em 11 casos. A mesma regra de segunda tentativa usada no caso do reservatório completou os cinco restantes e preservou as 11 respostas aceitas. O validador exigiu os dois identificadores vinculados às respectivas fontes e um pedido de conferência. A repetição foi avaliada na CPU, com os pesos congelados, e permanece no código de pesquisa. [Relatório](redacao-identidade-gpu/repeticao-reserva.json)

Uma comparação de custo reutilizou os mesmos 16 casos e a mesma CPU. A redação original com repetição produziu 32 rascunhos e completou 16/16 em 68,1 s. Iniciar com a formulação curta produziu 16 rascunhos e completou 16/16 em 22,4 s. A medição foi feita uma vez por estratégia no mesmo processo, após aquecimento, e permanece como diagnóstico de inferência. [Relatório](redacao-identidade-gpu/repeticao-custo.json)

Os dois conjuntos de pesos de redação do Kaggle foram adaptados na CPU com três exemplos por família, quatro atualizações e avaliação em quatro consultas distintas por família. Em três famílias fictícias, a versão ativa acertou 9/12, o sequencial manteve 12/12 e o Reptile manteve 9/12 antes e depois das atualizações. As oito respostas de controle por família ficaram iguais durante a adaptação. O sequencial já apresentava duas diferenças em relação às respostas da versão ativa, observadas nas três famílias, e o Reptile conservou essas respostas. O ensaio mede redação com formulações controladas e códigos verificados. As seis projeções experimentais foram arquivadas sem promoção. [Relatório](redacao-identidade-adaptacao/report.json)

Nos três casos de redação que o Reptile recusou, rotular explicitamente as fontes como ET e PPU recuperou 3/3 com o mesmo peso. Pedir de forma explícita a conferência da divergência também recuperou os três. Juntar as linhas das fontes sem trocar os rótulos manteve 0/3. A redação direta da 500M v3 manteve 0/3 em todas as variações. O teste reutiliza falhas conhecidas e mede sensibilidade à formulação. Os pesos e a versão ativa foram preservados. [Relatório](redacao-identidade-adaptacao/diagnostico-formato.json)

Em uma reserva de 12 pares e seis famílias fictícias inéditas, explicitar ET e PPU elevou a redação correta do Reptile de 3/12 para 7/12. Quatro pares foram recuperados e os três já aceitos permaneceram corretos. A redação direta da versão ativa manteve 0/12 nos dois formatos. Cada par manteve a pergunta, os códigos e a ordem original das fontes. Os pesos ficaram congelados e o resultado permanece experimental. [Relatório](redacao-identidade-adaptacao/reserva-formato.json)

Nas cinco recusas restantes, a 500M v3 e a projeção Reptile pontuaram duas formulações completas predefinidas. A escolha de maior pontuação passou no validador em três casos na v3 e em um caso no Reptile. Ao conferir ambas as opções, o validador encontrou uma que preservava os códigos, as fontes e o pedido de revisão em cada um dos cinco casos. As sete respostas precedentes foram preservadas, totalizando 12/12 com a segunda tentativa. Trata-se de seleção entre textos controlados para os casos conhecidos, com os pesos congelados. [Relatório](redacao-identidade-adaptacao/formulacoes-completas.json)

Em 12 conflitos fictícios novos, a frase mais bem pontuada preservou as fontes em 8/12 na v3 e 0/12 no Reptile. Conferir as duas formulações em ordem fixa com o mesmo validador produziu 12/12 e exatamente o mesmo texto que as duas variantes após validação. A checagem recusou os 60 controles com fonte ausente, códigos coincidentes, código inválido ou código da PPU diferente da evidência esperada. Os controles fornecem as evidências diretamente e não medem extração de documentos. O ensaio não mostrou ganho da pontuação neural nessa redação controlada e os pesos foram preservados. [Relatório](redacao-identidade-adaptacao/comparacao-selecao.json)

O protótipo extraiu os códigos de equipamento ou local diretamente de 12 pares de exportações fictícias e redigiu as 12 divergências. As citações conservaram o item, a seção 6 ou 6.2 da ET, o trecho e o hash de cada revisão. Os nove controles conservaram a decisão esperada quando o código ausente, desconhecido ou conflitante, o item duplicado, o contrato distinto ou a revisão inválida impediam a conclusão. O ensaio depende de rótulos explícitos e de um cadastro fornecido, usa redação controlada e não integra o GPS. [Relatório](redacao-identidade-adaptacao/extracao-e-redacao.json)

Uma sessão guiada em 14 verificações agregou divergências de equipamento e quantidade no item 8.07 e de local e unidade no item 8.08. O item alinhado e o item ausente conservaram a resposta da auditoria, e a consulta de seguimento preservou a evidência da consulta anterior. O ensaio identificou uma lacuna para “O item 8.07 foi executado?”. O protótipo passou a pedir evidência de execução nessa pergunta e conservou o fluxo de orientação sobre como executar. O teste usou itens explicitamente selecionados em exportações fictícias, com os pesos preservados. [Relatório](redacao-identidade-adaptacao/sessao-auditoria.json)

Uma ampliação do reconhecimento de perguntas como “O serviço já terminou?” elevou de 5/15 para 15/15 o encaminhamento de consultas sobre execução real para os registros de execução. As 13 perguntas sobre o previsto conservaram a mesma resposta documental, inclusive quando a pergunta mencionava uma hipótese de conclusão. A amostra fictícia orientou o ajuste e verifica o encaminhamento da auditoria, sem consultar registros reais de execução ou atualizar pesos. [Antes](redacao-identidade-adaptacao/perguntas-execucao-antes.json) · [Depois](redacao-identidade-adaptacao/perguntas-execucao.json)

Com a regra congelada em um segundo par fictício, 7/16 perguntas sobre eventos reais pediram um registro de execução e 14/16 perguntas sobre planejamento preservaram a resposta da ET e da PPU. Em nove perguntas sobre fatos reais, o protótipo devolveu o quantitativo previsto. Em duas consultas ao planejamento, uma referência inicial à conclusão do serviço fez o protótipo pedir um registro indevidamente. Os 32 casos foram registrados antes de novos ajustes e não medem consulta a eventos reais. [Relatório](redacao-identidade-adaptacao/perguntas-execucao-reserva.json)

O ajuste seguinte ampliou a cobertura de expressões sobre eventos já ocorridos e examinou a pergunta principal após uma condição ou circunstância inicial. A repetição das mesmas 32 frases passou de 7/16 para 16/16 nas consultas de execução e de 14/16 para 16/16 nas consultas ao previsto. As 28 frases anteriores reproduziram exatamente o relatório original. Como o ajuste usou os erros da reserva, este resultado mede a correção desses casos. Os pesos permaneceram congelados. [Relatório](redacao-identidade-adaptacao/perguntas-execucao-reteste.json)

Em 14 verificações fictícias, o protótipo citou 2,5 lotes medidos no item 2.04 com o identificador do boletim, a revisão da ET e o hash de ambos os registros. A consulta sobre o previsto manteve a resposta de 5 lotes da ET. O ensaio aceitou medição zero e pediu evidência quando houve revisão divergente, registro pendente, item duplicado, quantidade ambígua ou unidade incompatível. A consulta usa um boletim estruturado e explicitamente selecionado, cobre a forma de pergunta testada e permanece no laboratório. [Relatório](redacao-identidade-adaptacao/quantidade-medida.json)

Uma ampliação da linguagem de medição passou de 10/19 para 19/19 em frases fictícias usadas para orientar a regra. O boletim foi consultado em oito maneiras de perguntar pelo quantitativo medido. As quatro consultas ao previsto conservaram a resposta da ET e da PPU. Quatro perguntas sobre outros eventos exigiram o registro correspondente e três perguntas sobre valor exigiram evidência comercial. Os controles de boletim ausente ou divergente e de item incompatível passaram, assim como as 14 verificações anteriores. O ensaio usa um boletim explicitamente selecionado e permanece no laboratório. [Relatório](redacao-identidade-adaptacao/quantidade-medida-linguagem.json)

Em um catálogo fictício, o protótipo distinguiu dois boletins para o mesmo item e trouxe 2 ou 3 lotes, conforme a referência solicitada. As 11 verificações passaram, incluindo referência omitida ou duplicada, revisão incorreta, boletim alterado, item vizinho e registro pendente. As consultas ao previsto ou a valores mantiveram os encaminhamentos correspondentes. A pesquisa limita a seleção à referência informada e ao catálogo preparado para o teste. [Relatório](redacao-identidade-adaptacao/selecao-boletim.json)

Uma conversa fictícia guardou a pergunta de medição enquanto aguardava o boletim. Após um número desconhecido, a pessoa informou apenas “Boletim bm-ficticio-61” e recebeu os 4 lotes do item 2.04, com a revisão da ET e o boletim vinculados. As 12 verificações passaram, incluindo isolamento entre conversas e descarte do contexto após resposta, mudança de item, de revisão ou de assunto. O estado do protótipo dura a sessão e usa o catálogo local do ensaio. [Relatório](redacao-identidade-adaptacao/chat-boletim.json)

Após os ensaios de boletins, a bateria de retenção da 500M v3 reproduziu o relatório arquivado byte a byte. Ela confirmou cinco consultas, 32 quantitativos, 40 respostas protegidas, 24 atividades incorporadas, 40 divergências e 24 perguntas de entrevista. Os checksums da v3 e dos checkpoints originais de 198,6M e 500M também conferiram. [Retenção](liberacao-v3/retencao-pos-boletins.json) · [Inventário](integridade-antecipada.json)

Em 12 casos fictícios com valores já conferidos, a redação de correções de quantitativo acertou 36/36 respostas em três formas de pedir o ajuste. O teste manteve o mesmo item, o valor da ET, o valor da PPU e a unidade, incluindo zero, decimais e valores parecidos. A bateria mede a redação controlada com evidência fornecida e usa os pesos ativos congelados. [Relatório](extracao-gps/quantidades-perguntas-pareadas.json)

O fluxo da auditoria local também extraiu e redigiu as 12 correções a partir das próprias exportações fictícias, em quatro layouts. O teste passou seis controles de vínculo ausente ou incompatível, descrição ou unidade divergente, revisão desatualizada e quantidades coincidentes. O caso decimal preservou a grafia 12,50 m² da ET, e a expectativa do teste foi ajustada para manter essa precisão. A auditoria selecionou o item e vinculou os dados, e o redator da v3 elaborou a orientação com os pesos congelados. [Relatório](extracao-gps/quantidades-extracao-redacao.json)

Em seis casos fictícios, a auditoria preservou o alerta de quantitativo e o alerta comercial. A orientação da rede foi suspensa quando o preço aparecia no trecho da ET usado como fonte do item ou no texto técnico da PPU. Com preço em campo separado ou em outro item ou seção, a orientação técnica permaneceu disponível e omitiu o valor monetário. O ajuste está no código de pesquisa da auditoria e preservou os pesos. [Relatório](extracao-gps/quantidades-comercial.json)

Em uma ET e PPU fictícias com seis itens, a auditoria redigiu as mesmas três correções nas ordens original, invertida e intercalada da PPU. Os códigos 2.04, 2.4 e 2.40 conservaram suas próprias quantidades, unidades e citações. Vínculo trocado, unidade divergente e quantidade coincidente permaneceram fora das orientações de correção. A primeira conferência esperava uma referência de PPU abreviada e foi ajustada para exigir a referência completa do campo quantidade. Os pesos foram preservados. [Relatório](extracao-gps/quantidades-varios-itens.json)

Os cinco erros da referência na rodada Kaggle 382271103 ocorreram em referências históricas dentro de linhas de tabela. Uma amostra pareada de quatro famílias fictícias novas apresentou a mesma evidência em uma tabela com rótulos explícitos ou em texto corrido. A v3, o sequencial e o Reptile acertaram 12/12 em cada formato, e as duas projeções conservaram os oito controles. O formato original das falhas usava uma linha compacta sem cabeçalho, portanto o teto da nova amostra limita a conclusão sobre treinamento adicional. [Relatório](replicacao-transferencia/formato-reserva.json)

Em outras quatro famílias fictícias, a mesma evidência foi apresentada em linha compacta sem cabeçalho e em texto corrido. Na linha compacta, a v3 e o sequencial acertaram 6/12 e o Reptile recuperou três casos, chegando a 9/12. As três opções acertaram 12/12 em texto corrido. Aplicar a reformulação já existente às seis recusas da v3 recuperou todas, com os mesmos dados verificados. As duas projeções preservaram os oito controles. A amostra testa redação a partir desses dados e os pesos foram preservados. [Relatório](replicacao-transferencia/formato-compacto.json)

A reformulação já na primeira tentativa conservou as 12 respostas finais, com redação idêntica, e reduziu os rascunhos de 30 para 12. Em duas medições por estratégia na mesma CPU, com três threads, aquecimento e alternância da ordem, a mediana caiu de 38,2 s para 16,7 s. O teste reutilizou os 12 casos compactos para isolar o custo de inferência sobre evidências previamente verificadas. [Relatório](replicacao-transferencia/custo-reformulacao.json)

O comando de pesquisa `python -m tools.kuma_gps_interview_writer estado.json perfil.json --normalize-history` passou a aceitar a reformulação já na primeira tentativa para referência histórica. Em nove verificações com entrevistas fictícias, preservou as perguntas dos seis campos históricos e dos três controles de conflito, ausência de informação e valor confirmado. Os seis campos históricos mantiveram a pergunta de confirmação para a demanda atual. O estado da entrevista permaneceu igual. O comportamento padrão do comando continua disponível, e o tempo de resposta medido no ensaio de linhas compactas não foi extrapolado para este fluxo. [Relatório](entrevista-origens/reformulacao-primeiro.json)

Um teste com as projeções sequencial e Reptile arquivadas da rodada Kaggle 382271103 aplicou a mesma adaptação local de quatro atualizações com três exemplos por família. Nas oito consultas reservadas em duas famílias fictícias, o sequencial manteve 6/8 e o Reptile passou de 3/8 para 4/8. Os quatro controles por família conservaram a redação antes e depois em ambos os métodos. O ganho do Reptile foi de uma consulta na segunda família, com cobertura final menor que a do sequencial. As quatro projeções adaptadas foram arquivadas e a versão ativa foi preservada. [Relatório](historico-compacto-adaptacao/report.json)

A comparação nas mesmas oito consultas mostrou 5/8 na v3 com a pergunta compacta e 8/8 na v3 com a reformulação já existente. O caso recuperado pelo Reptile também foi respondido corretamente pela v3 com reformulação. Os quatro controles, repetidos em duas famílias, coincidiram com os da versão ativa nos dois métodos. O ensaio indica vantagem da reformulação sobre as projeções avaliadas nessa amostra e preserva os pesos de pesquisa. [Relatório](historico-compacto-adaptacao/comparacao-v3.json)

Na avaliação cruzada, cada projeção adaptada foi usada nas quatro consultas reservadas da outra família. O sequencial manteve 6/8 e o Reptile manteve 3/8, sem ganhos, perdas ou mudanças nos controles em nenhuma direção. O acerto adicional do Reptile observado na adaptação dentro da família não se repetiu no cruzamento. O ensaio reusou as projeções salvas, sem novas atualizações ou promoção. [Relatório](historico-compacto-adaptacao/transferencia-cruzada.json)

Uma jornada conversacional fictícia começou com o pedido “Quero montar uma ET e depois preparar a PPU”. O protótipo consultou o checklist preenchido em parte, pediu local e prazo com marco inicial, manteve o prazo histórico pendente e recusou a PPU antes da aprovação simulada. Depois gerou a minuta do item 2.04 com 6 lotes e o trecho da seção 6. As 12 verificações passaram. O ensaio usou reconhecimento de frases predefinidas, não treinou pesos e não foi instalado no GPS. [Relatório](extracao-gps/chat-jornada-et-ppu.json)

O protótipo de roteamento conversacional passou de 4/14 para 14/14 em frases fictícias que solicitam iniciar a ET, preparar uma PPU ou apenas entender o procedimento. Perguntas de orientação mantiveram os dados intactos, e local com duas alternativas ficou em revisão. A repetição da jornada anterior reproduziu as 12 verificações e o relatório original. As regras de intenção foram criadas para essas formas de expressão e ainda precisam de uma avaliação com frases independentes. [Relatório](extracao-gps/chat-jornada-parafrases.json)

Uma reserva independente com 24 frases aplicou o roteador experimental congelado. Acertou 12/24 e preparou cinco minutas em memória em perguntas que pediam orientação ou solicitavam adiar a geração. Exemplos incluem “Como faço para montar uma PPU no GPS?” e “Evite gerar a PPU por enquanto”. Não houve alteração do estado da entrevista nesses casos. O resultado impede promover a interpretação livre de pedidos, e a jornada guiada anterior permanece como a opção verificada. [Relatório](extracao-gps/chat-jornada-intencoes-reserva.json)

Um ajuste experimental passou a reconhecer mais perguntas de procedimento, pedidos de adiamento e comandos explícitos. Em 20 novas frases, o acerto passou de 8/20 para 17/20 e as minutas inesperadas em memória caíram de quatro para uma. A frase “Prepare a PPU só depois que eu avisar” ainda acionou uma minuta prematuramente, embora os três pedidos imediatos de PPU com aprovação fossem atendidos. O roteamento revisado permanece fora do piloto. [Relatório](extracao-gps/chat-jornada-intencoes-revisadas.json)

Uma regra experimental de adiamento bloqueou a ação nos 10 pedidos fictícios condicionados a uma confirmação futura e atendeu os seis pedidos imediatos. As minutas prematuras caíram de nove para zero no conjunto. Em três mensagens na mesma conversa, a regra aguardou, pediu esclarecimento diante de “Pode seguir?” e só montou a minuta quando o usuário pediu explicitamente a PPU com a ET aprovada. O caso pendente da avaliação anterior foi reproduzido e bloqueado. A regra cobre as expressões previstas, com os pesos preservados e sem integração ao GPS. [Relatório](extracao-gps/chat-jornada-adiamento.json)

Uma jornada fictícia de correção de local e prazo passou em 13 verificações. O protótipo pediu confirmação de cada mudança, preservou o histórico da entrevista e produziu uma nova ET com alterações limitadas às seções 5 e 9. A PPU exigiu a aprovação simulada da nova revisão, inclusive quando o horário informado coincidia com o da revisão atual mas o conteúdo ainda era o anterior. Os itens, as unidades e as quantidades da PPU permaneceram iguais. O teste cobre os comandos explícitos implementados no código de pesquisa e mantém os pesos da Kuma. [Relatório](extracao-gps/chat-jornada-correcao.json)

Em 12 verificações fictícias, uma correção explícita mudou o item 2.04 de 6 para 9 lotes e manteve o item 2.05 em 6 lotes. A PPU só usou a nova quantidade após confirmação e aprovação simulada da ET revisada, citando o trecho atualizado da seção 6. Item desconhecido ou duplicado e número com formato ambíguo ficaram em revisão. O ensaio cobre linhas com rótulos de item, serviço, unidade e quantidade. O teste anterior de local e prazo reproduziu as 13 verificações e o mesmo relatório. Os pesos foram preservados. [Relatório](extracao-gps/chat-jornada-correcao-quantidade.json)

Um ajuste experimental reconheceu mais formas de pedir a correção de uma quantidade. Entre 20 frases fictícias preparadas para testar a regra, o acerto passou de 1 para 20 e as ações indevidas em memória caíram de uma para zero. O reconhecimento conferiu a unidade e a quantidade anterior quando citadas, propôs apenas a mudança do item identificado e exigiu confirmação. Uma sequência adicional passou quatro verificações e continuou exigindo nova aprovação da ET para gerar a PPU. A bateria anterior de 12 verificações reproduziu o relatório original. A amostra foi construída para a regra e a cobertura em linguagem livre ainda precisa de avaliação independente. [Relatório](extracao-gps/chat-jornada-correcao-quantidade-linguagem.json)

Com a regra congelada, uma avaliação em outro contrato fictício obteve 14/28 acertos em frases inéditas. O protótipo reconheceu 4/12 pedidos de correção, pediu esclarecimento nos seis casos previstos e atendeu os dois pedidos diretos de PPU. Em oito consultas que dispensavam ação, houve duas propostas indevidas de correção e quatro minutas indevidas em memória. Nenhum caso alterou valores confirmados. Esse ensaio estabelece a referência para validar os ajustes de interpretação em perguntas e tutoriais antes de aprovar o chat livre para o piloto. [Relatório](extracao-gps/chat-jornada-correcao-quantidade-reserva.json)

O modo experimental que exige pedidos explícitos zerou as seis ações indevidas na repetição das 28 frases. O acerto subiu de 14/28 para 24/28, com 8/12 pedidos de correção reconhecidos e os dois pedidos de PPU atendidos. Frases em duas sentenças e uma correção iniciada pelo valor anterior ainda foram encaminhadas para revisão. A avaliação anterior de 20 frases manteve 20/20 e quatro verificações da sequência. O ajuste foi orientado pelos erros das 28 frases e requer outra reserva para medir generalização. [Relatório](extracao-gps/chat-jornada-correcao-quantidade-intencoes.json) · [Retenção](extracao-gps/chat-jornada-correcao-quantidade-intencoes-retencao.json)

Em 32 pedidos fictícios novos de orientação, entrevista, minuta ou espera, o roteador anterior acertou 18. O candidato ajustado nesse conjunto acertou os 32. Em outras 28 frases, aplicadas após congelar o candidato, os acertos passaram de 9 para 17 e os encaminhamentos indevidos caíram de sete para três. O candidato reconheceu os três bloqueios de PPU por aprovação ausente, revisão antiga ou correção pendente. As três falhas de encaminhamento restantes iniciaram a entrevista de ET em pedidos para depois ou condicionados à liberação. Os dois roteadores preservaram os campos da entrevista. O teste avaliou regras do protótipo local. O checkpoint ativo continua sendo a Kuma 500M v3. [Base e calibração](extracao-gps/chat-jornada-intencoes-nova-reserva.json) · [Replicação](extracao-gps/chat-jornada-intencoes-replicacao.json)

O protótipo passou a aguardar um novo pedido quando o usuário indica execução futura ou condicionada. A amostra de 28 frases passou de 17 para 20 acertos e de três para zero encaminhamentos indevidos. Os 32 acertos de calibração foram preservados. Em 20 frases novas sobre adiamento e pedidos imediatos, os acertos passaram de 13 para 20 e os encaminhamentos indevidos caíram de sete para zero. Os seis pedidos imediatos, as duas consultas de orientação e os dois bloqueios de PPU continuaram corretos. Uma conversa de três turnos confirmou que uma instrução ambígua após o adiamento pede esclarecimento. A cobertura geral ainda tem oito erros na bateria de 28 frases. O ajuste permanece no protótipo local. [Reserva de adiamento](extracao-gps/chat-jornada-intencoes-adiamento-reserva-nova.json) · [Reteste de 28 frases](extracao-gps/chat-jornada-intencoes-adiamento-reteste.json)

O protótipo de orientação passou de 20/28 para 28/28 no reteste e de 12/24 para 24/24 em frases inéditas. Um teste adicional mostrou que a primeira versão do ajuste respondia com orientação quando o usuário perguntava se um aceite ou pagamento já tinha ocorrido. A exigência de registro de execução resolveu os 16 casos conhecidos dessa bateria e preservou as respostas anteriores. Em 14 novas frases sobre orientação, eventos e pedidos mistos, acertou 13 e preservou o estado da entrevista em todas. No caso restante, pediu-se explicação da ET e geração da PPU na mesma frase. O protótipo devolveu orientação e não abriu minuta. As duas consultas reservadas sobre onde registrar o aceite citaram a seção 11. As regras continuam em pesquisa. [Orientação inicial](extracao-gps/chat-jornada-orientacao-reserva.json) · [Teste com evidência de execução](extracao-gps/chat-jornada-orientacao-evidencia.json)

Um ajuste para pedidos mistos pergunta se o usuário quer começar pela orientação ou pela minuta. Resolveu a frase pendente no reteste de 14 casos e elevou a calibração de pedidos mistos de 10/16 para 16/16. Em outras 16 frases, aplicadas com o ajuste congelado, passou de 8 para 14 acertos. Os dois erros restantes deram orientação em vez de perguntar qual etapa priorizar. Não houve geração de minuta ou mudança de entrevista fora do previsto. Os demais ensaios conservaram seus acertos e o ajuste ficou no protótipo. [Relatório](extracao-gps/chat-jornada-orientacao-pedidos-mistos.json)

Num roteiro de dez turnos com a mesma entrevista fictícia, o protótipo obteve nove acertos. As três mensagens vagas pediram esclarecimento. Um pedido explícito produziu 17 lotes com a revisão aprovada. Quando a ET mudou, o mesmo pedido foi bloqueado até o teste fornecer a nova aprovação, após a qual a minuta passou a citar 20 lotes e o SHA-256 da revisão correta. A pergunta sobre se a vistoria da ET aconteceu recebeu instruções genéricas. Esse caso ainda requer reconhecimento do pedido de evidência de execução. O teste forneceu a mudança de revisão de forma explícita e preservou o estado da entrevista em cada turno. [Sequência](extracao-gps/chat-jornada-orientacao-sequencia.json)

Um ajuste experimental passou a solicitar o registro da vistoria quando o usuário pergunta se ela aconteceu. O reteste da conversa passou nos dez turnos, com a aprovação da revisão corrente ainda exigida. Na bateria de 20 perguntas inéditas, o resultado subiu de 5 para 19 acertos. A pergunta “Pode me dizer se houve uma vistoria técnica?” pediu revisão genérica no lugar do registro específico. As perguntas sobre como fazer ou registrar a vistoria continuaram recebendo orientação, inclusive quando um evento foi mencionado como hipótese. O ajuste ficou no protótipo. [Reteste do diálogo](extracao-gps/chat-jornada-orientacao-sequencia-vistoria.json) · [Perguntas inéditas](extracao-gps/chat-jornada-vistoria-reserva.json)

O protótipo ampliou o reconhecimento de perguntas como “houve uma vistoria?” e corrigiu a resposta da bateria anterior, que passou de 19/20 para 20/20. Em outras 16 perguntas, os acertos passaram de 10 para 16. O teste distinguiu registro de execução, previsão no cronograma e orientação para procedimento. O ensaio manteve o estado da entrevista e não gerou minutas. [Relatório](extracao-gps/chat-jornada-vistoria-ocorrencia.json)

Com um registro de vistoria fictício selecionado, o protótipo informou a data e citou o registro vinculado ao item da ET. Quando o aceite estava pendente, solicitou o registro de aceite. A bateria passou em 18 casos, incluindo item divergente, revisão antiga, registro alterado e consulta com período diferente. O ensaio fornece registros e revisões de forma explícita, sem ler dados de produção. [Relatório](extracao-gps/chat-jornada-vistoria-registro.json)

Em uma rodada local de treino, variamos uma projeção do último bloco entre 256 e 512 colunas. Sequencial e Reptile receberam 72 atualizações por largura, com seis famílias fictícias de treino. A calibração em duas outras famílias selecionou 512 colunas. Em duas famílias reservadas, cada método recebeu quatro atualizações com dois exemplos de apoio por família. O sequencial manteve 4/6 e o Reptile foi de 2/6 para 3/6. A v3 ativa fez 6/6. Quando trocamos os pesos adaptados entre as duas famílias, o Reptile voltou a 2/6 e o sequencial permaneceu em 4/6. As respostas dos quatro controles permaneceram iguais. Os oito arquivos experimentais foram guardados e a v3 permaneceu ativa. [Treino e avaliação](evolucao-projecao-metalearning/report.json) · [Reteste entre famílias](evolucao-projecao-metalearning/transferencia-cruzada.json)

Com o pacote de pesquisa extraído e o checkpoint v3 na mesma pasta do perfil local, o comando abaixo repetiu o cruzamento. O relatório gerado coincidiu com o original em todos os campos.

```bash
python -m tools.verify_kuma_projection_evolution perfil-kuma-local.json \
  evolucao-projecao-metalearning/report.json reproducao-projecao.json
```

O reteste seguinte comparou dois exemplos de apoio de uma família com dois exemplos de famílias diferentes. Cada método recebeu quatro atualizações e respondeu aos mesmos seis casos de duas famílias distintas das de apoio. O sequencial manteve 6/6 e o Reptile manteve 4/6 sob as duas condições. A v3 obteve 6/6. Nenhuma resposta protegida mudou. Os quatro pesos desse ensaio foram arquivados como candidatos experimentais. [Reteste com apoio diverso](evolucao-apoio-diverso/report.json)

Outro ensaio mudou somente a apresentação dos mesmos dois exemplos de apoio, mantendo quatro atualizações. O Reptile passou de 4/6 para 5/6 na primeira reserva e de 5/6 para 6/6 em outras duas famílias. Com os exemplos no formato original, manteve 4/6 e 5/6. O sequencial manteve 6/6 nas duas reservas. No reteste em que cada projeção só recebeu os casos recusados pela v3, as quatro variantes recuperaram as mesmas duas respostas. A reformulação já disponível na v3 também passou de 10/12 para 12/12. Os quatro controles continuaram iguais e a v3 ficou ativa. [Formatos de apoio](evolucao-formatos-apoio/report.json) · [Replicação](evolucao-formatos-replicacao/report.json) · [Retentativa da v3](evolucao-formatos-replicacao/retentativa-v3.json)

Em seis cenários fictícios com uma referência histórica selecionada, o texto de entrada também incluiu valores de outro expediente e de uma minuta pendente. A v3 respondeu a 4/6 na primeira formulação e a 6/6 após reformular as duas recusas. Como retentativa dessas mesmas recusas, a projeção sequencial levou o total a 5/6 e a Reptile manteve 4/6. Nenhuma resposta usou os valores concorrentes e os quatro controles permaneceram iguais. O teste mede a redação a partir de uma referência já selecionada, sem medir a escolha da fonte a partir do texto bruto. [Relatório](evolucao-registros-concorrentes/report.json)

Em outra bateria, o protótipo recebeu o texto da exportação e o campo, a demanda e a revisão que deveriam ser conferidos. O seletor aceitou tabelas e linhas rotuladas, manteve a linha de origem e pediu esclarecimento diante de dois valores distintos no mesmo papel e revisão. Foram 15 casos corretos. A Kuma v3 redigiu sete perguntas de confirmação preservando o valor e a origem, incluindo um contrato com zeros à esquerda. Uma linha livre sem rótulos ficou em revisão. O teste mediu seleção e redação em exportações fictícias com a demanda e a revisão informadas pelo chamador. [Relatório](extracao-gps/historico-selecao-na-fonte.json)

O protótipo seguinte passou a ler a ordem das colunas pelo cabeçalho da tabela e conservou a linha original como evidência. Em 16 casos fictícios de cabeçalhos e formatos variados, passou de 4 para 16 acertos. O ajuste rejeitou tabelas com cabeçalho incompleto ou duplicado, ignorou exemplos em blocos de código e manteve em revisão os valores contraditórios. Os 15 resultados anteriores foram reproduzidos. O ensaio avalia regras de seleção no protótipo. [Relatório](extracao-gps/historico-cabecalhos.json)

No reteste de ponta a ponta, o seletor leu seis referências em dois formatos de exportação. A mesma v3 redigiu 12 perguntas e produziu o mesmo texto nos seis pares. Cada resposta preservou a linha de origem da sua exportação, e os dados históricos continuaram pendentes de confirmação. O teste cobre linhas rotuladas e tabelas com colunas reordenadas, com demanda e revisão informadas. [Relatório](extracao-gps/historico-formatos-redacao.json)

Na jornada da exportação até a minuta, três revisões vinculadas da entrevista separaram a leitura do local e prazo históricos da confirmação dos dados atuais. Na primeira minuta, as seções 5 e 9 ficaram pendentes. A segunda preencheu somente a seção 5, e a terceira levou o prazo confirmado à seção 9, com as fontes atuais preservadas. As três minutas bloquearam a PPU antes da aprovação simulada. Com a ET aprovada, a PPU técnica ficou em minuta com o item 4.07, três lotes e vínculo com a revisão aprovada. As 13 verificações passaram. [Relatório](extracao-gps/historico-da-fonte-a-minuta.json)

Em outra jornada fictícia, uma proposta de reaproveitar o local histórico divergiu do local atual confirmado. A Kuma v3 redigiu a pergunta com os dois valores e preservou as fontes. A ET deixou a seção 5 pendente durante o conflito e preservou a seção 9. Após a resolução simulada, a seção 5 voltou a usar o local confirmado, com a fonte atual correta. As 12 verificações passaram e a primeira revisão da entrevista foi preservada. [Relatório](extracao-gps/historico-conflito-de-reaproveitamento.json)

Na pasta extraída do pacote, os dois comandos abaixo reproduziram integralmente os relatórios. O segundo usa o checkpoint v3 indicado pelo perfil local.

```bash
python -m tools.verify_kuma_history_source_to_et perfil-kuma-local.json \
  extracao-gps/historico-formatos-redacao.json reproducao-et-ppu.json
python -m tools.verify_kuma_history_conflict_reuse perfil-kuma-local.json \
  reproducao-et-ppu.json reproducao-conflito.json
```

A jornada que corrige o item 4.07 de três para cinco lotes e compara os pares de revisões pode ser reproduzida com os arquivos fictícios do pacote. O resultado deve coincidir com o relatório arquivado nos **25 controles** da jornada, da correção e da auditoria. As aprovações são simuladas. [Relatório da auditoria](extracao-gps/historico-reserva-et-ppu-auditoria.json)

A consulta repetida entre três revisões do mesmo par pode ser reproduzida na pasta extraída. [Resultado por revisão](extracao-gps/sequencia-revisoes-et-ppu.json)

```bash
python -m tools.verify_kuma_ppu_revision_sequence perfil-kuma-local.json \
  extracao-gps/historico-reserva-et-ppu-auditoria.json /tmp/kuma-sequencia-revisoes.json
python -m tools.verify_kuma_ppu_revision_writing perfil-kuma-local.json \
  extracao-gps/sequencia-revisoes-et-ppu.json /tmp/kuma-sequencia-redacao.json
```

```bash
python -m tools.verify_kuma_history_source_to_et perfil-kuma-local.json \
  extracao-gps/historico-formatos-redacao.json reproducao-revisoes.json \
  --source-reserve extracao-gps/historico-fontes-concorrentes-reserva.json \
  --revise-quantity --audit-revision
```

Após os ensaios de histórico, uma nova inferência com a v3 reproduziu as 165 verificações arquivadas e gerou um relatório idêntico ao anterior. Passaram as cinco consultas contratuais, os 32 quantitativos, as 40 respostas protegidas, as 24 atividades incorporadas, as 40 divergências e as 24 perguntas de entrevista. [Retenção após os ensaios de histórico](liberacao-v3/retencao-pos-historico.json)

Na pasta extraída do pacote, com o checkpoint indicado pelo perfil local, os comandos abaixo reproduziram as 12 verificações do par ET e PPU fictício e as seis orientações do redator treinado. As orientações preservaram os códigos e as quantidades das fontes.

```bash
python -m tools.verify_kuma_et_ppu_unseen_pair perfil-kuma-local.json reproducao-par.json
python -m tools.verify_kuma_quantity_unseen_wording perfil-kuma-local.json \
  reproducao-par.json reproducao-redacao.json
```

O ensaio do chat com referências a atas também foi reproduzido a partir do pacote extraído. Ele usa o checkpoint indicado pelo perfil local, os documentos públicos incluídos e o utilitário `pdftotext` para conferir a extração da fonte. O resultado esperado é de quatro acertos em seis perguntas, com duas respostas citadas, dois pedidos corretos de registro e nenhum dado de execução afirmado indevidamente.

```bash
python -m tools.verify_kuma_public_payment_measurement_chat perfil-kuma-local.json \
  fontes-publicas-pncp extracao-gps/pncp-contratos-v3-revalidado.json \
  aprendizado-intencao-execucao/pagamento-medicao-ajuste.json reproducao-atas.json \
  --bulletin --contextual --payment-note --historical-bulletin --record-quantity \
  --record-context --delivery-minutes \
  --minutes-reserve aprendizado-intencao-execucao/pagamento-medicao-chat-ata.json
```
