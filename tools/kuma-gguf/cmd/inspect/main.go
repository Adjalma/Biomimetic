// Inspeção offline usando o código GGUF do Ollama, com licença preservada.
package main

import (
	"encoding/json"
	"fmt"
	"os"

	"kuma.local/gguf-tools/gguf"
)

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "uso: inspect modelo.gguf")
		os.Exit(2)
	}
	metadata, err := gguf.ReadFileMetadata(os.Args[1], -1)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	err = json.NewEncoder(os.Stdout).Encode(map[string]any{
		"architecture":     metadata.Architecture(),
		"parameters":       metadata.ParameterCount(),
		"tensors":          metadata.NumTensors(),
		"context":          metadata.ContextLength(),
		"production_ready": false,
	})
	if err != nil {
		os.Exit(1)
	}
}
