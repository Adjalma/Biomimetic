"""Piloto local de criação de ET e PPU com uma ET histórica selecionada no GPS."""

from argparse import ArgumentParser
from copy import deepcopy
from datetime import datetime, timezone
from getpass import getpass
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from uuid import uuid4

import torch

from kuma_native.gps_contract import ET_SECTION_CODES, gps_document_sha256, gps_sections, select_gps_snapshot
from kuma_native.gps_draft import load_gps_draft
from kuma_native.gps_interview import FIELDS, recommend_interview_action
from kuma_native.gps_interview_checkpoint import save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.research_sources import _fetch_json, _gps_root, _require_gps_token, fetch_gps_document
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_interview_writer import write_interview
from tools.kuma_technical_draft import clauses, unified_draft


ET_TYPES = ('ET', 'especificacao_tecnica')
APPROVED = ('approved', 'published')
FIELDS_BY_SECTION = {'scope': 'objectDescription', 'location': 'serviceLocation', 'schedule': 'serviceDuration'}
PROFILE = Path(__file__).resolve().with_name('perfil-kuma-local.json')


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    data = json.dumps(value, indent=2, ensure_ascii=False)
    with path.open('x', encoding='utf-8') as stream:
        stream.write(data + '\n')


def ask_required(question):
    value = input(question).strip()
    if not value:
        raise ValueError('Preencha o campo solicitado antes de continuar.')
    return value


def historic_et(url, identifier):
    if urlsplit(url).hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Informe o endereço local da API do GPS.')
    token = getpass('Token da sessão local do GPS: ').strip()
    _require_gps_token(token)
    if not identifier:
        records = _fetch_json(_gps_root(url) + '/documents/', token)
        if not isinstance(records, list):
            raise ValueError('A API do GPS não retornou uma lista de documentos.')
        entries = [row for row in records if row.get('document_type') in ET_TYPES and row.get('status') in APPROVED]
        if not entries:
            raise ValueError('Esta sessão não encontrou ETs aprovadas ou publicadas no GPS.')
        for index, row in enumerate(entries, 1):
            print(f"{index}. {row['document_number']} · {row['title']}")
        selected = int(ask_required('Número da ET de referência: '))
        if not 1 <= selected <= len(entries):
            raise ValueError('Escolha uma ET da lista.')
        identifier = entries[selected - 1]['id']
    payload, source = fetch_gps_document(url, token, identifier)
    document = payload.get('document', payload)
    document, snapshot = select_gps_snapshot(
        payload, expected_id=identifier, expected_updated_at=document.get('updated_at'), source=source,
        expected_document_sha256=gps_document_sha256(document),
    )
    if document['document_type'] not in ET_TYPES:
        raise ValueError('Selecione uma ET aprovada ou publicada como referência.')
    return document, snapshot


def interview(historic, snapshot, object_description):
    by_number = {}
    for number, section in gps_sections(historic['content']):
        content = section.get('content')
        if isinstance(content, str) and content.strip() and section.get('status') in (None, 'complete', *APPROVED):
            by_number.setdefault(number, set()).add(content.strip())
    context = {'family': object_description}
    state = {'context': context, 'checklist': [], 'fields': {}}
    print('\nResponda com o conteúdo confirmado para a demanda atual.')
    print('Use /usar para confirmar o trecho histórico exibido ou Enter para deixar a seção pendente.')
    print('Para itens, use: Item 2.04: Serviço: descrição; Unidade: lote; Quantidade: 3')
    print(r'Use \n para separar linhas na mesma resposta.')
    for index, section in enumerate(ET_SECTION_CODES, 1):
        number = str(index)
        field = FIELDS_BY_SECTION.get(section, section)
        state['checklist'].append(field)
        values = by_number.get(number, set())
        evidence = state['fields'][field] = {}
        if len(values) == 1:
            value, = values
            if number in ('5', '9'):
                prefix = 'Local de execução: ' if number == '5' else 'Prazo de execução: '
                value = value.removeprefix(prefix)
            if value.strip():
                evidence['historical'] = {'value': value, 'source': f"{snapshot['source']}#secao-{number}",
                                          'revision': snapshot['updated_at']}
        if field == 'objectDescription':
            evidence['confirmed'] = {'value': object_description, 'source': 'pedido do usuário nesta demanda'}
            continue
        question = FIELDS[field][1]
        if evidence and field in ('serviceLocation', 'serviceDuration') and '\n' not in value and len(value) <= 125:
            action = recommend_interview_action(field, evidence)
            question = write_interview(action, context, PROFILE)['question']
        print(f"\nSeção {number} · {FIELDS[field][0]}")
        if evidence:
            print('Referência histórica disponível:')
            print(evidence['historical']['value'])
        print(question)
        if field == 'measurement':
            print('Exemplo: Medição do item 2.04: Unidade: lote; Evento: entrega; '
                  'Evidência: relatório de vistoria; Aceite: conferência da fiscalização')
        while (answer := input('Resposta: ').strip()) == '/usar' and not evidence:
            print('Esta seção não tem referência única. Informe o conteúdo ou deixe pendente.')
        if answer:
            evidence['confirmed'] = (
                {**evidence['historical'], 'source': f"confirmação do usuário · {evidence['historical']['source']}"}
                if answer == '/usar' else {'value': answer.replace(r'\n', '\n'), 'source': 'resposta do usuário nesta demanda'}
            )
    return state


