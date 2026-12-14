# Criar uma ET e uma PPU com a Kuma no Windows

Use uma das instalações locais do GPS que já funciona. Neste piloto, a Kuma consulta uma ET aprovada ou publicada na sessão local do GPS, usa a referência na entrevista da nova demanda e grava os resultados em arquivos da sua máquina. A escolha da ET de referência é manual. A ligação automática com o botão de criação do GPS continua pendente.

## 1. Instale a Kuma

1. Baixe e extraia `kuma-500m-v3-local.zip` em `C:\Kuma\500M-v3` ou em outra pasta de sua preferência. Confira a soma do [instalador](kuma-500m-v3-local.sha256).
2. Coloque o [script iniciar-kuma-criacao.py](../../../iniciar-kuma-criacao.py) nessa mesma pasta, ao lado de `perfil-kuma-local.json` e `kuma-unificada-500m-v3.pt`. Se já clonou a branch, pode copiar somente o arquivo de pesos para a pasta do repositório e rodar os mesmos comandos nela.
3. Abra o PowerShell na pasta extraída. Com Python 3.12 de 64 bits instalado, rode os comandos abaixo. Se você tiver Python 3.11 de 64 bits, use `py -3.11` na primeira linha.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install -r .\requirements\requirements_kuma_native.txt
.\.venv\Scripts\python.exe -X utf8 .\iniciar-kuma-criacao.py --help
```

O último comando deve mostrar as opções `et` e `ppu`. A instalação de dependências precisa de acesso aos repositórios Python. A inferência usa a CPU e os pesos locais. O perfil confere o SHA-256 dos pesos na carga do modelo.

## 2. Crie a minuta da ET a partir do histórico

1. Abra o GPS local como de costume e entre na sua conta.
2. No GPS aberto no navegador, localize o valor de `gps_auth_token` em **F12 → Aplicativo → Armazenamento local**, selecionando a origem do GPS. Cole o valor somente quando o terminal pedir o token. O script usa a sessão para ler os documentos que ela permite acessar.
3. Execute o comando. Se a API local do GPS usa outra porta, troque `8000` pela porta do backend.

```powershell
.\.venv\Scripts\python.exe -X utf8 .\iniciar-kuma-criacao.py et --gps-url http://127.0.0.1:8000 --saida .\piloto-001
```

4. Escolha o número de uma ET aprovada ou publicada que sirva de referência. Informe o identificador **da nova demanda** e descreva o serviço solicitado.
5. Na entrevista, digite o conteúdo confirmado para esta contratação. Use **`/usar`** somente quando o texto histórico exibido valer para a nova demanda. Pressione **Enter** para deixar uma seção pendente. No campo de atividades, use uma linha por item no formato exibido. Para colocar várias linhas numa resposta, separe com o texto literal `\n`.

```text
Item 2.04: Serviço: inspeção das juntas; Unidade: lote; Quantidade: 3
```

Ao final, abra `piloto-001\et-minuta.json` e confira `document.content.sections`, `pending` e `provenance`. A pasta também contém `entrevista.json`, com o registro da entrevista. Se quiser refazer a entrevista, informe uma nova pasta de saída para manter a primeira cópia.

## 3. Revise a ET e monte a PPU técnica

Com a minuta completa, execute:

```powershell
.\.venv\Scripts\python.exe -X utf8 .\iniciar-kuma-criacao.py ppu --et .\piloto-001\et-minuta.json --saida .\piloto-001\ppu
```

O comando exibe as 13 seções para revisão. Se estiverem corretas, digite **`APROVAR PILOTO`**. Essa confirmação vale para o teste no seu PC. A pasta de saída guarda `et-revisada.json` e `ppu-minuta.json`, com itens, unidades, quantidades e o vínculo com a revisão da ET. Quando os itens estiverem completos, o piloto também tenta redigir os trechos técnicos e registra o resultado em `redacao-tecnica.json`.

No primeiro teste, use uma demanda cujo quantitativo atual difira do histórico. Confira se a ET e a PPU usam a quantidade que você confirmou e se o vínculo aponta para a seção 6 da ET revisada. O teste lê o GPS e salva arquivos na sua pasta. Para criar e aprovar minutas pela própria tela do GPS, será preciso ligar esse fluxo ao sistema.
