# Usar a Kuma como provedora de IA do GPS

O GPS chama a Kuma por HTTP no mesmo PC. O serviço da Kuma carrega os pesos
uma vez e recebe as instruções, o histórico e os trechos que o GPS envia para
a geração de texto. A pessoa que usa o GPS entra na sua conta normalmente e
interage pela tela da aplicação.

## 1. Prepare o clone da Kuma

Faça checkout de `research/kuma-local-from-scratch` e atualize com `git pull`.
Extraia do instalador o arquivo `kuma-unificada-500m-v3.pt` e copie para a
raiz do clone, ao lado de `perfil-kuma-local.json`. Os pesos estão no
instalador que acompanha a entrega.

No PowerShell, na raiz do clone:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install -r .\requirements\requirements_kuma_provider.txt
.\.venv\Scripts\python.exe -m kuma_native.provider_api --profile .\perfil-kuma-local.json
```

Com Python 3.11, use `py -3.11` no primeiro comando. Mantenha a janela
aberta. Quando o serviço indicar que está ouvindo na porta 11435, abra
[lista de modelos da API local](http://127.0.0.1:11435/v1/models). A lista
deve mostrar `kuma-500m-v3`.

## 2. Configure o GPS de teste

Use a branch [integration/kuma-homologacao](https://github.com/Adjalma/gps-data-pilot/tree/integration/kuma-homologacao)
na cópia do GPS que você usa para testes. No arquivo de configuração
dessa instalação, atualize estas chaves. Na versão instalada pelo
executável o padrão é `%LOCALAPPDATA%\GPS\config.env`. No desenvolvimento
via `start_dev.ps1`, o padrão é `backend\.env`. Se a instalação define
`GPS_CONFIG_FILE`, edite o arquivo indicado por essa variável.

```dotenv
LOCAL_LLM_ENABLED=true
LOCAL_LLM_PROVIDER=kuma
LOCAL_LLM_BASE_URL=http://127.0.0.1:11435/v1
LOCAL_LLM_MODEL=kuma-500m-v3
LOCAL_LLM_TIMEOUT_SECONDS=1800
PETROBRAS_LITELLM_ENABLED=false
```

Reinicie o GPS e entre com sua conta regular. Em **Configurações de IA**,
confira se aparece **Kuma local** como conectada. Abra **Nova demanda** para
testar o fluxo normal. O GPS usa a conexão também nas chamadas de geração e
auditoria que passam pelo provedor configurado.

Em **Repositório → Documentos**, use **Conferir parcela com a Kuma** para
testar uma linha da seção 6 com a revisão e a evidência registradas.
[Primeira etapa da homologação](HOMOLOGACAO-GPS-PRIMEIRA-ETAPA.md)

A busca semântica da branch de teste também pode usar a Kuma. Atualize
ambos os repositórios e reconstrua o índice de referências do GPS. A API
publica `/v1/embeddings` e identifica o encoder utilizado em `/v1/models`.
O GPS mantém os índices separados por encoder e checkpoint.

## Editais públicos em homologação

Com o `pdftotext` instalado, a Kuma pode ler os dois pacotes oficiais
verificados de calibração da UEPG e macrodrenagem de Tremembé. O fluxo
gera as minutas e os cinco pareceres iniciais, guarda o vínculo com a
fonte na conversa e permite reauditar a revisão atual no editor. O
reteste registrou 2/5 e 3/5 pareceres concluídos, respectivamente. Os
critérios pendentes continuam sujeitos à conferência dos procedimentos
aplicáveis e à evidência de cada contratação. [Medições e pendências](extracao-gps/calibracao-drenagem-retomada-gps.json)

Com as versões atuais das duas branches, uma frase em linguagem natural no
chat pode solicitar a ET e a PPU com os anexos oficiais selecionados. A Kuma
escolhe o estilo das aberturas e preserva o texto técnico extraído, os dados
da PPU e as evidências. Use **Abrir editor** e **Abrir auditoria** para
conferir a versão. A auditoria dos cinco pareceres padrão usa a revisão
oficial dos anexos vinculada à demanda.
[Reteste de macrodrenagem e calibração no navegador](extracao-gps/redacao-editais-teste-front.json)

## Capacidade da versão atual

A entrevista para ET e PPU tem um caminho estruturado no chat. Ela aceita
pedidos em linguagem natural, classifica a família pelo catálogo e divide
listas extensas em blocos. Quando cada entrega exige um comprovante próprio,
envie uma linha por parcela, por exemplo `6.1: termo de entrega assinado`.
O GPS guarda a origem dos quantitativos junto à conversa para verificá-los
novamente ao editar e auditar a ET e a PPU.

O serviço carrega políticas de auditoria revisadas com `--audit-policy`.
Uma política com `contract: null` pode atender demandas novas do mesmo código
de família quando o conteúdo das fontes corresponder à revisão homologada.
Uma política da demanda tem precedência. Decisões de inaplicabilidade exigem
uma política vinculada à demanda. Critérios sem comprovação ficam pendentes.

A API da v3 aceita o formato de geração textual que o GPS já usa. A janela
do checkpoint é de 4.096 tokens de byte compartilhados entre instruções,
histórico, fontes e resposta. Pedidos que ultrapassam esse limite retornam
um erro explícito. Os prompts normais do GPS incluem um conjunto de
diretrizes maior que essa janela. Em testes curtos, os pesos v3 também
falharam em redigir um escopo e em conduzir um turno de entrevista com
instruções livres. Use a configuração para validar o transporte em uma
instalação de testes. Usar a Kuma no fluxo completo exige adequar a janela
e validar o comportamento do modelo nos prompts reais de cada etapa.
