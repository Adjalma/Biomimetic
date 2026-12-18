# KUMA — conhecimento que se fortalece

Núcleo experimental local, com pesos inicializados do zero, treinamento e
inferência próprios em PyTorch. Não chama APIs de IA nem exige outro servidor
de modelos. Código de infraestrutura reutilizado conserva origem e licença.

**Estágio de pesquisa de engenharia.** O piloto usa um checkpoint unificado
de 499.988.736 parâmetros e prepara minutas técnicas com dados confirmados
para revisão humana. O nome Kuma foi adotado em 09/12/2026.

- [Auditoria dos materiais e limitações](docs/kuma/AUDITORIA.md)
- [Como instalar, treinar e executar localmente](docs/kuma/TREINAMENTO_LOCAL.md)
- [Evolução biomimética: implementado e planejado](docs/kuma/EVOLUCAO.md)
- [Resultados reproduzíveis](docs/kuma/RESULTADOS.md)
- [Medição longitudinal de retenção](docs/kuma/RETENCAO_EXPERIMENTAL.md)
- [Crescimento autônomo limitado e melhoria do treinamento](docs/kuma/CRESCIMENTO.md)
- [Piloto recuperável no Kaggle](docs/kuma/KAGGLE.md)
- [Meta de especialização em ET e PPU](docs/kuma/ESPECIALIZACAO_ET_PPU.md)
- [Instalar e criar ET e PPU com o histórico do GPS local](docs/kuma/piloto-v3/GUIA-CRIAR-ET-PPU-LOCAL.md)
- [Configurar a API local da Kuma como provedora do GPS](docs/kuma/piloto-v3/USAR-KUMA-COMO-PROVEDOR-GPS.md)
- [Resultados da Kuma 500M v3](docs/kuma/piloto-v3/RESUMO-PESQUISA.md)

O código e o perfil do piloto estão nesta branch. Para executar a v3, use
`kuma-unificada-500m-v3.pt` do instalador local, ao lado de
`perfil-kuma-local.json`. Os notebooks que usam um adaptador experimental
indicam o arquivo e seu SHA-256. Forneça o adaptador pela entrada do Kaggle
ou pelo caminho em `KUMA_EXPERIMENT_ADAPTER`.

## O que funciona nesta etapa

- Transformer causal com tokenizer UTF-8 por bytes, RMSNorm, RoPE e SwiGLU.
  A configuração padrão de teste tem 139.968 parâmetros.
- Treinamento supervisionado e Reptile com mudanças efetivas nos pesos.
- Opção de treinamento supervisionado AdamW com estado persistente durante a execução.
- Adaptação em cópias: a avaliação não modifica os pesos originais.
- Fontes identificadas por hash e separação por família/contrato entre conjuntos.
- Inventário somente leitura de um cofre local do Obsidian.
- Snapshots locais das fontes e exemplos, sem sobrescrever versões anteriores.
- Treino continuado com revisão de exemplos antigos (replay) e vínculo ao checkpoint pai.
- Comparação de candidatos por família, sem promoção automática para produção.
- Experimento de expansão automática da FFN, limitado por orçamento e validação.
- Checkpoints próprios, exportação GGUF e leitor de metadados com código reutilizado.
- CLI local: `python -m kuma_native --help`.

## Consulta ao Obsidian e ao GPS

Informe a pasta do Obsidian que deve ser consultada. Ela pode reunir temas
técnicos e gerais. A busca devolve os trechos com a nota e a linha, ou o documento
e a seção do GPS.

```bash
python -m kuma_native.research_sources 'Qual evidência de aceite exige a medição?' \
  --obsidian-root /caminho/do/cofre/ET-PPU \
  --gps-url https://gps.exemplo \
  --gps-document-id ID_DO_DOCUMENTO
```

A conexão com o GPS usa a sessão autorizada em `KUMA_GPS_TOKEN`. Use `--gps-export`
para consultar um JSON exportado, inclusive sem conexão. Os mesmos parâmetros são
aceitos por `python -m tools.kuma_contract_chat`, que inclui os trechos em
`evidence_lookup`. A consulta usa leitura e mantém as fontes fora do fluxo de treino.

Na conversa de pesquisa, use `--gps-revision ID_DO_DOCUMENTO UPDATED_AT` para
responder a partir de uma versão aprovada da ET, PPU ou minuta exportada.
Para leitura HTTP, indique `-` no lugar do arquivo e use `--gps-url`. A data
esperada deve vir da versão selecionada no GPS. O piloto aceita
`--gps-intent-guard` para distinguir cláusulas pedidas, dados em falta e
perguntas de outros assuntos. Os ensaios usam exportações fictícias e HTTP local.

O módulo `kuma_native.gps_workflow` confere exportações de uma ET aprovada e da
PPU correspondente, cada uma com seu identificador e revisão. O resultado traz
os vínculos entre atividades da seção 6, parcelas da PPU e critérios da seção 11,
com as evidências e pendências por item. Um rascunho de PPU com origem declarada
precisa corresponder ao identificador, ao horário e ao conteúdo da ET selecionada.

`kuma_native.gps_interview` propõe a próxima pergunta a partir dos dados
confirmados, propostos e históricos. `kuma_native.gps_interview_et_draft` reabre
uma revisão da entrevista pelo SHA-256 e leva os fatos confirmados ao rascunho.
Use `--all-sections` para preparar as 13 seções e registrar suas pendências.
`kuma_native.gps_ppu_draft` usa uma ET aprovada para montar as linhas técnicas
da PPU a partir das atividades explícitas da seção 6.

`tools.kuma_gps_pilot` serve consultas sucessivas por JSONL no mesmo processo.
Para consultar notas procedurais selecionadas, informe `--procedure-notes`
com a pasta local e envie a pergunta com `"kind": "procedure"`. Para uma
pergunta contratual, informe `document_id` e `updated_at` na solicitação.
Inclua `document_sha256` para confirmar o conteúdo da revisão. O piloto cita
trechos confirmados nas seções da ET, inclusive definições, revisões de
referências, condições de subcontratação e requisitos de aceite por item.
Para confirmar uma vistoria, um aceite, uma medição ou um pagamento ocorrido,
ele pede o registro de execução correspondente.

Para orientar um item a partir das duas fontes, envie `kind: "item_guidance"`,
o número em `item` e `topic: "scope"` ou `topic: "measurement"`. Em `et` e
`ppu`, informe `document_id`, `updated_at` e `document_sha256`. O retorno traz
o estado da orientação, as revisões consultadas e a evidência ou a pendência.

Use `kind: "pair_quantity"` com `et`, `ppu` e `item` ou `items` para comparar a quantidade
prevista na ET com a proposta na PPU. A resposta informa valores e fontes de
cada documento quando o vínculo está confirmado. Em caso de divergência, exibe
os dois valores com pedido de revisão. O pacote local oferece o mesmo modo em
`consultar-gps-local.py --comparar-quantidade`.

O protótipo não nasce conhecendo português ou contratação. Treinar do zero
também exige aprender linguagem; poucas dezenas de PDFs não equivalem a uma
base suficiente para um assistente geral. O corpus precisa ser preparado,
revisado e avaliado em tarefas reais antes de ampliar o modelo ou integrá-lo.

## Isolamento

Trabalho na branch `research/kuma-local-from-scratch`. Não altera a instalação
do GPS, credenciais, provedores ativos, vault do usuário ou roteamento de chat.
Arquivos de pesos e dados locais não devem ser enviados ao Git. A licença e a
proveniência do código de terceiros permanecem em `tools/kuma-gguf/`.
