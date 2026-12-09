"""Piloto supervisionado em minibatches, uma GPU/CPU, com retomada de estado.

Não é pré-treinamento massivo nem carrega PDFs brutos. Consome exemplos JSONL
já preparados e verificados; mantém arquitetura fixa durante cada execução.
"""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import time

import torch
from torch.nn import functional as F

from .data import Example, batch, read_examples
from .model import ByteCodec, ModelConfig, NativeLM


@dataclass(frozen=True)
class PilotConfig:
    batch_size: int = 2
    accumulation: int = 4
    learning_rate: float = 0.001
    seed: int = 42
    checkpoint_every: int = 50

    def __post_init__(self):
        if (min(self.batch_size, self.accumulation, self.checkpoint_every) < 1
                or not math.isfinite(self.learning_rate) or self.learning_rate <= 0):
            raise ValueError("Configuração de piloto inválida")


@torch.no_grad()
def validation_loss(model: NativeLM, examples: list[Example], batch_size: int,
                    forward_model=None, fp16: bool = False) -> dict:
    if not examples or any(e.split != "validation" or e.role != "query" for e in examples):
        raise ValueError("Validação deve usar somente query de validation")
    training = model.training
    total, count = 0., 0
    try:
        model.eval()
        for start in range(0, len(examples), batch_size):
            x, y = batch(examples[start:start + batch_size], model.cfg.context, next(model.parameters()).device)
            with torch.autocast(device_type=next(model.parameters()).device.type, dtype=torch.float16, enabled=fp16):
                logits = (forward_model or model)(x)
                value = F.cross_entropy(logits.flatten(0, 1), y.flatten(), ignore_index=-100, reduction="sum")
            if not torch.isfinite(value):
                raise ValueError("Perda de validação não finita")
            total += float(value)
            count += int((y != -100).sum())
    finally:
        model.train(training)
    return {"query_loss": total / count, "target_tokens": count, "examples": len(examples)}


