"""Serve a local Kuma checkpoint through the text API used by the GPS."""

from argparse import ArgumentParser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4
import json
import logging
import time

from anyio import CapacityLimiter, from_thread, to_thread
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
import torch
from torch.nn.functional import normalize
import uvicorn

from .unified import UnifiedKuma
from .document_evidence import DocumentReview
from .evidence_learning import features
from .gps_audit_policy import AuditPolicy, apply_audit_policy, load_audit_policies, select_audit_policy
from .gps_clause_draft import draft_gps_clause
from .gps_context_plan import ContextBudgetError, plan_gps_context
from .gps_demand_review import draft_review_packets, review_packets
from .gps_evidence_prose import prose_prompt, select_style
from .gps_focused_audit import focused_gps_audit
from .gps_finding_writer import quantity_explanation
from .gps_contract import ET_SECTION_CODES, _item_fields, confirmed_gps_unit
from .gps_interview import FIELDS as INTERVIEW_FIELDS
from .gps_long_demand import draft_long_demand
from .gps_public_tender import read_public_tender, render_public_tender_prose
from .gps_tender_files import MAX_TENDER_FILE_BYTES, read_tender_files
from .gps_opinion_writer import RANK, ROUTES, WORDING, checked_opinion, generate_opinions, opinion_prompt
from .conditioned_procedure import ConditionedProcedure
from .gps_ppu_preview import preview_gps_ppu
from .gps_parcel import extract_gps_parcel
from .verified_quantities import read_quantity


MODEL_ID = "kuma-500m-v3"
EMBEDDING_FORMAT = "kuma-encoder-mean-last-v1"
logger = logging.getLogger(__name__)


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


class EmbeddingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    input: str | list[str] = Field(min_length=1)


class ContextPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=8192)
    task: str = Field(min_length=1, max_length=1024)
    source: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=2_000_000)
    output_tokens: int = Field(600, ge=1)


class ParcelSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=128)
    updated_at: str = Field(min_length=1, max_length=64)
    document_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ETRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any]
    source: ParcelSource


class ParcelRequest(ETRevisionRequest):
    item: str = Field(min_length=1, max_length=32)


class FocusedAuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    et: ETRevisionRequest
    ppu: ETRevisionRequest
    family: str = Field(default='revisão técnica', min_length=1, max_length=80, pattern=r'^[^\[\]\r\n]+$')


class SourceQuantity(BaseModel):
    itemNumber: str
    unit: str
    quantity: str


class TenderAuditBasis(BaseModel):
    policy: AuditPolicy
    global_service: bool
    items: list[SourceQuantity] = Field(min_length=1, max_length=1000)


class AuditOpinionsRequest(FocusedAuditRequest):
    procedures_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    tender_basis: TenderAuditBasis | None = None
    interview_items: list[SourceQuantity] | None = Field(default=None, min_length=1, max_length=1000)
    structured_draft: bool = False
    catalog_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


class LongDemandRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    message: str = Field(min_length=1, max_length=2_000_000)
    contract: str = Field(min_length=1, max_length=100)
    family: str = Field(min_length=1, max_length=80, pattern=r'^[^\[\]\r\n]+$')
    confirmed_sections: dict[Literal['1', '2', '3', '4', '5', '7', '8', '9', '10', '11', '12', '13'], str] = Field(default_factory=dict)
    include_opinions: bool = True
    confirmed_scope: str | None = Field(default=None, min_length=1, max_length=40_000)


class TenderAttachment(BaseModel):
    model_config = ConfigDict(extra='forbid')

    source: str = Field(min_length=1, max_length=210)
    text: str = Field(min_length=1, max_length=2_000_000)


class PublicTenderRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    family: Literal['calibração', 'drenagem']
    contract: str = Field(min_length=1, max_length=100)
    documents: dict[Literal['edital', 'revisao', 'tecnico'], TenderAttachment]
    records: list[dict[str, Any]] = Field(min_length=1, max_length=1000)
    items_source: str = Field(min_length=1, max_length=210)
    write_explanations: bool = True


def count_context(instruction, user):
    messages = [Message(role='system', content=instruction), Message(role='user', content=user)]
    return len(format_prompt(messages).encode('utf-8')) + 1


