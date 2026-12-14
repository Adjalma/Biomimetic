# Kuma 500M v3 no GPS local

Extraia o pacote em uma pasta própria. Use o GPS local que você já tem e faça eventuais ajustes na branch de integração. A consulta usa a API de leitura do GPS e a sessão autorizada do seu usuário.

## Windows

No PowerShell, dentro da pasta extraída, com Python 3.11 ou 3.12 de 64 bits:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install -r requirements/requirements_kuma_native.txt
```

Com o GPS local aberto, use o endereço da API local. A porta padrão do backend é 8000. Se a sua instalação usa outra, ajuste o endereço no comando. Use o token da sua sessão local do GPS. No GPS aberto no navegador, ele está na chave `gps_auth_token` em **F12 → Aplicativo → Armazenamento local**, na origem do GPS. Cole o valor somente no terminal local quando o script pedir. Na seleção do documento, pressione Enter para listar as ETs e PPUs aprovadas que sua sessão pode consultar.

```powershell
.\.venv\Scripts\python.exe consultar-gps-local.py --gps-url http://127.0.0.1:8000
```

Pergunte, por exemplo, “Qual é o prazo de execução da ET?”. Para terminar, pressione Enter com a pergunta em branco.

Para comparar quantitativos, use o modo abaixo e informe os IDs da ET e da PPU quando solicitado. Digite um número de item ou vários separados por vírgula, como `1.01, 1.02`. A consulta confere o contrato, a revisão de cada documento e o vínculo de cada parcela com a seção 6.

```powershell
.\.venv\Scripts\python.exe consultar-gps-local.py --gps-url http://127.0.0.1:8000 --comparar-quantidade
```

## Conferência do modelo

O perfil resolve o peso na mesma pasta. A Kuma verifica o SHA-256 do peso ao abrir. O SHA-256 esperado de `kuma-unificada-500m-v3.pt` é:

```text
1586964b1bf7f67af02d27d2bdc9b3fefc85626a4eb3cf99cdb17ee2fe036fa7
```
