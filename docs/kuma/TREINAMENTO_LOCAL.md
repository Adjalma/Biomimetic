# Treinamento local da KUMA

Estágio de pesquisa. Execute na raiz desta branch; não substitua o ambiente do
GPS nem instale todas as dependências legadas para testar somente o núcleo.
Os comandos abaixo não geram contratos utilizáveis: demonstram treinamento,
retenção e execução com fontes locais.

## 1. Preparar um ambiente separado

Python 3.11 ou 3.12. No Windows:

```powershell
py -3.12 -m venv .venv-kuma
.\.venv-kuma\Scripts\Activate.ps1
python -m pip install -r requirements/requirements_kuma_native.txt
python -m pip install pytest
```

No Linux, criar com `python3 -m venv .venv-kuma` e ativar com
`source .venv-kuma/bin/activate`. Para CPU, instalar antes a distribuição
oficial de PyTorch para CPU. Para GPU, selecionar a distribuição correspondente
ao hardware/driver pelo instalador oficial de PyTorch; não presumir CUDA
apenas porque o computador tem GPU.

Verificação para NVIDIA/CUDA:

```sh
python -c "import torch; print(torch.__version__); print('CUDA:', torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
```

`--device auto` usa CUDA quando disponível; `--device cuda` falha claramente
se não estiver disponível. GPU não compatível com CUDA não é suportada pelo
seletor atual. CPU está testada nesta etapa; GPU e Windows ainda não.

Instalar dependências pode exigir internet. O treino e a geração do núcleo não
chamam APIs de IA. Um hook bloqueia sockets Python durante o CLI, mas não é
uma sandbox de bibliotecas nativas; isolamento de rede no sistema operacional
continua necessário para comprovar ausência de rede em todo o processo.

## 2. Conhecer o Obsidian sem modificar suas notas

```powershell
python -m kuma_native inventory --root "C:\caminho\MeuCofre" --output inventario-kuma.json
```

Informe o caminho real do cofre. O comando lê arquivos e registra metadados e
hashes; não executa conteúdo, não grava notas nem treina. PDFs e arquivos Office
ficam marcados como dependentes de extração. Arquivos ocultos são ignorados,
fontes acima de 5 MB são sinalizadas e links fora da raiz são rejeitados.

Não basta colocar documentos no cofre: selecionar versões vigentes, apontar
contradições, extrair texto/tabelas com rastreabilidade e revisar exemplos são
etapas necessárias. Parâmetros e notas do Obsidian não são pesos neurais.

## 3. Testar o motor com dados declaradamente sintéticos

```sh
python tools/make_native_smoke_dataset.py kuma-runs/smoke-sources
python -m kuma_native train --dataset kuma-runs/smoke-sources/examples.jsonl --source-root kuma-runs/smoke-sources --output kuma-runs/reptile --iterations 80 --inner-steps 3 --method reptile --allow-synthetic-test
python -m kuma_native train --dataset kuma-runs/smoke-sources/examples.jsonl --source-root kuma-runs/smoke-sources --output kuma-runs/supervised --iterations 80 --inner-steps 3 --method supervised --allow-synthetic-test
python -m kuma_native generate --checkpoint kuma-runs/supervised/model.pt --prompt "Campo para comprovar execução?" --limit 20
```

O script contém 16 casos artificiais e duas respostas curtas repetidas. Serve
para teste de engenharia, não para medir domínio de contratação. Alterar o
prompt pode produzir resposta incorreta mesmo com perda baixa no conjunto.

Cada execução gera `model.pt`, `model.gguf` e `report.json`. O relatório inclui
configuração, seed, dispositivo, hashes, perdas antes/depois e passos reais.
O diretório de saída precisa ser novo. Os checkpoints permanecem explicitamente
experimentais; nenhum deles é ativado no GPS.

## 4. Preparar exemplos reais