def audit_version(source: ParcelSource):
    return {"expected_id": source.id, "expected_updated_at": source.updated_at,
            "expected_document_sha256": source.document_sha256, "source": source.id}


def _check_source_quantities(items: list[SourceQuantity], ppu, packets, *, source: str):
    confirmed = {item.itemNumber: item for item in items}
    expected = {key: (confirmed_gps_unit(item.unit), read_quantity(item.quantity, 'pt-BR').value)
                for key, item in confirmed.items()}
    observed = {str(key): fields for key, fields in _item_fields(ppu['content'], 'PPU').items()}
    actual = {key: (confirmed_gps_unit(fields['unit'].text), read_quantity(fields['quantity'].text, 'pt-BR').value)
              if 'quantity' in fields else (None, None) for key, fields in observed.items()}
    if (len(expected) == len(items) and expected == actual
            and all(unit is not None and amount is not None for unit, amount in expected.values())):
        return
    affected = sorted(key for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key)
                      or None in expected.get(key, ()))
    detail = f'A PPU diverge {source}: ' + (', '.join(affected[:20]) or 'numeração ou unidade inválida') + '.'
    evidence = []
    if affected:
        key = affected[0]
        if item := confirmed.get(key):
            evidence.extend({'source': source, 'ref': f'Item {key} / {field}', 'quote': quote}
                            for field, quote in (('quantidade', item.quantity), ('unidade', item.unit)))
        evidence.extend({'source': span.source, 'ref': span.ref, 'quote': span.quote}
                        for span in observed.get(key, {}).values())
    for index, key in ((1, 'vinculos'), (4, 'coerencia')):
        criterion = next(row for row in packets[index]['criteria'] if row['id'] == key)
        previous = criterion['conclusion'] + ' ' if criterion['result'] == 'finding' else ''
        previous_evidence = criterion['evidence'] if previous else []
        criterion.update(result='finding', severity='ALTA', conclusion=previous + detail,
                         evidence=previous_evidence + evidence)
    packets[1]['checks_passed'] = False


def _render_evidence_notes(packets):
    for route, packet in enumerate(packets):
        finding = next((row for row in packet.get('criteria', ()) if row['result'] == 'finding'), None)
        if finding:
            evidence = finding['evidence']
            if evidence:
                packet['evidence'] = evidence[0]
                quotes = ' / '.join(f"“{quote}”" for quote in dict.fromkeys(span['quote'] for span in evidence))
                packet['explanation'] = f"{finding['conclusion']} Evidência: {quotes}"
            else:
                packet['explanation'] = None
            continue
        evidence = packet.get('evidence')
        if evidence and packet['status'] == 'partial':
            packet['explanation'] = f"A análise ainda tem critérios pendentes. Trecho examinado: “{evidence['quote']}”"
        elif evidence:
            packet['explanation'] = checked_opinion(route, WORDING[route], evidence['quote'])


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


async def run_inference(request: Request, operation, *args):
    # Borrow from a dedicated slot before starting a worker. Queued inference
    # must not exhaust Starlette's worker pool for the evidence routes.
    def connected_inference():
        if from_thread.run(request.is_disconnected):
            return None
        return operation(*args)

    return await to_thread.run_sync(connected_inference, limiter=request.app.state.inference_slot)


