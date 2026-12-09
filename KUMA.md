# KUMA — conhecimento que se fortalece

Núcleo experimental local, com pesos inicializados do zero, treinamento e
inferência próprios em PyTorch. Não chama APIs de IA nem exige outro servidor
de modelos. Código de infraestrutura reutilizado conserva origem e licença.

**Estágio: pesquisa de engenharia. Ainda não é gerador de ET/PPU nem substitui
o motor do GPS.** O nome foi adotado em 09/12/2026; referências anteriores ao
projeto nos documentos históricos não significam componentes diferentes.

- [Auditoria dos materiais e limitações](docs/kuma/AUDITORIA.md)
- [Como instalar, treinar e executar localmente](docs/kuma/TREINAMENTO_LOCAL.md)
- [Evolução biomimética: implementado e planejado](docs/kuma/EVOLUCAO.md)
- [Resultados reproduzíveis](docs/kuma/RESULTADOS.md)
- [Medição longitudinal de retenção](docs/kuma/RETENCAO_EXPERIMENTAL.md)
- [Crescimento autônomo limitado e melhoria do treinamento](docs/kuma/CRESCIMENTO.md)
- [Piloto recuperável no Kaggle](docs/kuma/KAGGLE.md)
- [Meta de especialização em ET e PPU](docs/kuma/ESPECIALIZACAO_ET_PPU.md)

## O que funciona nesta etapa

- Decoder causal pequeno: 139.968 parâmetros na configuração padrão, tokenizer
  UTF-8 por bytes, RMSNorm, RoPE e SwiGLU. Arquitetura baseada em técnicas conhecidas.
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

O protótipo não nasce conhecendo português ou contratação. Treinar do zero
também exige aprender linguagem; poucas dezenas de PDFs não equivalem a uma
base suficiente para um assistente geral. O corpus precisa ser preparado,
revisado e avaliado em tarefas reais antes de ampliar o modelo ou integrá-lo.

## Isolamento

Trabalho na branch `research/kuma-local-from-scratch`. Não altera a instalação
do GPS, credenciais, provedores ativos, vault do usuário ou roteamento de chat.
Arquivos de pesos e dados locais não devem ser enviados ao Git. A licença e a
proveniência do código de terceiros permanecem em `tools/kuma-gguf/`.
