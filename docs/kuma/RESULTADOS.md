# Resultados da etapa inicial da KUMA

Data: 09/12/2026. Execução Linux, CPU, Python 3.12.14 e PyTorch 2.15.0+cpu.
GPU do computador do usuário não foi medida. Resultados abaixo são de pesquisa,
não de geração contratual ou desempenho no Windows.

## Verificação do código

```sh
python -m pytest tests/native tests/test_meta_learning_gradients.py tests/test_bio_console_api_contract.py --cov=kuma_native --cov-report=term-missing -q
```

**53 testes passaram**, em 27,86 segundos nesta execução. Dois avisos de
depreciação vieram de dependências. Cobertura medida do pacote: 75%; comandos
CLI são exercitados também em subprocessos não incluídos nessa cobertura.
Esse número não deve ser convertido em cobertura de todo o projeto.

Verificações relevantes:

- Gradientes efetivamente alteram pesos; adaptação/avaliação preservam o pai.
- Reptile usa support, sem usar query para otimizar; atualização não depende
  da ordem das tarefas no caso testado.
- Checkpoint recarrega com saídas equivalentes e recusa pesos não finitos.
- Vazamentos por IDs, contrato/família, fonte e pares idênticos são rejeitados.
- Estouro de contexto é erro explícito, sem truncamento silencioso.
- Conexões Python são bloqueadas no CLI; não foi certificado todo código nativo.
- Snapshot continua legível após remoção da fonte original; alteração na cópia
  é detectada pelo hash. Uma versão existente não é sobrescrita.
- Treino continuado consome episódios de replay, muda pesos do candidato,
  registra a origem e mantém o checkpoint pai byte a byte.
- Seleção rejeita candidato idêntico e regressão em uma família mesmo quando
  a média melhora. Não usa o conjunto de teste para decidir.
- Testes existentes selecionados dos contratos da API continuam passando.

Também passaram os testes Go do leitor de GGUF com `GOPROXY=off` e
`GOTOOLCHAIN=local`. A interface completa, instalação Windows, GPU e integração
GPS não foram validadas. O workflow novo está configurado, mas ainda não foi
executado no GitHub nesta etapa.

## Comparação numérica reproduzível

Dataset produzido por `tools/make_native_smoke_dataset.py`: 16 exemplos,
duas famílias artificiais de treino, uma de validação e uma de teste, com
support/query separados. As mesmas duas respostas curtas aparecem em vários
casos; isso torna a tarefa fácil e não mede generalização técnica real.

SHA-256 do JSONL: `202769319e2cd272ce27dc1cb0b5c1ae59457333a0857f39947aef68fcde43e0`.
Seed 42, configuração padrão com 139.968 parâmetros, 80 iterações,
três passos internos, 480 passos de otimizador por método.

| Método | Validação antes de adaptar | Validação após adaptar | Teste antes de adaptar | Teste após adaptar |
| --- | ---: | ---: | ---: | ---: |
| Reptile | 0,391041 | 0,413981 | 0,402017 | 0,358893 |
| Supervisionado | 0,005952 | 0,005592 | 0,006855 | 0,006242 |

Valores são perdas de entropia cruzada; menor é melhor nessa métrica. O baseline
supervisionado foi melhor neste ensaio. A adaptação Reptile piorou a validação
nesse caso, embora tenha melhorado o teste. Não há demonstração de superioridade
geral de meta-learning, nem significância estatística com uma única seed.

O trecho de treinamento/avaliação final medido foi de aproximadamente 3,40 s
para Reptile e 3,24 s para supervisionado. Não inclui instalação, preparação de
corpus ou uma ET completa. O orçamento de passos é igual; os algoritmos não
têm a mesma dinâmica nem hiperparâmetros otimizados por busca comparável.

## Seleção usando os pesos reais desse ensaio

O comando `compare` aceitou o supervisionado como **candidato de pesquisa** em
relação ao Reptile, conforme as perdas da validação. A comparação inversa foi
rejeitada por falta de ganho e regressão. Nenhum modelo foi publicado ou
marcado como apto para produção. O teste reservado não entrou nessa decisão.

Na geração própria com o checkpoint supervisionado:

```text
Entrada: toy-d-query-1: Campo para comprovar execução?\n
Saída: evidencia
```

É uma resposta curta prevista na tarefa sintética; não comprova domínio de
critérios de medição ou capacidade de escrever ETs.

Houve ainda um teste anterior de compatibilidade com um executor externo e um
checkpoint anterior do protótipo: ambos os executores produziram a mesma saída
repetitiva, `encidencidencidencid`. Isso demonstrou compatibilidade apenas
naquele caso, com qualidade textual inadequada. O CLI atual gera diretamente
em PyTorch e não depende daquele executor. Não foi feito novo teste externo
após a mudança de nome.

## Retenção: o que ainda precisa ser demonstrado

Atualização: foi realizado um [ensaio longitudinal sintético em três seeds](RETENCAO_EXPERIMENTAL.md).
O replay reduziu o esquecimento médio nesse cenário, mas a precisão final
permaneceu baixa. A suíte selecionada ampliada passou com 56 testes.

Os testes comprovam preservação de arquivos, revisão de episódios e rejeição
de regressões medidas. Ainda não há benchmark longitudinal de contratos reais
mostrando quanto a KUMA esquece após sucessivas especializações.

A próxima avaliação deve comparar treino sequencial sem replay, com replay e
eventuais técnicas adicionais em várias seeds. Deve medir desempenho antigo e
novo após cada etapa, além de acurácia técnica, referências e cobertura ET/PPU.
Os limiares precisam ser definidos antes de olhar o teste final. Arquivos de
fonte preservados também precisam de backup fora do disco de treinamento.