def create_app(profile: Path, *, threads: int = 2, device: str = "cpu", experimental_finding_writer: Path | None = None,
               experimental_opinion_writer: Path | None = None, audit_policy: Path | list[Path] | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = json.loads(profile.read_bytes())
        if settings.get("format") != "kuma-unified-profile-v1" or settings.get("version") != "500m-v3":
            raise ValueError("Use um perfil Kuma 500M v3.")
        torch.set_num_threads(threads)
        app.state.runtime = UnifiedKuma.from_profile(profile, settings, device=device)
        app.state.checkpoint_sha256 = settings["checkpoint_sha256"]
        app.state.inference_slot = CapacityLimiter(1)
        app.state.finding_writer = None
        app.state.opinion_writer = None
        paths = [audit_policy] if isinstance(audit_policy, Path) else audit_policy or []
        app.state.audit_policies = load_audit_policies(paths)
        if experimental_finding_writer:
            model = app.state.runtime.model
            payload = torch.load(experimental_finding_writer, map_location='cpu', weights_only=True)
            if payload['checkpoint_sha256'] != settings['checkpoint_sha256']:
                raise ValueError('O redator experimental pertence a outro checkpoint.')
            writer = ConditionedProcedure(model.norm, model.cfg.width, 48, (0, 1, 2))
            writer.load_state_dict(payload['weights'], strict=True)
            app.state.finding_writer = writer.to(model.embedding.weight).eval().requires_grad_(False)
        if experimental_opinion_writer:
            model = app.state.runtime.model
            payload = torch.load(experimental_opinion_writer, map_location='cpu', weights_only=True)
            if payload['checkpoint_sha256'] != settings['checkpoint_sha256']:
                raise ValueError('O redator de pareceres pertence a outro checkpoint.')
            writer = ConditionedProcedure(model.norm, model.cfg.width, RANK, ROUTES)
            writer.load_state_dict(payload['weights'], strict=True)
            app.state.opinion_writer = writer.to(model.embedding.weight).eval().requires_grad_(False)
        yield

    app = FastAPI(title="Kuma 500M v3", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError):
        return api_error(400, "Os campos informados não seguem o esquema da API da Kuma.", "invalid_request")

    def embedding_space(request: Request) -> str:
        return f"{EMBEDDING_FORMAT}:{request.app.state.checkpoint_sha256}"

    @app.get("/v1/models")
    def models(request: Request):
        return {"object": "list", "data": [{
            "id": MODEL_ID, "object": "model", "owned_by": "kuma",
            "embedding_space": embedding_space(request),
        }]}

    def encode_text(runtime: UnifiedKuma, item: str) -> list[float]:
        with runtime.lock, runtime.model.active("encoder"), torch.inference_mode():
            hidden = features(runtime.model, item)
            return normalize(torch.cat((hidden.mean(0), hidden[-1])), dim=0).tolist()

    @app.post("/v1/embeddings")
    async def embeddings(body: EmbeddingRequest, request: Request):
        if body.model != MODEL_ID:
            return api_error(404, "Selecione o modelo kuma-500m-v3.", "model_not_found")
        inputs = [body.input] if isinstance(body.input, str) else body.input
        if len(inputs) > 32 or any(not item.strip() for item in inputs):
            return api_error(400, "Envie de 1 a 32 textos não vazios.", "invalid_input")
        runtime = request.app.state.runtime
        sizes = [len(item.encode("utf-8")) + 1 for item in inputs]
        if max(sizes) > runtime.model.cfg.context:
            return api_error(400, "Um texto excede a janela do encoder.", "context_length_exceeded")
        data = []
        for index, item in enumerate(inputs):
            vector = await run_inference(request, encode_text, runtime, item)
            if vector is None:
                return api_error(499, "A chamada foi cancelada antes da inferência.", "request_cancelled")
            data.append({"object": "embedding", "index": index, "embedding": vector})
        return {"object": "list", "data": data, "model": MODEL_ID,
                "embedding_space": embedding_space(request),
                "usage": {"prompt_tokens": sum(sizes), "total_tokens": sum(sizes)}}

    def run_et_operation(body: ETRevisionRequest, operation, **fields):
        try:
            return operation(body.document, et_version=audit_version(body.source), **fields)
        except DocumentReview as error:
            return api_error(409, "Revise a parcela ou a versão da ET selecionada.", str(error))

    @app.post("/v1/gps/et/parcel")
    def parcel(body: ParcelRequest):
        return run_et_operation(body, extract_gps_parcel, item=body.item)

    @app.post("/v1/gps/et/clause")
    def clause(body: ParcelRequest):
        return run_et_operation(body, draft_gps_clause, item=body.item)

    @app.post("/v1/gps/et/ppu-preview")
    def ppu_preview(body: ETRevisionRequest):
        return run_et_operation(body, preview_gps_ppu)

    @app.post("/v1/gps/audit/focused")
    async def focused_audit(body: FocusedAuditRequest, request: Request):
        try:
            result = await to_thread.run_sync(lambda: focused_gps_audit(
                body.et.document, body.ppu.document, et_version=audit_version(body.et.source),
                ppu_version=audit_version(body.ppu.source)))
        except DocumentReview as error:
            return api_error(409, "Confirme a origem e a revisão da ET e da PPU.", str(error))
        writer = request.app.state.finding_writer
        if writer:
            for finding in result['findings']:
                if finding['calculation']:
                    finding['explanation'] = await run_inference(request, quantity_explanation,
                        request.app.state.runtime, writer, finding['calculation'], body.family)
        return result

    @app.post('/v1/gps/demand/draft')
    async def long_demand(body: LongDemandRequest, request: Request):
        runtime = request.app.state.runtime
        started = time.perf_counter()
        try:
            draft = await to_thread.run_sync(lambda: draft_long_demand(
                body.message, contract=body.contract, context=runtime.model.cfg.context,
                count=count_context, confirmed_sections=body.confirmed_sections, confirmed_scope=body.confirmed_scope))
            drafted = time.perf_counter()
            packets = await to_thread.run_sync(draft_review_packets, draft) if body.include_opinions else None
        except (DocumentReview, ValueError) as error:
            return api_error(400, 'A demanda precisa de revisão antes da minuta local.', str(error))
        checked = time.perf_counter()
        if packets:
            await explain_packets(request, packets, body.family)
        questions = {number: INTERVIEW_FIELDS[field][1] for number in draft['pending']
                     if number.isdecimal() and (field := {'2': 'objectDescription', '5': 'serviceLocation',
                         '9': 'serviceDuration'}.get(number, ET_SECTION_CODES[int(number)-1])) in INTERVIEW_FIELDS}
        if '11' in questions:
            questions['11'] = ('Qual comprovante deve ser conferido no aceite de cada entrega? '
                               'Se for comum, informe em uma linha. Se variar por parcela, use uma linha por item '
                               'no formato “6.1: comprovante”, seguindo a ordem das entregas.')
        if 'declared_parcel_list' in draft['pending'] and not draft['unresolved']:
            questions['declared_parcel_list'] = 'Quais entregas terão medição própria? Informe a quantidade, a unidade e a descrição de cada serviço.'
        return {**draft, 'opinions': packets or [], 'questions': questions, 'timing_ms': {
            'draft': round((drafted - started) * 1000, 2), 'evidence_checks': round((checked - drafted) * 1000, 2),
            'writer_batch': round((time.perf_counter() - checked) * 1000, 2)}}

    async def explain_packets(request, packets, family):
        writer = request.app.state.opinion_writer
        routes = [route for route, packet in enumerate(packets) if packet['evidence']]
        if writer is None or not routes:
            return
        prompts = [opinion_prompt(route, family, packets[route]['result']) for route in routes]
        raw = await run_inference(request, generate_opinions, request.app.state.runtime, writer, prompts, routes)
        if raw is not None:
            for route, text in zip(routes, raw, strict=True):
                packet = packets[route]
                packet['explanation'] = checked_opinion(route, text, packet['evidence']['quote'])

    async def audit_public_tender(request, arguments, *, write_explanations, started, experimental_writer=False):
        context = request.app.state.runtime.model.cfg.context
        try:
            draft = await to_thread.run_sync(lambda: read_public_tender(**arguments, context=context,
                                                                        count=count_context))
        except DocumentReview as error:
            return api_error(422, 'O edital ou um anexo requer conferência antes de gerar a minuta.', str(error))
        checked = time.perf_counter()
        if write_explanations:
            if experimental_writer:
                await explain_packets(request, draft['opinions'], arguments['family'])
            else:
                _render_evidence_notes(draft['opinions'])
        draft['timing_ms'] = {'read_draft_and_checks': round((checked - started) * 1000, 2),
                              'writer': round((time.perf_counter() - checked) * 1000, 2)}
        return draft

    @app.post('/v1/gps/demand/public-tender')
    async def public_tender(body: PublicTenderRequest, request: Request):
        return await audit_public_tender(request, body.model_dump(exclude={'write_explanations'}),
                                         write_explanations=body.write_explanations, started=time.perf_counter(),
                                         experimental_writer=True)

    @app.post('/v1/gps/demand/public-tender/files')
    async def public_tender_files(request: Request, files: list[UploadFile] = File(...), evidence_prose: bool = False):
        started = time.perf_counter()
        if not 3 <= len(files) <= 4:
            return api_error(422, 'Envie o edital, a revisão e os itens do PNCP, junto ao termo de referência quando separado.',
                             'tender_file_count')
        binaries = [await file.read(MAX_TENDER_FILE_BYTES + 1) for file in files]
        if any(len(data) > MAX_TENDER_FILE_BYTES for data in binaries):
            return api_error(413, 'O anexo ultrapassa 10 MB.', 'tender_file_too_large')
        try:
            arguments = await to_thread.run_sync(read_tender_files, binaries)
        except DocumentReview as error:
            message = ('Instale o Poppler e disponibilize pdftotext no PATH da Kuma.'
                       if str(error) == 'tender_pdf_extractor_unavailable' else
                       'Os arquivos não correspondem a um pacote com revisão validada.')
            return api_error(422, message, str(error))
        extracted = time.perf_counter()
        result = await audit_public_tender(request, arguments, write_explanations=not evidence_prose, started=extracted)
        if isinstance(result, dict):
            if evidence_prose:
                prompt = prose_prompt(result['et']['content']['sections'])
                writing_started = time.perf_counter()
                style = await run_inference(request, select_style, request.app.state.runtime, prompt)
                if style is None:
                    return api_error(499, 'A chamada foi cancelada antes da redação.', 'request_cancelled')
                await to_thread.run_sync(render_public_tender_prose, result, style)
                written = time.perf_counter()
                _render_evidence_notes(result['opinions'])
                result['timing_ms']['evidence_prose'] = round((written - writing_started) * 1000, 2)
                result['timing_ms']['writer'] = round((time.perf_counter() - written) * 1000, 2)
            result['tender'] = {'family': arguments['family'], 'contract': arguments['contract']}
            result['timing_ms']['file_extraction'] = round((extracted - started) * 1000, 2)
        return result

    @app.post('/v1/gps/audit/opinions')
    async def evidence_opinions(body: AuditOpinionsRequest, request: Request):
        started = time.perf_counter()
        basis = body.tender_basis
        et_content = body.et.document.get('content')
        contract = et_content.get('contract_number') if isinstance(et_content, dict) else None
        if basis and (basis.policy.contract != contract or basis.policy.family != body.family or
                      basis.policy.digest != body.procedures_sha256):
            return api_error(409, 'A fonte do edital não corresponde à versão auditada.', 'tender_revision_conflict')
        try:
            packets = await to_thread.run_sync(lambda: review_packets(
                body.et.document, body.ppu.document, et_version=audit_version(body.et.source),
                ppu_version=audit_version(body.ppu.source), global_service=bool(basis and basis.global_service)))
        except DocumentReview as error:
            return api_error(409, 'Confirme a origem e a revisão da ET e da PPU.', str(error))
        policy = basis.policy if basis else select_audit_policy(request.app.state.audit_policies, body.procedures_sha256,
                                                               body.family, contract)
        catalog_policy = request.app.state.audit_policies.get((body.catalog_sha256, body.family, contract)) if basis else None
        if basis:
            _check_source_quantities(basis.items, body.ppu.document, packets, source='dos itens publicados no PNCP')
        elif body.interview_items:
            _check_source_quantities(body.interview_items, body.ppu.document, packets,
                                     source='dos quantitativos confirmados na entrevista')
        if policy:
            await to_thread.run_sync(lambda: apply_audit_policy(policy, body.et.document, packets, catalog_policy=catalog_policy))
        elif body.structured_draft:
            for packet in packets:
                packet['pending'] = [row['title'] for row in packet['criteria'] if row['result'] == 'pending']
                packet['status'] = 'partial' if packet['pending'] else 'complete'
        checked = time.perf_counter()
        if basis or body.structured_draft:
            _render_evidence_notes(packets)
        else:
            await explain_packets(request, packets, body.family)
        return {'opinions': packets, 'policy_sha256': policy.digest if policy else None,
                'structured_checks': body.structured_draft and not basis and not policy,
                'catalog_policy_sha256': catalog_policy.digest if catalog_policy else None,
                'timing_ms': {'checks': round((checked - started) * 1000, 2),
                'writer': round((time.perf_counter() - checked) * 1000, 2)}}

    @app.post("/v1/gps/context/plan")
    def context_plan(body: ContextPlanRequest, request: Request):
        context = request.app.state.runtime.model.cfg.context
        try:
            parts = plan_gps_context(**body.model_dump(), context=context, count=count_context)
        except ContextBudgetError as error:
            return api_error(400, str(error), "context_length_exceeded")
        except ValueError as error:
            return api_error(400, str(error), "invalid_input")
        return {"context": context, "output_tokens": body.output_tokens, "parts": parts}

    def infer(runtime, prompt, limit, temperature, preallocate_cache):
        with runtime.lock, runtime.model.active("generator"):
            started = time.perf_counter()
            answer, ended = runtime.model.complete(prompt, limit, valid_utf8=True, temperature=temperature,
                                                   preallocate_cache=preallocate_cache)
        return answer, ended, started, time.perf_counter()

    @app.post("/v1/chat/completions")
    async def completions(body: CompletionRequest, request: Request):
        if body.model != MODEL_ID:
            return api_error(404, "Selecione o modelo kuma-500m-v3.", "model_not_found")
        if body.messages[-1].role != "user" or not body.messages[-1].content.strip():
            return api_error(400, "Informe a última mensagem do usuário.", "invalid_messages")

        runtime = request.app.state.runtime
        received = time.perf_counter()
        prompt = format_prompt(body.messages)
        prompt_tokens = len(prompt.encode("utf-8")) + 1
        available = runtime.model.cfg.context - prompt_tokens
        if available < min(128, body.max_tokens):
            logger.info("kuma_completion model=%s checkpoint=%s input=%d requested=%d context=%d outcome=context_limit",
                        MODEL_ID, request.app.state.checkpoint_sha256, prompt_tokens, body.max_tokens,
                        runtime.model.cfg.context)
            return api_error(
                400,
                f"Context length da Kuma excedido. Limite de {runtime.model.cfg.context} tokens de byte "
                f"para instruções, histórico e resposta. O pedido usou {prompt_tokens} antes da resposta.",
                "context_length_exceeded",
            )
        limit = min(body.max_tokens, available)
        result = await run_inference(
            request, infer, runtime, prompt, limit, body.temperature, prompt_tokens >= 1024,
        )
        if result is None:
            return api_error(499, "A chamada foi cancelada antes da inferência.", "request_cancelled")
        answer, ended, inference_started, inference_finished = result
        completion_tokens = len(answer.encode("utf-8"))
        finish_reason = ("stop" if ended else "length") if answer.strip() else "empty"
        logger.info(
            "kuma_completion model=%s checkpoint=%s input=%d requested=%d output=%d budget=%d "
            "queue_ms=%.0f inference_ms=%.0f outcome=%s",
            MODEL_ID, request.app.state.checkpoint_sha256, prompt_tokens, body.max_tokens, completion_tokens,
            limit, (inference_started - received) * 1000, (inference_finished - inference_started) * 1000,
            finish_reason,
        )
        if not answer.strip():
            return api_error(502, "A Kuma devolveu uma resposta vazia.", "empty_completion")

        return {
            "id": f"chatcmpl-{uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": MODEL_ID,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": answer},
                         "finish_reason": finish_reason}],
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
    parser.add_argument("--experimental-finding-writer", type=Path)
    parser.add_argument('--experimental-opinion-writer', type=Path)
    parser.add_argument('--audit-policy', type=Path, action='append', help='Política local por demanda ou família. Repita para carregar várias.')
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads deve ser maior que zero.")
    if not 1 <= args.port <= 65535:
        parser.error("--port deve estar entre 1 e 65535.")
    logger.setLevel(logging.INFO)
    logger.addHandler(logging.StreamHandler())
    uvicorn.run(create_app(args.profile, threads=args.threads, device=args.device,
                          experimental_finding_writer=args.experimental_finding_writer,
                          experimental_opinion_writer=args.experimental_opinion_writer,
                          audit_policy=args.audit_policy), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
