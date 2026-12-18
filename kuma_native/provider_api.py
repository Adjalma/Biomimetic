"""Serve a local Kuma checkpoint through the text API used by the GPS."""

from argparse import ArgumentParser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4
import json
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
import torch
import uvicorn

from .unified import UnifiedKuma


MODEL_ID = "kuma-500m-v3"


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class CompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    messages: list[Message] = Field(min_length=1)
    max_tokens: int = Field(default=256, ge=1)
    temperature: float = Field(default=0.0, ge=0, le=2)
    stream: Literal[False] = False
    reasoning_effort: Literal["none"] = "none"


def format_prompt(messages: list[Message]) -> str:
    """Keep GPS instructions and history in order using Kuma's question format."""
    roles = {"system": "Instruções", "user": "Pergunta", "assistant": "Resposta"}
    lines = [f"{roles[message.role]}: {message.content}" for message in messages]
    return "\n".join([*lines, "Resposta:"])


def api_error(status: int, message: str, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "error": {"message": message, "type": "invalid_request_error" if status < 500 else "server_error",
                  "code": code},
    })


def create_app(profile: Path, *, threads: int = 2, device: str = "cpu") -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = json.loads(profile.read_bytes())
        if settings.get("format") != "kuma-unified-profile-v1" or settings.get("version") != "500m-v3":
            raise ValueError("Use um perfil Kuma 500M v3.")
        torch.set_num_threads(threads)
        app.state.runtime = UnifiedKuma.from_profile(profile, settings, device=device)
        yield

    app = FastAPI(title="Kuma 500M v3", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError):
        return api_error(400, "Envie mensagens de texto e stream=false.", "invalid_request")

    @app.get("/v1/models")
    def models():
        return {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "kuma"}]}

    @app.post("/v1/chat/completions")
    def completions(body: CompletionRequest, request: Request):
        if body.model != MODEL_ID:
            return api_error(404, "Selecione o modelo kuma-500m-v3.", "model_not_found")
        if body.messages[-1].role != "user" or not body.messages[-1].content.strip():
            return api_error(400, "Informe a última mensagem do usuário.", "invalid_messages")

        runtime = request.app.state.runtime
        prompt = format_prompt(body.messages)
        prompt_tokens = len(prompt.encode("utf-8")) + 1
        available = runtime.model.cfg.context - prompt_tokens
        if available < min(128, body.max_tokens):
            return api_error(
                400,
                f"Context length da Kuma excedido. Limite de {runtime.model.cfg.context} tokens de byte "
                f"para instruções, histórico e resposta. O pedido usou {prompt_tokens} antes da resposta.",
                "context_length_exceeded",
            )
        limit = min(body.max_tokens, available)
        with runtime.lock, runtime.model.active("generator"):
            answer, ended = runtime.model.complete(prompt, limit, valid_utf8=True, temperature=body.temperature)
        if not answer.strip():
            return api_error(502, "A Kuma devolveu uma resposta vazia.", "empty_completion")

        completion_tokens = len(answer.encode("utf-8"))
        return {
            "id": f"chatcmpl-{uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": MODEL_ID,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": answer},
                         "finish_reason": "stop" if ended else "length"}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                      "total_tokens": prompt_tokens + completion_tokens},
        }

    return app


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=Path("perfil-kuma-local.json"))
    parser.add_argument("--port", type=int, default=11435)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads deve ser maior que zero.")
    if not 1 <= args.port <= 65535:
        parser.error("--port deve estar entre 1 e 65535.")
    uvicorn.run(create_app(args.profile, threads=args.threads, device=args.device), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
