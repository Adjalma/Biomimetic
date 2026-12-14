"""Open an approved GPS document and ask revision-bound questions locally."""

from argparse import ArgumentParser
from getpass import getpass
import json
from pathlib import Path
from urllib.parse import urlsplit

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import select_gps_snapshot, gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.research_sources import _fetch_json, _gps_root, _require_gps_token, fetch_gps_document
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_pilot import pair_quantity


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--gps-url', required=True, help='Endereço da API local do GPS')
    parser.add_argument('--comparar-quantidade', action='store_true', help='Confronta um item da ET com a PPU')
    args = parser.parse_args()
    if urlsplit(args.gps_url).hostname not in ('localhost', '127.0.0.1', '::1'):
        parser.error('Informe o endereço local do GPS.')

    token = getpass('Token da sessão local do GPS: ').strip()
    _require_gps_token(token)

    def read(identifier):
        return fetch_gps_document(args.gps_url, token, identifier)

    if args.comparar_quantidade:
        specs = {}
        for role in ('et', 'ppu'):
            identifier = input(f'ID da {role.upper()} no GPS: ').strip()
            payload, _ = read(identifier)
            selected = payload.get('document', payload)
            specs[role] = {'document_id': identifier, 'updated_at': selected.get('updated_at'),
                           'document_sha256': gps_document_sha256(selected)}
        selected = input('Item(ns) da ET e da PPU, separados por vírgula: ').split(',')
        items = [item.strip() for item in selected]
        result = pair_quantity(read, {**specs, 'items': items})
        print(result['answer'])
        for row in result.get('items', []):
            for role, evidence in row.get('evidence', {}).items():
                print(f"{role.upper()} · {evidence['quantity']['ref']} · {evidence['quantity']['quote']}")
        return

    doc_id = input('ID da ET ou PPU no GPS (Enter para listar): ').strip()
    if not doc_id:
        payload = _fetch_json(_gps_root(args.gps_url) + '/documents/', token)
        if not isinstance(payload, list):
            raise ValueError('A API do GPS não retornou uma lista de documentos.')
        documents = [row for row in payload if row.get('status') in ('approved', 'published')
                     and row.get('document_type') in ('especificacao_tecnica', 'planilha_precos')]
        if not documents:
            raise ValueError('Não encontrei ET ou PPU aprovada ou publicada nesta sessão.')
        for index, row in enumerate(documents, 1):
            print(f"{index}. {row['document_number']} · {row['title']}")
        selected_number = int(input('Número do documento: '))
        if not 1 <= selected_number <= len(documents):
            raise ValueError('Escolha um número da lista de documentos.')
        doc_id = documents[selected_number - 1]['id']

    payload, source = read(doc_id)
    selected = payload.get('document', payload)
    timestamp = selected.get('updated_at')
    doc, _ = select_gps_snapshot(payload, expected_id=doc_id, expected_updated_at=timestamp, source=source)
    fingerprint = gps_document_sha256(doc)
    profile = Path(__file__).resolve().with_name('perfil-kuma-local.json')
    torch.set_num_threads(2)
    print('Carregando a Kuma 500M v3...')
    runtime = UnifiedKuma.from_profile(profile, json.loads(profile.read_bytes()))
    chat = runtime.open_chat(evidence_parts=({}, {}, []))
    chat.intent_resolver = explicit_gps_contract_route
    pilot = GpsPilot(chat, read)
    followup = None
    print('Documento selecionado. Pressione Enter sem escrever para sair.')

    while question := input('\nPergunta: ').strip():
        result = pilot.answer(doc_id, timestamp, question, followup=followup, expected_document_sha256=fingerprint)
        print(result['answer'])
        for span in (result.get('evidence') or {}).values():
            print(f"Seção ou item {span['ref']} · {span['quote']}")
        for span in result.get('conflicting_references', []):
            print(f"Seção {span['ref']} para revisão · {span['quote']}")
        if result.get('reason') == 'gps_snapshot_mismatch':
            print('A revisão mudou. Abra a consulta novamente para selecionar a revisão atual.')
            break
        followup = result.get('followup')


if __name__ == '__main__':
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        pass
    except (OSError, ValueError) as exc:
        raise SystemExit(f'Não foi possível abrir a consulta: {exc}') from None