Arquivo JSONL, uma linha por exemplo, com estes campos obrigatórios:

| Campo | Conteúdo |
| --- | --- |
| `id` | Identificador único |
| `family`, `contract` | Família e contrato de origem; usar IDs estáveis em revisões |
| `split` | `train`, `validation` ou `test` |
| `role` | `support` para adaptação ou `query` para avaliação |
| `source` | Caminho relativo à raiz autorizada |
| `source_sha256` | SHA-256 dos bytes da fonte |
| `prompt`, `target` | Entrada e resposta revisada esperada |
| `provenance` | `human_reviewed`; testes artificiais exigem `synthetic_test` e opção explícita |
| `reviewed_by` | Responsável pela revisão |

Cada família deve ter support e query. Uma família ou contrato não pode cruzar
splits. Fontes idênticas e pares idênticos também não podem cruzar conjuntos
ou support/query. O programa verifica essas condições e hashes, mas o texto
`human_reviewed` não autentica um revisor nem comprova correção por si só.

A configuração mínima tem contexto de **256 tokens de byte**, não 256 palavras.
Não cabe uma ET completa. Estouro de contexto gera erro, sem truncar serviços.
O contexto é configurável até 8192; isso não demonstra que a qualidade, memória
ou velocidade nesse tamanho já tenham sido validadas. Um gerador contratual
precisará composição por seções, recuperação de fontes e validação global.

## 5. Preservar conhecimento antes de novo treinamento

```sh
python -m kuma_native snapshot --dataset meus-dados/examples.jsonl --source-root meus-dados --output kuma-runs/memoria-v001
```

O snapshot contém `examples.jsonl`, fontes copiadas e `manifest.json`. O manifesto
é escrito por último. Uma execução interrompida pode deixar um diretório
incompleto: não o use como versão válida nem o sobrescreva. Refaça em outro nome.
O comando de treino revalida as fontes. Faça também backup fora desse disco.

Para continuar aprendendo sem apagar o modelo anterior:

```sh
python -m kuma_native train --resume kuma-runs/versao-anterior/model.pt --dataset dados-novos/examples.jsonl --source-root dados-novos --replay-dataset memoria-treino/examples.jsonl --replay-source-root memoria-treino --output kuma-runs/candidato-v002 --method supervised
```

`memoria-treino` deve conter somente episódios antigos de treino, sem sobrepor
IDs/conjuntos dos dados novos. Inclua avaliações de retenção nos exemplos de
validação do conjunto principal. Não copie o teste reservado para replay.
Com `--resume`, a arquitetura vem do checkpoint; opções de tamanho se aplicam
apenas a novas inicializações. O otimizador SGD reinicia: é continuação dos
pesos, não restauração exata de uma execução interrompida.

## 6. Comparar antes de promover

```sh
python -m kuma_native compare --incumbent kuma-runs/reptile/model.pt --candidate kuma-runs/supervised/model.pt --dataset kuma-runs/smoke-sources/examples.jsonl --source-root kuma-runs/smoke-sources --output kuma-runs/decisao.json --allow-synthetic-test
```

`compare` escreve a decisão e hashes sem modificar pesos. Exige ganho na média
de validação e ausência de regressão por família conforme os limiares. Seu
resultado não autoriza uso contratual e não é promoção automática. Leia também
[a descrição de retenção e evolução](EVOLUCAO.md).

## 7. Testes e inspeção

```sh
python -m pytest tests/native -q
python -m kuma_native export --checkpoint kuma-runs/supervised/model.pt --output kuma-runs/inspecao.gguf
```

O leitor Go opcional está em `tools/kuma-gguf/`. Ele verifica estrutura e
metadados do arquivo, não qualidade textual. Para testes do módulo legado
corrigido e dos contratos da API, usar as dependências de desenvolvimento
existentes e executar também `tests/test_meta_learning_gradients.py` e
`tests/test_bio_console_api_contract.py`.