def train(dataset: Path, source_root: Path, output: Path, model_config: ModelConfig,
          config: PilotConfig = PilotConfig(), total_steps: int = 100,
          device: str = "cpu", resume: Path | None = None,
          allow_synthetic: bool = False, precision: str = "fp32",
          data_parallel: bool = False, max_seconds: float | None = None) -> dict:
    """Total_steps é o destino absoluto, inclusive ao retomar; saída sempre nova."""
    if total_steps < 1 or device not in {"cpu", "cuda"}:
        raise ValueError("Passos positivos; dispositivo cpu ou cuda")
    if max_seconds is not None and (not math.isfinite(max_seconds) or max_seconds <= 0):
        raise ValueError("Limite de tempo deve ser finito e positivo")
    if device == "cuda" and not torch.cuda.is_available():
        raise ValueError("GPU CUDA solicitada e indisponível; sem fallback silencioso")
    if precision not in {"fp32", "fp16"} or (precision == "fp16" and device != "cuda"):
        raise ValueError("FP16 requer CUDA; CPU usa FP32")
    gpu_count = min(2, torch.cuda.device_count()) if device == "cuda" and data_parallel else (1 if device == "cuda" else 0)
    if data_parallel and (gpu_count < 2 or config.batch_size < 2):
        raise ValueError("Paralelismo exige duas GPUs CUDA e batch_size >= 2")
    examples = read_examples(dataset, source_root, allow_synthetic)
    support = [e for e in examples if e.split == "train" and e.role == "support"]
    validation = [e for e in examples if e.split == "validation" and e.role == "query"]
    if not support or not validation:
        raise ValueError("Treino support e validação query são obrigatórios")
    for e in support + validation:
        if len(ByteCodec.encode(e.prompt)) + len(ByteCodec.encode(e.target)) + 1 > model_config.context:
            raise ValueError(f"Exemplo {e.id} excede contexto; não será truncado")
    digest = sha256(dataset.read_bytes()).hexdigest()
    torch.manual_seed(config.seed)
    if device == "cuda":
        torch.cuda.manual_seed_all(config.seed)
        for gpu in range(gpu_count):
            torch.cuda.reset_peak_memory_stats(gpu)
    model = NativeLM(model_config).to(device)
    forward_model = torch.nn.DataParallel(model, device_ids=[0, 1]) if data_parallel else model
    optimizer = torch.optim.AdamW(model.parameters(), lr=config.learning_rate, weight_decay=.01)
    scaler = torch.amp.GradScaler("cuda", enabled=precision == "fp16")
    sampler = torch.Generator(device="cpu").manual_seed(config.seed)
    start_step = 0
    optimizer_updates = 0
    if resume:
        state = torch.load(resume, map_location="cpu", weights_only=True)
        if (state.get("pilot_format") != 1 or state["dataset_sha256"] != digest
                or state["config"] != asdict(model_config) or state["pilot_config"] != asdict(config)
                or state["device"] != device or state["precision"] != precision or state["gpu_count"] != gpu_count):
            raise ValueError("Checkpoint incompatível: dataset, configuração ou dispositivo divergente")
        model.load_state_dict(state["weights"], strict=True)
        if not all(torch.isfinite(p).all() for p in model.parameters()):
            raise ValueError("Checkpoint com pesos não finitos")
        optimizer.load_state_dict(state["optimizer"])
        scaler.load_state_dict(state["scaler"])
        sampler.set_state(state["sampler_rng"])
        torch.set_rng_state(state["torch_rng"])
        if device == "cuda":
            torch.cuda.set_rng_state_all(state["cuda_rng"])
        start_step = state["step"]
        optimizer_updates = state["optimizer_updates"]
        if total_steps <= start_step:
            raise ValueError("Destino de passos deve superar o checkpoint")
    output.mkdir(parents=True, exist_ok=False)
    initial = validation_loss(model, validation, config.batch_size, forward_model, precision == "fp16")
    started = time.monotonic()
    records, checkpoint = [], None
    for step in range(start_step + 1, total_steps + 1):
        model.train()
        optimizer.zero_grad(set_to_none=True)
        train_loss = 0.
        for _ in range(config.accumulation):
            indices = torch.randint(len(support), (config.batch_size,), generator=sampler).tolist()
            x, y = batch([support[i] for i in indices], model.cfg.context, device)
            with torch.autocast(device_type=device, dtype=torch.float16, enabled=precision == "fp16"):
                value = F.cross_entropy(forward_model(x).flatten(0, 1), y.flatten(), ignore_index=-100)
            if not torch.isfinite(value):
                raise ValueError("Perda de treino não finita; usar último checkpoint íntegro")
            scaler.scale(value / config.accumulation).backward()
            train_loss += float(value.detach()) / config.accumulation
        scaler.unscale_(optimizer)
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=precision != "fp16")
        old_scale = scaler.get_scale()
        scaler.step(optimizer)
        scaler.update()
        optimizer_updates += int(scaler.get_scale() >= old_scale)
        time_limit = max_seconds is not None and time.monotonic() - started >= max_seconds
        if step % config.checkpoint_every == 0 or step == total_steps or time_limit:
            metrics = validation_loss(model, validation, config.batch_size, forward_model, precision == "fp16")
            record = {"step": step, "optimizer_updates": optimizer_updates,
                      "train_loss": train_loss, "validation": metrics, "scale": scaler.get_scale()}
            records.append(record)
            checkpoint = output / f"step-{step:07d}.pt"
            payload = {"pilot_format": 1, "config": asdict(model.cfg), "weights": model.state_dict(),
                       "metadata": {"format": 1, "production_ready": False, "pretrained_weights": False},
                       "pilot_config": asdict(config), "optimizer": optimizer.state_dict(),
                       "step": step, "dataset_sha256": digest, "device": device,
                       "precision": precision, "gpu_count": gpu_count, "scaler": scaler.state_dict(),
                       "optimizer_updates": optimizer_updates,
                       "sampler_rng": sampler.get_state(), "torch_rng": torch.get_rng_state(),
                       "cuda_rng": [torch.cuda.get_rng_state(i) for i in range(gpu_count)]}
            temporary = checkpoint.with_suffix(".tmp")
            torch.save(payload, temporary)
            temporary.replace(checkpoint)
            # Append com flush via fechamento: progresso útil mesmo com interrupção posterior.
            with (output / "metrics.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record) + "\n")
            print(json.dumps(record), flush=True)
        if time_limit:
            break
    model.save(output / "model.pt", {"dataset_sha256": digest, "method": "pilot-adamw", "steps": step})
    report = {"model": "KUMA", "production_ready": False, "test_used": False,
              "device": device, "torch_version": str(torch.__version__),
              "precision": precision, "gpu_count": gpu_count, "optimizer_updates": optimizer_updates,
              "parameters": sum(p.numel() for p in model.parameters()),
              "dataset_sha256": digest, "parent_checkpoint_sha256": sha256(resume.read_bytes()).hexdigest() if resume else None,
              "config": asdict(model.cfg), "pilot_config": asdict(config),
              "start_step": start_step, "total_steps": step, "requested_total_steps": total_steps,
              "stopped_by_time_limit": time_limit, "initial_validation": initial,
              "final_validation": records[-1]["validation"], "last_checkpoint": checkpoint.name,
              "cuda_peak_allocated_bytes": torch.cuda.max_memory_allocated() if device == "cuda" else None,
              "cuda_peak_allocated_bytes_by_device": [torch.cuda.max_memory_allocated(i) for i in range(gpu_count)],
              "elapsed_seconds": time.monotonic() - started}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
