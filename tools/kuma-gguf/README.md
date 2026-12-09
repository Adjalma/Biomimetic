# Código do Ollama reaproveitado diretamente

`gguf/*.go` são cópias sem modificação do leitor de GGUF do Ollama, revisão
`71716689cea7a39ea61fd0a27d4bb056c65ad001`. Origem e hashes estão em
`UPSTREAM.json`; o aviso MIT está em `LICENSE-OLLAMA`. Não são pesos de modelo.

O código próprio em `cmd/inspect` usa esse componente para validar o arquivo
exportado pelo KUMA, inclusive integridade estrutural dos tensores. O módulo
Go não depende de bibliotecas externas. Não inicia o servidor Ollama, não baixa
modelos e não acessa provedores.

Com Go >= 1.23 instalado:

```sh
GOTOOLCHAIN=local GOPROXY=off go build -o inspect ./cmd/inspect
./inspect ../../data/native-run/model.gguf
```

Ler GGUF não demonstra equivalência numérica de inferência nem especialização
em ET/PPU. Esses testes devem ser registrados separadamente. Não se deve
substituir o motor do GPS só porque a importação dos pesos funciona.