def make_et(args):
    historic, snapshot = historic_et(args.gps_url, args.et_historica)
    number = ask_required('Identificador da nova demanda ou contratação: ')
    object_description = ask_required('Descreva o serviço solicitado para esta demanda: ')
    state = interview(historic, snapshot, object_description)
    args.saida.mkdir(parents=True, exist_ok=False)
    checkpoint = args.saida / 'entrevista.json'
    identity = str(uuid4())
    revision = save_interview_checkpoint(checkpoint, state, interview_id=identity, revision=1)
    result = draft_et_from_interview(
        checkpoint, interview_id=identity, revision=1, expected_sha256=revision['sha256'],
        et_id=str(uuid4()), et_updated_at=now(), contract_number=number, include_all_sections=True,
    )
    result['historical_et'] = snapshot
    save(args.saida / 'et-minuta.json', result)
    print(f"ET salva em {args.saida / 'et-minuta.json'} · {len(result['pending'])} seções pendentes.")


def make_ppu(args):
    payload = json.loads(args.et.read_bytes())
    document = payload.get('document', payload)
    if document.get('document_type') not in ET_TYPES:
        raise ValueError('Informe uma ET revisada.')
    if args.saida.exists():
        raise ValueError('A pasta de saída já existe. Escolha outra para preservar os arquivos.')
    if payload.get('pending'):
        raise ValueError('A ET ainda tem seções pendentes. Revise a minuta antes de montar a PPU.')
    local_review = document['status'] == 'draft'
    if local_review:
        sections = document['content'].get('sections')
        if (not isinstance(sections, list) or len(sections) != len(ET_SECTION_CODES)
                or any(not isinstance(section, dict) or section.get('status') != 'draft'
                       or not isinstance(section.get('content'), str) or not section['content'].strip()
                       for section in sections)
                or [section.get('number') for section in sections] != [str(n) for n in range(1, 14)]):
            raise ValueError('Confira se as 13 seções da ET estão preenchidas na minuta local.')
        for section in sections:
            print(f"\nSeção {section['number']}\n{section['content']}")
        if input('\nDigite APROVAR PILOTO para usar esta ET neste teste local: ').strip() != 'APROVAR PILOTO':
            raise ValueError('A PPU exige a aprovação da revisão da ET.')
        document = deepcopy(document)
        document.update(status='approved', updated_at=now())
        for section in document['content']['sections']:
            section['status'] = 'approved'
    elif document['status'] not in APPROVED:
        raise ValueError('Use uma ET aprovada ou a minuta produzida neste piloto.')
    source = args.saida / 'et-revisada.json' if local_review else args.et
    version = {'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
               'expected_document_sha256': gps_document_sha256(document), 'source': str(source)}
    result = draft_gps_ppu(document, et_version=version, ppu_id=str(uuid4()), ppu_updated_at=now())
    if local_review:
        result['approval'] = 'confirmação local para o piloto'
    args.saida.mkdir(parents=True, exist_ok=False)
    if local_review:
        save(source, document)
    save(args.saida / 'ppu-minuta.json', result)
    print(f"PPU técnica salva em {args.saida / 'ppu-minuta.json'} · {len(result['pending'])} itens pendentes.")
    if not result['pending']:
        settings = json.loads(PROFILE.read_bytes())
        runtime = UnifiedKuma.from_profile(PROFILE, settings)
        facts, _, provenance = load_gps_draft(source, expected_id=version['expected_id'],
                                               expected_updated_at=version['expected_updated_at'],
                                               expected_document_sha256=version['expected_document_sha256'])
        tasks, pending = clauses(facts)
        save(args.saida / 'redacao-tecnica.json',
             {'items': unified_draft(runtime, tasks), 'pending': pending, 'sources': provenance})
        print(f"Redação da Kuma salva em {args.saida / 'redacao-tecnica.json'}.")


def main():
    parser = ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest='comando', required=True)
    et = subcommands.add_parser('et', help='Iniciar uma ET com uma referência histórica do GPS')
    et.add_argument('--gps-url', default='http://127.0.0.1:8000')
    et.add_argument('--et-historica', help='ID da ET histórica. Sem ID, o programa mostra a lista.')
    et.add_argument('--saida', type=Path, required=True)
    ppu = subcommands.add_parser('ppu', help='Montar a PPU técnica a partir da revisão aprovada da ET')
    ppu.add_argument('--et', type=Path, required=True)
    ppu.add_argument('--saida', type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(2)
    try:
        if args.comando == 'et' and args.saida.exists():
            raise ValueError('A pasta de saída já existe. Escolha outra para preservar os arquivos.')
        (make_et if args.comando == 'et' else make_ppu)(args)
    except HTTPError as error:
        parser.exit(1, f'O GPS local respondeu HTTP {error.code}. Confira a porta, a sessão e o acesso à ET.\n')
    except (OSError, ValueError, EOFError) as error:
        parser.exit(1, f'Piloto interrompido. {error}\n')


if __name__ == '__main__':
    main()
