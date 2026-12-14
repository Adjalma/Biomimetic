"""Check the active research release and retained outputs without changing any weights."""
from datetime import datetime, timezone
from fcntl import LOCK_EX, flock
from hashlib import file_digest, sha256
from itertools import combinations
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
DEADLINE = datetime.fromisoformat('2026-12-14T07:00:00-03:00')

def json_read(path):
    return json.loads(path.read_bytes())

def artifact_digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()

def check_artifact(path, expected):
    actual = artifact_digest(path)
    if actual != expected:
        raise ValueError(f'Arquivo divergente do manifesto: {path}')
    return str(path)


def verify_local_checkpoint(archive, active):
    checkpoint = Path(active['local_path']).name
    with ZipFile(archive) as bundle:
        profile = json.loads(bundle.read('perfil-kuma-local.json'))
        if (profile['version'] != active['version']
                or profile['checkpoint_sha256'] != active['checkpoint_sha256']
                or Path(profile['local_path']).name != checkpoint
                or bundle.namelist().count(checkpoint) != 1):
            raise ValueError('O perfil ou o checkpoint no pacote local diverge do manifesto ativo')
        with bundle.open(checkpoint) as stream:
            digest = file_digest(stream, 'sha256').hexdigest()
        if digest != active['checkpoint_sha256']:
            raise ValueError('Os pesos dentro do pacote local divergem do checkpoint ativo')
    return {'archive': str(archive), 'checkpoint': checkpoint, 'checkpoint_sha256': digest}


def verify_bundle(archive, verification):
    result = json_read(verification)
    with ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        packaged_inventory = 0
        for original, metadata in result['artifact_inventory'].items():
            path = Path(original)
            if not path.is_relative_to(ROOT):
                continue
            relative = path.relative_to(ROOT).as_posix()
            if relative not in names:
                continue
            if relative == 'LEIA-ME.md':
                check_artifact(path, metadata['sha256'])
                expected = path.read_text(encoding='utf-8').replace(
                    '[Manifesto ativo](../active-model.json)', '[Perfil local](perfil-kuma-local.json)').replace(
                    '[Pacote local](kuma-500m-v3-local.zip) · [Verificação]', '[Verificação do pacote local]')
                if bundle.read(relative) != expected.encode():
                    raise ValueError('O manual local no ZIP diverge da versão para distribuição')
            else:
                with bundle.open(relative) as stream:
                    if file_digest(stream, 'sha256').hexdigest() != metadata['sha256']:
                        raise ValueError(f'O arquivo publicado no ZIP diverge do inventário: {relative}')
            packaged_inventory += 1
        print(f'{packaged_inventory} entradas do inventário conferidas diretamente no ZIP')
        for original, metadata in result['artifact_inventory'].items():
            path = Path(original)
            optional_prefixes = {ROOT.parent / 'overnight-2026-12-13': 'avaliacao-retencao',
                                 ROOT.parent / 'public-pncp-v1': 'fontes-publicas-pncp',
                                 ROOT.parents[1] / 'Biomimetic': ''}
            for source, prefix in optional_prefixes.items():
                if not path.is_relative_to(source):
                    continue
                relative = (Path(prefix) / path.relative_to(source)).as_posix()
                if relative in names:
                    with bundle.open(relative) as stream:
                        if file_digest(stream, 'sha256').hexdigest() != metadata['sha256']:
                            raise ValueError(f'O arquivo externo incluído no ZIP diverge do inventário: {relative}')
        for document in ('RESUMO-PESQUISA.md', 'LEIA-ME.md'):
            markdown = bundle.read(document).decode('utf-8')
            for target in re.findall(r'\]\(([^)]+)\)', markdown):
                url = urlsplit(target)
                if not url.scheme and not url.netloc and url.path and unquote(url.path) not in names:
                    raise ValueError(f'Link local ausente do pacote em {document}: {target}')
        public_profile = result.get('published_profile_check')
        if public_profile:
            path = public_profile['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A conferência do perfil diverge do inventário')
            for name, digest in json.loads(payload)['source_digests'].items():
                if sha256(bundle.read(name)).hexdigest() != digest:
                    raise ValueError(f'O perfil publicado depende de um relatório divergente: {name}')
        if bundle.read(verification.name) != verification.read_bytes():
            raise ValueError('O pacote de pesquisa contém outra versão do relatório')
        family_report = result.get('paired_equal_family_weight')
        if family_report:
            path = family_report['report']
            if sha256(bundle.read(Path(path).name)).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A comparação com peso igual por família diverge do inventário')
        value_report = result.get('paired_value_templates')
        if value_report:
            path = value_report['report']
            if sha256(bundle.read(Path(path).name)).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A comparação de valores e modelos de resposta diverge do inventário')
        draft_report = result.get('paired_draft_stop')
        if draft_report:
            path = draft_report['report']
            if sha256(bundle.read(Path(path).name)).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('O diagnóstico de fim de redação diverge do inventário')
        ranking = result.get('paired_complete_response_ranking')
        if ranking:
            for entry in (ranking, ranking.get('fixed_order')):
                if entry:
                    path = entry['report']
                    if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('A avaliação de formulações completas diverge do inventário')
        profile = json.loads(bundle.read('perfil-kuma-local.json'))
        if profile['checkpoint_sha256'] != result['lineage']['active_sha256']:
            raise ValueError('O perfil no pacote diverge do checkpoint ativo')
        historical_name = 'manifesto-198m-historico.json'
        historical = bundle.read(historical_name)
        historical_digest, = (entry['sha256'] for path, entry in result['artifact_inventory'].items()
                              if Path(path).name == historical_name)
        if sha256(historical).hexdigest() != historical_digest:
            raise ValueError('O manifesto do checkpoint original de 198,6M diverge do inventário')
        manual = result.get('procedure_manual')
        if manual:
            for entry in (manual, manual.get('composition'), manual.get('neural_retrieval'), manual.get('example_retrieval'),
                          manual.get('review_suggestions'), manual.get('guidance_routes')):
                if entry:
                    path = entry['report']
                    if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('O relatório do manual diverge do inventário')
            for name, digest in manual['notes_sha256'].items():
                if sha256(bundle.read(f'piloto-procedimentos/guia/{name}')).hexdigest() != digest:
                    raise ValueError(f'A nota do manual diverge do inventário: {name}')
        inherited_forward = result.get('inherited_weight_verification', {}).get('inference')
        if inherited_forward:
            for entry in (inherited_forward, inherited_forward.get('portable_replay')):
                if entry:
                    path = entry['report']
                    if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('A paridade de inferência da rota base diverge do inventário')
        paired_retention = result.get('installed_kaggle_projection', {}).get('paired_retention')
        if paired_retention:
            for entry in (paired_retention, paired_retention.get('portable')):
                if entry:
                    path = entry['report']
                    if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('A retenção das projeções pareadas diverge do inventário')
        transfer_reserve = result.get('gpu_transfer', {}).get('competing_reserve')
        if transfer_reserve:
            for entry in (transfer_reserve, transfer_reserve.get('conflict_decoding')):
                if entry:
                    path = entry['report']
                    if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('A reserva de transferência com fontes concorrentes diverge do inventário')
        rejection_audit = result.get('ppu_guarded_continual_retention', {}).get('rejections')
        if rejection_audit:
            path = rejection_audit['report']
            if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A auditoria de rejeições da adaptação de PPU diverge do inventário')
        confirmed_reserve = result.get('ppu_review_calibration', {}).get('fresh_reserve')
        if confirmed_reserve:
            for entry in (confirmed_reserve, confirmed_reserve.get('score_diagnostic'), confirmed_reserve.get('lexical_scaling'),
                          confirmed_reserve.get('scope_guard'), confirmed_reserve.get('compound_scope'),
                          confirmed_reserve.get('compound_aliases')):
                if entry:
                    path = entry['report']
                    if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('A reserva de calibração de PPU diverge do inventário')
            prefix = 'ppu-descricao-requisitos/perda-contrastiva/'
            classifier_archive = json.loads(bundle.read(prefix + 'report.json'))
            for name, arm in classifier_archive['arms'].items():
                with bundle.open(prefix + f'{name}.pt') as stream:
                    if file_digest(stream, 'sha256').hexdigest() != arm['weights_sha256']:
                        raise ValueError(f'O classificador de PPU no pacote diverge do relatório: {name}')
        ppu_replay = result.get('ppu_packaged_replay')
        if ppu_replay:
            path = ppu_replay['report']
            if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('O registro da reprodução de PPU diverge do inventário')
            for entry in ppu_replay['results'].values():
                if sha256(bundle.read(f"extracao-gps/{entry['file']}")).hexdigest() != entry['sha256']:
                    raise ValueError(f"Um resultado reproduzido de PPU diverge do pacote: {entry['file']}")
        latest_suite = result.get('latest_portable_native_tests')
        if latest_suite:
            path = latest_suite['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A suíte nativa mais recente diverge no ZIP de pesquisa')
        installer_pair = result.get('local_package_http', {}).get('et_ppu_pair')
        if installer_pair:
            path = installer_pair['report']
            if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A consulta pareada do instalador diverge do relatório verificado')
        research_query = result.get('local_package_http', {}).get('research_query')
        if research_query:
            path = research_query['report']
            if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A consulta HTTP com o código de pesquisa diverge do relatório verificado')
        installer_code = result.get('local_package_http', {}).get('code_parity')
        if installer_code:
            path = installer_code['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A comparação de código do instalador diverge do relatório verificado')
            parity = json.loads(payload)
            with ZipFile(result['local_package_checkpoint']['archive']) as installed_zip:
                installed = {name for name in installed_zip.namelist() if name.endswith('.py')}
                researched = {name for name in names if name.endswith('.py')}
                common = installed & researched
                changes = {}
                for name in sorted(common):
                    old, new = installed_zip.read(name), bundle.read(name)
                    if old != new:
                        changes[name] = {'installer_sha256': sha256(old).hexdigest(),
                                         'research_sha256': sha256(new).hexdigest()}
                if (parity['changed'] != changes or parity['common_modules'] != len(common)
                        or parity['identical_modules'] != len(common) - len(changes)
                        or parity['installer_only'] != sorted(installed - researched)):
                    raise ValueError('O código do ZIP não corresponde à comparação do instalador')
        behavior = result.get('local_package_http', {}).get('code_behavior')
        if behavior:
            path = behavior['report']
            if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A comparação de comportamento dos pacotes diverge do inventário')
        checked = 0
        for trial in result['paired_comparison']['trials']:
            for method, artifact in trial['weights'].items():
                path = artifact['path']
                with bundle.open(path) as stream:
                    if file_digest(stream, 'sha256').hexdigest() != artifact['sha256']:
                        raise ValueError(f'Os pesos de {method} no pacote divergem do relatório: {path}')
                checked += 1
        for entry in result.get('paired_kaggle_replays', {}).values():
            path = entry['report']
            if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A reprodução das rodadas pareadas diverge do inventário')
        kaggle_packaged = result.get('kaggle_packaged_replay')
        if kaggle_packaged:
            path = kaggle_packaged['report']
            if sha256(bundle.read(f'extracao-gps/{Path(path).name}')).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('O registro da reprodução do Kaggle pelo ZIP diverge do inventário')
            for entry in kaggle_packaged['replays'].values():
                if sha256(bundle.read(f"extracao-gps/{entry['file']}")).hexdigest() != entry['sha256']:
                    raise ValueError('Um relatório reproduzido a partir do ZIP diverge do registro')
        if 'quantity_writer_lineage' in result:
            lineage_path = result['quantity_writer_lineage']['report']
            payload = bundle.read(f'extracao-gps/{Path(lineage_path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][lineage_path]['sha256']:
                raise ValueError('A linhagem dos redatores no pacote diverge do inventário')
            stages = json.loads(payload)['quantity_stages']
            origin = json.loads(bundle.read('redatores-quantidades/origem.json'))['checkpoints']
            if set(origin) != set(stages) or len(stages) != result['quantity_writer_lineage']['stages']:
                raise ValueError('A lista de redatores no pacote diverge do relatório')
            for name, stage in stages.items():
                artifact = origin[name]
                filename = f'{name}.pt'
                if artifact['path'] != filename or artifact['sha256'] != stage['sha256']:
                    raise ValueError(f'A origem do redator {name} diverge do relatório')
                with bundle.open(f'redatores-quantidades/{filename}') as stream:
                    if file_digest(stream, 'sha256').hexdigest() != stage['sha256']:
                        raise ValueError(f'Os pesos do redator {name} no pacote divergem do relatório')
                checked += 1
        if 'projection_evolution' in result:
            path = result['projection_evolution']['report']
            relative = f'evolucao-projecao-metalearning/{Path(path).name}'
            payload = bundle.read(relative)
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('O relatório de evolução da projeção no pacote diverge do inventário')
            for name, digest in json.loads(payload)['weights'].items():
                with bundle.open(str(Path(relative).with_name(name))) as stream:
                    if file_digest(stream, 'sha256').hexdigest() != digest:
                        raise ValueError(f'Os pesos da projeção experimental divergem do relatório: {name}')
                checked += 1
            for key in ('width_reserve', 'width_competing'):
                reserve = result['projection_evolution'].get(key)
                if reserve:
                    path = reserve['report']
                    payload = bundle.read(f'evolucao-projecao-metalearning/{Path(path).name}')
                    if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('A reserva de larguras no pacote diverge do inventário')
        public = result.get('public_contracts', {}).get('reproduction')
        if public:
            prefix = 'fontes-publicas-pncp/'
            manifest = bundle.read(prefix + 'manifest.json')
            replay = bundle.read(f"extracao-gps/{Path(public['report']).name}")
            if (sha256(replay).hexdigest() != result['artifact_inventory'][public['report']]['sha256']
                    or sha256(manifest).hexdigest() != json.loads(replay)['manifest_sha256']):
                raise ValueError('O manifesto ou a reprodução do PNCP diverge no pacote')
            contracts = json.loads(manifest)
            for contract in ('ufsm-equipment', 'ufsm-laundry', 'jfrj-maintenance', 'school-food'):
                for name, digest in contracts[contract]['files_sha256'].items():
                    with bundle.open(prefix + name) as stream:
                        if file_digest(stream, 'sha256').hexdigest() != digest:
                            raise ValueError(f'A fonte pública do PNCP diverge no pacote: {name}')
        historical_reserve = result.get('historical_source_selection', {}).get('competing_reserve')
        if historical_reserve:
            path = historical_reserve['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A reserva de fontes históricas no pacote diverge do relatório')
            workflow = historical_reserve.get('workflow')
            if workflow:
                for entry in (workflow, workflow.get('quantity_revision'), workflow.get('audit')):
                    if entry is None:
                        continue
                    path = entry['report']
                    payload = bundle.read(f'extracao-gps/{Path(path).name}')
                    if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError(f'O relatório da jornada histórica diverge no pacote: {Path(path).name}')
        delivery_order = result.get('delivery_question_order')
        if delivery_order:
            for path in delivery_order['reports']:
                payload = bundle.read(f'extracao-gps/{Path(path).name}')
                if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                    raise ValueError(f'O ensaio de ordem da pergunta diverge no pacote: {path}')
        classifier = result.get('public_classifier_usage')
        if classifier:
            path = classifier['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A auditoria do classificador em contratos públicos diverge do inventário')
            for diagnostic in ('encoder', 'fixed_reply'):
                if diagnostic not in classifier:
                    continue
                path = classifier[diagnostic]['report']
                payload = bundle.read(f'extracao-gps/{Path(path).name}')
                if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                    raise ValueError(f'O teste em contratos públicos diverge do inventário: {Path(path).name}')
        minimal_pairs = result.get('delivery_minimal_pairs')
        if minimal_pairs:
            for entry in (minimal_pairs, minimal_pairs.get('filter_replay'), minimal_pairs.get('contextual_replay'),
                          minimal_pairs.get('signal_audit'), minimal_pairs.get('signal_holdout'),
                          minimal_pairs.get('question_focus'), minimal_pairs.get('detector_comparison'),
                          minimal_pairs.get('clarification'), minimal_pairs.get('clarification_followup'),
                          minimal_pairs.get('clarification_public')):
                if entry:
                    path = entry['report']
                    payload = bundle.read(f'extracao-gps/{Path(path).name}')
                    if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('Os pares de perguntas sobre entrega divergem do inventário')
        intent = result.get('execution_intent')
        catalog = result.get('local_catalog_pilot')
        if catalog:
            path = catalog['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if (sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']
                    or sha256(bundle.read('tools/kuma_gps_pilot.py')).hexdigest() != json.loads(payload)['pilot_module_sha256']):
                raise ValueError('O piloto com catálogo diverge do código ou do relatório no pacote')
        decimals = result.get('packaged_decimal_comparisons')
        if decimals:
            path = decimals['report']
            fixture = json.loads(bundle.read(f'extracao-gps/{Path(path).name}'))
            for name, expected in (
                ('tools/verify_kuma_decimal_et_ppu.py', fixture['benchmark_sha256']),
                ('tools/kuma_gps_pilot.py', fixture['pilot_sha256']['research']),
            ):
                if sha256(bundle.read(name)).hexdigest() != expected:
                    raise ValueError(f'A avaliação de decimais diverge do código no ZIP: {name}')
            writer = decimals['writer']
            fixture = json.loads(bundle.read(f"extracao-gps/{Path(writer['report']).name}"))
            if sha256(bundle.read('tools/verify_kuma_decimal_guidance.py')).hexdigest() != fixture['benchmark_sha256']:
                raise ValueError('A avaliação de redação de decimais diverge do código no ZIP')
        cpu_pilot = result.get('cpu_pilot_timings')
        if cpu_pilot:
            fixture = json.loads(bundle.read(f"extracao-gps/{Path(cpu_pilot['report']).name}"))
            if sha256(bundle.read('tools/benchmark_kuma_local_cpu.py')).hexdigest() != fixture['benchmark_sha256']:
                raise ValueError('A medição do piloto em CPU diverge do código no ZIP')
        metric = result.get('quantity_metric_units')
        if metric:
            fixture = json.loads(bundle.read(f"extracao-gps/{Path(metric['report']).name}"))
            if sha256(bundle.read('tools/verify_kuma_quantity_metric_units.py')).hexdigest() != fixture['benchmark_sha256']:
                raise ValueError('O teste de unidades e somas diverge do código no ZIP')
        revisions = result.get('ppu_revision_sequence')
        if revisions:
            for entry in (revisions, revisions.get('writing'), revisions.get('followup'), revisions.get('equal_totals')):
                if entry:
                    path = entry['report']
                    payload = bundle.read(f'extracao-gps/{Path(path).name}')
                    if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('A sequência de revisões diverge do inventário')
        narrative = result.get('ppu_narrative_identity')
        if narrative:
            for study in (narrative, narrative.get('holdout'), narrative.get('obligation_forms')):
                if study:
                    path = study['report']
                    payload = bundle.read(f'ppu-descricao-requisitos/{Path(path).name}')
                    if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('O ensaio de identificadores em texto diverge do inventário')
        directives = result.get('ppu_directive_learning')
        if directives:
            path = directives['report']
            payload = bundle.read(f'ppu-descricao-requisitos/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('O ensaio de diretivas contratuais no pacote diverge do inventário')
            for entry in json.loads(payload)['results'].values():
                weight = entry['weights']
                with bundle.open(f"ppu-descricao-requisitos/{weight['path']}") as stream:
                    if file_digest(stream, 'sha256').hexdigest() != weight['sha256']:
                        raise ValueError('Os pesos do classificador de diretivas divergem do relatório')
                checked += 1
            for entry in (directives.get('replay'), directives.get('replay_holdout'), directives.get('disagreement'),
                          directives.get('prohibition_holdout'), directives.get('prohibition_scope'),
                          directives.get('prohibition_source'), directives.get('prohibition_ratification')):
                if entry:
                    path = entry['report']
                    payload = bundle.read(f'ppu-descricao-requisitos/{Path(path).name}')
                    if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError('O ensaio de reapresentação de diretivas diverge do inventário')
        if intent:
            for path in intent['artifacts']:
                relative = f'aprendizado-intencao-execucao/{Path(path).name}'
                with bundle.open(relative) as stream:
                    if file_digest(stream, 'sha256').hexdigest() != result['artifact_inventory'][path]['sha256']:
                        raise ValueError(f'O ensaio de intenção de execução diverge no pacote: {path}')
                checked += Path(path).suffix == '.pt'
        portable_tests = result.get('portable_native_tests')
        if portable_tests:
            path = portable_tests['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('O log da suíte portátil diverge do inventário')
        one_thread = result.get('single_thread_retention')
        if one_thread:
            path = one_thread['report']
            payload = bundle.read(f'extracao-gps/{Path(path).name}')
            if sha256(payload).hexdigest() != result['artifact_inventory'][path]['sha256']:
                raise ValueError('A retenção com uma thread no pacote diverge do inventário')
    return checked

def write_verification(report, *, directory=ROOT, now=None):
    checked_at = datetime.now(timezone.utc) if now is None else now
    closing = checked_at >= DEADLINE
    file = directory / ('fechamento-14.json' if closing else 'integridade-antecipada.json')
    payload = {**report, 'time': checked_at.isoformat(), 'deadline': DEADLINE.isoformat(),
               'status': 'final' if closing else 'preliminary'}
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, prefix=f'.{file.name}.', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.close()
            temporary.replace(file)
        finally:
            temporary.unlink(missing_ok=True)
    return file

def verify():
    active = json_read(ROOT.parent / 'active-model.json')
    archived = json_read(Path(active['archived_base']))
    prior = json_read(Path(active['previous_active_manifest']))
    retained = json_read(Path(active['retention_report']))
    rerun = ROOT / 'liberacao-v3/retencao-revalidada.json'
    learned = json_read(Path(active['learned_band_report']))
    pilot = json_read(ROOT / 'extracao-gps/ponta-a-ponta-secoes.json')
    executions = json_read(ROOT / 'kaggle-execucoes.json')
    if not retained['retention_gate'] or not learned['retention_gate'] or active['gps_modified']:
        raise ValueError('Manifesto sem decisão de promoção válida')
    if (active['checkpoint_sha256'] != retained['sha256']
            or active['checkpoint_sha256'] != learned['artifact']['sha256']):
        raise ValueError('Relatórios e checkpoint ativo precisam corresponder')
    if (learned['previous']['checkpoint_sha256'] != prior['checkpoint_sha256']
            or prior['archived_base'] != active['archived_base']):
        raise ValueError('A linhagem registrada diverge dos manifestos anteriores')
    if not pilot['complete'] or pilot['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('A validação do piloto precisa corresponder ao checkpoint ativo')
    validated = {
        'active': check_artifact(Path(active['local_path']), active['checkpoint_sha256']),
        'original_500m': check_artifact(Path(active['kaggle_original']), active['kaggle_original_sha256']),
        'original_198m': check_artifact(Path(archived['local_path']), archived['checkpoint_sha256']),
    }
    source = Path(executions['second_round']['local_report'])
    check_artifact(source, learned['gpu_report_sha256'])
    verified_gpu = {key: check_artifact(source.with_name(f'{key}.pt'), row['weights_sha256'])
                    for key, row in learned['arms'].items()}
    previous_checkpoint = check_artifact(Path(prior['local_path']), prior['checkpoint_sha256'])
    report = {
        'version': active['version'], 'parameters': active['active_base_parameters'], 'verified': validated,
        'lineage': {'archived_parameters': archived['verified_parameter_count'],
                    'previous_version': prior['version'], 'previous_sha256': prior['checkpoint_sha256'],
                    'active_sha256': active['checkpoint_sha256']},
        'promotion': {'decision': 'keep_active_research_version', 'method': learned['winner'],
                      'retention_gate': retained['retention_gate'], 'production_ready': active['production_ready'],
                      'report': active['learned_band_report'],
                      'metrics': {method: {split: {key: arm[split][key] for key in ('correct', 'cases')}
                                           for split in ('calibration', 'held', 'retention')}
                                  for method, arm in learned['arms'].items()}},
        'kaggle': [{key: executions[run][key] for key in ('version', 'status', 'accelerator', 'duration_seconds', 'url')
                    if key in executions[run]}
                   for run in ('completed', 'second_round', 'third_round') if run in executions],
        'earlier_release': previous_checkpoint,
        'promoted_band_trial': {'report': str(source), 'weights': verified_gpu},
        'reserved': {name: measures['held']['correct'] for name, measures in learned['arms'].items()},
        'protected_retention': {key: retained['checks']['incorporated']['protected'][key]
                                for key in ('correct', 'cases', 'changes')},
        'conversation_retention': {key: row['same'] for key, row in retained['checks']['conversation'].items()},
        'quantity_retention': retained['checks']['quantities'],
        'fictional_extraction': {key: val for key, val in json_read(ROOT / 'extracao-gps/depois.json').items()
                                if key in ('exact', 'cases', 'controls_passed')},
        'public_pncp_overlay': {key: val for key, val in json_read(ROOT / 'extracao-gps/pncp.json').items()
                                if key in ('exact', 'cases', 'notices')},
        'linked_items': {key: val for key, val in json_read(ROOT / 'extracao-gps/vinculo-multiplos-itens.json').items()
                         if key in ('items', 'exact_items', 'cases', 'exact')},
        'pilot': {'complete': pilot['complete'], 'checkpoint_matches': pilot['checkpoint_sha256'] == active['checkpoint_sha256'],
                  'conflicting_measurement': pilot['conflicting_measurement']['measurement']['reason'],
                  'conflicting_units': pilot['conflicting_units']['measurement']['measurement_review']['code'],
                  'mixed_document': {
                      'et_quantity': pilot['mixed_document']['et_quantity']['evidence']['quantity']['text'],
                      'ppu_quantity': pilot['mixed_document']['ppu_quantity']['evidence']['quantity']['text'],
                      'pending_et': pilot['mixed_document']['pending_et']['reason'],
                      'et_request_on_ppu': pilot['mixed_document']['et_request_on_ppu']['reason'],
                      'ppu_request_on_et': pilot['mixed_document']['ppu_request_on_et']['reason'],
                      'comparison': pilot['mixed_document']['comparison']['reason'],
                  }},
    }
    if rerun.is_file():
        replay = json_read(rerun)
        if replay['sha256'] != active['checkpoint_sha256'] or replay.get('retention_gate') is False:
            raise ValueError('A revalidação da retenção divergiu da versão ativa')
        if replay.get('retention_gate'):
            if replay['checks'] != retained['checks']:
                raise ValueError('A revalidação de retenção mudou as respostas arquivadas')
            report['retention_revalidated'] = {'report': str(rerun), 'matches': True}
    latest_retention = ROOT / 'liberacao-v3/retencao-pos-piloto.json'
    latest_session = ROOT / 'piloto-procedimentos/sessao-pos-partes.json'
    latest_pncp = ROOT / 'extracao-gps/pncp-revalidado.json'
    if all(path.is_file() for path in (latest_retention, latest_session, latest_pncp)):
        retention, mixed, pncp = map(json_read, (latest_retention, latest_session, latest_pncp))
        if (retention != retained or not mixed['complete'] or mixed['passed'] != len(mixed['requests'])
                or mixed['checkpoint_sha256'] != active['checkpoint_sha256']
                or pncp != json_read(ROOT / 'extracao-gps/pncp.json')):
            raise ValueError('A revalidação posterior às alterações de consulta da ET falhou')
        report['post_pilot_revalidation'] = {'checkpoint_sha256': active['checkpoint_sha256'],
                                             'session_passed': mixed['passed'], 'pncp_cases': pncp['exact'],
                                             'reports': [str(path) for path in (latest_retention, latest_session, latest_pncp)]}
    adaptation = ROOT / 'adaptacao-v3.json'
    if adaptation.is_file():
        values = json_read(adaptation)
        report['few_shot'] = {'complete': values['complete'], 'selection': values['selection'],
                              'report': str(adaptation)}
    transfer = ROOT / 'transferencia-familias/report.json'
    if transfer.is_file():
        values = json_read(transfer)
        if values['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError('O experimento de transferência aponta para outra versão')
        arms = values['arms']
        report['new_families'] = {
            'status': values['status'], 'decisions': values['decisions'], 'report': str(transfer),
            'baseline': {key: row['correct'] for key, row in values.get('baseline', {}).items()},
            'held': {key: row['held']['correct'] for key, row in arms.items() if 'held' in row},
            'weights': {key: check_artifact(transfer.with_name(f'{key}.pt'), row['weights_sha256'])
                        for key, row in arms.items()},
        }
    session = ROOT / 'piloto-procedimentos/sessao.json'
    if session.is_file():
        values = json_read(session)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['passed'] != len(values['requests']) or not all(values.get('binding_checks', {}).values())
                or not all(values.get('guidance_checks', {}).values())
                or not all(values.get('ppu_recovery_checks', {}).values())
                or not all(values.get('numeric_format_checks', {}).values())
                or len(values['activity_recovery_checks']) != 6
                or not all(values['activity_recovery_checks'].values())):
            raise ValueError('A sessão do piloto diverge da versão ativa')
        report['mixed_session'] = {
            'complete': values['complete'], 'passed': values['passed'], 'report': str(session),
            'checkpoint_matches': values['checkpoint_sha256'] == active['checkpoint_sha256'],
            'binding_checks': len(values.get('binding_checks', {})),
            'guidance_checks': len(values.get('guidance_checks', {})),
            'ppu_recovery_checks': len(values.get('ppu_recovery_checks', {})),
            'numeric_format_checks': len(values.get('numeric_format_checks', {})),
            'activity_recovery_checks': len(values['activity_recovery_checks']),
        }
    interview = ROOT / 'extracao-gps/entrevista-reserva.json'
    if interview.is_file():
        values = json_read(interview)
        if not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError('A avaliação da entrevista diverge do checkpoint ativo')
        report['history_interviews'] = {key: values[key] for key in (
            'cases', 'first', 'rendered', 'sources_preserved', 'recovered', 'families',
        )}
    reconstruction = ROOT / 'transferencia-familias/validacao-reconstrucao.json'
    if reconstruction.is_file():
        values = json_read(reconstruction)
        if (values['active_source_sha256'] != active['checkpoint_sha256']
                or values['base_sha256'] != active['kaggle_original_sha256']
                or not (values['metadata_equal'] and values['config_equal'])):
            raise ValueError('A reconstrução do Kaggle diverge da versão ativa')
        patch = reconstruction.with_name('kuma-v3-reconstrucao.pt')
        report['kaggle_reconstruction'] = {
            'file': check_artifact(patch, values['patch_sha256']), 'bytes': values['patch_bytes'],
            'verified_tensors': values['verified_tensors'], 'report': str(reconstruction),
        }
    gpu_run = executions.get('third_round')
    if gpu_run and gpu_run['status'] == 'successful':
        source = Path(gpu_run['local_report'])
        gpu = json_read(source)
        proof = json_read(Path(gpu_run['local_reconstruction']))
        if (gpu['status'] != 'complete' or gpu['device'] != 'cuda'
                or proof['active_source_sha256'] != active['checkpoint_sha256']
                or proof['base_sha256'] != active['kaggle_original_sha256']
                or gpu['checkpoint_sha256'] != proof['reconstructed_sha256']):
            raise ValueError('A transferência GPU diverge da linhagem da versão ativa')
        report['gpu_transfer'] = {
            'report': str(source), 'decisions': gpu['decisions'], 'verified_tensors': proof['verified_tensors'],
            'held': {key: row['held']['correct'] for key, row in gpu['arms'].items()},
            'weights': {key: check_artifact(source.with_name(f'{key}.pt'), row['weights_sha256'])
                        for key, row in gpu['arms'].items()},
        }
    identity_gpu = ROOT / 'redacao-identidade-gpu/execucao.json'
    if identity_gpu.is_file():
        run = json_read(identity_gpu)
        report['gpu_identity_writing'] = {'run': str(identity_gpu), 'version': run['version'],
                                          'status': run['status'], 'promoted': run['promoted']}
        if run.get('outputs_verified'):
            source = identity_gpu.parent / 'report.json'
            trial = json_read(source)
            proof_path = identity_gpu.parent / 'reconstruction.json'
            proof = json_read(proof_path)
            if (trial['status'] != 'complete' or trial['device'] != 'cuda'
                    or trial['checkpoint_sha256'] != proof['reconstructed_sha256']
                    or proof['active_source_sha256'] != active['checkpoint_sha256']
                    or proof['base_sha256'] != active['kaggle_original_sha256']
                    or set(trial['arms']) != {'sequential', 'reptile'}
                    or trial['decisions']['eligible_for_release_check'] or run['promoted']
                    or any(arm['controls']['cases'] != 40 or arm['controls']['changes']
                           for arm in trial['arms'].values())):
                raise ValueError('A execução de redação GPU diverge da linhagem da versão ativa')
            report['gpu_identity_writing'].update(
                report=check_artifact(source, run['report_sha256']),
                proof=check_artifact(proof_path, run['reconstruction_report_sha256']),
                archive=check_artifact(identity_gpu.with_name('saidas-kaggle-382402853.zip'), run['archive_sha256']),
                held={name: arm['held']['correct'] for name, arm in trial['arms'].items()},
                weights={name: check_artifact(source.with_name(f'{name}.pt'), arm['weights_sha256'])
                         for name, arm in trial['arms'].items()},
            )
            report['kaggle'].append({key: run[key] for key in ('version', 'status', 'accelerator', 'duration_seconds', 'url')})
            retry = identity_gpu.with_name('repeticao-redacao.json')
            if retry.is_file():
                values = json_read(retry)
                if (not values['complete'] or values['promoted'] or not values['fictional']
                        or values['checkpoint_sha256'] != active['checkpoint_sha256']
                        or not values['untouched_previously_accepted'] or values['retention_cases'] != 40):
                    raise ValueError('A repetição de redação da Kuma está incompleta')
                check_artifact(source, values['source_sha256'])
                report['gpu_identity_writing_retry'] = {'report': str(retry), 'held': values['after_held'],
                                                        'retention': values['retention_identical'], 'promoted': False}
                reserve = identity_gpu.with_name('repeticao-reserva.json')
                if reserve.is_file():
                    study = json_read(reserve)
                    if (not study['complete'] or study['promoted'] or not study['fictional']
                            or study['checkpoint_sha256'] != active['checkpoint_sha256']
                            or not study['untouched_previously_accepted'] or len(study['cases']) != 16):
                        raise ValueError('A avaliação reservada da segunda redação está incompleta')
                    check_artifact(retry, study['source_sha256'])
                    report['gpu_identity_writing_retry_fresh'] = {'report': str(reserve), 'before': study['before'],
                                                                  'after': study['after'], 'promoted': False}
                    timing = identity_gpu.with_name('repeticao-custo.json')
                    if timing.is_file():
                        measured = json_read(timing)
                        if (not measured['complete'] or measured['promoted'] or not measured['fictional']
                                or measured['checkpoint_sha256'] != active['checkpoint_sha256']
                                or set(measured['results']) != {'validation_then_retry', 'normalized_first'}
                                or any(value['cases'] != 16 for value in measured['results'].values())):
                            raise ValueError('A comparação de custo da redação está incompleta')
                        check_artifact(reserve, measured['source_sha256'])
                        report['gpu_identity_writing_retry_cost'] = {'report': str(timing), 'promoted': False,
                            'candidates': {mode: row['writer_candidates'] for mode, row in measured['results'].items()}}
    replication = ROOT / 'replicacao-transferencia/report.json'
    if replication.is_file():
        values = json_read(replication)
        if values['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError('A replicação dos pesos não corresponde à versão ativa')
        report['transfer_replication'] = {
            'complete': values['complete'], 'report': str(replication), 'selection': values['selection'],
            'eligible': values.get('eligible_for_release_check'),
            'results': {split: {**{key: row['correct'] for key, row in values[split]['arms'].items()},
                                'v3': values[split]['v3'], 'cases': values[split]['cases'],
                                'normalized_without_training': values[split]['normalized_without_training']}
                        for split in ('calibration', 'held') if values[split]},
        }
        format_reserve = replication.with_name('formato-reserva.json')
        if format_reserve.is_file():
            layout_trial = json_read(format_reserve)
            if layout_trial['complete']:
                if (layout_trial['promoted'] or not layout_trial['fictional']
                        or layout_trial['checkpoint_sha256'] != active['checkpoint_sha256']
                        or set(layout_trial['summary']) != {'table', 'prose'}
                        or any(len(rows) != 12 or layout_trial['summary'][form]['cases'] != len(rows)
                               for form, rows in layout_trial['partitions'].items())
                        or [row['values'] for row in layout_trial['partitions']['table']]
                        != [row['values'] for row in layout_trial['partitions']['prose']]):
                    raise ValueError('A reserva de formatos históricos está incompleta')
                check_artifact(replication, layout_trial['source_sha256'])
                check_artifact(ROOT / 'kaggle-382271103/report.json', layout_trial['gpu_sha256'])
                report['historical_transfer_layout'] = {'report': str(format_reserve), 'summary': layout_trial['summary'],
                                                        'normalized_table': layout_trial['normalization']['after'],
                                                        'promoted': False}
                compact_path = format_reserve.with_name('formato-compacto.json')
                if compact_path.is_file():
                    compact = json_read(compact_path)
                    if compact['complete']:
                        if (compact['promoted'] or not compact['fictional'] or not compact['compact']
                                or compact['checkpoint_sha256'] != active['checkpoint_sha256']
                                or compact['gpu_sha256'] != layout_trial['gpu_sha256']
                                or set(compact['summary']) != {'table', 'prose'}
                                or any(len(rows) != 12 or compact['summary'][form]['cases'] != len(rows)
                                       for form, rows in compact['partitions'].items())
                                or [row['values'] for row in compact['partitions']['table']]
                                != [row['values'] for row in compact['partitions']['prose']]
                                or any(arm['cases'] != 8 or arm['changes'] for arm in compact['controls'].values())):
                            raise ValueError('O teste de linhas compactas históricas está incompleto')
                        check_artifact(format_reserve, compact['source_sha256'])
                        report['historical_transfer_compact'] = {
                            'report': str(compact_path), 'summary': compact['summary'],
                            'normalized_table': compact['normalization']['after'], 'promoted': False,
                        }
                        cost_path = compact_path.with_name('custo-reformulacao.json')
                        if cost_path.is_file():
                            cost = json_read(cost_path)
                            if (not cost['complete'] or cost['promoted'] or not cost['fictional']
                                    or cost['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or cost['cases'] != 12 or set(cost['summary']) != {'retry_after_compact', 'normalized_first'}
                                    or any(arm['correct'] != sum(row['answer'] is not None for row in arm['answers'].values())
                                           or len(arm['answers']) != 12 or len(arm['seconds']) != 2
                                           for arm in cost['summary'].values())):
                                raise ValueError('A comparação de custo das referências históricas falhou')
                            check_artifact(compact_path, cost['source_sha256'])
                            report['historical_retry_cost'] = {'report': str(cost_path), 'promoted': False,
                                                               'drafts': {name: arm['drafts'] for name, arm in cost['summary'].items()}}
                            interview_retry = ROOT / 'entrevista-origens/reformulacao-primeiro.json'
                            if interview_retry.is_file():
                                interviewed = json_read(interview_retry)
                                if (not interviewed['complete'] or interviewed['promoted'] or not interviewed['fictional']
                                        or interviewed['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or not interviewed['unchanged_state'] or interviewed['passed'] != 9
                                        or len(interviewed['cases']) != 9 or not all(row['exact'] for row in interviewed['cases'])):
                                    raise ValueError('A reformulação histórica da entrevista divergiu da evidência')
                                check_artifact(cost_path, interviewed['source_sha256'])
                                report['interview_history_normalization'] = {'report': str(interview_retry),
                                                                             'passed': interviewed['passed'], 'promoted': False}
    journey = ROOT / 'entrevista-ate-ppu/report.json'
    if journey.is_file():
        values = json_read(journey)
        if not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError('A jornada da entrevista não corresponde à versão ativa')
        report['interview_to_ppu'] = {
            'report': str(journey), 'unapproved_et_review': values['refusal'],
            'ppu_items': len(values['ppu']['document']['content']['ppu_items']),
            'technical_clauses': sum(len(row['parts']) for row in values['technical_drafts']),
        }
        natural = ROOT / 'extracao-gps/chat-jornada-et-ppu.json'
        if natural.is_file():
            observed = json_read(natural)
            if (not observed['complete'] or observed['promoted'] or not observed['fictional']
                    or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                    or observed['passed'] != 12 or not all(observed['checks'].values())):
                raise ValueError('O ensaio da jornada conversacional ET e PPU está incompleto')
            check_artifact(journey, observed['source_sha256'])
            report['natural_et_ppu_journey'] = {'report': str(natural), 'checks': observed['passed'], 'promoted': False}
            paraphrases = natural.with_name('chat-jornada-parafrases.json')
            if paraphrases.is_file():
                study = json_read(paraphrases)
                if (not study['complete'] or study['promoted'] or not study['fictional']
                        or study['checkpoint_sha256'] != active['checkpoint_sha256']
                        or study['after'] != 14 or not all(row['after_exact'] for row in study['cases'])):
                    raise ValueError('A verificação de paráfrases da jornada está incompleta')
                check_artifact(natural, study['source_sha256'])
                report['natural_et_ppu_paraphrases'] = {'report': str(paraphrases), 'before': study['before'],
                                                         'after': study['after'], 'promoted': False}
                independent = natural.with_name('chat-jornada-intencoes-reserva.json')
                if independent.is_file():
                    held = json_read(independent)
                    if (not held['complete'] or held['promoted'] or not held['fictional']
                            or held['checkpoint_sha256'] != active['checkpoint_sha256'] or len(held['cases']) != 24):
                        raise ValueError('O ensaio independente de intenções da jornada está incompleto')
                    case_flags = {'exact': 'exact', 'unexpected_drafts': 'unexpected_draft',
                                  'unexpected_state_changes': 'unexpected_state_change'}
                    if any(held[key] != sum(case[flag] for case in held['cases']) for key, flag in case_flags.items()):
                        raise ValueError('As contagens do ensaio de intenções não correspondem aos casos')
                    check_artifact(paraphrases, held['source_sha256'])
                    report['natural_et_ppu_intents_held'] = {'report': str(independent), 'exact': held['exact'],
                                                            'unexpected_drafts': held['unexpected_drafts'], 'promoted': False}
                    revised = natural.with_name('chat-jornada-intencoes-revisadas.json')
                    if revised.is_file():
                        result = json_read(revised)
                        if (not result['complete'] or result['promoted'] or not result['fictional'] or not result['revised']
                                or result['checkpoint_sha256'] != active['checkpoint_sha256'] or len(result['cases']) != 20
                                or result['exact'] != sum(row['exact'] for row in result['cases'])
                                or result['unexpected_drafts'] != sum(row['unexpected_draft'] for row in result['cases'])):
                            raise ValueError('O ensaio da regra revisada de intenções está incompleto')
                        check_artifact(paraphrases, result['source_sha256'])
                        report['natural_et_ppu_intents_revised'] = {'report': str(revised), 'exact': result['exact'],
                                                                   'unexpected_drafts': result['unexpected_drafts'],
                                                                   'promoted': False}
                        deferred = natural.with_name('chat-jornada-adiamento.json')
                        if deferred.is_file():
                            decision = json_read(deferred)
                            cases = decision['cases']
                            sequence = decision['sequence']
                            if (not decision['complete'] or decision['promoted'] or not decision['fictional']
                                    or decision['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or len(cases) != 16 or decision['exact'] != len(cases)
                                    or sum(row['expected'] == 'deferred' for row in cases) != 10
                                    or not all(row['exact'] and row['state_unchanged'] for row in cases)
                                    or decision['unexpected_before'] != sum(row['unexpected_before'] for row in cases)
                                    or decision['unexpected_after'] != 0 or any(row['unexpected_after'] for row in cases)
                                    or not decision['original_failure_resolved']
                                    or [row['status'] for row in sequence] != ['review', 'review', 'draft']
                                    or [row['has_draft'] for row in sequence] != [False, False, True]
                                    or sequence[0]['reason'] != 'awaiting_explicit_request'
                                    or not all(row['state_unchanged'] for row in sequence)):
                                raise ValueError('O ensaio de adiamento da minuta está incompleto')
                            check_artifact(revised, decision['source_sha256'])
                            check_artifact(natural, decision['journey_sha256'])
                            report['natural_et_ppu_deferral'] = {
                                'report': str(deferred), 'exact': decision['exact'], 'unexpected_drafts': 0,
                                'sequence_checks': len(sequence), 'promoted': False,
                            }
                            correction = natural.with_name('chat-jornada-correcao.json')
                            if correction.is_file():
                                updated = json_read(correction)
                                if (not updated['complete'] or not updated['fictional'] or updated['promoted']
                                        or updated['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or updated['passed'] != len(updated['checks']) or not all(updated['checks'].values())
                                        or len(set(updated['et_revision_sha256'])) != 2):
                                    raise ValueError('O ensaio de correção e nova aprovação da ET está incompleto')
                                check_artifact(deferred, updated['source_sha256'])
                                check_artifact(natural, updated['journey_sha256'])
                                report['natural_et_ppu_correction'] = {
                                    'report': str(correction), 'passed': updated['passed'], 'promoted': False,
                                }
                                quantity = natural.with_name('chat-jornada-correcao-quantidade.json')
                                if quantity.is_file():
                                    result = json_read(quantity)
                                    if (not result['complete'] or not result['fictional'] or result['promoted']
                                            or result['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or result['passed'] != 12 or len(result['checks']) != 12
                                            or not all(result['checks'].values())):
                                        raise ValueError('O ensaio de correção de quantidade da ET está incompleto')
                                    check_artifact(correction, result['source_sha256'])
                                    check_artifact(natural, result['journey_sha256'])
                                    report['natural_et_ppu_quantity_correction'] = {
                                        'report': str(quantity), 'passed': result['passed'], 'promoted': False,
                                    }
                                    language = natural.with_name('chat-jornada-correcao-quantidade-linguagem.json')
                                    if language.is_file():
                                        observed = json_read(language)
                                        sample = observed['cases']
                                        if (not observed['complete'] or not observed['fictional'] or observed['promoted']
                                                or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                                                or len(sample) != 20 or len(observed['sequence']) != 4
                                                or not all(observed['sequence'].values())
                                                or any(observed['exact'][arm] != sum(row[arm]['exact'] for row in sample)
                                                       or observed['unexpected_actions'][arm] != sum(
                                                           row[arm]['unexpected_action'] for row in sample)
                                                       for arm in ('before', 'after'))):
                                            raise ValueError('O ensaio de linguagem para correções de quantidade está incompleto')
                                        check_artifact(quantity, observed['source_sha256'])
                                        check_artifact(natural, observed['journey_sha256'])
                                        report['natural_et_ppu_quantity_correction_language'] = {
                                            'report': str(language), 'exact': observed['exact'],
                                            'unexpected_actions': observed['unexpected_actions'], 'promoted': False,
                                        }
                                        held_path = natural.with_name('chat-jornada-correcao-quantidade-reserva.json')
                                        if held_path.is_file():
                                            held = json_read(held_path)
                                            cases = held['cases']
                                            flags = {'exact': 'exact', 'unexpected_actions': 'unexpected_action',
                                                     'confirmed_changes': 'confirmed_changed'}
                                            if (not held['complete'] or held['promoted'] or not held['fictional']
                                                    or held['checkpoint_sha256'] != active['checkpoint_sha256']
                                                    or len(cases) != 28
                                                    or any(held[key] != sum(row[flag] for row in cases)
                                                           for key, flag in flags.items())
                                                    or any(group['cases'] != sum(row['expected'] == label for row in cases)
                                                           or group['exact'] != sum(row['expected'] == label and row['exact']
                                                                                    for row in cases)
                                                           for label, group in held['groups'].items())):
                                                raise ValueError('A reserva de linguagem para correção de quantidade está incompleta')
                                            check_artifact(language, held['source_sha256'])
                                            check_artifact(natural, held['journey_sha256'])
                                            report['natural_et_ppu_quantity_correction_held'] = {
                                                'report': str(held_path), 'exact': held['exact'], 'groups': held['groups'],
                                                'unexpected_actions': held['unexpected_actions'], 'promoted': False,
                                            }
                                            revised_path = natural.with_name('chat-jornada-correcao-quantidade-intencoes.json')
                                            revised_retention = natural.with_name('chat-jornada-correcao-quantidade-intencoes-retencao.json')
                                            if revised_path.is_file() and revised_retention.is_file():
                                                replay, calibration = map(json_read, (revised_path, revised_retention))
                                                if (any(not row['complete'] or not row['fictional'] or row['promoted']
                                                        or not row['explicit_actions']
                                                        or row['checkpoint_sha256'] != active['checkpoint_sha256']
                                                        for row in (replay, calibration))
                                                        or [row['question'] for row in replay['cases']]
                                                        != [row['question'] for row in cases]
                                                        or replay['exact'] != sum(row['exact'] for row in replay['cases'])
                                                        or replay['unexpected_actions'] or replay['confirmed_changes']
                                                        or any(row['unexpected_action'] or row['confirmed_changed'] for row in replay['cases'])
                                                        or calibration['exact']['after'] != 20
                                                        or len(calibration['cases']) != 20
                                                        or not all(row['after']['exact'] for row in calibration['cases'])
                                                        or not all(calibration['sequence'].values())):
                                                    raise ValueError('A repetição das intenções de correção está incompleta')
                                                check_artifact(language, replay['source_sha256'])
                                                check_artifact(quantity, calibration['source_sha256'])
                                                for experiment in (replay, calibration):
                                                    check_artifact(natural, experiment['journey_sha256'])
                                                report['natural_et_ppu_quantity_correction_explicit'] = {
                                                    'report': str(revised_path), 'retention': str(revised_retention),
                                                    'exact': [held['exact'], replay['exact']], 'promoted': False,
                                                }
    chat_runs = {}
    for phase, suffixes in (('calibration', ('nova-reserva', 'nova-calibracao')),
                            ('replication', ('replicacao-base', 'replicacao'))):
        paths = [ROOT / f'extracao-gps/chat-jornada-intencoes-{suffix}.json' for suffix in suffixes]
        if not all(path.is_file() for path in paths):
            continue
        baseline, candidate = map(json_read, paths)
        signatures = []
        metrics = []
        for index, (path, observed) in enumerate(zip(paths, (baseline, candidate), strict=True)):
            cases = observed['cases']
            if (not observed['complete'] or not observed['fictional'] or observed['promoted']
                    or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                    or observed['replication'] != (phase == 'replication')
                    or ('candidate_sha256' in observed) != bool(index)
                    or observed['exact'] != sum(row['exact'] for row in cases)
                    or observed['unexpected_actions'] != sum(row['unexpected_action'] for row in cases)
                    or observed['interview_changes'] or any(row['interview_changed'] for row in cases)):
                raise ValueError('O ensaio de intenções no chat do GPS está incompleto')
            check_artifact(path.with_name('chat-jornada-et-ppu.json'), observed['journey_sha256'])
            check_artifact(path.with_name('chat-jornada-correcao-quantidade-intencoes.json'), observed['source_sha256'])
            for name, digest in observed['router_sha256'].items():
                check_artifact(ROOT.parents[1] / 'Biomimetic/tools' / name, digest)
            signatures.append([(row['question'], row['expected'], row['context']) for row in cases])
            metrics.append({'report': str(path), 'exact': observed['exact'], 'unexpected': observed['unexpected_actions']})
        if signatures[0] != signatures[1] or baseline['router_sha256'] != candidate['router_sha256']:
            raise ValueError('A comparação do chat usa casos ou roteadores de referência diferentes')
        check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_gps_chat_intent_experiment.py', candidate['candidate_sha256'])
        chat_runs[phase] = {'cases': len(signatures[0]), 'baseline': metrics[0], 'candidate': metrics[1]}
    if chat_runs:
        report['natural_et_ppu_chat_intents'] = {'runs': chat_runs, 'promoted': False}
    hold_trials = {}
    for phase, prior_suffix, suffix in (
        ('calibration_retention', 'nova-calibracao', 'adiamento-retencao'),
        ('replication_replay', 'replicacao', 'adiamento-reteste'),
        ('timing_holdout', 'adiamento-reserva-base', 'adiamento-reserva-nova'),
    ):
        folder = ROOT / 'extracao-gps'
        prior_path = folder / f'chat-jornada-intencoes-{prior_suffix}.json'
        path = folder / f'chat-jornada-intencoes-{suffix}.json'
        if not path.is_file():
            continue
        baseline_hold, replay = map(json_read, (prior_path, path))
        for key in ('source_sha256', 'journey_sha256', 'router_sha256', 'candidate_sha256', 'replication', 'scope'):
            if replay[key] != baseline_hold[key]:
                raise ValueError(f'A reavaliação de adiamento diverge da referência em {key}')
        for field, flag in (('exact', 'exact'), ('unexpected_actions', 'unexpected_action'),
                            ('interview_changes', 'interview_changed')):
            if any(observed[field] != sum(row[flag] for row in observed['cases']) for observed in (baseline_hold, replay)):
                raise ValueError(f'Os totais da reavaliação divergem em {field}')
        if (any(not observed['complete'] or not observed['fictional'] or observed['promoted']
                or observed['checkpoint_sha256'] != active['checkpoint_sha256'] for observed in (baseline_hold, replay))
                or replay['unexpected_actions'] or replay['interview_changes']
                or set(replay['sequence']) != {'deferred', 'ambiguous', 'resumed', 'interview_unchanged'}
                or not all(replay['sequence'].values())):
            raise ValueError(f'O ensaio de adiamento falhou em {phase}')
        for old, new in zip(baseline_hold['cases'], replay['cases'], strict=True):
            if (any(old[key] != new[key] for key in ('question', 'expected', 'context'))
                    or (old['exact'] and not new['exact'])):
                raise ValueError(f'O ensaio de adiamento alterou um caso ou perdeu um acerto em {phase}')
        tools_dir = ROOT.parents[1] / 'Biomimetic/tools'
        check_artifact(tools_dir / 'kuma_gps_chat_intent_experiment.py', replay['candidate_sha256'])
        check_artifact(tools_dir / 'kuma_gps_chat_hold_experiment.py', replay['hold_sha256'])
        if phase == 'timing_holdout' and (not baseline_hold['timing_sample'] or not replay['timing_sample']
                                         or replay['exact'] != len(replay['cases'])):
            raise ValueError('O teste reservado de adiamento não foi reproduzido')
        hold_trials[phase] = {'baseline_report': str(prior_path), 'report': str(path),
                              'cases': len(replay['cases']), 'exact': [baseline_hold['exact'], replay['exact']],
                              'unexpected': [baseline_hold['unexpected_actions'], replay['unexpected_actions']]}
    if hold_trials:
        report['natural_et_ppu_chat_hold'] = {'runs': hold_trials, 'promoted': False}
    guidance_trials = {}
    for suffix, tool_name, evidence_gate in (
        ('reserva', 'kuma_gps_chat_guidance_experiment.py', False),
        ('evidencia', 'kuma_gps_chat_evidence_experiment.py', True),
        ('pedidos-mistos', 'kuma_gps_chat_mixed_experiment.py', True),
    ):
        path = ROOT / f'extracao-gps/chat-jornada-orientacao-{suffix}.json'
        if not path.is_file():
            continue
        observed = json_read(path)
        if (not observed['complete'] or not observed['fictional'] or observed['promoted']
                or observed.get('evidence_gate', False) != evidence_gate
                or observed.get('mixed_intents', False) != (suffix == 'pedidos-mistos')
                or observed['checkpoint_sha256'] != active['checkpoint_sha256']):
            raise ValueError('O ensaio de orientação diverge do manifesto de pesquisa')
        check_artifact(path.with_name('chat-jornada-et-ppu.json'), observed['journey_sha256'])
        check_artifact(path.with_name('chat-jornada-correcao-quantidade-intencoes.json'), observed['source_sha256'])
        metrics = {}
        for phase, result in observed['runs'].items():
            before, after = result['baseline'], result['candidate']
            check_artifact(ROOT.parents[1] / 'Biomimetic/tools' / tool_name, after['handler_sha256'])
            if suffix == 'pedidos-mistos':
                check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_gps_chat_evidence_experiment.py',
                               before['handler_sha256'])
            regressions = []
            for old, new in zip(before['cases'], after['cases'], strict=True):
                if any(old[key] != new[key] for key in ('question', 'expected', 'context')):
                    raise ValueError('Os ensaios de orientação usam mensagens diferentes')
                if old['exact'] and not new['exact']:
                    regressions.append(old['question'])
            if (regressions != result['regressions'] or after['interview_changes'] or after['unexpected_actions']
                    or any(run['exact'] != sum(row['exact'] for row in run['cases']) for run in (before, after))):
                raise ValueError('As métricas de orientação não correspondem aos casos executados')
            metrics[phase] = {'cases': len(after['cases']), 'exact': [before['exact'], after['exact']],
                              'regressions': len(regressions), 'unexpected': after['unexpected_actions']}
        guidance_trials[suffix] = {'report': str(path), 'runs': metrics,
                                   'acceptance_section_11': observed['acceptance_section_11']}
    if guidance_trials:
        report['natural_et_ppu_chat_guidance'] = {'trials': guidance_trials, 'promoted': False}
    coordinated = ROOT / 'extracao-gps/chat-jornada-pedidos-coordenados.json'
    coordinated_artifacts = {}
    if coordinated.is_file():
        observed = json_read(coordinated)
        frozen = coordinated.with_name('chat-jornada-orientacao-pedidos-mistos.json')
        coordinated_artifacts[check_artifact(frozen, observed['frozen_sha256'])] = observed['frozen_sha256']
        previous = json_read(frozen)['runs']
        runs = observed['runs']
        if (not observed['complete'] or not observed['fictional'] or observed['promoted']
                or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                or set(runs) != {*previous, 'coordinated_reserve'}):
            raise ValueError('O ensaio de pedidos coordenados diverge da pesquisa')
        scores = {}
        tools_dir = ROOT.parents[1] / 'Biomimetic/tools'
        for label, comparison in runs.items():
            before, after = comparison['baseline'], comparison['candidate']
            for arm, name in ((before, 'mixed'), (after, 'coordinated')):
                digest = arm['handler_sha256']
                artifact = check_artifact(tools_dir / f'kuma_gps_chat_{name}_experiment.py', digest)
                coordinated_artifacts[artifact] = digest
            if (label in previous and before != previous[label]['candidate']
                    or any(arm['checkpoint_sha256'] != active['checkpoint_sha256']
                           or arm['exact'] != sum(row['exact'] for row in arm['cases'])
                           for arm in (before, after))
                    or comparison['regressions']):
                raise ValueError(f'A comparação de pedidos coordenados diverge em {label}')
            for old, new in zip(before['cases'], after['cases'], strict=True):
                if (any(old[key] != new[key] for key in ('question', 'expected', 'context'))
                        or old['exact'] and not new['exact']
                        or new['unexpected_action'] or new['interview_changed']):
                    raise ValueError(f'O ensaio de pedidos coordenados perdeu um controle em {label}')
            scores[label] = {'cases': len(after['cases']), 'exact': [before['exact'], after['exact']]}
        for artifact in (coordinated, tools_dir / 'verify_kuma_gps_chat_coordinated.py'):
            coordinated_artifacts[str(artifact)] = artifact_digest(artifact)
        report['natural_et_ppu_chat_coordinated'] = {'report': str(coordinated), 'runs': scores, 'promoted': False}
    resumed = ROOT / 'extracao-gps/chat-retomada-revisao-et.json'
    if resumed.is_file():
        observed = json_read(resumed)
        tools_dir = ROOT.parents[1] / 'Biomimetic/tools'
        for artifact, key in ((coordinated, 'previous_sha256'),
                              (resumed.with_name('chat-jornada-et-ppu.json'), 'journey_sha256'),
                              (tools_dir / 'kuma_gps_chat_coordinated_experiment.py', 'handler_sha256')):
            coordinated_artifacts[check_artifact(artifact, observed[key])] = observed[key]
        checks = observed['checks']
        if (not observed['complete'] or not observed['fictional'] or observed['promoted']
                or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                or observed['passed'] != len(checks) or not checks or not all(checks.values())
                or len(set(observed['interview_revision_sha256'])) != 3):
            raise ValueError('O ensaio de retomada da entrevista diverge dos controles arquivados')
        for artifact in (resumed, tools_dir / 'verify_kuma_gps_resumed_revision.py'):
            coordinated_artifacts[str(artifact)] = artifact_digest(artifact)
        report['natural_et_ppu_chat_resumed_revision'] = {'report': str(resumed), 'passed': observed['passed'],
                                                         'checks': len(checks), 'promoted': False}
        cli = resumed.with_name('retomada-cli-validacao.json')
        if cli.is_file():
            result = json_read(cli)
            revisions = result['revisions']
            sections = result['draft_sections_6']
            item, = result['ppu']['document']['content']['ppu_items']
            if (not result['complete'] or not result['fictional'] or result['promoted']
                    or result['checkpoint_sha256'] != active['checkpoint_sha256']
                    or len(result['checks']) != 8 or not all(result['checks'].values())
                    or [row['revision'] for row in revisions] != [1, 2, 3]
                    or any(parent['sha256'] != child['previous_sha256'] for parent, child in zip(revisions, revisions[1:]))
                    or sections[1]['status'] != 'pending' or sections[1]['content']
                    or result['stale_approval']['reason'] != 'current_revision_approval_required'
                    or (item['itemNumber'], str(item['quantity']), item['sourceSection6Excerpt']) != ('9.03', '15', sections[2]['content'])):
                raise ValueError('O piloto de retomada por linha de comando diverge da ET confirmada')
            coordinated_artifacts[str(cli)] = artifact_digest(cli)
            report['natural_et_ppu_chat_resumed_revision']['cli'] = {'report': str(cli), 'checks': len(result['checks'])}
    unseen = ROOT / 'extracao-gps/et-documentos-ineditos-baseline.json'
    if unseen.is_file():
        tools_dir = ROOT.parents[1] / 'Biomimetic/tools'
        benchmark = tools_dir / 'verify_kuma_et_unseen_documents.py'
        candidate_tool = tools_dir / 'kuma_gps_et_question_experiment.py'
        unseen_runs = {}
        for label, baseline_name, candidate_name in (
            ('retest', 'baseline', 'candidate'),
            ('replication', 'replication', 'replication-candidate'),
        ):
            paths = [unseen.with_name(f'et-documentos-ineditos-{name}.json') for name in (baseline_name, candidate_name)]
            outcomes = [json_read(path) for path in paths]
            for index, (path, tested) in enumerate(zip(paths, outcomes, strict=True)):
                cases = tested['cases']
                answerable = [case for case in cases if case['expected_ref'] is not None]
                controls = [case for case in cases if case['expected_reason'] is not None]
                if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                        or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                        or tested['candidate'] != bool(index) or tested['replication'] != (label == 'replication')
                        or tested['answerable'] != len(answerable) or tested['controls'] != len(controls)
                        or tested['exact_answers'] != sum(case['exact'] for case in answerable)
                        or tested['exact_controls'] != sum(case['exact'] for case in controls)
                        or tested['wrong_answers'] != sum(case['result']['status'] == 'answered' and not case['exact']
                                                           for case in cases)):
                    raise ValueError(f'O relatório de ETs inéditas diverge dos casos executados: {path}')
                for source, key in ((benchmark, 'benchmark_sha256'), (candidate_tool, 'candidate_sha256')):
                    if key in tested:
                        coordinated_artifacts[check_artifact(source, tested[key])] = tested[key]
                coordinated_artifacts[str(path)] = artifact_digest(path)
            before, after = outcomes
            if before['fixtures'] != after['fixtures'] or any(
                any(old[key] != new[key] for key in ('family', 'question', 'expected_ref', 'expected_terms', 'expected_reason'))
                or old['exact'] and not new['exact']
                for old, new in zip(before['cases'], after['cases'], strict=True)
            ):
                raise ValueError(f'O reteste de ETs inéditas mudou a reserva ou perdeu acertos em {label}')
            unseen_runs[label] = {key: [run[key] for run in outcomes]
                                  for key in ('answerable', 'exact_answers', 'controls', 'exact_controls', 'wrong_answers')}
        report['unseen_et_document_questions'] = {'runs': unseen_runs, 'promoted': False}
    approval_test = ROOT / 'extracao-gps/et-aprovacao-execucao-experimento.json'
    if approval_test.is_file():
        observed = json_read(approval_test)
        previous = approval_test.with_name('et-documentos-ineditos-replication-candidate.json')
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_et_execution_approval.py'
        for path, key in ((previous, 'previous_sha256'), (benchmark, 'benchmark_sha256')):
            coordinated_artifacts[check_artifact(path, observed[key])] = observed[key]
        previous_et_questions = json_read(previous)
        if (not observed['complete'] or not observed['fictional'] or observed['promoted']
                or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                or observed['fixtures']['replay'] != previous_et_questions['fixtures']['arquivo-filmes']['document']
                or any(case['question'] != old['question'] or case['baseline']['result'] != old['result']
                       or case['baseline']['exact'] != old['exact']
                       for case, old in zip(observed['replay'], previous_et_questions['cases'], strict=True))):
            raise ValueError('O ensaio de aprovação em execução diverge do reteste arquivado')
        extra = {}
        for group in ('replay', 'reserve'):
            cases = observed[group]
            scores = {arm: sum(case[arm]['exact'] for case in cases) for arm in ('baseline', 'candidate')}
            if (scores != observed['scores'][group] or scores['candidate'] != len(cases)
                    or scores['candidate'] <= scores['baseline']):
                raise ValueError(f'As métricas do ensaio de aprovação divergem em {group}')
            extra[group] = scores
        coordinated_artifacts[str(approval_test)] = artifact_digest(approval_test)
        report['et_execution_approval_questions'] = {'report': str(approval_test), 'scores': extra, 'promoted': False}
    unseen_pair = ROOT / 'extracao-gps/et-ppu-quantidades-par-inedito.json'
    if unseen_pair.is_file():
        tested = json_read(unseen_pair)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_et_ppu_unseen_pair.py'
        coordinated_artifacts[check_artifact(benchmark, tested['benchmark_sha256'])] = tested['benchmark_sha256']
        cases = tested['cases']
        if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                or tested['passed'] != len(cases) or len(cases) != 12 or not all(case['exact'] for case in cases.values())):
            raise ValueError('O ensaio do novo par ET e PPU diverge das verificações arquivadas')
        coordinated_artifacts[str(unseen_pair)] = artifact_digest(unseen_pair)
        report['unseen_et_ppu_quantity_pair'] = {'report': str(unseen_pair), 'passed': tested['passed'], 'promoted': False}
    unseen_wording = ROOT / 'extracao-gps/et-ppu-redacao-par-inedito.json'
    if unseen_wording.is_file():
        tested = json_read(unseen_wording)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_quantity_unseen_wording.py'
        for path, key in ((unseen_pair, 'source_sha256'), (benchmark, 'benchmark_sha256')):
            coordinated_artifacts[check_artifact(path, tested[key])] = tested[key]
        source_cases = json_read(unseen_pair)['cases']
        expected = {row['result']['item']: row['result']['evidence'] for row in source_cases.values()
                    if row['result'].get('comparison') == 'quantity_conflict'}
        outcomes = tested['outcomes']
        if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                or tested['checkpoint_sha256'] != active['checkpoint_sha256'] or tested['evidence'] != expected
                or set(tested['pilot_notes']) != set(expected)
                or tested['cases'] != 6 or tested['passed'] != tested['cases']
                or sum(len(row['cases']) for row in outcomes.values()) != tested['cases']
                or any(set(row['cases']) != set(expected) or row['passed'] != len(row['cases'])
                       or not all(case['exact'] and case['answer'] for case in row['cases'].values())
                       for row in outcomes.values())):
            raise ValueError('O ensaio de redação de quantitativos diverge das fontes verificadas')
        coordinated_artifacts[str(unseen_wording)] = artifact_digest(unseen_wording)
        report['unseen_et_ppu_quantity_wording'] = {'report': str(unseen_wording), 'passed': tested['passed'], 'promoted': False}
    free_wording = ROOT / 'extracao-gps/et-ppu-redacao-sem-restricao.json'
    if free_wording.is_file():
        tested = json_read(free_wording)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_quantity_free_decoding.py'
        for path, key in ((unseen_wording, 'source_sha256'), (benchmark, 'benchmark_sha256')):
            coordinated_artifacts[check_artifact(path, tested[key])] = tested[key]
        control = json_read(unseen_wording)['outcomes']
        groups = tested['groups']
        if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                or tested['checkpoint_sha256'] != active['checkpoint_sha256'] or set(groups) != set(control)
                or any(tested[key] != sum(group[key] for group in groups.values())
                       for key in ('constrained', 'free_accepted', 'cases'))):
            raise ValueError('O ensaio de geração livre diverge dos resultados arquivados')
        for label, group in groups.items():
            expected = {item: row['answer'] for item, row in control[label]['cases'].items()}
            recovered = {item: row['bound_values'] for attempts in group['attempts'].values()
                         for item, row in attempts.items() if row['exact']}
            if (group['constrained_answers'] != expected or group['cases'] != len(expected)
                    or group['constrained'] != control[label]['passed'] or group['accepted'] != recovered
                    or group['free_accepted'] != len(recovered) or set(recovered) - set(expected)):
                raise ValueError(f'O ensaio de geração livre diverge dos casos executados em {label}')
        coordinated_artifacts[str(free_wording)] = artifact_digest(free_wording)
        report['unseen_et_ppu_free_quantity_wording'] = {'report': str(free_wording), 'promoted': False,
                                                        **{key: tested[key] for key in ('constrained', 'free_accepted', 'cases')}}
    writer_lineage = ROOT / 'extracao-gps/et-ppu-linhagem-redatores.json'
    if writer_lineage.is_file():
        tested = json_read(writer_lineage)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_quantity_writer_lineage.py'
        archive = ROOT.parent / 'overnight-2026-12-13/quantidades-retomada-estagio26/report.json'
        for path, key in ((free_wording, 'experiment_sha256'), (benchmark, 'verification_sha256'),
                          (archive, 'archive_sha256')):
            coordinated_artifacts[check_artifact(path, tested[key])] = tested[key]
        checkpoints = json_read(archive)['checkpoints']
        attempts = json_read(free_wording)['groups']['handoff']['attempts']
        recovered = {name: sorted(item for item, row in trial.items() if row['exact']) for name, trial in attempts.items()}
        stages = tested['quantity_stages']
        if (not tested['complete'] or tested['promoted'] or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                or set(stages) != set(recovered) or tested['handoff_exact_by_stage'] != recovered
                or any(not row['tensors_exact'] or row['sha256'] != checkpoints[name]['sha256']
                       or row['path'] != checkpoints[name]['path'] for name, row in stages.items())):
            raise ValueError('A linhagem dos redatores de quantitativos diverge do ensaio arquivado')
        for row in stages.values():
            coordinated_artifacts[check_artifact(Path(row['path']), row['sha256'])] = row['sha256']
        coordinated_artifacts[str(writer_lineage)] = artifact_digest(writer_lineage)
        report['quantity_writer_lineage'] = {'report': str(writer_lineage), 'stages': len(stages), 'recovered': recovered}
    paired_wording = ROOT / 'extracao-gps/et-ppu-redatores-pareados.json'
    if paired_wording.is_file():
        tested = json_read(paired_wording)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_quantity_adapter_order.py'
        for path, key in ((free_wording, 'source_sha256'), (unseen_wording, 'wording_sha256'),
                          (benchmark, 'benchmark_sha256')):
            coordinated_artifacts[check_artifact(path, tested[key])] = tested[key]
        reference = json_read(free_wording)
        groups = tested['groups']
        scores = {name: sum(row['accepted'] is not None for group in groups.values()
                            for row in group['stages'][name].values()) for name in tested['scores']}
        if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                or set(groups) != set(reference['groups']) or scores != tested['scores']
                or tested['cases'] != reference['cases'] or tested['chain'] != reference['free_accepted']
                or any(group['chain'] != reference['groups'][label]['accepted'] for label, group in groups.items())):
            raise ValueError('O comparativo dos redatores diverge da geração arquivada')
        coordinated_artifacts[str(paired_wording)] = artifact_digest(paired_wording)
        report['quantity_writer_paired_results'] = {'report': str(paired_wording), 'scores': scores,
                                                    'chain': tested['chain'], 'cases': tested['cases']}
    stage_retention = ROOT / 'extracao-gps/retencao-redator-estagio-4.json'
    if stage_retention.is_file():
        tested = json_read(stage_retention)
        reserve = ROOT.parent / 'overnight-2026-12-13/quantidades-transferencia-nova'
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_quantity_stage_retention.py'
        for path, key in ((reserve / 'cases.json', 'fixture_sha256'),
                          (reserve / 'verificacao-execucao.json', 'previous_sha256'), (benchmark, 'benchmark_sha256')):
            coordinated_artifacts[check_artifact(path, tested[key])] = tested[key]
        reference = json_read(reserve / 'verificacao-execucao.json')
        alternative = {**reference['attempts']['reference'], **tested['alternative_stage_13_attempts']}
        changes = {item: {'current': entry['accepted'], 'without_stage_4': alternative[item]['accepted']}
                   for item, entry in reference['final'].items() if entry['accepted'] != alternative[item]['accepted']}
        if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                or tested['cases'] != len(reference['final']) or tested['changed_responses'] != changes
                or tested['current'] != sum(entry['accepted'] is not None for entry in reference['final'].values())
                or tested['without_stage_4'] != sum(entry['accepted'] is not None for entry in alternative.values())
                or tested['changed_to_refusal'] != sum(entry['without_stage_4'] is None for entry in changes.values())):
            raise ValueError('A retirada experimental do estágio 4 diverge das respostas arquivadas')
        coordinated_artifacts[str(stage_retention)] = artifact_digest(stage_retention)
        report['quantity_writer_stage_retention'] = {'report': str(stage_retention), **{
            key: tested[key] for key in ('cases', 'current', 'without_stage_4', 'changed_to_refusal')}}
    historical_ids = ROOT / 'extracao-gps/historico-formatos-identificadores.json'
    if historical_ids.is_file():
        tested = json_read(historical_ids)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_history_identifier_formats.py'
        digest = tested['benchmark_sha256']
        coordinated_artifacts[check_artifact(benchmark, digest)] = digest
        cases = tested['cases']
        if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                or len(cases) != 6 or tested['passed'] != len(cases)
                or tested['same_question'] != sum(case['before']['question'] == case['after']['question'] for case in cases)
                or any(not case['exact'] or not all(case['checks'].values())
                       or case['after']['question'].count(case['value']) != 1
                       or case['after']['action'] != 'confirm_historical_reference' for case in cases)):
            raise ValueError('A verificação de identificadores históricos diverge dos casos registrados')
        coordinated_artifacts[str(historical_ids)] = artifact_digest(historical_ids)
        report['history_identifier_formats'] = {'report': str(historical_ids), 'cases': len(cases),
                                                'passed': tested['passed'], 'same_question': tested['same_question']}
    followup = ROOT / 'extracao-gps/chat-jornada-orientacao-sequencia.json'
    if followup.is_file():
        traced = json_read(followup)
        turns = traced['turns']
        if (not traced['complete'] or not traced['fictional'] or traced['promoted']
                or traced['checkpoint_sha256'] != active['checkpoint_sha256']
                or not traced['original_interview_preserved'] or not all(turn['state_preserved'] for turn in turns)
                or traced['passed'] != sum(turn['passed'] for turn in turns)
                or any(not turn['passed'] for turn in turns if turn['draft'] or turn['expected_status'] == 'draft')):
            raise ValueError('A sequência após esclarecimento não preservou o fluxo de aprovação')
        check_artifact(followup.with_name('chat-jornada-et-ppu.json'), traced['journey_sha256'])
        check_artifact(followup.with_name('chat-jornada-orientacao-pedidos-mistos.json'), traced['mixed_report_sha256'])
        check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_gps_chat_mixed_experiment.py', traced['router_sha256'])
        report['natural_et_ppu_chat_followup'] = {'report': str(followup), 'cases': len(turns),
                                                 'passed': traced['passed'], 'promoted': False}
    inspection = ROOT / 'extracao-gps/chat-jornada-vistoria-reserva.json'
    if inspection.is_file():
        assessed = json_read(inspection)
        inspection_replay = inspection.with_name('chat-jornada-orientacao-sequencia-vistoria.json')
        replay = json_read(inspection_replay)
        cases = assessed['cases']
        turns = replay['turns']
        if (any(not row['complete'] or not row['fictional'] or row['promoted']
                or row['checkpoint_sha256'] != active['checkpoint_sha256'] for row in (assessed, replay))
                or replay['passed'] != len(turns) or not all(turn['passed'] and turn['state_preserved'] for turn in turns)
                or not all(row['candidate']['state_preserved'] for row in cases)
                or any(assessed['exact'][arm] != sum(row[arm]['exact'] for row in cases)
                       for arm in ('baseline', 'candidate'))
                or assessed['regressions'] != [row['question'] for row in cases
                                               if row['baseline']['exact'] and not row['candidate']['exact']]):
            raise ValueError('As evidências do ensaio de vistoria divergem dos casos registrados')
        tools_dir = ROOT.parents[1] / 'Biomimetic/tools'
        check_artifact(tools_dir / 'kuma_gps_chat_inspection_experiment.py', assessed['inspection_sha256'])
        check_artifact(tools_dir / 'kuma_gps_chat_inspection_experiment.py', replay['inspection_sha256'])
        check_artifact(tools_dir / 'kuma_gps_chat_mixed_experiment.py', assessed['baseline_sha256'])
        check_artifact(followup, assessed['source_sha256'])
        check_artifact(inspection.with_name('chat-jornada-et-ppu.json'), replay['journey_sha256'])
        check_artifact(inspection.with_name('chat-jornada-orientacao-pedidos-mistos.json'), replay['mixed_report_sha256'])
        report['natural_et_ppu_chat_inspection'] = {'report': str(inspection), 'replay': str(inspection_replay),
                                                   'cases': len(cases), 'exact': assessed['exact'],
                                                   'replayed_turns': len(turns), 'promoted': False}
        event_existence = inspection.with_name('chat-jornada-vistoria-ocorrencia.json')
        if event_existence.is_file():
            events = json_read(event_existence)
            cases, calibration = events['cases'], events['calibration']
            if (not events['complete'] or not events['fictional'] or events['promoted']
                    or events['checkpoint_sha256'] != active['checkpoint_sha256'] or events['regressions']
                    or events['inspection_sha256'] != assessed['inspection_sha256']
                    or [row['question'] for row in calibration] != [row['question'] for row in assessed['cases']]
                    or any(not row['candidate']['exact'] or not row['candidate']['state_preserved']
                           for row in cases + calibration)
                    or any(events['exact'][arm] != sum(row[arm]['exact'] for row in cases)
                           for arm in ('baseline', 'candidate'))):
                raise ValueError('O ensaio sobre ocorrência da vistoria diverge dos resultados')
            check_artifact(followup, events['source_sha256'])
            check_artifact(tools_dir / 'kuma_gps_chat_event_existence_experiment.py', events['existence_sha256'])
            report['natural_et_ppu_event_existence'] = {'report': str(event_existence), 'cases': len(cases),
                                                       'exact': events['exact'], 'calibration': len(calibration),
                                                       'promoted': False}
            inspection_record = inspection.with_name('chat-jornada-vistoria-registro.json')
            if inspection_record.is_file():
                inspected = json_read(inspection_record)
                if (not inspected['complete'] or not inspected['fictional'] or inspected['promoted']
                        or inspected['checkpoint_sha256'] != active['checkpoint_sha256']
                        or inspected['passed'] != len(inspected['cases'])
                        or not all(row['exact'] and row['state_preserved'] for row in inspected['cases'])):
                    raise ValueError('O ensaio de consulta ao registro de vistoria diverge dos casos salvos')
                check_artifact(event_existence, inspected['source_sha256'])
                check_artifact(inspection.with_name('chat-jornada-et-ppu.json'), inspected['journey_sha256'])
                check_artifact(tools_dir / 'kuma_gps_chat_inspection_record_experiment.py', inspected['tool_sha256'])
                report['natural_et_ppu_inspection_record'] = {'report': str(inspection_record),
                                                              'checks': inspected['passed'], 'promoted': False}
    origins = ROOT / 'entrevista-origens/report.json'
    if origins.is_file():
        values = json_read(origins)
        roles = values['source_roles']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or roles['passed'] != len(roles['checks'])
                or not all(row['values_preserved'] for row in roles['learned_responses'].values())):
            raise ValueError('A verificação das origens da entrevista falhou')
        report['interview_source_roles'] = {'report': str(origins), 'passed': roles['passed'],
                                              'learned_responses': len(roles['learned_responses'])}
    informal = ROOT / 'extracao-gps/conversao-unidades.json'
    revision_link = ROOT / 'extracao-gps/vinculo-revisao-depois.json'
    if revision_link.is_file():
        values = json_read(revision_link)
        links = values['revision_link']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or links['passed'] != len(links['checks']) or not all(links['checks'].values())):
            raise ValueError('A verificação do vínculo entre a ET e a PPU falhou')
        report['ppu_revision_link'] = {'report': str(revision_link), 'passed': links['passed']}
    reordered = ROOT / 'extracao-gps/itens-desordenados.json'
    if reordered.is_file():
        values = json_read(reordered)
        checks = values['reordered_items']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A verificação de itens reordenados falhou')
        report['reordered_items'] = {'report': str(reordered), 'passed': checks['passed']}
    partial_measurement = ROOT / 'extracao-gps/medicao-parcial-depois.json'
    if partial_measurement.is_file():
        values = json_read(partial_measurement)
        checks = values['partial_measurement']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A verificação de critério de medição parcial falhou')
        report['partial_measurement'] = {'report': str(partial_measurement), 'passed': checks['passed']}
    sections = ROOT / 'extracao-gps/cobertura-et-depois.json'
    if sections.is_file():
        values = json_read(sections)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or values['passed'] != len(values['cases'])
                or values['controls_passed'] != len(values['controls'])):
            raise ValueError('A verificação das seções da ET falhou')
        report['et_section_coverage'] = {'report': str(sections), 'passed': values['passed'],
                                         'controls': values['controls_passed']}
    replication = ROOT / 'extracao-gps/cobertura-et-replicacao-depois.json'
    if replication.is_file():
        values = json_read(replication)
        if values['checkpoint_sha256'] != active['checkpoint_sha256'] or values['controls_passed'] != len(values['controls']):
            raise ValueError('A replicação das consultas da ET diverge da versão ativa ou dos controles')
        report['et_section_replication'] = {'report': str(replication), 'passed': values['passed'],
                                            'cases': len(values['cases']), 'controls': values['controls_passed']}
    parties = ROOT / 'extracao-gps/et-partes-protocolo.json'
    if parties.is_file():
        values = json_read(parties)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['passed'] != len(values['cases']) or not all(row['passed'] for row in values['cases'])):
            raise ValueError('A verificação de partes e protocolo da ET falhou')
        report['et_party_procedure'] = {'report': str(parties), 'passed': values['passed']}
    selector = ROOT / 'extracao-gps/seletor-neural-et.json'
    if selector.is_file():
        values = json_read(selector)
        if not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError('A avaliação do seletor de seções diverge da versão ativa')
        report['et_router_experiment'] = {'report': str(selector), 'cases': len(values['pilot']),
                                           'promoted': False}
    retrieval = ROOT / 'extracao-gps/busca-textual-et.json'
    if retrieval.is_file():
        values = json_read(retrieval)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or len(values['held']) != len(values['with_pilot'])):
            raise ValueError('A avaliação da busca na ET está incompleta')
        report['et_retrieval_experiment'] = {'report': str(retrieval), 'cases': len(values['held']),
                                              'promoted': False}
    definitions = ROOT / 'extracao-gps/et-definicoes.json'
    if definitions.is_file():
        values = json_read(definitions)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['passed'] != len(values['cases']) or values['controls_passed'] != len(values['controls'])
                or not all(values['definitions'][key] for key in ('exact', 'missing', 'ambiguous'))):
            raise ValueError('A verificação das definições da ET falhou')
        report['et_definition_lookup'] = {'report': str(definitions), 'checks': 3}
    references = ROOT / 'extracao-gps/et-revisao-referencias.json'
    if references.is_file():
        values = json_read(references)
        checks = values['reference_revisions']
        if (values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['passed'] != len(values['cases']) or values['controls_passed'] != len(values['controls'])
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A verificação das revisões de referência da ET falhou')
        report['et_reference_lookup'] = {'report': str(references), 'checks': checks['passed']}
    acceptance = ROOT / 'extracao-gps/aceite-tabela-depois.json'
    if acceptance.is_file():
        values = json_read(acceptance)
        checks = values['acceptance_table']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A verificação da tabela de aceite falhou')
        report['et_acceptance_table'] = {'report': str(acceptance), 'checks': checks['passed']}
    coverage = ROOT / 'extracao-gps/ppu-cobertura-depois.json'
    if coverage.is_file():
        values = json_read(coverage)
        checks = values['item_coverage']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A verificação de cobertura da PPU falhou')
        report['ppu_item_coverage'] = {'report': str(coverage), 'checks': checks['passed']}
    incorporated = ROOT / 'extracao-gps/ppu-incorporada-depois.json'
    if incorporated.is_file():
        values = json_read(incorporated)
        checks = values['incorporated_activity']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A verificação da atividade incorporada falhou')
        report['ppu_incorporated_activity'] = {'report': str(incorporated), 'checks': checks['passed']}
    conflict = ROOT / 'extracao-gps/ppu-incorporacao-conflito-depois.json'
    if conflict.is_file():
        values = json_read(conflict)
        checks = values['incorporated_activity']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A verificação dos vínculos conflitantes da atividade incorporada falhou')
        report['ppu_incorporation_conflict'] = {'report': str(conflict), 'checks': checks['passed']}
    quantity_format = ROOT / 'extracao-gps/formato-quantitativo-depois.json'
    if quantity_format.is_file():
        values = json_read(quantity_format)
        checks = values['quantity_formats']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['cases']) or not all(row['exact'] for row in checks['cases'].values())):
            raise ValueError('A verificação dos formatos de quantidade falhou')
        report['quantity_format_cases'] = {'report': str(quantity_format), 'checks': checks['passed']}
    incorporated_journey = ROOT / 'entrevista-atividade-incorporada/report.json'
    if incorporated_journey.is_file():
        values = json_read(incorporated_journey)
        checks = values['incorporated_journey']
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or checks['passed'] != len(checks['checks']) or not all(checks['checks'].values())):
            raise ValueError('A atividade incorporada divergiu na jornada da entrevista à PPU')
        report['incorporated_journey'] = {'report': str(incorporated_journey), 'checks': checks['passed']}
    if informal.is_file():
        values = json_read(informal)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['answer_correct'] != len(values['cases'])
                or values['control_correct'] != len(values['controls'])):
            raise ValueError('A verificação informal de quantitativos falhou')
        report['informal_quantities'] = {'report': str(informal), 'answered': values['answer_correct'],
                                         'cases': len(values['cases']), 'controls': values['control_correct']}
    stages = ROOT / 'extracao-gps/etapas-quantitativas-depois.json'
    if stages.is_file():
        values = json_read(stages)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['stage_correct'] != len(values['stages'])
                or values['answer_correct'] != len(values['cases'])
                or values['control_correct'] != len(values['controls'])):
            raise ValueError('A verificação entre previsão, proposta e execução falhou')
        report['quantity_stages'] = {'report': str(stages), 'passed': values['stage_correct']}
    few_shot = ROOT / 'adaptacao-transferencia/report.json'
    if few_shot.is_file():
        values = json_read(few_shot)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or not values['calibration'] or not values['held']):
            raise ValueError('A adaptação dos pesos do Kaggle não está verificada')
        report['transfer_adaptation'] = {
            'report': str(few_shot), 'selection': values['selection'],
            'held_cases': sum(len(task['query']) for task in values['held']),
            'held_selected': {method: sum(task['methods'][method][str(dose)]['correct'] for task in values['held'])
                              for method, dose in values['selection'].items()},
        }
    wording = ROOT / 'adaptacao-transferencia/diagnostico-redacao.json'
    if wording.is_file():
        values = json_read(wording)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or not all(len(rows) == values['cases'] for rows in values['arms'].values())):
            raise ValueError('O diagnóstico de redação em referências históricas está incompleto')
        report['wording_diagnostic'] = {'report': str(wording), 'cases': values['cases'],
                                        'exact': {method: sum(row['exact_evidence'] for row in rows)
                                                  for method, rows in values['arms'].items()}}
    fixed = {
        **coordinated_artifacts,
        validated['active']: active['checkpoint_sha256'],
        validated['original_500m']: active['kaggle_original_sha256'],
        validated['original_198m']: archived['checkpoint_sha256'],
        previous_checkpoint: prior['checkpoint_sha256'],
        **{path: learned['arms'][key]['weights_sha256'] for key, path in verified_gpu.items()},
    }
    inherited_path = ROOT / 'liberacao-v3/linhagem-verificada.json'
    if inherited_path.is_file():
        inherited = json_read(inherited_path)
        if (not inherited['complete'] or inherited['promoted']
                or inherited['checkpoint_sha256'] != active['checkpoint_sha256']
                or inherited['archived_sha256'] != archived['checkpoint_sha256']
                or inherited['previous_sha256'] != prior['checkpoint_sha256']
                or inherited['parameters']['archive'] != archived['verified_parameter_count']
                or inherited['parameters']['active'] != active['active_base_parameters']
                or inherited['parameters']['trained_projection'] != learned['new_trained_parameters']
                or inherited['inherited_exact'] != len(inherited['inherited'])
                or not all(inherited['inherited'].values()) or not all(inherited['modules_preserved'].values())):
            raise ValueError('A conferência dos pesos herdados falhou')
        fixed[str(inherited_path)] = artifact_digest(inherited_path)
        report['inherited_weight_verification'] = {'report': str(inherited_path), 'tensors': inherited['inherited_exact'],
                                                   'trained_projection': inherited['parameters']['trained_projection']}
        forward_path = ROOT / 'extracao-gps/paridade-inferencia-base.json'
        if forward_path.is_file():
            forward = json_read(forward_path)
            rows = forward['cases']
            counts = {'exact_full': sum(row['same']['full'] for row in rows),
                      'exact_cached_prompt': sum(row['same']['cached_prompt'] for row in rows),
                      'positions': sum(row['positions'] for row in rows),
                      'decoded_tokens': sum(len(row['decoded']) for row in rows),
                      'decoded_tokens_equal': sum(token['original'] == token['expanded'] for row in rows for token in row['decoded']),
                      'max_cached_step_error': max(row['maximum_absolute_error']['cached_steps'] for row in rows)}
            widths = forward['expanded_output_projection']
            if (not forward['complete'] or not forward['fictional'] or forward['promoted'] or forward['route'] != 'base'
                    or forward['checkpoint_sha256'] != active['checkpoint_sha256']
                    or forward['archive_sha256'] != archived['checkpoint_sha256']
                    or forward['lineage_sha256'] != fixed[str(inherited_path)]
                    or any(forward[key] != value for key, value in counts.items())
                    or any(not 0 < len(row['decoded']) <= 12 for row in rows)
                    or not 0 < widths['nonzero'] < widths['total']):
                raise ValueError('A paridade de inferência da rota base está incompleta')
            fixed[str(forward_path)] = artifact_digest(forward_path)
            report['inherited_weight_verification']['inference'] = {'report': str(forward_path), 'prompts': len(rows), **counts}
            portable_forward = forward_path.with_name('paridade-inferencia-pacote.json')
            if portable_forward.is_file():
                replay = json_read(portable_forward)
                if (not replay['complete'] or not replay['separate_directory'] or not replay['same_bytes']
                        or replay['checkpoint_sha256'] != active['checkpoint_sha256'] or replay['archive_sha256'] != archived['checkpoint_sha256']
                        or replay['source_sha256'] != fixed[str(forward_path)]
                        or any(replay[key] != forward[key] for key in ('positions', 'decoded_tokens_equal'))):
                    raise ValueError('A paridade da rota base reproduzida pelo ZIP diverge do relatório')
                fixed[str(portable_forward)] = artifact_digest(portable_forward)
                report['inherited_weight_verification']['inference']['portable_replay'] = {'report': str(portable_forward)}
        projection_path = inherited_path.with_name('projecao-kaggle-verificada.json')
        if projection_path.is_file():
            projection = json_read(projection_path)
            installed = projection.pop('installed_projection')
            selected_method = learned['winner']
            if (projection != inherited or installed['method'] != selected_method
                    or installed['kaggle_version'] != active['latest_kaggle_version']
                    or installed['report_sha256'] != learned['gpu_report_sha256']
                    or installed['changed_from_parent'] != learned['new_trained_parameters']
                    or {arm for arm, matches in installed['matches_active'].items() if matches} != {selected_method}
                    or installed['archived_weights'] != {
                        arm: {'path': path, 'sha256': learned['arms'][arm]['weights_sha256']}
                        for arm, path in verified_gpu.items()}):
                raise ValueError('A projeção instalada não corresponde à rodada selecionada do Kaggle')
            fixed[str(projection_path)] = artifact_digest(projection_path)
            report['installed_kaggle_projection'] = {'report': str(projection_path), 'method': selected_method,
                                                     'version': installed['kaggle_version'],
                                                     'parameters': installed['changed_from_parent']}
            paired_retention_path = ROOT / 'extracao-gps/retencao-projecoes-pareadas.json'
            if paired_retention_path.is_file():
                paired_retention = json_read(paired_retention_path)
                checks = paired_retention['checks']
                expected = {'conversation': len(retained['checks']['conversation']),
                            'quantities': retained['checks']['quantities']['cases']}
                expected.update({f'{name}_{split}': retained['checks'][name][split]['cases']
                                 for name in ('incorporated', 'conflict', 'interview')
                                 for split in ('protected', 'corrected') if retained['checks'][name][split]['cases']})
                if (not paired_retention['complete'] or paired_retention['promoted'] or not paired_retention['in_memory']
                        or not paired_retention['restored'] or paired_retention['checkpoint_sha256'] != active['checkpoint_sha256']
                        or paired_retention['projection_report_sha256'] != fixed[str(projection_path)]
                        or paired_retention['sequential_sha256'] != installed['archived_weights']['sequential']['sha256']
                        or {name: row['cases'] for name, row in checks.items()} != expected
                        or paired_retention['cases'] != sum(expected.values())
                        or paired_retention['same'] != sum(row['cases'] - len(row['changes']) for row in checks.values())):
                    raise ValueError('A comparação de retenção das duas projeções está incompleta')
                fixed[str(paired_retention_path)] = artifact_digest(paired_retention_path)
                report['installed_kaggle_projection']['paired_retention'] = {'report': str(paired_retention_path),
                                                                             'same': paired_retention['same'],
                                                                             'cases': paired_retention['cases']}
                portable_pair = paired_retention_path.with_name('retencao-pareada-pacote.json')
                if portable_pair.is_file():
                    proof = json_read(portable_pair)
                    public_source = ROOT / 'extracao-gps/pncp-contratos-v3-revalidado.json'
                    if (not proof['complete'] or not proof['separate_directory'] or not proof['same_bytes']
                            or proof['checkpoint_sha256'] != active['checkpoint_sha256']
                            or proof['retention_sha256'] != fixed[str(paired_retention_path)]
                            or proof['retention_cases'] != paired_retention['cases']
                            or proof['public_contract_cases'] != len(json_read(public_source)['cases'])):
                        raise ValueError('A reprodução da retenção pelo ZIP diverge do relatório pareado')
                    check_artifact(public_source, proof['public_sha256'])
                    fixed[str(portable_pair)] = artifact_digest(portable_pair)
                    report['installed_kaggle_projection']['paired_retention']['portable'] = {'report': str(portable_pair)}
            effect_path = projection_path.with_name('efeito-projecao-kaggle.json')
            if effect_path.is_file():
                effect = json_read(effect_path)
                summaries = {}
                if (not effect['complete'] or effect['promoted']
                        or effect['checkpoint_sha256'] != active['checkpoint_sha256']
                        or effect['kaggle_version'] != installed['kaggle_version']
                        or effect['method'] != selected_method or any(effect['archive_differences'].values())):
                    raise ValueError('A reavaliação da projeção do Kaggle diverge da versão ativa')
                for split, archive_split in (('protected', 'retention'), ('calibration', 'calibration'), ('held', 'held')):
                    replayed = effect['splits'][split]
                    expected = learned['arms'][selected_method][archive_split]
                    if (any(replayed[key] != expected[key] for key in ('cases', 'archived_correct', 'correct'))
                            or replayed['regressions'] or set(replayed['changes']) != set(expected['changes'])):
                        raise ValueError(f'A reavaliação divergiu no conjunto {split}')
                    summaries[split] = {'cases': replayed['cases'], 'without': replayed['archived_correct'],
                                        'with': replayed['correct'], 'changed': len(replayed['changes'])}
                promoted_gpu_report = Path(report['promoted_band_trial']['report'])
                for path, key in ((promoted_gpu_report.with_name('cases.json'), 'fixtures_sha256'),
                                  (Path(active['learned_band_report']), 'promotion_report_sha256')):
                    check_artifact(path, effect[key])
                fixtures = json_read(promoted_gpu_report.with_name('cases.json'))
                for split in summaries:
                    groups = {}
                    changes = effect['splits'][split]['changes']
                    for case in fixtures[split]:
                        key = case['key']
                        before = learned['reference'][key]
                        after = learned['arms'][selected_method]['output'][key]
                        if key in changes and changes[key] != {'expected': before, 'measured': after}:
                            raise ValueError(f'A resposta recuperada divergiu da promoção: {key}')
                        group = groups.setdefault(before['group'], {'cases': 0, 'without': 0, 'with': 0})
                        group['cases'] += 1
                        group['without'] += before['answer'] is not None
                        group['with'] += after['answer'] is not None
                    if any(sum(group[key] for group in groups.values()) != summaries[split][key]
                           for key in ('cases', 'without', 'with')):
                        raise ValueError(f'Os totais por tipo de tarefa divergem no conjunto {split}')
                    summaries[split]['by_task'] = groups
                fixed[str(effect_path)] = artifact_digest(effect_path)
                report['installed_kaggle_projection']['effect'] = {'report': str(effect_path), 'splits': summaries}
                portable_effect = effect_path.with_name('efeito-projecao-pacote-extraido.json')
                if portable_effect.is_file():
                    fixed[check_artifact(portable_effect, fixed[str(effect_path)])] = fixed[str(effect_path)]
                    report['installed_kaggle_projection']['effect']['portable_replay'] = str(portable_effect)
    if 'gpu_transfer' in report:
        fixed.update({path: gpu['arms'][key]['weights_sha256'] for key, path in report['gpu_transfer']['weights'].items()})
        competing_transfer = ROOT / 'extracao-gps/transferencia-kaggle-fontes-concorrentes.json'
        if competing_transfer.is_file():
            reserve = json_read(competing_transfer)
            source = Path(report['gpu_transfer']['report'])
            check_artifact(source, reserve['source_sha256'])
            cases_path = source.with_name('cases.json')
            check_artifact(cases_path, reserve['cases_sha256'])
            known_families = {case['family'] for split in json_read(cases_path).values() for case in split}
            methods = {'v3', 'sequential', 'reptile', 'sequential_direct', 'reptile_direct'}
            if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted']
                    or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                    or reserve['weights'] != {key: arm['weights_sha256'] for key, arm in gpu['arms'].items()}
                    or known_families.intersection(reserve['families'])
                    or set(reserve['results']) != {'clean', 'competing'}
                    or any(set(results) != methods for results in reserve['results'].values())):
                raise ValueError('A reserva de transferência diverge da rodada pareada do Kaggle')
            transfer_totals = {}
            for split, results in reserve['results'].items():
                transfer_totals[split] = {}
                for method, arm in results.items():
                    rows = arm['cases']
                    if (arm['correct'] != sum(row['pass'] for row in rows) or
                            [row['case'] for row in rows] != [row['case'] for row in results['v3']['cases']] or
                            any(row['pass'] != (row['output']['answer'] is not None and not row['copied_distractor']) for row in rows)):
                        raise ValueError('Os acertos da reserva de transferência divergem das respostas')
                    transfer_totals[split][method] = {'cases': len(rows), 'correct': arm['correct'],
                                                       'controls_changed': len(arm['controls_changed'])}
            fixed[str(competing_transfer)] = artifact_digest(competing_transfer)
            report['gpu_transfer']['competing_reserve'] = {'report': str(competing_transfer), 'totals': transfer_totals}
            decoding_path = competing_transfer.with_name('transferencia-kaggle-decodificacao-conflitos.json')
            if decoding_path.is_file():
                decoded = json_read(decoding_path)
                if (not decoded['complete'] or not decoded['fictional'] or decoded['promoted']
                        or decoded['checkpoint_sha256'] != active['checkpoint_sha256']
                        or decoded['source_sha256'] != fixed[str(competing_transfer)] or decoded['kaggle_sha256'] != reserve['source_sha256']
                        or decoded['weights'] != reserve['weights']):
                    raise ValueError('A decodificação dos conflitos diverge da reserva de transferência')
                totals = {}
                for method in reserve['weights']:
                    original = {row['case']['key']: row for row in reserve['results']['competing'][f'{method}_direct']['cases']
                                if row['output']['group'] == 'conflict'}
                    replay = {row['key']: row for row in decoded['cases'] if row['method'] == method}
                    if (set(original) != set(replay) or any(replay[key]['archived'] != row['output']
                            or replay[key]['values'] != row['case']['values'] or replay[key]['archive_pass'] != row['pass']
                            for key, row in original.items())):
                        raise ValueError('As respostas recuperadas divergem dos conflitos arquivados')
                    totals[method] = {'cases': len(replay), 'archived': sum(row['archive_pass'] for row in replay.values()),
                                      **{key: sum(row['passes'][key] for row in replay.values()) for key in ('ranking', 'fixed')}}
                if totals != decoded['totals']:
                    raise ValueError('Os totais da decodificação dos conflitos divergem')
                fixed[str(decoding_path)] = artifact_digest(decoding_path)
                report['gpu_transfer']['competing_reserve']['conflict_decoding'] = {'report': str(decoding_path), 'totals': totals}
    passage_meta = ROOT / 'roteamento-et-meta-adaptacao/report.json'
    if passage_meta.is_file():
        values = json_read(passage_meta)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['candidate_promoted'] or len(values['arms']) != 4):
            raise ValueError('O experimento de busca com meta-learning está incompleto')
        metrics = {}
        for arm, details in values['arms'].items():
            path = passage_meta.with_name(f'{arm}.pt')
            fixed[check_artifact(path, details['weights_sha256'])] = details['weights_sha256']
            metrics[arm] = {
                phase: {key: details[phase][key] for key in ('section_hits', 'safe_reviews', 'wrong_citations')}
                for phase in ('held', 'after_four_examples')
            }
        report['et_passage_meta_experiment'] = {'report': str(passage_meta), 'arms': metrics, 'promoted': False}
    replay = ROOT / 'roteamento-et-replay/report.json'
    if replay.is_file():
        values = json_read(replay)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['candidate_promoted'] or set(values['arms']) != {'sequential', 'reptile'}):
            raise ValueError('O experimento de reapresentação de exemplos está incompleto')
        check_artifact(passage_meta, values['prior_report_sha256'])
        methods = {}
        for method, arm in values['arms'].items():
            methods[method] = {'selected_ratio': arm['selected_ratio'], 'weights': []}
            for trial in arm['held']:
                path = replay.with_name(trial['weights'])
                fixed[check_artifact(path, trial['weights_sha256'])] = trial['weights_sha256']
                methods[method]['weights'].append(str(path))
        report['et_replay_experiment'] = {'report': str(replay), 'methods': methods, 'promoted': False}
    recalibration = ROOT / 'roteamento-et-recalibrado/report.json'
    if recalibration.is_file():
        values = json_read(recalibration)
        if (not values['complete'] or not values['recalibration'] or values['candidate_promoted']
                or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or set(values['arms']) != {'sequential', 'reptile'}):
            raise ValueError('A recalibração do ranqueador de ET está incompleta')
        check_artifact(passage_meta, values['prior_report_sha256'])
        methods = {}
        for method, arm in values['arms'].items():
            methods[method] = {'selected': arm['selected_config'], 'replication_cases': len(arm['replication']['baseline']['rows'])}
            for trial in arm['held']:
                path = recalibration.with_name(trial['weights'])
                fixed[check_artifact(path, trial['weights_sha256'])] = trial['weights_sha256']
        report['et_recalibration_experiment'] = {'report': str(recalibration), 'methods': methods, 'promoted': False}
    technical_transfer = ROOT / 'transferencia-tecnica/report.json'
    if technical_transfer.is_file():
        values = json_read(technical_transfer)
        if not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']:
            raise ValueError('A validação técnica dos pesos candidatos está incompleta')
        report['technical_transfer'] = {
            'report': str(technical_transfer), 'selection': values['selection'],
            'held_cases': values['held']['cases'], 'held_reference': values['held']['v3'],
            'held': {name: row['correct'] for name, row in values['held']['arms'].items()},
            'controls': {name: row['correct'] for name, row in values['controls'].items()},
        }
    workflow = ROOT / 'extracao-gps/estados-a-partir-de-documentos.json'
    if workflow.is_file():
        values = json_read(workflow)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['end_to_end_exact'] != len(values['cases'])):
            raise ValueError('A verificação dos estados de ET e PPU a partir dos documentos falhou')
        report['workflow_from_documents'] = {'report': str(workflow), 'checks': values['end_to_end_exact']}
    guarded_workflow = ROOT / 'extracao-gps/estados-controversos-depois.json'
    if guarded_workflow.is_file():
        values = json_read(guarded_workflow)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['end_to_end_exact'] != len(values['cases'])
                or any(row['state'] != 'review' or row['answer'] is not None for row in values['cases'])):
            raise ValueError('A verificação de documentos com evidência conflitante falhou')
        report['guarded_workflow'] = {'report': str(guarded_workflow), 'checks': values['end_to_end_exact']}
    guidance = ROOT / 'extracao-gps/piloto-orientacao-et-ppu.json'
    if guidance.is_file():
        results = {}
        for label, path in (('normal', guidance), ('controls', guidance.with_name('piloto-orientacao-controles.json'))):
            values = json_read(path)
            if (not values['complete'] or not values['pilot'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                    or values['end_to_end_exact'] != len(values['cases'])):
                raise ValueError('A verificação de orientação por item no piloto falhou')
            results[label] = {'report': str(path), 'checks': values['end_to_end_exact']}
            fixed[str(path)] = artifact_digest(path)
        report['pilot_item_guidance'] = results
    activity_parent = ROOT / 'extracao-gps/piloto-atividade-pai-depois.json'
    if activity_parent.is_file():
        values = json_read(activity_parent)
        cases = values['activity_parent']
        if (not values['complete'] or not values['pilot'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['end_to_end_exact'] != len(values['cases']) or not all(cases['checks'].values())):
            raise ValueError('A verificação do item principal da atividade incorporada falhou')
        report['pilot_incorporation_parent'] = {'report': str(activity_parent), 'checks': cases['passed']}
    manual_path = ROOT / 'extracao-gps/manual-perguntas-ineditas.json'
    if manual_path.is_file():
        manual = json_read(manual_path)
        if (not manual['complete'] or manual['promoted'] or manual['uses_model_inference']
                or sum(row['total'] for row in manual['groups'].values()) != len(manual['cases'])
                or sum(row['passed'] for row in manual['groups'].values()) != sum(row['pass'] for row in manual['cases'])):
            raise ValueError('O teste do manual do GPS está incompleto')
        for name, digest in manual['notes_sha256'].items():
            note = ROOT / 'piloto-procedimentos/guia' / name
            fixed[check_artifact(note, digest)] = digest
        fixed[str(manual_path)] = artifact_digest(manual_path)
        report['procedure_manual'] = {'report': str(manual_path), 'groups': manual['groups'], 'notes_sha256': manual['notes_sha256']}
        composed_path = manual_path.with_name('manual-orientacao-composta.json')
        if composed_path.is_file():
            composed = json_read(composed_path)
            totals = {}
            for split in ('retest', 'reserved'):
                rows = [row for row in composed['cases'] if row['split'] == split]
                totals[split] = {'cases': len(rows), **{mode: sum(row['pass'][mode] for row in rows)
                                                       for mode in ('baseline', 'composed')}}
            retest = [row for row in composed['cases'] if row['split'] == 'retest']
            if (not composed['complete'] or composed['promoted'] or composed['uses_model_inference']
                    or composed['source_sha256'] != fixed[str(manual_path)] or composed['notes_sha256'] != manual['notes_sha256']
                    or composed['totals'] != totals or len(retest) != len(manual['cases'])
                    or any((before['question'], before['result'], before['pass']) != (after['question'], after['baseline'], after['pass']['baseline'])
                           for before, after in zip(manual['cases'], retest, strict=True))):
                raise ValueError('A comparação da orientação composta diverge do manual')
            fixed[str(composed_path)] = artifact_digest(composed_path)
            report['procedure_manual']['composition'] = {'report': str(composed_path), 'totals': totals}
        retrieval_path = manual_path.with_name('manual-recuperacao-neural.json')
        if retrieval_path.is_file():
            retrieval = json_read(retrieval_path)
            rows = retrieval['cases']
            modes = ('lexical', 'neural', 'combined')
            metrics = {}
            for split in ('retest', 'reserved'):
                subset = [row for row in rows if row['split'] == split]
                metrics[split] = {'cases': len(subset), 'modes': {mode: {
                    'top1': sum(row['ranks'][mode] == 1 for row in subset),
                    'top3': sum(row['ranks'][mode] <= 3 for row in subset)} for mode in modes}}
            if (not retrieval['complete'] or retrieval['promoted'] or not retrieval['uses_model_inference'] or not retrieval['fixed_notes']
                    or retrieval['source_sha256'] != fixed[str(manual_path)] or retrieval['notes_sha256'] != manual['notes_sha256']
                    or retrieval['checkpoint_sha256'] != active['checkpoint_sha256'] or retrieval['metrics'] != metrics
                    or len({row['question'] for row in rows}) != len(rows)
                    or any(set(row['rankings'][mode]) != set(manual['notes_sha256'])
                           or row['rankings'][mode].index(row['expected']) + 1 != row['ranks'][mode]
                           for row in rows for mode in modes)):
                raise ValueError('A comparação de busca neural diverge das notas e das classificações do manual')
            fixed[str(retrieval_path)] = artifact_digest(retrieval_path)
            report['procedure_manual']['neural_retrieval'] = {'report': str(retrieval_path), 'metrics': metrics}
            examples_path = retrieval_path.with_name('manual-recuperacao-exemplos.json')
            if examples_path.is_file():
                examples = json_read(examples_path)
                modes = ('lexical', 'neural_examples', 'lexical_examples', 'guarded_lexical_examples')
                totals = {}
                for split in ('retest', 'reserved', 'fresh'):
                    subset = [row for row in examples['cases'] if row['split'] == split]
                    totals[split] = {'cases': len(subset), 'modes': {mode: {
                        'top1': sum(row['ranks'][mode] == 1 for row in subset),
                        'top3': sum(row['ranks'][mode] <= 3 for row in subset),
                        'lost_lexical_top1': sum(row['ranks']['lexical'] == 1 and row['ranks'][mode] != 1 for row in subset),
                        'recovered_lexical_top1': sum(row['ranks']['lexical'] != 1 and row['ranks'][mode] == 1 for row in subset),
                    } for mode in modes}}
                support = {question.strip().casefold() for group in examples['support'].values() for question in group}
                if (not examples['complete'] or examples['promoted'] or not examples['uses_model_inference']
                        or examples['checkpoint_sha256'] != active['checkpoint_sha256']
                        or examples['source_sha256'] != fixed[str(retrieval_path)] or examples['notes_sha256'] != manual['notes_sha256']
                        or examples['metrics'] != totals or support & {row['question'].strip().casefold() for row in examples['cases']}
                        or set(examples['support']) != set(manual['notes_sha256'])
                        or any(len(group) != 2 for group in examples['support'].values())
                        or any(set(row['orders'][mode]) != set(manual['notes_sha256'])
                               or row['orders'][mode].index(row['expected']) + 1 != row['ranks'][mode]
                               for row in examples['cases'] for mode in modes)
                        or any((before['question'], before['ranks']['lexical']) != (after['question'], after['ranks']['lexical'])
                               for before, after in zip(retrieval['cases'], examples['cases']))):
                    raise ValueError('A recuperação a partir de exemplos diverge da bateria do manual')
                fixed[str(examples_path)] = artifact_digest(examples_path)
                report['procedure_manual']['example_retrieval'] = {'report': str(examples_path), 'metrics': totals}
                suggestions_path = examples_path.with_name('manual-sugestoes-revisao.json')
                if suggestions_path.is_file():
                    suggestions = json_read(suggestions_path)
                    checked_rows = suggestions['cases']
                    archived_rows = [row for row in checked_rows if row['split'] != 'controls']
                    if (not suggestions['complete'] or suggestions['promoted'] or suggestions['uses_model_inference']
                            or not suggestions['keeps_reply_verbatim'] or suggestions['notes_sha256'] != manual['notes_sha256']
                            or suggestions['source_sha256'] != fixed[str(examples_path)]
                            or len(archived_rows) != len(examples['cases'])
                            or any((after['question'], after['expected'], after['split']) != (before['question'], before['expected'], before['split'])
                                   for before, after in zip(examples['cases'], archived_rows, strict=True))
                            or any(not set(row['example_shortlist']) <= set(row['original_candidates']) for row in checked_rows)):
                        raise ValueError('As sugestões do manual divergem da bateria de recuperação')
                    for split, totals in suggestions['totals'].items():
                        rows = [row for row in checked_rows if row['split'] == split]
                        if (totals['cases'] != len(rows) or totals['review'] != sum(row['response']['status'] == 'review' for row in rows)
                                or any(totals[key] != sum(row['expected'] in row[key] for row in rows)
                                       for key in ('fixed_shortlist', 'example_shortlist'))):
                            raise ValueError('Os totais das sugestões para revisão divergem')
                    fixed[str(suggestions_path)] = artifact_digest(suggestions_path)
                    report['procedure_manual']['review_suggestions'] = {'report': str(suggestions_path), 'totals': suggestions['totals']}
                    guidance_path = suggestions_path.with_name('manual-entrevista-normas.json')
                    if guidance_path.is_file():
                        guidance = json_read(guidance_path)
                        retested = [row for row in guidance['cases'] if row['split'] == 'retest']
                        if (not guidance['complete'] or guidance['promoted'] or guidance['uses_model_inference']
                                or guidance['notes_sha256'] != manual['notes_sha256']
                                or guidance['source_sha256'] != fixed[str(suggestions_path)] or len(retested) != len(checked_rows)
                                or any((after['question'], after['baseline']) != (before['question'], before['response'])
                                       for before, after in zip(checked_rows, retested, strict=True))):
                            raise ValueError('A orientação sobre entrevista e normas diverge do manual arquivado')
                        for split, metrics in guidance['totals'].items():
                            selected = [row for row in guidance['cases'] if row['split'] == split]
                            if metrics != {'cases': len(selected), 'baseline': sum(row['marks']['baseline'] for row in selected),
                                           'candidate': sum(row['marks']['candidate'] for row in selected),
                                           'changes': sum(row['baseline'] != row['candidate'] for row in selected),
                                           'regressions': sum(row['marks']['baseline'] and not row['marks']['candidate'] for row in selected)}:
                                raise ValueError('Os totais da orientação sobre entrevista e normas divergem')
                        fixed[str(guidance_path)] = artifact_digest(guidance_path)
                        report['procedure_manual']['guidance_routes'] = {'report': str(guidance_path), 'totals': guidance['totals']}
    evidence = (
        Path(active['retention_report']), Path(active['learned_band_report']), Path(report['promoted_band_trial']['report']),
        ROOT / 'kaggle-execucoes.json', ROOT / 'LEIA-ME.md', ROOT / 'RESUMO-PESQUISA.md',
        ROOT / 'extracao-gps/ponta-a-ponta-secoes.json',
        *(Path(report[key]['report']) for key in ('retention_revalidated', 'gpu_transfer', 'new_families',
                                                 'transfer_replication', 'historical_transfer_layout', 'historical_transfer_compact',
                                                 'historical_retry_cost', 'interview_history_normalization',
                                                 'mixed_session', 'interview_to_ppu',
                                                 'kaggle_reconstruction', 'informal_quantities',
                                                 'quantity_stages', 'transfer_adaptation',
                                                 'interview_source_roles', 'ppu_revision_link', 'reordered_items',
                                                 'partial_measurement', 'wording_diagnostic', 'et_section_coverage',
                                                 'et_section_replication', 'et_router_experiment',
                                                 'et_retrieval_experiment', 'et_definition_lookup', 'et_reference_lookup',
                                                 'et_acceptance_table', 'ppu_item_coverage', 'ppu_incorporated_activity',
                                                 'incorporated_journey', 'ppu_incorporation_conflict', 'technical_transfer',
                                                 'workflow_from_documents', 'guarded_workflow', 'quantity_format_cases',
                                                 'pilot_incorporation_parent', 'et_passage_meta_experiment',
                                                 'et_replay_experiment', 'et_recalibration_experiment',
                                                 'et_party_procedure')
           if key in report),
    )
    for path in evidence:
        fixed[str(path)] = artifact_digest(path)
    for name in ('natural_et_ppu_journey', 'natural_et_ppu_paraphrases', 'natural_et_ppu_intents_held',
                 'natural_et_ppu_intents_revised', 'natural_et_ppu_deferral', 'natural_et_ppu_correction',
                 'natural_et_ppu_quantity_correction', 'natural_et_ppu_quantity_correction_language',
                 'natural_et_ppu_quantity_correction_held', 'natural_et_ppu_quantity_correction_explicit'):
        if name in report:
            path = report[name]['report']
            fixed[path] = artifact_digest(Path(path))
            if retention := report[name].get('retention'):
                fixed[retention] = artifact_digest(Path(retention))
    for phase in chat_runs.values():
        for arm in ('baseline', 'candidate'):
            path = phase[arm]['report']
            fixed[path] = artifact_digest(Path(path))
    for phase in hold_trials.values():
        for path in (phase['baseline_report'], phase['report']):
            fixed[path] = artifact_digest(Path(path))
    for trial in guidance_trials.values():
        path = trial['report']
        fixed[path] = artifact_digest(Path(path))
    if 'natural_et_ppu_chat_followup' in report:
        fixed[str(followup)] = artifact_digest(followup)
    if 'natural_et_ppu_chat_inspection' in report:
        for path in (inspection, inspection_replay):
            fixed[str(path)] = artifact_digest(path)
    if 'natural_et_ppu_event_existence' in report:
        fixed[str(event_existence)] = artifact_digest(event_existence)
    if 'natural_et_ppu_inspection_record' in report:
        fixed[str(inspection_record)] = artifact_digest(inspection_record)
    geometry = ROOT / 'evolucao-projecao-metalearning/report.json'
    if geometry.is_file():
        evolved = json_read(geometry)
        if evolved['complete']:
            if (not evolved['fictional'] or evolved['promoted']
                    or evolved['checkpoint_sha256'] != active['checkpoint_sha256']
                    or len(evolved['held']) != 2 or len(evolved['controls']) != 4
                    or [row['width'] for row in evolved['geometries']] != [256, 512]
                    or evolved['selected_width'] not in (256, 512)
                    or evolved['local_updates'] != 4):
                raise ValueError('O ensaio de evolução da projeção diverge da configuração avaliada')
            archive = ROOT / 'kaggle-382271103/cases.json'
            check_artifact(archive, evolved['archive_sha256'])
            calibration = evolved['geometries'][0]['calibration']
            partitions = {'train': evolved['train'], 'controls': evolved['controls']}
            for name, tasks in (('calibration', calibration), ('held', evolved['held'])):
                for role in ('support', 'query'):
                    partitions[f'{name}_{role}'] = [case for task in tasks for case in task[role]]
            for field in ('key', 'prompt'):
                values = [row[field] for cases in partitions.values() for row in cases]
                if len(values) != len(set(values)):
                    raise ValueError(f'As partições da evolução da projeção repetem {field}')
            family_sets = [{row['family'] for row in partitions[name]}
                           for name in ('train', 'calibration_query', 'held_query', 'controls')]
            if any(left & right for left, right in combinations(family_sets, 2)):
                raise ValueError('As partições da evolução da projeção compartilham famílias')
            for tasks in (calibration, evolved['held']):
                if any(row['family'] != task['family'] for task in tasks
                       for row in task['support'] + task['query']):
                    raise ValueError('Os exemplos de adaptação ou avaliação divergem da família registrada')
            archived_prompts = {row['prompt'] for rows in json_read(archive).values() for row in rows}
            if any(row['prompt'] in archived_prompts for name, cases in partitions.items()
                   if name != 'controls' for row in cases):
                raise ValueError('O ensaio de evolução da projeção repetiu perguntas da rodada anterior')
            for name, digest in evolved['weights'].items():
                fixed[check_artifact(geometry.with_name(name), digest)] = digest
            for trial in evolved['geometries']:
                if [(task['family'], task['support'], task['query']) for task in trial['calibration']] != [
                    (task['family'], task['support'], task['query']) for task in calibration
                ]:
                    raise ValueError('As larguras foram comparadas com exemplos diferentes de calibração')
                budgets = {row['updates'] for row in trial['training'].values()}
                if len(budgets) != 1 or any(row['trainable_parameters'] != 768 * trial['width']
                                             for row in trial['training'].values()):
                    raise ValueError('O ensaio sequencial e Reptile usou orçamentos diferentes')
            held_summary = {}
            for method in ('sequential', 'reptile'):
                arms = [task['methods'][method] for task in evolved['held']]
                for arm in arms:
                    if (len(arm['losses']) != evolved['local_updates']
                            or any(arm[stage] != sum(answer[f'{stage}_exact'] for answer in arm['answers'])
                                   for stage in ('before', 'after'))):
                        raise ValueError('O reteste de adaptação não corresponde às respostas salvas')
                held_summary[method] = {stage: sum(arm[stage] for arm in arms) for stage in ('before', 'after')}
                held_summary[method]['changed_controls'] = sum(len(arm['changed_controls']) for arm in arms)
            fixed[str(geometry)] = artifact_digest(geometry)
            report['projection_evolution'] = {'report': str(geometry), 'width': evolved['selected_width'],
                                              'held': held_summary, 'reference': evolved['v3']['normalized'],
                                              'partition_cases': {name: len(cases) for name, cases in partitions.items()},
                                              'promoted': False}
            cross_family = geometry.with_name('transferencia-cruzada.json')
            if cross_family.is_file():
                cross = json_read(cross_family)
                if cross['complete']:
                    if (not cross['fictional'] or cross['promoted'] or len(cross['pairs']) != 2
                            or cross['source_sha256'] != fixed[str(geometry)]
                            or cross['checkpoint_sha256'] != active['checkpoint_sha256']):
                        raise ValueError('O reteste entre famílias diverge da rodada de adaptação')
                    for method, held_result in held_summary.items():
                        arms = [pair['methods'][method] for pair in cross['pairs']]
                        if (sum(arm['before'] for arm in arms) != held_result['before']
                                or sum(arm['same_family'] for arm in arms) != held_result['after']
                                or any(arm['cross_family'] != sum(row['exact'] for row in arm['cases'])
                                       for arm in arms)):
                            raise ValueError('As respostas entre famílias não correspondem à adaptação registrada')
                        held_result['cross_family'] = sum(arm['cross_family'] for arm in arms)
                        held_result['cross_changed_controls'] = sum(len(arm['changed_controls']) for arm in arms)
                    fixed[str(cross_family)] = artifact_digest(cross_family)
                    report['projection_evolution']['cross_family_report'] = str(cross_family)
            width_reserve = geometry.with_name('larguras-reserva.json')
            if width_reserve.is_file():
                reserve = json_read(width_reserve)
                known = {row['family'] for row in evolved['train'] + evolved['controls']}
                known.update(task['family'] for row in evolved['geometries'] for task in row['calibration'])
                known.update(task['family'] for task in evolved['held'])
                expected_weights = {name: digest for name, digest in evolved['weights'].items()
                                    if name.startswith(('256-', '512-'))}
                if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted']
                        or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                        or reserve['source_sha256'] != fixed[str(geometry)] or reserve['weights'] != expected_weights
                        or reserve['controls'] != evolved['controls'] or known.intersection(reserve['families'])):
                    raise ValueError('A reserva de larguras usou outros pesos, controles ou famílias já treinadas')
                summaries = {}
                reference_cases = [row['case'] for row in reserve['results']['v3']['cases']]
                for arm, result in reserve['results'].items():
                    cases = result['cases']
                    if [row['case'] for row in cases] != reference_cases or result['correct'] != sum(row['exact'] for row in cases):
                        raise ValueError('A reserva de larguras alterou as perguntas ou os totais')
                    summaries[arm] = {'correct': result['correct'], 'cases': len(cases), 'changed_controls': len(result['changed_controls'])}
                fixed[str(width_reserve)] = artifact_digest(width_reserve)
                report['projection_evolution']['width_reserve'] = {'report': str(width_reserve), 'results': summaries}
                competing_path = geometry.with_name('larguras-fontes-concorrentes.json')
                if competing_path.is_file():
                    competing = json_read(competing_path)
                    for field in ('complete', 'fictional', 'promoted', 'checkpoint_sha256', 'source_sha256',
                                  'weights', 'families', 'controls'):
                        if competing[field] != reserve[field]:
                            raise ValueError('O teste de larguras com fontes concorrentes mudou as condições básicas')
                    if (competing['competing_from_sha256'] != fixed[str(width_reserve)]
                            or set(competing['results']) != set(reserve['results'])):
                        raise ValueError('O teste de fontes concorrentes diverge da reserva de larguras')
                    summaries = {}
                    for arm, result in competing['results'].items():
                        for old, new in zip(reference_cases, result['cases'], strict=True):
                            current = new['case']
                            if (any(value != current[key] for key, value in old.items() if key != 'prompt')
                                    or len(new['other_values']) != 2 or any(value not in current['prompt'] for value in new['other_values'])
                                    or new['copied_other_value'] != any(value in (new['response']['answer'] or '')
                                                                        for value in new['other_values'])):
                                raise ValueError('O teste de fontes concorrentes mudou um caso ou marcou incorretamente os valores')
                        if result['correct'] != sum(row['exact'] for row in result['cases']):
                            raise ValueError('O total do teste de fontes concorrentes diverge das respostas')
                        summaries[arm] = {'correct': result['correct'], 'cases': len(result['cases']),
                                          'changed_controls': len(result['changed_controls']),
                                          'other_values': sum(row['copied_other_value'] for row in result['cases'])}
                    fixed[str(competing_path)] = artifact_digest(competing_path)
                    report['projection_evolution']['width_competing'] = {'report': str(competing_path), 'results': summaries}
            diverse_support = ROOT / 'evolucao-apoio-diverso/report.json'
            if diverse_support.is_file():
                support = json_read(diverse_support)
                if support['complete']:
                    if (not support['fictional'] or support['promoted'] or support['source_sha256'] != fixed[str(geometry)]
                            or support['checkpoint_sha256'] != active['checkpoint_sha256']
                            or support['width'] != evolved['selected_width'] or support['support_examples'] != 2
                            or support['updates'] != evolved['local_updates']
                            or set(support['methods']) != {'sequential', 'reptile'}):
                        raise ValueError('O ensaio de apoio diverso não corresponde à rodada anterior')
                    for name, digest in support['weights'].items():
                        fixed[check_artifact(diverse_support.with_name(name), digest)] = digest
                    results = {}
                    for method, modes in support['methods'].items():
                        if set(modes) != {'single_family', 'mixed_families'}:
                            raise ValueError('Falta uma condição de apoio no reteste')
                        results[method] = {}
                        for mode, outcome in modes.items():
                            if (len(outcome['answers']) != support['cases'] or len(outcome['losses']) != support['updates']
                                    or any(outcome[stage] != sum(case[f'{stage}_exact'] for case in outcome['answers'])
                                           for stage in ('before', 'after'))):
                                raise ValueError('O resultado de apoio diverso não reproduz as respostas registradas')
                            results[method][mode] = {key: outcome[key] for key in ('before', 'after', 'changed_controls')}
                    fixed[str(diverse_support)] = artifact_digest(diverse_support)
                    report['projection_evolution']['diverse_support'] = {'report': str(diverse_support),
                                                                         'cases': support['cases'], 'v3': support['v3'],
                                                                         'methods': results}
            support_formats = ROOT / 'evolucao-formatos-apoio/report.json'
            if support_formats.is_file():
                formats = json_read(support_formats)
                if formats['complete']:
                    if (not formats['fictional'] or formats['promoted'] or formats['source_sha256'] != fixed[str(geometry)]
                            or formats['checkpoint_sha256'] != active['checkpoint_sha256']
                            or formats['width'] != evolved['selected_width'] or formats['support_examples'] != 2
                            or formats['updates'] != evolved['local_updates'] or len(formats['held']) != formats['cases']
                            or set(formats['methods']) != {'sequential', 'reptile'}):
                        raise ValueError('O reteste de formatos de apoio diverge da rodada anterior')
                    original_formats = formats['formats']['original_formats']
                    mixed_formats = formats['formats']['mixed_formats']
                    if (len(original_formats) != formats['support_examples'] or any(
                            old['prompt'] == new['prompt'] or any(old[key] != new[key] for key in old if key != 'prompt')
                            for old, new in zip(original_formats, mixed_formats, strict=True))):
                        raise ValueError('Os formatos usam exemplos ou dados de apoio diferentes')
                    for name, digest in formats['weights'].items():
                        fixed[check_artifact(support_formats.with_name(name), digest)] = digest
                    results = {}
                    for method, modes in formats['methods'].items():
                        if set(modes) != {'original_formats', 'mixed_formats'}:
                            raise ValueError('Falta uma condição no ensaio de formatos de apoio')
                        results[method] = {}
                        for mode, outcome in modes.items():
                            if (len(outcome['answers']) != formats['cases'] or len(outcome['losses']) != formats['updates']
                                    or any(outcome[stage] != sum(case[f'{stage}_exact'] for case in outcome['answers'])
                                           for stage in ('before', 'after'))):
                                raise ValueError('O reteste de formatos não reproduz as respostas registradas')
                            results[method][mode] = {key: outcome[key] for key in ('before', 'after', 'changed_controls')}
                    fixed[str(support_formats)] = artifact_digest(support_formats)
                    report['projection_evolution']['support_formats'] = {'report': str(support_formats),
                                                                          'cases': formats['cases'], 'v3': formats['v3'],
                                                                          'methods': results}
                    competing_records = ROOT / 'evolucao-registros-concorrentes/report.json'
                    if competing_records.is_file():
                        competing = json_read(competing_records)
                        if competing['complete']:
                            if (not competing['fictional'] or competing['promoted']
                                    or competing['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or competing['geometry_sha256'] != fixed[str(geometry)]
                                    or competing['source_sha256'] != fixed[str(support_formats)]
                                    or competing['controls'] != len(evolved['controls'])
                                    or set(competing['methods']) != {'sequential', 'reptile'}):
                                raise ValueError('O teste de registros concorrentes diverge das projeções arquivadas')
                            counts = {}
                            for label, measured in (('v3_raw', competing['v3_raw']),
                                                    ('v3_normalized_retry', competing['v3_normalized_retry']),
                                                    *competing['methods'].items()):
                                rows = measured['cases']
                                if (len(rows) != competing['cases'] or measured['exact'] != sum(row['exact'] for row in rows)
                                        or measured['distractors'] != sum(row['distractor_returned'] for row in rows)
                                        or (label in competing['methods'] and measured['weights_sha256']
                                            != formats['weights'][f'{label}-mixed_formats.pt'])):
                                    raise ValueError('A avaliação de registros concorrentes diverge das saídas salvas')
                                counts[label] = {key: measured[key] for key in ('exact', 'refused', 'distractors')}
                            fixed[str(competing_records)] = artifact_digest(competing_records)
                            report['projection_evolution']['competing_records'] = {
                                'report': str(competing_records), 'cases': competing['cases'], 'methods': counts,
                            }
                            history_selection = ROOT / 'extracao-gps/historico-selecao-na-fonte.json'
                            if history_selection.is_file():
                                selection = json_read(history_selection)
                                if (not selection['complete'] or not selection['fictional'] or selection['promoted']
                                        or selection['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or selection['source_sha256'] != fixed[str(competing_records)]
                                        or selection['passed'] != sum(row['exact'] for row in selection['cases'])
                                        or selection['writing_checks'] != sum('writing' in row for row in selection['cases'])):
                                    raise ValueError('A avaliação de seleção de fontes diverge dos casos arquivados')
                                check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_gps_history_source_experiment.py',
                                               selection['tool_sha256'])
                                fixed[str(history_selection)] = artifact_digest(history_selection)
                                report['historical_source_selection'] = {
                                    'report': str(history_selection), 'passed': selection['passed'],
                                    'cases': len(selection['cases']), 'writing_checks': selection['writing_checks'],
                                    'promoted': False,
                                }
                                headers = history_selection.with_name('historico-cabecalhos.json')
                                if headers.is_file():
                                    varied = json_read(headers)
                                    if (not varied['complete'] or not varied['fictional'] or varied['promoted']
                                            or varied['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or varied['source_sha256'] != fixed[str(history_selection)]
                                            or len(varied['retained']) != len(selection['cases'])
                                            or not all(row['exact'] for row in varied['retained'])
                                            or any(varied['exact'][arm] != sum(row[arm]['exact'] for row in varied['cases'])
                                                   for arm in ('baseline', 'candidate'))):
                                        raise ValueError('O ensaio de cabeçalhos diverge da seleção de fontes arquivada')
                                    check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_gps_history_header_experiment.py',
                                                   varied['tool_sha256'])
                                    fixed[str(headers)] = artifact_digest(headers)
                                    report['historical_source_selection']['headers'] = {
                                        'report': str(headers), 'cases': len(varied['cases']), 'exact': varied['exact'],
                                        'retained': len(varied['retained']),
                                    }
                                    competing_reserve = headers.with_name('historico-fontes-concorrentes-reserva.json')
                                    if competing_reserve.is_file():
                                        study = json_read(competing_reserve)
                                        if (not study['complete'] or not study['fictional'] or study['promoted']
                                                or study['checkpoint_sha256'] != active['checkpoint_sha256']
                                                or study['source_sha256'] != artifact_digest(headers.with_name('historico-formatos-redacao.json'))
                                                or study['tool_sha256'] != varied['tool_sha256']):
                                            raise ValueError('A reserva de fontes históricas diverge da versão verificada')
                                        cases = study['cases']
                                        scores = {arm: sum(row[arm]['passed'] for row in cases) for arm in ('baseline', 'header')}
                                        scores['writing'] = sum(row.get('writing_preserved', False) for row in cases)
                                        if scores != study['scores'] or len({row['document'] for row in cases}) != len(cases):
                                            raise ValueError('Os totais de fontes concorrentes divergem das seleções')
                                        fixed[str(competing_reserve)] = artifact_digest(competing_reserve)
                                        report['historical_source_selection']['competing_reserve'] = {
                                            'report': str(competing_reserve), 'cases': len(cases), 'scores': scores,
                                        }
                                        reserve_workflow = competing_reserve.with_name('historico-reserva-et-ppu.json')
                                        if reserve_workflow.is_file():
                                            journey = json_read(reserve_workflow)
                                            sources = {row['field']: row['header']['result']['action']['historical'] for row in cases
                                                       if row.get('writing_preserved') and row['field'] in ('serviceLocation', 'serviceDuration')}
                                            if (not journey['complete'] or not journey['fictional'] or journey['promoted']
                                                    or journey['checkpoint_sha256'] != active['checkpoint_sha256']
                                                    or journey['source_reserve_sha256'] != fixed[str(competing_reserve)]
                                                    or journey['selector_sha256'] != varied['tool_sha256']
                                                    or journey['historical_sources'] != sources or journey['passed'] != len(journey['checks'])
                                                    or not all(journey['checks'].values())):
                                                raise ValueError('A jornada da reserva histórica diverge das fontes ou das confirmações')
                                            fixed[str(reserve_workflow)] = artifact_digest(reserve_workflow)
                                            report['historical_source_selection']['competing_reserve']['workflow'] = {
                                                'report': str(reserve_workflow), 'passed': journey['passed'],
                                            }
                                            correction_path = reserve_workflow.with_name('historico-reserva-et-ppu-corrigida.json')
                                            if correction_path.is_file():
                                                correction = json_read(correction_path)
                                                if any(correction[key] != value for key, value in journey.items()):
                                                    raise ValueError('A correção do quantitativo alterou o histórico da jornada')
                                                revision = correction['quantity_revision']
                                                old, = revision['old_ppu']['document']['content']['ppu_items']
                                                new, = revision['new_ppu']['document']['content']['ppu_items']
                                                if (revision['old_ppu'] != journey['ppu'] or revision['passed'] != 7
                                                        or len(revision['checks']) != 7 or not all(revision['checks'].values())
                                                        or revision['mismatch'] != 'gps_snapshot_mismatch'
                                                        or (str(old['quantity']), str(new['quantity'])) != ('3', '5')
                                                        or old['itemNumber'] != new['itemNumber']
                                                        or 'Quantidade: 5' not in new['sourceSection6Excerpt']):
                                                    raise ValueError('A PPU corrigida diverge da revisão aprovada da ET')
                                                fixed[str(correction_path)] = artifact_digest(correction_path)
                                                report['historical_source_selection']['competing_reserve']['workflow']['quantity_revision'] = {
                                                    'report': str(correction_path), 'passed': revision['passed'],
                                                }
                                                audit_path = correction_path.with_name('historico-reserva-et-ppu-auditoria.json')
                                                if audit_path.is_file():
                                                    audited = json_read(audit_path)
                                                    if (any(audited[key] != value for key, value in correction.items() if key != 'quantity_revision')
                                                            or any(audited['quantity_revision'][key] != value for key, value in revision.items())):
                                                        raise ValueError('A auditoria da PPU alterou a jornada de correção')
                                                    audit = audited['quantity_revision']['audit']
                                                    old, stale, new, wrong_hash = (audit['cases'][key] for key in ('old', 'outdated', 'new', 'stale_hash'))
                                                    if (audit['passed'] != 5 or len(audit['checks']) != 5 or not all(audit['checks'].values())
                                                            or old['comparison'] != 'matched_quantity' or new['comparison'] != 'matched_quantity'
                                                            or stale['status'] != 'review' or stale.get('evidence')
                                                            or {'quantity_conflict', 'unconfirmed_ppu_source'} - {row['code'] for row in stale['findings']}
                                                            or wrong_hash['reason'] != 'gps_snapshot_mismatch'):
                                                        raise ValueError('A auditoria da PPU não conferiu a revisão correta')
                                                    fixed[str(audit_path)] = artifact_digest(audit_path)
                                                    report['historical_source_selection']['competing_reserve']['workflow']['audit'] = {
                                                        'report': str(audit_path), 'passed': audit['passed'],
                                                    }
                                    invariance = headers.with_name('historico-formatos-redacao.json')
                                    if invariance.is_file():
                                        written = json_read(invariance)
                                        if (not written['complete'] or not written['fictional'] or written['promoted']
                                                or written['checkpoint_sha256'] != active['checkpoint_sha256']
                                                or written['source_sha256'] != fixed[str(headers)]
                                                or written['tool_sha256'] != varied['tool_sha256']
                                                or written['passed'] != sum(pair['exact'] for pair in written['pairs'])
                                                or written['written'] != sum('writing' in row for pair in written['pairs']
                                                                             for row in pair['formats'].values())):
                                            raise ValueError('O teste da mesma evidência em dois formatos diverge do manifesto')
                                        fixed[str(invariance)] = artifact_digest(invariance)
                                        report['historical_source_selection']['writer_invariance'] = {
                                            'report': str(invariance), 'pairs': len(written['pairs']),
                                            'passed': written['passed'], 'written': written['written'],
                                        }
                                        source_to_draft = invariance.with_name('historico-da-fonte-a-minuta.json')
                                        if source_to_draft.is_file():
                                            workflow = json_read(source_to_draft)
                                            if (not workflow['complete'] or not workflow['fictional'] or workflow['promoted']
                                                    or workflow['checkpoint_sha256'] != active['checkpoint_sha256']
                                                    or workflow['source_sha256'] != fixed[str(invariance)]
                                                    or workflow['selector_sha256'] != varied['tool_sha256']
                                                    or workflow['passed'] != len(workflow['checks'])
                                                    or not all(workflow['checks'].values())):
                                                raise ValueError('A jornada da fonte à minuta mudou desde a verificação')
                                            fixed[str(source_to_draft)] = artifact_digest(source_to_draft)
                                            report['historical_source_selection']['source_to_draft'] = {
                                                'report': str(source_to_draft), 'passed': workflow['passed'],
                                                'revisions': len(workflow['checkpoints']),
                                            }
                                            conflict_reuse = source_to_draft.with_name('historico-conflito-de-reaproveitamento.json')
                                            if conflict_reuse.is_file():
                                                handled = json_read(conflict_reuse)
                                                if (not handled['complete'] or not handled['fictional'] or handled['promoted']
                                                        or handled['checkpoint_sha256'] != active['checkpoint_sha256']
                                                        or handled['source_sha256'] != fixed[str(source_to_draft)]
                                                        or handled['passed'] != len(handled['checks'])
                                                        or not all(handled['checks'].values())):
                                                    raise ValueError('A resolução do conflito de reaproveitamento diverge do relatório')
                                                fixed[str(conflict_reuse)] = artifact_digest(conflict_reuse)
                                                report['historical_source_selection']['conflict_reuse'] = {
                                                    'report': str(conflict_reuse), 'passed': handled['passed'],
                                                    'revisions': len(handled['checkpoints']),
                                                }
                    format_replay = ROOT / 'evolucao-formatos-replicacao/report.json'
                    if format_replay.is_file():
                        repeated = json_read(format_replay)
                        if repeated['complete']:
                            if (not repeated['fictional'] or repeated['promoted'] or not repeated['replication']
                                    or repeated['source_sha256'] != formats['source_sha256']
                                    or repeated['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or repeated['formats'] != formats['formats'] or repeated['updates'] != formats['updates']
                                    or set(repeated['families']) & set(formats['families'])
                                    or len(repeated['held']) != repeated['cases']
                                    or set(repeated['methods']) != set(formats['methods'])):
                                raise ValueError('A replicação requer novos casos com as mesmas condições de apoio')
                            for name, digest in repeated['weights'].items():
                                fixed[check_artifact(format_replay.with_name(name), digest)] = digest
                            repeated_results = {}
                            for method, modes in repeated['methods'].items():
                                if set(modes) != set(formats['methods'][method]):
                                    raise ValueError('A replicação não usou os mesmos formatos por método')
                                repeated_results[method] = {}
                                for mode, outcome in modes.items():
                                    if (len(outcome['answers']) != repeated['cases']
                                            or len(outcome['losses']) != repeated['updates']
                                            or any(outcome[stage] != sum(case[f'{stage}_exact'] for case in outcome['answers'])
                                                   for stage in ('before', 'after'))):
                                        raise ValueError('A replicação diverge das respostas salvas')
                                    repeated_results[method][mode] = {key: outcome[key]
                                                                      for key in ('before', 'after', 'changed_controls')}
                            fixed[str(format_replay)] = artifact_digest(format_replay)
                            report['projection_evolution']['support_formats_replication'] = {
                                'report': str(format_replay), 'cases': repeated['cases'], 'v3': repeated['v3'],
                                'methods': repeated_results,
                            }
                            format_retry = format_replay.with_name('retentativa-v3.json')
                            if format_retry.is_file():
                                retry = json_read(format_retry)
                                if (not retry['complete'] or not retry['fictional'] or retry['promoted']
                                        or retry['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or retry['geometry_sha256'] != fixed[str(geometry)]
                                        or retry['source_sha256'] != {'first': fixed[str(support_formats)],
                                                                      'replication': fixed[str(format_replay)]}
                                        or retry['cases'] != formats['cases'] + repeated['cases']
                                        or retry['v3'] != formats['v3'] + repeated['v3']):
                                    raise ValueError('O reteste de acionamento da projeção diverge da versão ativa')
                                summaries = {}
                                for method, modes in retry['methods'].items():
                                    summaries[method] = {}
                                    for mode, result in modes.items():
                                        filename = f'{method}-{mode}.pt'
                                        if (result['weights_sha256'] != formats['weights'][filename]
                                                or result['correct'] != retry['v3'] + len(result['recovered'])
                                                or len(result['outputs']) != retry['pending']):
                                            raise ValueError('A retentativa não corresponde aos pesos e casos arquivados')
                                        summaries[method][mode] = {
                                            key: result[key] for key in ('correct', 'recovered', 'changed_controls')
                                        }
                                fixed[str(format_retry)] = artifact_digest(format_retry)
                                report['projection_evolution']['support_formats_retry'] = {
                                    'report': str(format_retry), 'cases': retry['cases'], 'v3': retry['v3'],
                                    'v3_reformulated': retry['v3_reformulated'], 'methods': summaries,
                                }
    if identity_gpu.is_file():
        for path in sorted(identity_gpu.parent.glob('*.json')):
            fixed[str(path)] = artifact_digest(path)
        writing = report.get('gpu_identity_writing', {})
        for path in (*writing.get('weights', {}).values(), writing.get('archive')):
            if path:
                fixed[path] = artifact_digest(Path(path))
        adaptation_path = ROOT / 'redacao-identidade-adaptacao/report.json'
        if adaptation_path.is_file():
            experiment = json_read(adaptation_path)
            if experiment['complete']:
                methods = {'sequential', 'reptile'}
                tasks = experiment['tasks']
                if (experiment['promoted'] or not experiment['fictional']
                        or experiment['checkpoint_sha256'] != active['checkpoint_sha256']
                        or experiment['updates_per_family'] != 4 or len(tasks) != 3
                        or len(experiment['controls']) != 8 or len(experiment['weights']) != 6
                        or any(set(task['methods']) != methods or len(task['support']) != 3
                               or len(task['query']) != 4 for task in tasks)
                        or any(len(arm['losses']) != 4 or len(arm['rows']) != len(task['query'])
                               or any(arm[f'{stage}_exact'] != sum(row[f'{stage}_exact'] for row in arm['rows'])
                                      for stage in ('before', 'after'))
                               for task in tasks for arm in task['methods'].values())):
                    raise ValueError('A adaptação de redação com pesos do Kaggle está incompleta')
                check_artifact(identity_gpu.with_name('report.json'), experiment['source_sha256'])
                check_artifact(identity_gpu.with_name('cases.json'), experiment['cases_sha256'])
                for name, digest in experiment['weights'].items():
                    path = adaptation_path.with_name(name)
                    fixed[check_artifact(path, digest)] = digest
                fixed[str(adaptation_path)] = artifact_digest(adaptation_path)
                report['gpu_identity_few_shot'] = {
                    'report': str(adaptation_path), 'promoted': False,
                    'active_exact': sum(task['active_exact'] for task in tasks),
                    'query_cases': sum(len(task['query']) for task in tasks),
                    'methods': {name: {
                        stage: sum(task['methods'][name][f'{stage}_exact'] for task in tasks)
                        for stage in ('before', 'after')
                    } | {
                        'control_changes': sum(len(task['methods'][name]['control_changes']) for task in tasks),
                        'control_differences_from_active': sum(task['methods'][name]['control_differences_from_active']
                                                               for task in tasks),
                    }
                        for name in sorted(methods)},
                }
                layout_path = adaptation_path.with_name('diagnostico-formato.json')
                if layout_path.is_file():
                    layout = json_read(layout_path)
                    if (not layout['complete'] or not layout['fictional'] or layout['promoted']
                            or layout['checkpoint_sha256'] != active['checkpoint_sha256']
                            or layout['families'] != 3 or len(layout['cases']) != 15
                            or layout['summary']['reptile']['original'] != 0
                            or any(count != sum(row['outcomes'][arm]['exact'] for row in layout['cases']
                                               if row['case'].endswith(f'/{variant}'))
                                   for arm, variants in layout['summary'].items() for variant, count in variants.items())):
                        raise ValueError('O diagnóstico de formato da redação está incompleto')
                    check_artifact(adaptation_path, layout['source_sha256'])
                    check_artifact(identity_gpu.with_name('reptile.pt'), layout['reptile_sha256'])
                    fixed[str(layout_path)] = artifact_digest(layout_path)
                    report['gpu_identity_layout'] = {'report': str(layout_path), 'summary': layout['summary'],
                                                     'promoted': False}
                    reserve_path = layout_path.with_name('reserva-formato.json')
                    if reserve_path.is_file():
                        reserve = json_read(reserve_path)
                        pairs = list(zip(reserve['cases'][::2], reserve['cases'][1::2], strict=True))
                        if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted']
                                or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                                or reserve['reptile_sha256'] != layout['reptile_sha256']
                                or reserve['families'] != 6 or len(pairs) != 12
                                or any(a['case'].removesuffix('/original') != b['case'].removesuffix('/labels')
                                       or a['values'] != b['values'] for a, b in pairs)):
                            raise ValueError('A reserva de rótulos da ET e da PPU está incompleta')
                        for arm in ('active', 'reptile'):
                            before, after = ([pair[index]['outcomes'][arm]['exact'] for pair in pairs] for index in (0, 1))
                            changes = list(zip(before, after, strict=True))
                            if (reserve['summary'][arm] != {'original': sum(before), 'labels': sum(after)}
                                    or reserve['paired_changes'][arm] != {'recovered': changes.count((False, True)),
                                                                           'lost': changes.count((True, False))}):
                                raise ValueError('A contagem da reserva de rótulos diverge dos resultados')
                        check_artifact(layout_path, reserve['diagnostic_sha256'])
                        check_artifact(adaptation_path, reserve['source_sha256'])
                        fixed[str(reserve_path)] = artifact_digest(reserve_path)
                        report['gpu_identity_layout_reserve'] = {'report': str(reserve_path), 'pairs': len(pairs),
                                                                  'summary': reserve['summary'], 'promoted': False}
                        drafts_path = reserve_path.with_name('formulacoes-completas.json')
                        if drafts_path.is_file():
                            drafts = json_read(drafts_path)
                            rows = drafts['cases']
                            if (not drafts['complete'] or not drafts['fictional'] or drafts['promoted']
                                    or drafts['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or drafts['reptile_sha256'] != reserve['reptile_sha256']
                                    or [row['case'] for row in rows] != [after['case'] for _, after in pairs]
                                    or [row['baseline'] for row in rows] != [after['outcomes']['reptile'] for _, after in pairs]
                                    or drafts['ranked_cases'] != sum(not row['baseline']['exact'] for row in rows)
                                    or any(row['selected'] != row['baseline'] for row in rows if row['baseline']['exact'])
                                    or any(row['selected'] and not row['selected']['exact'] for row in rows)
                                    or drafts['before'] != sum(row['baseline']['exact'] for row in rows)
                                    or drafts['after'] != sum(row['selected'] is not None for row in rows)
                                    or drafts['recovered'] != drafts['after'] - drafts['before']):
                                raise ValueError('A avaliação de formulações completas está incompleta')
                            check_artifact(reserve_path, drafts['source_sha256'])
                            fixed[str(drafts_path)] = artifact_digest(drafts_path)
                            report['gpu_identity_complete_drafts'] = {'report': str(drafts_path), 'promoted': False,
                                                                       'before': drafts['before'], 'after': drafts['after']}
                            selection_path = drafts_path.with_name('comparacao-selecao.json')
                            if selection_path.is_file():
                                selection = json_read(selection_path)
                                examples = selection['cases']
                                if (not selection['complete'] or not selection['fictional'] or selection['promoted']
                                        or selection['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or selection['reptile_sha256'] != reserve['reptile_sha256']
                                        or len(examples) != 12 or len(selection['controls']) != 60
                                        or selection['invalid_accepted'] != sum(row['accepted'] for row in selection['controls'])
                                        or selection['deterministic'] != sum(row['deterministic'] is not None for row in examples)
                                        or any(metrics['top_exact'] != sum(row['arms'][arm]['top_exact'] for row in examples)
                                               or metrics['validated'] != sum(row['arms'][arm]['selected'] is not None
                                                                              for row in examples)
                                               for arm, metrics in selection['summary'].items())):
                                    raise ValueError('A comparação de seleção de redação está incompleta')
                                check_artifact(drafts_path, selection['source_sha256'])
                                fixed[str(selection_path)] = artifact_digest(selection_path)
                                report['gpu_identity_selection_comparison'] = {
                                    'report': str(selection_path), 'deterministic': selection['deterministic'],
                                    'summary': selection['summary'], 'invalid_accepted': selection['invalid_accepted'],
                                    'promoted': False,
                                }
                                exports_path = selection_path.with_name('extracao-e-redacao.json')
                                if exports_path.is_file():
                                    exports = json_read(exports_path)
                                    if (not exports['complete'] or not exports['fictional'] or exports['promoted']
                                            or exports['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or len(exports['cases']) != 12 or len(exports['controls']) != 9
                                            or exports['exact'] != 12 or exports['controls_exact'] != 9
                                            or not all(row['exact'] for row in exports['cases'] + exports['controls'])):
                                        raise ValueError('A redação a partir de exportações está incompleta')
                                    check_artifact(selection_path, exports['source_sha256'])
                                    fixed[str(exports_path)] = artifact_digest(exports_path)
                                    report['gpu_identity_document_drafts'] = {
                                        'report': str(exports_path), 'exact': exports['exact'],
                                        'controls_exact': exports['controls_exact'], 'promoted': False,
                                    }
                                    session_path = exports_path.with_name('sessao-auditoria.json')
                                    if session_path.is_file():
                                        session = json_read(session_path)
                                        if (not session['complete'] or not session['fictional'] or session['promoted']
                                                or session['checkpoint_sha256'] != active['checkpoint_sha256']
                                                or session['passed'] != 14 or len(session['checks']) != 14
                                                or not all(session['checks'].values())):
                                            raise ValueError('A sessão de auditoria da ET e da PPU está incompleta')
                                        check_artifact(exports_path, session['source_sha256'])
                                        fixed[str(session_path)] = artifact_digest(session_path)
                                        report['identity_audit_session'] = {'report': str(session_path),
                                                                            'passed': session['passed'], 'promoted': False}
                                        execution_paths = [session_path.with_name(name) for name in (
                                            'perguntas-execucao-antes.json', 'perguntas-execucao.json')]
                                        if all(path.is_file() for path in execution_paths):
                                            before, after = map(json_read, execution_paths)
                                            for run in (before, after):
                                                if (not run['complete'] or not run['fictional'] or run['promoted']
                                                        or run['checkpoint_sha256'] != active['checkpoint_sha256']
                                                        or len(run['cases']) != 28
                                                        or any(run['summary'][kind]['exact'] != sum(
                                                            row['kind'] == kind and row['exact'] for row in run['cases'])
                                                               for kind in ('actual', 'planned'))):
                                                    raise ValueError('A verificação de perguntas de execução está incompleta')
                                                check_artifact(session_path, run['source_sha256'])
                                            if ([(c['kind'], c['question']) for c in before['cases']]
                                                    != [(c['kind'], c['question']) for c in after['cases']]
                                                    or not all(row['exact'] for row in after['cases'])):
                                                raise ValueError('A repetição dos testes de execução divergiu')
                                            for path in execution_paths:
                                                fixed[str(path)] = artifact_digest(path)
                                            report['execution_questions'] = {'report': str(execution_paths[1]),
                                                                             'before': before['summary'],
                                                                             'after': after['summary'], 'promoted': False}
                                            reserve_path = session_path.with_name('perguntas-execucao-reserva.json')
                                            if reserve_path.is_file():
                                                reserve = json_read(reserve_path)
                                                rows = reserve['cases']
                                                if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted']
                                                        or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                                                        or len(rows) != 32 or len(reserve['router_sha256']) != 64
                                                        or {row['question'].casefold() for row in rows}
                                                        & {row['question'].casefold() for row in after['cases']}
                                                        or any(reserve['summary'][kind]['cases'] != 16
                                                               or sum(row['kind'] == kind for row in rows) != 16
                                                               or reserve['summary'][kind]['exact'] != sum(
                                                                   row['kind'] == kind and row['exact'] for row in rows)
                                                               for kind in ('actual', 'planned'))):
                                                    raise ValueError('A reserva de perguntas de execução está incompleta')
                                                check_artifact(execution_paths[1], reserve['source_sha256'])
                                                fixed[str(reserve_path)] = artifact_digest(reserve_path)
                                                report['execution_questions_reserve'] = {
                                                    'report': str(reserve_path), 'summary': reserve['summary'], 'promoted': False,
                                                }
                                                retest_path = reserve_path.with_name('perguntas-execucao-reteste.json')
                                                if retest_path.is_file():
                                                    retest = json_read(retest_path)
                                                    if (not retest['complete'] or not retest['fictional'] or retest['promoted']
                                                            or retest['checkpoint_sha256'] != active['checkpoint_sha256']
                                                            or retest['router_sha256'] == reserve['router_sha256']
                                                            or [(r['kind'], r['question']) for r in retest['cases']]
                                                            != [(r['kind'], r['question']) for r in rows]
                                                            or not all(row['exact'] for row in retest['cases'])
                                                            or any(retest['summary'][kind] != {'cases': 16, 'exact': 16}
                                                                   for kind in ('actual', 'planned'))):
                                                        raise ValueError('A repetição da reserva de execução está incompleta')
                                                    check_artifact(execution_paths[1], retest['source_sha256'])
                                                    fixed[str(retest_path)] = artifact_digest(retest_path)
                                                    report['execution_questions_retest'] = {'report': str(retest_path),
                                                                                           'summary': retest['summary'],
                                                                                           'promoted': False}
                                                    measured_path = retest_path.with_name('quantidade-medida.json')
                                                    if measured_path.is_file():
                                                        measurement = json_read(measured_path)
                                                        if (not measurement['complete'] or not measurement['fictional']
                                                                or measurement['promoted']
                                                                or measurement['checkpoint_sha256'] != active['checkpoint_sha256']
                                                                or measurement['passed'] != 14 or len(measurement['checks']) != 14
                                                                or not all(measurement['checks'].values())):
                                                            raise ValueError('A validação da quantidade medida está incompleta')
                                                        check_artifact(retest_path, measurement['source_sha256'])
                                                        fixed[str(measured_path)] = artifact_digest(measured_path)
                                                        report['measurement_record'] = {'report': str(measured_path),
                                                                                        'passed': measurement['passed'],
                                                                                        'promoted': False}
                                                        language_path = measured_path.with_name('quantidade-medida-linguagem.json')
                                                        if language_path.is_file():
                                                            language = json_read(language_path)
                                                            rows = language['cases']
                                                            if (not language['complete'] or language['promoted'] or not language['fictional']
                                                                    or language['checkpoint_sha256'] != active['checkpoint_sha256']
                                                                    or len(rows) != 19 or len(language['checks']) != 3
                                                                    or not all(language['checks'].values())
                                                                    or language['before'] != sum(row['before_exact'] for row in rows)
                                                                    or language['after'] != sum(row['after_exact'] for row in rows)):
                                                                raise ValueError('A validação da linguagem de medição está incompleta')
                                                            check_artifact(measured_path, language['source_sha256'])
                                                            fixed[str(language_path)] = artifact_digest(language_path)
                                                            report['measurement_language'] = {'report': str(language_path),
                                                                                              'before': language['before'],
                                                                                              'after': language['after'],
                                                                                              'promoted': False}
                                                            catalog_path = language_path.with_name('selecao-boletim.json')
                                                            if catalog_path.is_file():
                                                                selected = json_read(catalog_path)
                                                                if (not selected['complete'] or selected['promoted']
                                                                        or not selected['fictional']
                                                                        or selected['checkpoint_sha256'] != active['checkpoint_sha256']
                                                                        or selected['passed'] != 11 or len(selected['cases']) != 11
                                                                        or not all(row['exact'] for row in selected['cases'])):
                                                                    raise ValueError('A seleção de boletins de medição está incompleta')
                                                                check_artifact(language_path, selected['source_sha256'])
                                                                fixed[str(catalog_path)] = artifact_digest(catalog_path)
                                                                report['measurement_catalog'] = {'report': str(catalog_path),
                                                                                                 'passed': selected['passed'],
                                                                                                 'promoted': False}
                                                                dialogue_path = catalog_path.with_name('chat-boletim.json')
                                                                if dialogue_path.is_file():
                                                                    dialogue = json_read(dialogue_path)
                                                                    if (not dialogue['complete'] or dialogue['promoted']
                                                                            or not dialogue['fictional']
                                                                            or dialogue['checkpoint_sha256'] != active['checkpoint_sha256']
                                                                            or dialogue['passed'] != 12 or len(dialogue['checks']) != 12
                                                                            or not all(dialogue['checks'].values())):
                                                                        raise ValueError('A continuação de consulta ao boletim está incompleta')
                                                                    check_artifact(catalog_path, dialogue['source_sha256'])
                                                                    fixed[str(dialogue_path)] = artifact_digest(dialogue_path)
                                                                    report['measurement_dialogue'] = {'report': str(dialogue_path),
                                                                                                      'passed': dialogue['passed'],
                                                                                                      'promoted': False}
    for path in report.get('post_pilot_revalidation', {}).get('reports', []):
        fixed[path] = artifact_digest(Path(path))
    compact_adaptation = ROOT / 'historico-compacto-adaptacao/report.json'
    if compact_adaptation.is_file():
        study = json_read(compact_adaptation)
        if study['complete']:
            tasks = study['tasks']
            methods = ('sequential', 'reptile')
            if (study['promoted'] or not study['fictional'] or study['checkpoint_sha256'] != active['checkpoint_sha256']
                    or study['updates_per_family'] != 4 or len(tasks) != 2 or len(study['controls']) != 4
                    or len(study['weights']) != 4
                    or any(len(task['support']) != 3 or len(task['query']) != 4
                           or set(task['methods']) != set(methods) for task in tasks)
                    or any(len(arm['losses']) != 4 or len(arm['query']) != 4
                           or any(arm[stage] != sum(row[f'{stage}_exact'] for row in arm['query'])
                                  for stage in ('before', 'after'))
                           for task in tasks for arm in task['methods'].values())):
                raise ValueError('A adaptação de referências históricas compactas está incompleta')
            check_artifact(ROOT / 'replicacao-transferencia/formato-compacto.json', study['source_sha256'])
            check_artifact(ROOT / 'kaggle-382271103/report.json', study['gpu_sha256'])
            for name, digest in study['weights'].items():
                fixed[check_artifact(compact_adaptation.with_name(name), digest)] = digest
            fixed[str(compact_adaptation)] = artifact_digest(compact_adaptation)
            report['compact_history_adaptation'] = {'report': str(compact_adaptation), 'promoted': False,
                'methods': {method: {stage: sum(task['methods'][method][stage] for task in tasks)
                                     for stage in ('before', 'after')} | {
                    'control_changes': sum(len(task['methods'][method]['controls_changed']) for task in tasks),
                } for method in methods}}
            reference_path = compact_adaptation.with_name('comparacao-v3.json')
            if reference_path.is_file():
                reference_trial = json_read(reference_path)
                cases = reference_trial['cases']
                if (not reference_trial['complete'] or not reference_trial['fictional'] or reference_trial['promoted']
                        or reference_trial['checkpoint_sha256'] != active['checkpoint_sha256']
                        or [row['key'] for row in cases] != [row['key'] for task in tasks for row in task['query']]
                        or any(count != sum(row['exact'][arm] for row in cases)
                               for arm, count in reference_trial['counts'].items())
                        or any(reference_trial['counts'][f'{method}_{stage}']
                               != report['compact_history_adaptation']['methods'][method][stage]
                               for method in methods for stage in ('before', 'after'))):
                    raise ValueError('A comparação da adaptação com a v3 ativa está incompleta')
                check_artifact(compact_adaptation, reference_trial['source_sha256'])
                fixed[str(reference_path)] = artifact_digest(reference_path)
                report['compact_history_adaptation_reference'] = {'report': str(reference_path),
                                                                  'counts': reference_trial['counts'], 'promoted': False}
                cross_path = compact_adaptation.with_name('transferencia-cruzada.json')
                if cross_path.is_file():
                    crossed = json_read(cross_path)
                    if crossed['complete']:
                        pairs = crossed['pairs']
                        if (crossed['promoted'] or not crossed['fictional']
                                or crossed['checkpoint_sha256'] != active['checkpoint_sha256'] or len(pairs) != 2
                                or any(pair['support_family'] == pair['query_family'] or set(pair['methods']) != set(methods)
                                       for pair in pairs)
                                or any(len(arm['cases']) != 4 or arm['before'] != sum(row['before_exact'] for row in arm['cases'])
                                       or arm['after'] != sum(row['cross_exact'] for row in arm['cases'])
                                       or arm['after'] - arm['before'] != arm['gained'] - arm['lost']
                                       for pair in pairs for arm in pair['methods'].values())):
                            raise ValueError('O teste de transferência cruzada da adaptação está incompleto')
                        check_artifact(reference_path, crossed['source_sha256'])
                        check_artifact(compact_adaptation, crossed['adaptation_sha256'])
                        fixed[str(cross_path)] = artifact_digest(cross_path)
                        report['compact_history_cross_transfer'] = {'report': str(cross_path), 'promoted': False,
                            'methods': {method: {stat: sum(pair['methods'][method][stat] for pair in pairs)
                                                 for stat in ('before', 'after', 'gained', 'lost')} | {
                                'control_changes': sum(len(pair['methods'][method]['controls_changed']) for pair in pairs),
                            } for method in methods}}
    after_measurements = ROOT / 'liberacao-v3/retencao-pos-boletins.json'
    if after_measurements.is_file():
        retained_again = json_read(after_measurements)
        if retained_again.get('retention_gate') is not None:
            if retained_again != retained:
                raise ValueError('A retenção após os experimentos de medição divergiu da versão ativa')
            fixed[str(after_measurements)] = artifact_digest(after_measurements)
            report['post_measurement_retention'] = {'report': str(after_measurements), 'matches': True,
                                                   'checkpoint_sha256': active['checkpoint_sha256']}
    after_history = ROOT / 'liberacao-v3/retencao-pos-historico.json'
    if after_history.is_file():
        retained_again = json_read(after_history)
        if retained_again.get('retention_gate') is not None:
            if retained_again != retained:
                raise ValueError('A retenção após os experimentos históricos divergiu da versão ativa')
            fixed[str(after_history)] = artifact_digest(after_history)
            checks = retained_again['checks']
            count = (len(checks['conversation']) + checks['quantities']['cases'] + checks['incorporated']['protected']['cases']
                     + sum(checks[name]['corrected']['cases'] for name in ('incorporated', 'conflict', 'interview')))
            report['post_history_retention'] = {'report': str(after_history), 'matches': True, 'cases': count,
                                                'checkpoint_sha256': active['checkpoint_sha256']}
    portable_retention = ROOT / 'liberacao-v3/retencao-pacote-extraido.json'
    if portable_retention.is_file():
        portable = json_read(portable_retention)
        if (not portable['retention_gate'] or portable['sha256'] != active['checkpoint_sha256']
                or portable['checks'] != retained['checks']
                or portable['checkpoint'] != Path(active['local_path']).name):
            raise ValueError('A reprodução da retenção a partir do pacote divergiu da referência')
        fixed[str(portable_retention)] = artifact_digest(portable_retention)
        report['portable_retention'] = {'report': str(portable_retention), 'matches': True,
                                        'checkpoint_sha256': active['checkpoint_sha256']}
        quantity_prompts = ROOT / 'extracao-gps/quantidades-perguntas-pareadas.json'
        if quantity_prompts.is_file():
            paired = json_read(quantity_prompts)
            forms = paired['variants']
            if (not paired['complete'] or paired['promoted'] or not paired['fictional']
                    or paired['checkpoint_sha256'] != active['checkpoint_sha256']
                    or set(forms) != {'direct', 'question', 'informal'}
                    or any(len(rows) != 12 or [entry['case']['values'] for entry in rows]
                           != [entry['case']['values'] for entry in forms['direct']]
                           or paired['summary'][variant]['exact'] != sum(row['exact'] for row in rows)
                           or paired['summary'][variant]['wrong_accepted'] != sum(
                               not row['exact'] and row['result']['accepted'] is not None for row in rows)
                           for variant, rows in forms.items())):
                raise ValueError('A medição pareada das perguntas de quantitativo está incompleta')
            check_artifact(portable_retention, paired['source_sha256'])
            fixed[str(quantity_prompts)] = artifact_digest(quantity_prompts)
            report['quantity_prompt_pairs'] = {'report': str(quantity_prompts), 'summary': paired['summary'],
                                               'promoted': False}
            source_notes = quantity_prompts.with_name('quantidades-extracao-redacao.json')
            if source_notes.is_file():
                notes = json_read(source_notes)
                if (not notes['complete'] or not notes['fictional'] or notes['promoted']
                        or notes['checkpoint_sha256'] != active['checkpoint_sha256']
                        or len(notes['cases']) != 12 or len(notes['controls']) != 6
                        or notes['extracted'] != sum(row['extraction'] for row in notes['cases'])
                        or notes['exact'] != sum(row['exact'] for row in notes['cases'])
                        or notes['controls_exact'] != sum(row['exact'] for row in notes['controls'])):
                    raise ValueError('A verificação de redação de quantitativos por documento está incompleta')
                check_artifact(quantity_prompts, notes['source_sha256'])
                fixed[str(source_notes)] = artifact_digest(source_notes)
                report['quantity_source_notes'] = {'report': str(source_notes), 'extracted': notes['extracted'],
                                                   'exact': notes['exact'], 'controls': notes['controls_exact'],
                                                   'promoted': False}
                separated_prices = source_notes.with_name('quantidades-comercial.json')
                if separated_prices.is_file():
                    price_trial = json_read(separated_prices)
                    if (not price_trial['complete'] or not price_trial['fictional'] or price_trial['promoted']
                            or price_trial['checkpoint_sha256'] != active['checkpoint_sha256']
                            or price_trial['passed'] != 6 or len(price_trial['cases']) != 6
                            or not all(row['exact'] for row in price_trial['cases'])):
                        raise ValueError('A conferência de quantitativos com dados comerciais está incompleta')
                    check_artifact(source_notes, price_trial['source_sha256'])
                    fixed[str(separated_prices)] = artifact_digest(separated_prices)
                    report['quantity_commercial_boundary'] = {'report': str(separated_prices),
                                                              'passed': price_trial['passed'], 'promoted': False}
                    multi_notes = separated_prices.with_name('quantidades-varios-itens.json')
                    if multi_notes.is_file():
                        grouped = json_read(multi_notes)
                        if (not grouped['complete'] or not grouped['fictional'] or grouped['promoted']
                                or grouped['checkpoint_sha256'] != active['checkpoint_sha256']
                                or grouped['passed'] != 7 or len(grouped['checks']) != 7
                                or not all(grouped['checks'].values())):
                            raise ValueError('A associação de orientações de quantidade a múltiplos itens falhou')
                        check_artifact(separated_prices, grouped['source_sha256'])
                        fixed[str(multi_notes)] = artifact_digest(multi_notes)
                        report['quantity_multiple_notes'] = {'report': str(multi_notes), 'passed': grouped['passed'],
                                                             'promoted': False}
    revision_review = ROOT / 'extracao-gps/confirmacao-por-revisao.json'
    if revision_review.is_file():
        values = json_read(revision_review)
        if (not values['complete'] or values['promoted'] or values['passed'] != 8
                or not all(values['checks'].values()) or values['checkpoint_sha256'] != active['checkpoint_sha256']):
            raise ValueError('A verificação de confirmação por revisão está incompleta')
        fixed[str(revision_review)] = artifact_digest(revision_review)
        report['revision_bound_review'] = {'report': str(revision_review), 'cases': values['passed'], 'promoted': False}
    persistent_review = ROOT / 'extracao-gps/confirmacao-persistente.json'
    if persistent_review.is_file():
        values = json_read(persistent_review)
        if (not values['complete'] or values['promoted'] or values['passed'] != len(values['checks'])
                or values['passed'] != 12 or not all(values['checks'].values())
                or values['checkpoint_sha256'] != active['checkpoint_sha256']):
            raise ValueError('A verificação de confirmação persistente está incompleta')
        fixed[str(persistent_review)] = artifact_digest(persistent_review)
        report['persistent_review'] = {'report': str(persistent_review), 'cases': values['passed'], 'promoted': False}
    local_smoke = ROOT / 'teste-pacote-gps-http.json'
    if local_smoke.is_file():
        values = json_read(local_smoke)
        if (not values['complete'] or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or len(values['checks']) != 11 or not all(values['checks'].values())):
            raise ValueError('A verificação HTTP do pacote local falhou')
        local_package = check_artifact(ROOT / 'kuma-500m-v3-local.zip', values['package_sha256'])
        fixed[local_package] = values['package_sha256']
        fixed[str(local_smoke)] = artifact_digest(local_smoke)
        report['local_package_http'] = {'report': str(local_smoke), 'cases': len(values['checks']),
                                        'gps_revision': values['git_base']}
        report['local_package_checkpoint'] = verify_local_checkpoint(Path(local_package), active)
        parity_path = ROOT / 'extracao-gps/paridade-codigo-instalador-pesquisa.json'
        if parity_path.is_file():
            parity = json_read(parity_path)
            if (not parity['complete'] or parity['promoted'] or not parity['profile_matches']
                    or parity['checkpoint_sha256'] != active['checkpoint_sha256']
                    or parity['common_modules'] != parity['identical_modules'] + len(parity['changed'])):
                raise ValueError('A comparação de código do instalador está incompleta')
            fixed[str(parity_path)] = artifact_digest(parity_path)
            report['local_package_http']['code_parity'] = {'report': str(parity_path), 'common': parity['common_modules'],
                                                           'identical': parity['identical_modules'], 'different': len(parity['changed'])}
        behavior_path = ROOT / 'extracao-gps/instalador-pesquisa-comportamento.json'
        if behavior_path.is_file():
            comparison = json_read(behavior_path)
            if (not comparison['complete'] or not comparison['fictional'] or comparison['promoted']
                    or not comparison['same_weights'] or comparison['checkpoint_sha256'] != active['checkpoint_sha256']
                    or comparison['installer_sha256'] != values['package_sha256']
                    or set(comparison['results']) != {'installer', 'research'} or len(comparison['requests']) != 6
                    or any(set(rows) != set(comparison['requests']) for rows in comparison['results'].values())
                    or any(len(checks) != len(comparison['requests']) for checks in comparison['checks'].values())):
                raise ValueError('A comparação de comportamento dos pacotes está incompleta')
            fixed[str(behavior_path)] = artifact_digest(behavior_path)
            report['local_package_http']['code_behavior'] = {'report': str(behavior_path), 'checks': comparison['checks']}
        installer_pair_path = ROOT / 'extracao-gps/instalador-consulta-par-et-ppu.json'
        if installer_pair_path.is_file():
            paired = json_read(installer_pair_path)
            if (not paired['complete'] or not paired['fictional'] or paired['promoted']
                    or paired['checkpoint_sha256'] != active['checkpoint_sha256'] or paired['installer_sha256'] != values['package_sha256']
                    or len(paired['checks']) != 7 or not all(paired['checks'].values())
                    or not paired['requests'] or any(row['method'] != 'GET' or not row['authorized'] for row in paired['requests'])):
                raise ValueError('A consulta pareada do instalador não passou na verificação local')
            check_artifact(installer_pair_path.with_name('et-ppu-total-igual-itens-divergentes.json'), paired['fixture_sha256'])
            fixed[str(installer_pair_path)] = artifact_digest(installer_pair_path)
            report['local_package_http']['et_ppu_pair'] = {'report': str(installer_pair_path), 'checks': len(paired['checks'])}
        research_query_path = ROOT / 'extracao-gps/pesquisa-consulta-local-http.json'
        if research_query_path.is_file():
            tested = json_read(research_query_path)
            if (not tested['complete'] or not tested['fictional'] or tested['promoted'] or not tested['research_package']
                    or tested['checkpoint_sha256'] != active['checkpoint_sha256'] or tested['installer_sha256'] != values['package_sha256']
                    or len(tested['checks']) != 8 or not all(tested['checks'].values())
                    or any(row['method'] != 'GET' or not row['authorized'] for row in tested['requests'])):
                raise ValueError('O comando de consulta HTTP com o código de pesquisa diverge da verificação local')
            check_artifact(research_query_path.with_name('et-ppu-total-igual-itens-divergentes.json'), tested['fixture_sha256'])
            fixed[str(research_query_path)] = artifact_digest(research_query_path)
            report['local_package_http']['research_query'] = {'report': str(research_query_path), 'checks': len(tested['checks'])}
    catalog_pilot = ROOT / 'extracao-gps/piloto-catalogo-local.json'
    if catalog_pilot.is_file():
        values = json_read(catalog_pilot)
        source = catalog_pilot.with_name('et-ppu-quantidades-par-inedito.json')
        pilot_module = ROOT.parents[1] / 'Biomimetic/tools/kuma_gps_pilot.py'
        if (not values['complete'] or not values['fictional'] or values['promoted']
                or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['source_sha256'] != artifact_digest(source)
                or values['pilot_module_sha256'] != artifact_digest(pilot_module)
                or len(values['cases']) != len(values['checks']) or len(values['checks']) != 6
                or not all(values['checks'].values())):
            raise ValueError('O piloto com catálogo não verificou as seis consultas nas mesmas fontes')
        fixed[str(catalog_pilot)] = artifact_digest(catalog_pilot)
        report['local_catalog_pilot'] = {'report': str(catalog_pilot), 'cases': len(values['checks'])}
    decimal_comparisons = ROOT / 'extracao-gps/et-ppu-quantidades-decimais-pacotes.json'
    if decimal_comparisons.is_file():
        proof = json_read(decimal_comparisons)
        tools = ROOT.parents[1] / 'Biomimetic/tools'
        if (not proof['complete'] or not proof['fictional'] or proof['promoted'] or proof['model_inference']
                or not proof['responses_identical'] or proof['passed'] != {'installer': 15, 'research': 15}
                or len(proof['cases']) != 15 or not all(row['exact'] for row in proof['cases'].values())
                or proof['benchmark_sha256'] != artifact_digest(tools / 'verify_kuma_decimal_et_ppu.py')
                or proof['pilot_sha256']['research'] != artifact_digest(tools / 'kuma_gps_pilot.py')):
            raise ValueError('O teste de quantitativos decimais dos pacotes está incompleto')
        with ZipFile(ROOT / 'kuma-500m-v3-local.zip') as installer:
            if sha256(installer.read('tools/kuma_gps_pilot.py')).hexdigest() != proof['pilot_sha256']['installer']:
                raise ValueError('O teste de quantitativos decimais diverge do instalador')
        fixed[str(decimal_comparisons)] = artifact_digest(decimal_comparisons)
        decimal_writer = decimal_comparisons.with_name('et-ppu-redacao-quantidades-decimais.json')
        writer = json_read(decimal_writer)
        if (not writer['complete'] or not writer['fictional'] or writer['promoted']
                or writer['checkpoint_sha256'] != active['checkpoint_sha256']
                or writer['benchmark_sha256'] != artifact_digest(tools / 'verify_kuma_decimal_guidance.py')
                or writer['total'] != writer['passed'] or len(writer['results']) != writer['total'] or writer['total'] != 16
                or writer['redactions'] != 5
                or sum(row['answer'] is not None for row in writer['results'].values()) != writer['redactions']
                or not all(row['decision_matches'] and row['wording_matches'] for row in writer['results'].values())):
            raise ValueError('O teste de redação de quantitativos decimais está incompleto')
        fixed[str(decimal_writer)] = artifact_digest(decimal_writer)
        report['packaged_decimal_comparisons'] = {'report': str(decimal_comparisons), 'passed': proof['passed'],
                                                  'responses_identical': True,
                                                  'writer': {'report': str(decimal_writer), 'cases': writer['passed'],
                                                             'answers': writer['redactions']}}
    cpu_pilot = ROOT / 'extracao-gps/piloto-cpu-latencia.json'
    if cpu_pilot.is_file():
        proof = json_read(cpu_pilot)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/benchmark_kuma_local_cpu.py'
        expected_cases = {'cited_quantity': 8, 'proof_of_execution': 8, 'neural_quantity_correction': 5}
        if (not proof['complete'] or not proof['fictional'] or proof['promoted']
                or proof['checkpoint_sha256'] != active['checkpoint_sha256']
                or proof['benchmark_sha256'] != artifact_digest(benchmark) or set(proof['runs']) != {'1', '2'}):
            raise ValueError('A medição do piloto em CPU está incompleta')
        for threads, run in proof['runs'].items():
            if (not run['complete'] or not run['fictional'] or run['promoted'] or run['device'] != 'cpu'
                    or run['checkpoint_sha256'] != active['checkpoint_sha256'] or run['torch_threads'] != int(threads)
                    or not run['init_seconds'] > 0 or not run['peak_rss_mib'] > 0 or set(run['timings']) != set(expected_cases)
                    or any(len(run['timings'][name]['warm']['seconds']) != count for name, count in expected_cases.items())):
                raise ValueError(f'A medição do piloto em CPU com {threads} threads está incompleta')
        fixed[str(cpu_pilot)] = artifact_digest(cpu_pilot)
        report['cpu_pilot_timings'] = {'report': str(cpu_pilot), 'threads': [1, 2], 'fictional': True}
    metric_units = ROOT / 'extracao-gps/et-ppu-unidades-soma-reserva.json'
    if metric_units.is_file():
        proof = json_read(metric_units)
        benchmark = ROOT.parents[1] / 'Biomimetic/tools/verify_kuma_quantity_metric_units.py'
        if (not proof['complete'] or not proof['fictional'] or proof['promoted']
                or proof['checkpoint_sha256'] != active['checkpoint_sha256']
                or proof['benchmark_sha256'] != artifact_digest(benchmark)):
            raise ValueError('A origem da avaliação de unidades e somas diverge')
        expected = {'retest': (7, 11), 'reserve': (3, 6)}
        for group, (before, total) in expected.items():
            previous, current = proof['before'][group], proof['groups'][group]
            if (len(previous['cases']) != total or set(previous['cases']) != set(current['cases'])
                    or previous['passed'] != before or previous['passed'] != sum(row['exact'] for row in previous['cases'].values())
                    or current['passed'] != total or not all(row['exact'] for row in current['cases'].values())
                    or any(previous['cases'][key]['question'] != row['question'] for key, row in current['cases'].items())):
                raise ValueError(f'A comparação de unidades e somas está incompleta: {group}')
        fixed[str(metric_units)] = artifact_digest(metric_units)
        report['quantity_metric_units'] = {'report': str(metric_units), 'before': [7, 3], 'after': [11, 6]}
    pair_session = ROOT / 'piloto-procedimentos/sessao-descricao-ppu.json'
    if pair_session.is_file():
        values = json_read(pair_session)
        checks = values['pair_quantity_checks']
        grouped = values['pair_group_quantity_checks']
        descriptions = values['ppu_description_checks']
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or len(checks) != 8 or not all(checks.values()) or values['passed'] != len(values['requests'])
                or len(grouped) != 5 or not all(grouped.values())
                or len(descriptions) != 3 or not all(descriptions.values())):
            raise ValueError('O teste da consulta pareada de quantitativos falhou')
        fixed[str(pair_session)] = artifact_digest(pair_session)
        report['et_ppu_quantity_pair'] = {'report': str(pair_session), 'checks': len(checks),
                                          'group_checks': len(grouped), 'description_checks': len(descriptions),
                                          'session_checks': values['passed']}
    scope_and_term = ROOT / 'extracao-gps/et-execucao-e-vigencia.json'
    if scope_and_term.is_file():
        values = json_read(scope_and_term)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or values['passed'] != 7 or not all(row['passed'] for row in values['cases'])):
            raise ValueError('A verificação do prazo de execução e da vigência falhou')
        fixed[str(scope_and_term)] = artifact_digest(scope_and_term)
        report['et_scope_and_term'] = {'report': str(scope_and_term), 'cases': values['passed']}
    public_baseline = ROOT / 'extracao-gps/pncp-contratos-v3.json'
    ppu_paraphrases = ROOT / 'extracao-gps/ppu-descricao-parafrase.json'
    if ppu_paraphrases.is_file():
        values = json_read(ppu_paraphrases)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or values['promoted'] or len(values['held']) != 18):
            raise ValueError('A avaliação de paráfrases de descrição da PPU está incompleta')
        fixed[str(ppu_paraphrases)] = artifact_digest(ppu_paraphrases)
        report['ppu_description_paraphrases'] = {'report': str(ppu_paraphrases),
                                                   'held': {name: arm['held'] for name, arm in values['arms'].items()}}
    ppu_meta = ROOT / 'ppu-descricao-meta/report.json'
    if ppu_meta.is_file():
        values = json_read(ppu_meta)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or values['promoted'] or values['training_updates_per_arm'] != 240 or len(values['arms']) != 4):
            raise ValueError('A comparação sequencial e Reptile para descrições da PPU está incompleta')
        fixed[str(ppu_meta)] = artifact_digest(ppu_meta)
        summaries = {}
        for name, arm in values['arms'].items():
            weights = ppu_meta.with_name(f'{name}.pt')
            fixed[check_artifact(weights, arm['weights_sha256'])] = arm['weights_sha256']
            summaries[name] = {'reserved': arm['totals'], 'worst_previous_errors': max(
                row['known_after']['false_equivalences'] for row in arm['held'])}
        report['ppu_description_meta'] = {'report': str(ppu_meta), 'arms': summaries, 'promoted': False}
    ppu_replay = ROOT / 'ppu-descricao-meta/replay.json'
    if ppu_replay.is_file():
        values = json_read(ppu_replay)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or values['promoted'] or set(values['arms']) != {'sequential', 'reptile'}):
            raise ValueError('A comparação com reapresentação de descrições está incompleta')
        check_artifact(ppu_meta, values['previous_sha256'])
        fixed[str(ppu_replay)] = artifact_digest(ppu_replay)
        report['ppu_description_replay'] = {'report': str(ppu_replay), 'replay_cases': values['replay_pairs'],
                                           'ratios': values['ratios'], 'promoted': False}
    ppu_protected = ROOT / 'ppu-descricao-meta/replay-recalibrado.json'
    if ppu_protected.is_file():
        values = json_read(ppu_protected)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or values['promoted'] or not values['protect_cached']
                or set(values['arms']) != {'sequential', 'reptile'}
                or any(any(trial[phase]['previous_errors']) for arms in values['arms'].values() for trial in arms
                       for phase in ('previous_reserve', 'replication'))):
            raise ValueError('A verificação de retenção após recalibração está incompleta')
        check_artifact(ppu_meta, values['previous_sha256'])
        fixed[str(ppu_protected)] = artifact_digest(ppu_protected)
        report['ppu_description_recalibration'] = {'report': str(ppu_protected), 'ratios': values['ratios'],
                                                   'promoted': False}
    ppu_constraints = ROOT / 'ppu-descricao-meta/checagem-requisitos.json'
    if ppu_constraints.is_file():
        values = json_read(ppu_constraints)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or values['promoted'] or not all(row['exact'] for row in values['controls'])):
            raise ValueError('A checagem de requisitos da PPU está incompleta')
        check_artifact(ppu_protected, values['source_sha256'])
        fixed[str(ppu_constraints)] = artifact_digest(ppu_constraints)
        report['ppu_description_constraints'] = {'report': str(ppu_constraints), 'controls': len(values['controls'])}
    ppu_training = ROOT / 'ppu-descricao-requisitos/report.json'
    if ppu_training.is_file():
        values = json_read(ppu_training)
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                or values['promoted'] or len(values['arms']) != 4):
            raise ValueError('O treino comparativo de requisitos da PPU está incompleto')
        fixed[str(ppu_training)] = artifact_digest(ppu_training)
        for name, arm in values['arms'].items():
            weights = ppu_training.with_name(f'{name}.pt')
            fixed[check_artifact(weights, arm['weights_sha256'])] = arm['weights_sha256']
        report['ppu_requirement_training'] = {'report': str(ppu_training), 'updates_per_arm': values['updates_per_arm'],
                                               'arms': {name: arm['reserved'] for name, arm in values['arms'].items()}}
        curriculum_comparison = ppu_training.with_name('comparacao-curriculos.json')
        if curriculum_comparison.is_file():
            study = json_read(curriculum_comparison)
            if not study['complete'] or study['promoted'] or study['checkpoint_sha256'] != active['checkpoint_sha256']:
                raise ValueError('A comparação dos currículos de PPU está incompleta')
            fixed[str(curriculum_comparison)] = artifact_digest(curriculum_comparison)
            for name, run in study['runs'].items():
                path = Path(run['report'])
                fixed[check_artifact(path, run['sha256'])] = run['sha256']
                details = json_read(path)
                if not details['complete'] or details['checkpoint_sha256'] != active['checkpoint_sha256']:
                    raise ValueError(f'O currículo {name} diverge do checkpoint ativo')
                for arm, values in details['arms'].items():
                    weights = path.with_name(f'{arm}.pt')
                    fixed[check_artifact(weights, values['weights_sha256'])] = values['weights_sha256']
            report['ppu_curriculum_comparison'] = {'report': str(curriculum_comparison), 'promoted': False}
        rates = ppu_training.with_name('taxa-adaptacao.json')
        if rates.is_file():
            experiment = json_read(rates)
            if (not experiment['complete'] or experiment['promoted']
                    or experiment['checkpoint_sha256'] != active['checkpoint_sha256'] or len(experiment['arms']) != 4):
                raise ValueError('O ensaio de taxas de adaptação da PPU está incompleto')
            check_artifact(ppu_training.parent / 'curriculo-ampliado/report.json', experiment['source_sha256'])
            fixed[str(rates)] = artifact_digest(rates)
            report['ppu_adaptation_rates'] = {'report': str(rates), 'rates': experiment['rates'],
                                               'selected': {arm: row['selected_rate'] for arm, row in experiment['arms'].items()}}
        scoped = ppu_training.with_name('adaptacao-local.json')
        if scoped.is_file():
            experiment = json_read(scoped)
            if (not experiment['complete'] or experiment['promoted']
                    or experiment['checkpoint_sha256'] != active['checkpoint_sha256'] or len(experiment['arms']) != 4
                    or not all(row['scoped_retention_identical'] for row in experiment['arms'].values())):
                raise ValueError('O ensaio de adaptação por serviço está incompleto')
            check_artifact(ppu_training.parent / 'curriculo-ampliado/report.json', experiment['source_sha256'])
            fixed[str(scoped)] = artifact_digest(scoped)
            report['ppu_scoped_adaptation'] = {'report': str(scoped), 'promoted': False,
                                                 'arms': {arm: row['reserved'] for arm, row in experiment['arms'].items()}}
        routing = ppu_training.with_name('roteamento-local-final.json')
        if routing.is_file():
            experiment = json_read(routing)
            if (not experiment['complete'] or experiment['promoted']
                    or experiment['checkpoint_sha256'] != active['checkpoint_sha256'] or len(experiment['arms']) != 4):
                raise ValueError('A avaliação de seleção do escopo está incompleta')
            check_artifact(scoped, experiment['source_sha256'])
            fixed[str(routing)] = artifact_digest(routing)
            report['ppu_scope_routing'] = {'report': str(routing), 'promoted': False,
                'arms': {name: {key: arm['held'][key] for key in ('matched', 'incorrect', 'base_correct')}
                         for name, arm in experiment['arms'].items()}}
        pairwise = ppu_training.parent / 'perda-contrastiva/report.json'
        if pairwise.is_file():
            experiment = json_read(pairwise)
            if (not experiment['complete'] or experiment['promoted'] or experiment['reserve_families'] != 6
                    or experiment['checkpoint_sha256'] != active['checkpoint_sha256']
                    or set(experiment['arms']) != {'binary_sequential', 'binary_reptile',
                                                   'pairwise_sequential', 'pairwise_reptile'}):
                raise ValueError('A comparação contrastiva de descrições da PPU está incompleta')
            check_artifact(ppu_training.parent / 'curriculo-ampliado/report.json', experiment['source_sha256'])
            fixed[str(pairwise)] = artifact_digest(pairwise)
            for name, arm in experiment['arms'].items():
                fixed[check_artifact(pairwise.with_name(f'{name}.pt'), arm['weights_sha256'])] = arm['weights_sha256']
            report['ppu_pairwise_comparison'] = {'report': str(pairwise), 'promoted': False,
                                                 'arms': {name: arm['reserved'] for name, arm in experiment['arms'].items()}}
            local_updates = ppu_training.parent / 'atualizacao-local-integra/report.json'
            if local_updates.is_file():
                study = json_read(local_updates)
                if (not study['complete'] or study['promoted'] or study['families'] != 6
                        or study['checkpoint_sha256'] != active['checkpoint_sha256'] or study['retention_cases'] != 97
                        or set(study['arms']) != {'sequential', 'reptile'}
                        or not all(arm['earlier_identical'] for arm in study['arms'].values())):
                    raise ValueError('A verificação das atualizações locais de PPU falhou')
                check_artifact(pairwise, study['source_sha256'])
                fixed[str(local_updates)] = artifact_digest(local_updates)
                for name, arm in study['arms'].items():
                    path = local_updates.with_name(f'{name}.pt')
                    fixed[check_artifact(path, arm['weights_sha256'])] = arm['weights_sha256']
                report['ppu_validated_local_updates'] = {'report': str(local_updates), 'promoted': False,
                                                         'families': study['families']}
            local_threshold = ppu_training.parent / 'limiar-local-validado/report.json'
            if local_threshold.is_file():
                study = json_read(local_threshold)
                if (not study['complete'] or study['promoted'] or study['families'] != 6
                        or study['checkpoint_sha256'] != active['checkpoint_sha256'] or study['retention_cases'] != 97
                        or not study['threshold_only'] or study['updates_per_proposal'] != 0
                        or set(study['arms']) != {'sequential', 'reptile'}
                        or not all(arm['earlier_identical'] for arm in study['arms'].values())):
                    raise ValueError('A verificação do limiar local de PPU falhou')
                check_artifact(pairwise, study['source_sha256'])
                fixed[str(local_threshold)] = artifact_digest(local_threshold)
                for name, arm in study['arms'].items():
                    path = local_threshold.with_name(f'{name}.pt')
                    fixed[check_artifact(path, arm['weights_sha256'])] = arm['weights_sha256']
                report['ppu_validated_local_threshold'] = {'report': str(local_threshold), 'promoted': False,
                                                           'families': study['families']}
            intervals = ppu_training.with_name('intervalos-equivalentes.json')
            if intervals.is_file():
                study = json_read(intervals)
                if (not study['complete'] or study['promoted'] or study['retention_cases'] != 97
                        or study['checkpoint_sha256'] != active['checkpoint_sha256'] or len(study['cases']) != 24
                        or study['retention_changes'] or study['false_equivalences'] or study['equivalents_after'] != 10):
                    raise ValueError('A verificação de intervalos equivalentes da PPU falhou')
                check_artifact(ppu_training.parent / 'curriculo-ampliado/report.json', study['source_sha256'])
                fixed[str(intervals)] = artifact_digest(intervals)
                report['ppu_recurring_intervals'] = {'report': str(intervals), 'promoted': False,
                                                      'equivalents': study['equivalents_after']}
            interval_classifier = ppu_training.with_name('intervalos-classificador.json')
            if interval_classifier.is_file():
                study = json_read(interval_classifier)
                if (not study['complete'] or study['promoted'] or study['families'] != 6
                        or study['checkpoint_sha256'] != active['checkpoint_sha256']
                        or set(study['arms']) != set(experiment['arms'])
                        or any(len(arm['held']['rows']) != 30 or len(arm['retention']['rows']) != 97
                               for arm in study['arms'].values())):
                    raise ValueError('A avaliação do classificador com intervalos está incompleta')
                check_artifact(pairwise, study['source_sha256'])
                fixed[str(interval_classifier)] = artifact_digest(interval_classifier)
                report['ppu_interval_classifier'] = {'report': str(interval_classifier), 'promoted': False,
                                                       'families': study['families']}
                interval_veto = ppu_training.with_name('intervalos-veto.json')
                if interval_veto.is_file():
                    checked = json_read(interval_veto)
                    if (not checked['complete'] or checked['promoted'] or checked['families'] != 6
                            or checked['checkpoint_sha256'] != active['checkpoint_sha256']
                            or set(checked['arms']) != set(study['arms'])
                            or any(len(arm['retention']['rows']) != 97
                                   or arm['retention']['require_comparable']['changed_decisions']
                                   for arm in checked['arms'].values())):
                        raise ValueError('A avaliação do veto por intervalo está incompleta')
                    check_artifact(interval_classifier, checked['source_sha256'])
                    fixed[str(interval_veto)] = artifact_digest(interval_veto)
                    report['ppu_interval_veto'] = {'report': str(interval_veto), 'promoted': False,
                                                   'families': checked['families']}
                    scope_cues = ppu_training.with_name('atividade-grandeza.json')
                    if scope_cues.is_file():
                        inspected = json_read(scope_cues)
                        if (not inspected['complete'] or inspected['promoted'] or inspected['passed'] != 8
                                or inspected['checkpoint_sha256'] != active['checkpoint_sha256']
                                or set(inspected['arms']) != set(checked['arms'])):
                            raise ValueError('A verificação de atividade e grandeza de PPU está incompleta')
                        check_artifact(interval_veto, inspected['source_sha256'])
                        fixed[str(scope_cues)] = artifact_digest(scope_cues)
                        report['ppu_scope_cues'] = {'report': str(scope_cues), 'promoted': False,
                                                    'checks': inspected['passed']}
                        scope_holdout = ppu_training.with_name('atividade-grandeza-reserva.json')
                        if scope_holdout.is_file():
                            tested = json_read(scope_holdout)
                            if (not tested['complete'] or tested['promoted'] or not tested['scope_holdout']
                                    or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or set(tested['arms']) != set(experiment['arms'])
                                    or any(len(arm['held']['rows']) != 30 or len(arm['retention']['rows']) != 97
                                           for arm in tested['arms'].values())):
                                raise ValueError('A avaliação reservada de atividade e grandeza está incompleta')
                            check_artifact(pairwise, tested['source_sha256'])
                            fixed[str(scope_holdout)] = artifact_digest(scope_holdout)
                            report['ppu_scope_holdout'] = {'report': str(scope_holdout), 'promoted': False,
                                                            'families': tested['families']}
                            asset_location = ppu_training.with_name('equipamento-local.json')
                            if asset_location.is_file():
                                verified = json_read(asset_location)
                                if (not verified['complete'] or not verified['fictional'] or verified['promoted']
                                        or verified['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or set(verified['arms']) != set(tested['arms']) or len(verified['checks']) != 9
                                        or not all(verified['checks'].values())):
                                    raise ValueError('A verificação de equipamento e local está incompleta')
                                check_artifact(scope_holdout, verified['source_sha256'])
                                fixed[str(asset_location)] = artifact_digest(asset_location)
                                report['ppu_asset_location'] = {'report': str(asset_location), 'promoted': False,
                                                                'checks': len(verified['checks'])}
                                extraction = ppu_training.with_name('equipamento-local-extracao.json')
                                if extraction.is_file():
                                    observed = json_read(extraction)
                                    if (not observed['complete'] or not observed['fictional'] or observed['promoted']
                                            or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or observed['exact'] != 16 or not all(row['pass'] for row in observed['cases'])):
                                        raise ValueError('A verificação de extração dos identificadores está incompleta')
                                    check_artifact(asset_location, observed['source_sha256'])
                                    for path in (extraction.with_name('equipamento-local-extracao-antes.json'), extraction):
                                        fixed[str(path)] = artifact_digest(path)
                                    report['ppu_identity_extraction'] = {'report': str(extraction), 'promoted': False,
                                                                         'checks': observed['exact']}
                                    binding = ppu_training.with_name('equipamento-local-vinculo.json')
                                    if binding.is_file():
                                        bound = json_read(binding)
                                        if (not bound['complete'] or not bound['fictional'] or bound['promoted']
                                                or bound['checkpoint_sha256'] != active['checkpoint_sha256']
                                                or bound['passed'] != 11 or not all(bound['checks'].values())):
                                            raise ValueError('O vínculo dos identificadores à revisão está incompleto')
                                        check_artifact(extraction, bound['source_sha256'])
                                        fixed[str(binding)] = artifact_digest(binding)
                                        report['ppu_identity_binding'] = {'report': str(binding), 'promoted': False,
                                                                          'checks': bound['passed']}
                                        narrative = binding.with_name('equipamento-local-narrativo.json')
                                        if narrative.is_file():
                                            extracted = json_read(narrative)
                                            if (not extracted['complete'] or not extracted['fictional'] or extracted['promoted']
                                                    or extracted['checkpoint_sha256'] != active['checkpoint_sha256']
                                                    or not extracted['snapshot_guard'] or extracted['passed'] != 16
                                                    or extracted['total'] != len(extracted['cases']) + 1
                                                    or not all(row['pass'] for row in extracted['cases'])):
                                                raise ValueError('O ensaio de identificadores em texto está incompleto')
                                            check_artifact(binding, extracted['source_sha256'])
                                            fixed[str(narrative)] = artifact_digest(narrative)
                                            report['ppu_narrative_identity'] = {'report': str(narrative), 'promoted': False,
                                                                                'checks': extracted['passed']}
                                            holdout = narrative.with_name('equipamento-local-narrativo-reserva.json')
                                            if holdout.is_file():
                                                reserve = json_read(holdout)
                                                if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted']
                                                        or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                                                        or reserve['total'] != len(reserve['cases'])
                                                        or reserve['passed'] != sum(row['pass'] for row in reserve['cases'])
                                                        or reserve['candidate_passed'] != sum(row['candidate_pass'] for row in reserve['cases'])
                                                        or not all(row['pass'] for row in reserve['candidate_retention'])):
                                                    raise ValueError('A reserva de identificadores em texto está incompleta')
                                                check_artifact(narrative, reserve['source_sha256'])
                                                fixed[str(holdout)] = artifact_digest(holdout)
                                                report['ppu_narrative_identity']['holdout'] = {
                                                    'report': str(holdout), 'passed': reserve['passed'],
                                                    'total': reserve['total'], 'candidate_passed': reserve['candidate_passed'],
                                                }
                                                forms = narrative.with_name('equipamento-local-formas-obrigacao.json')
                                                if forms.is_file():
                                                    extension = json_read(forms)
                                                    groups = extension['groups']
                                                    if (not extension['complete'] or not extension['fictional'] or extension['promoted']
                                                            or extension['checkpoint_sha256'] != active['checkpoint_sha256']
                                                            or set(groups) != {'retest', 'development', 'prohibition', 'reserve'}
                                                            or any(group['total'] != len(group['rows']) or
                                                                   group['passed'] != sum(row['pass'] for row in group['rows'])
                                                                   for group in groups.values())
                                                            or not all(row['retained'] for key in ('development', 'prohibition')
                                                                       for row in groups[key]['rows'])):
                                                        raise ValueError('A comparação das formas de obrigação está incompleta')
                                                    check_artifact(holdout, extension['source_sha256'])
                                                    fixed[str(forms)] = artifact_digest(forms)
                                                    report['ppu_narrative_identity']['obligation_forms'] = {
                                                        'report': str(forms), 'passed': groups['reserve']['passed'],
                                                        'total': groups['reserve']['total'],
                                                    }
                                        explanation = ppu_training.with_name('equipamento-local-resposta.json')
                                        if explanation.is_file():
                                            explained = json_read(explanation)
                                            if (not explained['complete'] or not explained['fictional'] or explained['promoted']
                                                    or explained['checkpoint_sha256'] != active['checkpoint_sha256']
                                                    or explained['passed'] != 9 or not all(explained['checks'].values())):
                                                raise ValueError('O teste da resposta comparada de equipamento está incompleto')
                                            check_artifact(binding, explained['source_sha256'])
                                            fixed[str(explanation)] = artifact_digest(explanation)
                                            report['ppu_identity_explanation'] = {'report': str(explanation), 'promoted': False,
                                                                                   'checks': explained['passed']}
                                            multiple = ppu_training.with_name('equipamento-local-resposta-multiplos.json')
                                            if multiple.is_file():
                                                group = json_read(multiple)
                                                if (not group['complete'] or not group['fictional'] or group['promoted']
                                                        or group['checkpoint_sha256'] != active['checkpoint_sha256']
                                                        or group['passed'] != 11 or not all(group['checks'].values())):
                                                    raise ValueError('O teste da resposta de múltiplos itens falhou')
                                                check_artifact(explanation, group['source_sha256'])
                                                fixed[str(multiple)] = artifact_digest(multiple)
                                                report['ppu_identity_explanation_multiple'] = {'report': str(multiple),
                                                                                               'promoted': False,
                                                                                               'checks': group['passed']}
                                                writing = ppu_training.with_name('equipamento-local-redacao.json')
                                                if writing.is_file():
                                                    generated = json_read(writing)
                                                    if (not generated['complete'] or not generated['fictional']
                                                            or generated['promoted'] or not generated['audit_preserved']
                                                            or generated['checkpoint_sha256'] != active['checkpoint_sha256']
                                                            or len(generated['rows']) != 4):
                                                        raise ValueError('A avaliação de redação de divergências está incompleta')
                                                    check_artifact(multiple, generated['source_sha256'])
                                                    fixed[str(writing)] = artifact_digest(writing)
                                                    report['ppu_identity_writing'] = {'report': str(writing), 'promoted': False,
                                                                                     'cases': len(generated['rows'])}
                                                    fresh_writing = ppu_training.with_name('equipamento-local-redacao-reserva.json')
                                                    if fresh_writing.is_file():
                                                        unseen = json_read(fresh_writing)
                                                        if (not unseen['complete'] or not unseen['fictional'] or unseen['promoted']
                                                                or unseen['checkpoint_sha256'] != active['checkpoint_sha256']
                                                                or len(unseen['rows']) != 4 or unseen['controls_passed'] != 8):
                                                            raise ValueError('A avaliação reservada da redação está incompleta')
                                                        check_artifact(writing, unseen['source_sha256'])
                                                        fixed[str(fresh_writing)] = artifact_digest(fresh_writing)
                                                        report['ppu_identity_writing_fresh'] = {'report': str(fresh_writing),
                                                                                                'promoted': False,
                                                                                                'accepted': unseen['guarded_accepted']}
                    scope_errors = ppu_training.with_name('intervalos-erros-escopo.json')
                    if scope_errors.is_file():
                        inspected = json_read(scope_errors)
                        if (not inspected['complete'] or inspected['promoted'] or inspected['reviewed_controls'] != 18
                                or inspected['checkpoint_sha256'] != active['checkpoint_sha256']
                                or set(inspected['arms']) != set(checked['arms'])):
                            raise ValueError('A inspeção dos erros de escopo de intervalos está incompleta')
                        check_artifact(interval_veto, inspected['source_sha256'])
                        fixed[str(scope_errors)] = artifact_digest(scope_errors)
                        report['ppu_interval_scope_errors'] = {'report': str(scope_errors), 'promoted': False,
                                                               'cases': inspected['unique_scope_errors']}
            continual = ppu_training.parent / 'retencao-continuada/report.json'
            if continual.is_file():
                study = json_read(continual)
                if (not study['complete'] or study['promoted'] or study['families'] != 6
                        or study['checkpoint_sha256'] != active['checkpoint_sha256']
                        or study['retention_cases'] != 97 or study['updates_per_stage'] != 2
                        or set(study['arms']) != {'sequential_current', 'sequential_replay',
                                                  'reptile_current', 'reptile_replay'}):
                    raise ValueError('A comparação de retenção continuada da PPU falhou')
                check_artifact(pairwise, study['source_sha256'])
                fixed[str(continual)] = artifact_digest(continual)
                for name, variant in study['arms'].items():
                    for order, run in variant['runs'].items():
                        weights = continual.with_name(f'{name}-{order}.pt')
                        fixed[check_artifact(weights, run['weights_sha256'])] = run['weights_sha256']
                report['ppu_continual_retention'] = {'report': str(continual), 'promoted': False,
                                                     'families': study['families']}
                guarded = ppu_training.parent / 'retencao-controlada/report.json'
                if guarded.is_file():
                    verified = json_read(guarded)
                    if (not verified['complete'] or not verified['guarded'] or verified['promoted']
                            or verified['checkpoint_sha256'] != active['checkpoint_sha256']
                            or verified['families'] != study['families'] or verified['retention_cases'] != 97
                            or set(verified['arms']) != set(study['arms'])):
                        raise ValueError('A comparação com controle de retenção falhou')
                    check_artifact(pairwise, verified['source_sha256'])
                    fixed[str(guarded)] = artifact_digest(guarded)
                    for name, variant in verified['arms'].items():
                        for order, run in variant['runs'].items():
                            if any(stage['retention'] != variant['retention_before'] for stage in run['stages']):
                                raise ValueError('Uma atualização alterou os casos protegidos')
                            weights = guarded.with_name(f'{name}-{order}.pt')
                            fixed[check_artifact(weights, run['weights_sha256'])] = run['weights_sha256']
                    report['ppu_guarded_continual_retention'] = {'report': str(guarded), 'promoted': False,
                                                                 'families': verified['families']}
                    reasons_path = ROOT / 'extracao-gps/atualizacao-continua-motivos-rejeicao.json'
                    if reasons_path.is_file():
                        reasons = json_read(reasons_path)
                        trials = [(arm, order, stage, trial) for arm, variant in verified['arms'].items()
                                  for order, run in variant['runs'].items() for stage in run['stages'] for trial in stage['trials']]
                        rows = reasons['cases']
                        if (not reasons['complete'] or reasons['promoted'] or not reasons['retrospective']
                                or reasons['checkpoint_sha256'] != active['checkpoint_sha256']
                                or reasons['source_sha256'] != fixed[str(guarded)] or reasons['proposals'] != len(trials)
                                or len(rows) != len(trials)):
                            raise ValueError('A auditoria de rejeições da adaptação de PPU está incompleta')
                        for row, (arm, order, stage, trial) in zip(rows, trials, strict=True):
                            gain = trial['validation_correct'] - stage['validation_before']
                            failed = ([] if gain > 0 else ['no_validation_gain']) + (
                                [] if trial['exact_retention'] else ['changed_protected_decision']) + (
                                ['accepted_scope_change'] if trial['false_equivalences'] else [])
                            if (row['arm'], row['order'], row['family'], row['rate'], row['gain'], row['failed']) != (
                                    arm, order, stage['item'], trial['rate'], gain, failed):
                                raise ValueError('Uma rejeição registrada diverge dos critérios da rodada')
                        if (reasons['gains'] != [row for row in rows if row['gain'] > 0]
                                or any(reasons['reasons'][reason] != sum(reason in row['failed'] for row in rows)
                                       for reason in ('no_validation_gain', 'changed_protected_decision', 'accepted_scope_change'))):
                            raise ValueError('Os totais de rejeição da adaptação de PPU divergem')
                        fixed[str(reasons_path)] = artifact_digest(reasons_path)
                        report['ppu_guarded_continual_retention']['rejections'] = {
                            'report': str(reasons_path), 'proposals': reasons['proposals'], 'reasons': reasons['reasons'],
                            'gains': len(reasons['gains']),
                        }
            confirmed = ppu_training.with_name('calibracao-confirmada.json')
            if confirmed.is_file():
                calibration = json_read(confirmed)
                if (not calibration['complete'] or calibration['promoted']
                        or calibration['checkpoint_sha256'] != active['checkpoint_sha256']
                        or calibration['retention_cases'] != 97 or calibration['held_families'] != 6
                        or set(calibration['arms']) != set(experiment['arms'])
                        or any(arm['changed_retention_decisions'] for arm in calibration['arms'].values())):
                    raise ValueError('A verificação da calibração por confirmação está incompleta')
                check_artifact(pairwise, calibration['source_sha256'])
                fixed[str(confirmed)] = artifact_digest(confirmed)
                report['ppu_review_calibration'] = {'report': str(confirmed), 'promoted': False,
                                                    'retention_cases': calibration['retention_cases']}
                fresh_calibration_path = ROOT / 'extracao-gps/ppu-calibracao-confirmada-reserva.json'
                if fresh_calibration_path.is_file():
                    fresh = json_read(fresh_calibration_path)
                    if (not fresh['complete'] or not fresh['fictional'] or fresh['promoted']
                            or fresh['checkpoint_sha256'] != active['checkpoint_sha256']
                            or fresh['source_sha256'] != calibration['source_sha256']
                            or fresh['calibration_sha256'] != fixed[str(confirmed)] or set(fresh['arms']) != set(calibration['arms'])):
                        raise ValueError('A reserva de calibração de PPU diverge da rodada arquivada')
                    totals = {}
                    for arm, data in fresh['arms'].items():
                        if (data['fraction'] != calibration['arms'][arm]['fraction'] or data['protected_references_affected']
                                or data['protected_decisions'] != calibration['retention_cases']):
                            raise ValueError('A nova calibração afeta a proteção das referências anteriores')
                        totals[arm] = {}
                        for mode in ('baseline', 'local'):
                            row = data[mode]
                            if (row['accepted_equivalents'] != sum(r['accepted'] and r['equivalent'] for r in row['rows'])
                                    or row['false_equivalences'] != sum(r['accepted'] and not r['equivalent'] for r in row['rows'])
                                    or len(row['rows']) != 4 * len(fresh['families'])):
                                raise ValueError('Os totais da reserva de calibração de PPU divergem')
                            totals[arm][mode] = {key: row[key] for key in ('equivalents', 'accepted_equivalents', 'scope_changes', 'false_equivalences')}
                    fixed[str(fresh_calibration_path)] = artifact_digest(fresh_calibration_path)
                    report['ppu_review_calibration']['fresh_reserve'] = {'report': str(fresh_calibration_path), 'totals': totals}
                    scores_path = fresh_calibration_path.with_name('ppu-calibracao-diagnostico-pontuacoes.json')
                    if scores_path.is_file():
                        scores = json_read(scores_path)
                        rows = scores['cases']
                        if (not scores['complete'] or not scores['fictional'] or scores['promoted']
                                or scores['checkpoint_sha256'] != active['checkpoint_sha256']
                                or scores['source_sha256'] != fixed[str(fresh_calibration_path)]
                                or scores['model_report_sha256'] != calibration['source_sha256']
                                or len(rows) != len(fresh['arms']) * len(fresh['families'])
                                or any(abs(row['logit_gap'] - sum(row['contributions'].values())) > 1e-5 for row in rows)):
                            raise ValueError('O diagnóstico das pontuações diverge da reserva de calibração')
                        expected = {'cases': len(rows), 'scored_change_higher': sum(row['logit_gap'] < 0 for row in rows),
                                    'largest_negative_is_lexical': sum(row['leading_negative'] == 'lexical_overlap' for row in rows),
                                    'flip_without_lexical': sum(row['would_flip_without_lexical_overlap'] for row in rows),
                                    'same_formats_numbers_ordering': sum(all(row['explicit_signals'][key][0] == row['explicit_signals'][key][1]
                                                                       for key in ('formats', 'numbers', 'ordering')) for row in rows)}
                        if scores['totals'] != expected:
                            raise ValueError('Os totais das pontuações da calibração de PPU divergem')
                        fixed[str(scores_path)] = artifact_digest(scores_path)
                        report['ppu_review_calibration']['fresh_reserve']['score_diagnostic'] = {'report': str(scores_path), 'totals': expected}
                    scaling_path = fresh_calibration_path.with_name('ppu-calibracao-peso-lexical.json')
                    if scaling_path.is_file():
                        scaling = json_read(scaling_path)
                        if (not scaling['complete'] or not scaling['fictional'] or scaling['promoted']
                                or scaling['checkpoint_sha256'] != active['checkpoint_sha256']
                                or scaling['source_sha256'] != fixed[str(fresh_calibration_path)]
                                or scaling['model_report_sha256'] != calibration['source_sha256'] or not scaling['thresholds_unchanged']
                                or set(scaling['results']) != set(fresh['arms'])):
                            raise ValueError('O teste de peso lexical diverge da reserva de calibração')
                        aggregate = {}
                        for name, runs in scaling['results'].items():
                            aggregate[name] = {}
                            for split, rows in runs.items():
                                unchanged = rows[0]
                                baseline = fresh['arms'][name]['baseline'] if split == 'fresh' else experiment['arms'][name]['retention_before']
                                if (rows[0]['scale'] != 1.0 or [row['scale'] for row in rows] != scaling['scales']
                                        or unchanged['changed'] or unchanged['cases'] != len(baseline['rows'])
                                        or any(unchanged[key] != baseline[key] for key in ('accepted_equivalents', 'false_equivalences'))):
                                    raise ValueError('A referência do teste de peso lexical diverge')
                                for row in rows:
                                    delta = {label: sum(int(change['adjusted']) - int(change['baseline']) for change in row['changed']
                                                        if change['equivalent'] is expected)
                                             for label, expected in (('accepted_equivalents', True), ('false_equivalences', False))}
                                    if any(row[key] != unchanged[key] + difference for key, difference in delta.items()):
                                        raise ValueError('A mudança de pontuação lexical diverge das decisões registradas')
                                aggregate[name][split] = [{key: row[key] for key in ('scale', 'accepted_equivalents', 'false_equivalences')}
                                                          | {'changes': len(row['changed'])} for row in rows]
                        fixed[str(scaling_path)] = artifact_digest(scaling_path)
                        report['ppu_review_calibration']['fresh_reserve']['lexical_scaling'] = {'report': str(scaling_path), 'results': aggregate}
                        guard_path = scaling_path.with_name('ppu-calibracao-guardas-escopo.json')
                        if guard_path.is_file():
                            guard = json_read(guard_path)
                            if (not guard['complete'] or not guard['fictional'] or guard['promoted']
                                    or guard['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or guard['source_sha256'] != fixed[str(scaling_path)] or guard['retrospective_scaling'] not in scaling['scales']
                                    or guard['reserved_passed'] != sum(row['pass'] for row in guard['reserve'])):
                                raise ValueError('O controle de escopo diverge do teste de peso lexical')
                            for arm, splits in guard['summary'].items():
                                for split, counts in splits.items():
                                    rows = [row for row in guard['retrospective'] if row['arm'] == arm and row['split'] == split]
                                    if counts != {'recoveries': sum(row['equivalent'] for row in rows),
                                                  'incorrect': sum(not row['equivalent'] for row in rows),
                                                  'recoveries_blocked': sum(row['equivalent'] and row['blocked'] for row in rows),
                                                  'incorrect_blocked': sum(not row['equivalent'] and row['blocked'] for row in rows)}:
                                        raise ValueError('Os totais do controle de escopo divergem')
                            fixed[str(guard_path)] = artifact_digest(guard_path)
                            report['ppu_review_calibration']['fresh_reserve']['scope_guard'] = {
                                'report': str(guard_path), 'summary': guard['summary'], 'passed': guard['reserved_passed'],
                                'total': len(guard['reserve']),
                            }
                            compound_path = guard_path.with_name('ppu-calibracao-atividades-compostas.json')
                            if compound_path.is_file():
                                compound = json_read(compound_path)
                                retest = compound['results']['retest']
                                if (not compound['complete'] or not compound['fictional'] or compound['promoted']
                                        or compound['uses_model_inference'] or compound['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or compound['source_sha256'] != fixed[str(guard_path)] or len(retest) != len(guard['reserve'])
                                        or any((before['et'], before['ppu'], before['pass']) != (after['et'], after['ppu'], after['baseline_pass'])
                                               for before, after in zip(guard['reserve'], retest, strict=True))):
                                    raise ValueError('A checagem de atividades compostas diverge do reteste de escopo')
                                expected = {split: {'cases': len(rows), 'baseline': sum(row['baseline_pass'] for row in rows),
                                                    'candidate': sum(row['pass'] for row in rows),
                                                    'false_alarms': sum(bool(row['candidate']) and not row['expected_conflict'] for row in rows),
                                                    'missed_changes': sum(not row['candidate'] and row['expected_conflict'] for row in rows)}
                                            for split, rows in compound['results'].items()}
                                if compound['totals'] != expected:
                                    raise ValueError('Os totais de atividades compostas divergem')
                                fixed[str(compound_path)] = artifact_digest(compound_path)
                                report['ppu_review_calibration']['fresh_reserve']['compound_scope'] = {'report': str(compound_path), 'totals': expected}
                                aliases_path = compound_path.with_name('ppu-calibracao-aliases-compostas.json')
                                if aliases_path.is_file():
                                    aliases = json_read(aliases_path)
                                    original = [row for rows in compound['results'].values() for row in rows]
                                    retest = aliases['results']['retest']
                                    if (not aliases['complete'] or not aliases['fictional'] or aliases['promoted']
                                            or aliases['uses_model_inference'] or aliases['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or aliases['source_sha256'] != fixed[str(compound_path)] or len(retest) != len(original)
                                            or any((before['et'], before['ppu'], before['pass']) != (after['et'], after['ppu'], after['previous_pass'])
                                                   for before, after in zip(original, retest, strict=True))):
                                        raise ValueError('O teste de equivalências de ações diverge do ensaio de atividades compostas')
                                    expected = {split: {'cases': len(rows), 'baseline': sum(row['previous_pass'] for row in rows),
                                                        'candidate': sum(row['pass'] for row in rows),
                                                        'false_alarms': sum(bool(row['candidate']) and not row['expected_conflict'] for row in rows),
                                                        'missed_changes': sum(not row['candidate'] and row['expected_conflict'] for row in rows)}
                                                for split, rows in aliases['results'].items()}
                                    if aliases['totals'] != expected:
                                        raise ValueError('Os totais de equivalências de ações divergem')
                                    fixed[str(aliases_path)] = artifact_digest(aliases_path)
                                    report['ppu_review_calibration']['fresh_reserve']['compound_aliases'] = {'report': str(aliases_path), 'totals': expected}
                noisy = ppu_training.with_name('calibracao-erros-revisao-replicado.json')
                if noisy.is_file():
                    study = json_read(noisy)
                    if (not study['complete'] or study['promoted'] or study['families'] != 6
                            or study['checkpoint_sha256'] != active['checkpoint_sha256']
                            or set(study['arms']) != set(calibration['arms'])):
                        raise ValueError('O ensaio de erros de revisão está incompleto')
                    check_artifact(confirmed, study['source_sha256'])
                    fixed[str(noisy)] = artifact_digest(noisy)
                    report['ppu_review_noise'] = {'report': str(noisy), 'promoted': False,
                                                  'families': study['families']}
                consensus = ppu_training.with_name('calibracao-consenso.json')
                if consensus.is_file():
                    study = json_read(consensus)
                    if (not study['complete'] or study['promoted'] or study['families'] != 6
                            or study['checkpoint_sha256'] != active['checkpoint_sha256']
                            or set(study['arms']) != set(calibration['arms'])
                            or any(set(arm['consensus']) != {'two_pairs', 'three_pairs', 'four_pairs'}
                                   for arm in study['arms'].values())):
                        raise ValueError('O ensaio de consenso entre revisões está incompleto')
                    check_artifact(confirmed, study['source_sha256'])
                    fixed[str(consensus)] = artifact_digest(consensus)
                    report['ppu_review_consensus'] = {'report': str(consensus), 'promoted': False,
                                                      'families': study['families']}
        robustness = ppu_training.with_name('robustez-sementes.json')
        if robustness.is_file():
            study = json_read(robustness)
            if study['checkpoint_sha256'] != active['checkpoint_sha256'] or study['promoted'] or not study['complete']:
                raise ValueError('A replicação do treino de requisitos está incompleta')
            for seed, run in study['runs'].items():
                path = Path(run['report'])
                fixed[check_artifact(path, run['sha256'])] = run['sha256']
                details = json_read(path)
                if details['checkpoint_sha256'] != active['checkpoint_sha256'] or not details['complete']:
                    raise ValueError(f'A replicação com semente {seed} diverge da versão ativa')
                for arm, metrics in details['arms'].items():
                    weights = path.with_name(f'{arm}.pt')
                    fixed[check_artifact(weights, metrics['weights_sha256'])] = metrics['weights_sha256']
            fixed[str(robustness)] = artifact_digest(robustness)
            report['ppu_requirement_robustness'] = {'report': str(robustness), 'seeds': list(study['runs'])}
        ensemble = ppu_training.parent / 'combinacao/report.json'
        if ensemble.is_file():
            values = json_read(ensemble)
            if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or not values['complete']
                    or values['promoted'] or len(values['seeds']) != 3):
                raise ValueError('A comparação por consenso de sementes está incompleta')
            check_artifact(robustness, values['source_sha256'])
            fixed[str(ensemble)] = artifact_digest(ensemble)
            for arm, metrics in values['arms'].items():
                weights = ensemble.with_name(f'{arm}.pt')
                fixed[check_artifact(weights, metrics['averaged_weights_sha256'])] = metrics['averaged_weights_sha256']
            report['ppu_requirement_ensemble'] = {'report': str(ensemble), 'seeds': values['seeds'], 'promoted': False}
            fresh = ppu_training.parent / 'familias-novas/report.json'
            if fresh.is_file():
                experiment = json_read(fresh)
                if (experiment['checkpoint_sha256'] != active['checkpoint_sha256'] or not experiment['complete']
                        or experiment['promoted'] or experiment['fresh_families'] != 5
                        or set(experiment['arms']) != set(values['arms'])):
                    raise ValueError('O teste congelado em novas famílias está incompleto')
                check_artifact(ensemble, experiment['frozen_ensemble_sha256'])
                fixed[str(fresh)] = artifact_digest(fresh)
                report['ppu_requirement_fresh_families'] = {'report': str(fresh), 'families': experiment['fresh_families'],
                                                            'promoted': False}
            independent = ppu_training.parent / 'familias-independentes/report.json'
            if independent.is_file():
                experiment = json_read(independent)
                if (experiment['checkpoint_sha256'] != active['checkpoint_sha256'] or not experiment['complete']
                        or experiment['promoted'] or experiment['fresh_families'] != 6 or not experiment['independent']
                        or set(experiment['arms']) != set(values['arms'])):
                    raise ValueError('O segundo teste congelado está incompleto')
                check_artifact(ensemble, experiment['frozen_ensemble_sha256'])
                fixed[str(independent)] = artifact_digest(independent)
                report['ppu_requirement_independent'] = {'report': str(independent),
                                                         'families': experiment['fresh_families'], 'promoted': False}
    subsection = ROOT / 'extracao-gps/et-escolha-subsecao-dialogo.json'
    if subsection.is_file():
        values = json_read(subsection)
        checks = values['conflict_clarification']
        followups = values['conflict_followups']
        if (values['checkpoint_sha256'] != active['checkpoint_sha256'] or checks['passed'] != 4
                or not all(checks['checks'].values()) or values['passed'] != len(values['cases'])
                or followups['passed'] != 6 or not all(followups['checks'].values())
                or values['controls_passed'] != len(values['controls'])):
            raise ValueError('A verificação de escolha da subseção da ET falhou')
        fixed[str(subsection)] = artifact_digest(subsection)
        report['et_subsection_review'] = {'report': str(subsection), 'checks': checks['passed'],
                                         'followups': followups['passed'],
                                         'section_queries': values['passed'], 'controls': values['controls_passed']}
    exact_clause = ROOT / 'extracao-gps/clausula-exata-depois.json'
    if exact_clause.is_file():
        prior = exact_clause.with_name('clausula-exata-antes.json')
        replication = exact_clause.with_name('clausula-exata-retencao.json')
        baseline, updated, replay = map(json_read, (prior, exact_clause, replication))
        if (any(row['checkpoint_sha256'] != active['checkpoint_sha256'] for row in (baseline, updated, replay))
                or not updated['complete'] or not updated['fictional']
                or set(baseline['checks']) != set(updated['checks'])
                or updated['passed'] != updated['total'] or not all(row['pass'] for row in updated['checks'].values())
                or replay['passed'] != len(replay['cases']) or replay['controls_passed'] != len(replay['controls'])
                or not all(replay['reference_revisions']['checks'].values())
                or not all(replay['conflict_followups']['checks'].values())):
            raise ValueError('A verificação de cláusulas numeradas da ET falhou')
        for path in (prior, exact_clause, replication):
            fixed[str(path)] = artifact_digest(path)
        report['et_exact_clause'] = {'report': str(exact_clause), 'baseline': baseline['passed'],
                                     'passed': updated['passed'], 'retention': str(replication)}
    layouts = ROOT / 'extracao-gps/clausula-formatos-depois.json'
    if layouts.is_file():
        prior_layouts = layouts.with_name('clausula-formatos-antes.json')
        retained_layouts = layouts.with_name('clausula-formatos-retencao.json')
        baseline, updated, replay = map(json_read, (prior_layouts, layouts, retained_layouts))
        if (any(row['checkpoint_sha256'] != active['checkpoint_sha256'] for row in (baseline, updated, replay))
                or baseline['passed'] != 12 or updated['passed'] != 17 or replay['passed'] != 18
                or set(baseline['checks']) != set(updated['checks'])
                or any(not row['complete'] or not row['fictional'] or row['passed'] != row['total']
                       or not all(check['pass'] for check in row['checks'].values()) for row in (updated, replay))):
            raise ValueError('A verificação de formatos de cláusula da ET falhou')
        for path in (prior_layouts, layouts, retained_layouts):
            fixed[str(path)] = artifact_digest(path)
        report['et_excerpt_layouts'] = {'report': str(layouts), 'passed': updated['passed'],
                                         'retention': str(retained_layouts)}
    revision_delta = ROOT / 'extracao-gps/comparacao-revisoes-et.json'
    if revision_delta.is_file():
        values = json_read(revision_delta)
        if (not values['complete'] or not values['fictional'] or values['promoted']
                or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['passed'] != len(values['checks']) or not all(values['checks'].values())):
            raise ValueError('A verificação de comparação de revisões da ET falhou')
        fixed[str(revision_delta)] = artifact_digest(revision_delta)
        report['et_revision_delta'] = {'report': str(revision_delta), 'passed': values['passed'], 'promoted': False}
    whole_revision = ROOT / 'extracao-gps/comparacao-integral-et.json'
    if whole_revision.is_file():
        values = json_read(whole_revision)
        if (not values['complete'] or not values['fictional'] or values['promoted']
                or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['passed'] != 11 or not all(values['checks'].values())):
            raise ValueError('A verificação de comparação integral da ET falhou')
        fixed[str(whole_revision)] = artifact_digest(whole_revision)
        report['et_whole_revision'] = {'report': str(whole_revision), 'passed': values['passed'], 'promoted': False}
    renumbering = ROOT / 'extracao-gps/renumeracao-et.json'
    if renumbering.is_file():
        values = json_read(renumbering)
        if (not values['complete'] or not values['fictional'] or values['promoted']
                or values['checkpoint_sha256'] != active['checkpoint_sha256']
                or values['passed'] != 9 or not all(values['checks'].values())):
            raise ValueError('A verificação de renumeração de seções da ET falhou')
        fixed[str(renumbering)] = artifact_digest(renumbering)
        report['et_renumbering'] = {'report': str(renumbering), 'passed': values['passed'], 'promoted': False}
    public_rerun = ROOT / 'extracao-gps/pncp-contratos-v3-revalidado.json'
    public_session = ROOT / 'piloto-procedimentos/sessao-pos-pncp.json'
    public_conversations = ROOT / 'extracao-gps/conversas-pos-pncp.json'
    public_files = (public_baseline, public_rerun, public_session, public_conversations)
    if all(path.is_file() for path in public_files):
        baseline, updated, session, conversations = map(json_read, public_files)
        if (any(row['checkpoint_sha256'] != active['checkpoint_sha256'] or not row['complete']
                for row in (baseline, updated, session, conversations))
                or baseline['manifest_sha256'] != updated['manifest_sha256']
                or any(row['exact'] != row['answerable'] or row['safe_reviews'] != row['review_cases']
                       or row['wrong_answers'] for row in updated['groups'].values())
                or conversations['checks'] != retained['checks']['conversation']):
            raise ValueError('A revalidação dos documentos públicos PNCP falhou')
        for path in public_files:
            fixed[str(path)] = artifact_digest(path)
        report['public_contracts'] = {'reports': [str(path) for path in public_files],
                                      'contracts': updated['contracts'], 'groups': updated['groups'],
                                      'session_checks': session['passed'], 'conversation_checks': conversations['passed']}
        public_replay = public_rerun.with_name('pncp-contratos-v3-reproducao.json')
        if public_replay.is_file():
            reproduced = json_read(public_replay)
            if reproduced != updated:
                raise ValueError('A reexecução dos contratos públicos diverge da bateria arquivada')
            public_manifest = ROOT.parent / 'public-pncp-v1/manifest.json'
            fixed[check_artifact(public_manifest, reproduced['manifest_sha256'])] = reproduced['manifest_sha256']
            fixed[str(public_replay)] = artifact_digest(public_replay)
            report['public_contracts']['reproduction'] = {'report': str(public_replay),
                                                          'cases': len(reproduced['cases']), 'matches': True}
            public_portable = public_replay.with_name('pncp-contratos-v3-pacote-extraido.json')
            if public_portable.is_file():
                fixed[check_artifact(public_portable, fixed[str(public_replay)])] = fixed[str(public_replay)]
                report['public_contracts']['reproduction']['portable'] = str(public_portable)
        order_stem = public_rerun.with_name('pncp-contratos-entrega-ordem-inversa.json')
        order_paths = [order_stem.with_stem(order_stem.stem + suffix)
                       for suffix in ('', '-reserva', '-ajuste', '-casos-novos', '-avaliacao')]
        if all(path.is_file() for path in order_paths):
            development, reserve, calibration, fixture, evaluation = map(json_read, order_paths)
            for trial in (development, reserve, calibration, evaluation):
                if (not trial['complete'] or not trial['public_sources'] or trial['promoted']
                        or trial['checkpoint_sha256'] != active['checkpoint_sha256']
                        or trial['manifest_sha256'] != updated['manifest_sha256']):
                    raise ValueError('O ensaio de ordem da pergunta diverge da versão analisada')
                for arm in ('baseline', 'candidate'):
                    if (trial['passed'][arm] != sum(row[arm]['exact'] for row in trial['cases'])
                            or trial['wrong_answers'][arm] != sum(
                                row[arm]['result']['status'] == 'answered' and not row[arm]['exact']
                                for row in trial['cases'])):
                        raise ValueError('Os totais de perguntas sobre entrega divergem das respostas')
            known = {row['question'].casefold() for trial in (development, reserve) for row in trial['cases']}
            if (fixture['calibration'] != order_paths[2].name
                    or evaluation['calibration_sha256'] != artifact_digest(order_paths[2])
                    or evaluation['evaluation_sha256'] != artifact_digest(order_paths[3])
                    or [row['question'] for row in evaluation['cases']] != [row[1] for row in fixture['cases']]
                    or any(row['question'].casefold() in known for row in evaluation['cases'])):
                raise ValueError('A reserva de perguntas sobre entrega diverge da partição arquivada')
            if any(before['candidate']['exact'] and before['candidate'] != after['candidate']
                   for before, after in zip(reserve['cases'], calibration['cases'], strict=True)):
                raise ValueError('A calibração alterou uma resposta correta de entrega')
            for path in order_paths:
                fixed[str(path)] = artifact_digest(path)
            report['delivery_question_order'] = {
                'reports': [str(path) for path in order_paths],
                'reserve_cases': len(evaluation['cases']),
                'passed': evaluation['passed'],
                'wrong_answers': evaluation['wrong_answers'],
                'promoted': False,
            }
            intent_dir = ROOT / 'aprendizado-intencao-execucao'
            studies = [intent_dir / name for name in (
                'report.json', 'treino-pareado.json', 'leitura-vetores.json', 'calibracao-limiar.json', 'concordancia.json'
            )]
            if all(path.is_file() for path in studies):
                experiments = [json_read(path) for path in studies]
                if any(not study['complete'] or study['promoted']
                       or study['checkpoint_sha256'] != active['checkpoint_sha256'] for study in experiments):
                    raise ValueError('Os ensaios de intenção não correspondem à versão ativa')
                reference, paired, readouts, limits, agreement = experiments
                temporal_path = intent_dir / 'sinais-temporais.json'
                candidates = []
                if temporal_path.is_file():
                    temporal = json_read(temporal_path)
                    if (not temporal['complete'] or temporal['promoted']
                            or temporal['checkpoint_sha256'] != active['checkpoint_sha256']
                            or temporal['readout'] != 'mean' or not temporal['temporal_cues']):
                        raise ValueError('O ensaio com sinais temporais diverge da configuração avaliada')
                    studies.append(temporal_path)
                    candidates.append(temporal)
                if (any(study['public_report_sha256'] != fixed[str(order_paths[-1])]
                        for study in (reference, paired, readouts, *candidates))
                        or artifact_digest(studies[0]) != limits['source_sha256']
                        or artifact_digest(studies[2]) != agreement['source_sha256']):
                    raise ValueError('A linhagem dos ensaios de intenção diverge dos relatórios de origem')
                artifacts = [str(path) for path in studies]
                for trial in (reference, paired, *readouts['representations'].values(), *candidates):
                    if trial['train'] != reference['train'] or trial['updates'] != reference['updates']:
                        raise ValueError('Os ensaios de intenção usaram dados ou orçamentos diferentes')
                    for artifact in trial['weights'].values():
                        path = check_artifact(intent_dir / artifact['path'], artifact['sha256'])
                        fixed[path] = artifact['sha256']
                        artifacts.append(path)
                for path in studies:
                    fixed[str(path)] = artifact_digest(path)
                contextual = {}
                fixture_path = intent_dir / 'foco-pergunta-casos-novos.json'
                for name in ('sinais-temporais-reserva.json', 'foco-pergunta.json', 'foco-pergunta-reserva.json',
                             'foco-representacao.json', 'foco-contratos-publicos.json'):
                    path = intent_dir / name
                    if not path.is_file():
                        continue
                    trial = json_read(path)
                    if (not trial['complete'] or trial['promoted']
                            or trial['checkpoint_sha256'] != active['checkpoint_sha256']
                            or trial['readouts_sha256'] != fixed[str(studies[2])]
                            or trial['temporal_sha256'] != fixed[str(temporal_path)]):
                        raise ValueError(f'A avaliação de contexto não corresponde aos pesos arquivados: {name}')
                    if not trial['fictional']:
                        expected = {(row['question'], row['expected'] == 'execution_evidence_required')
                                    for row in evaluation['cases']}
                        observed = {(row['question'], row['actual_execution']) for row in trial['cases']}
                        if (trial['public_report_sha256'] != fixed[str(order_paths[-1])] or observed != expected
                                or len(trial['cases']) != len(evaluation['cases'])):
                            raise ValueError('A avaliação de contexto diverge das perguntas contratuais arquivadas')
                    if 'challenge_sha256' in trial:
                        fixture = json_read(fixture_path)
                        expected = [(family, question, actual) for family, cases in fixture.items()
                                    for question, actual in cases]
                        observed = [(row['family'], row['question'], row['actual_execution']) for row in trial['cases']]
                        if observed != expected:
                            raise ValueError(f'A avaliação de contexto usa perguntas diferentes da reserva: {name}')
                        fixed[check_artifact(fixture_path, trial['challenge_sha256'])] = trial['challenge_sha256']
                    for arm, metrics in trial['metrics'].items():
                        cases = trial['cases']
                        if metrics != {'correct': sum(row['actual_execution'] == row[arm] for row in cases),
                                       'missed_execution': sum(row['actual_execution'] and not row[arm] for row in cases),
                                       'false_execution': sum(not row['actual_execution'] and row[arm] for row in cases)}:
                            raise ValueError(f'Os totais da avaliação de contexto divergem das predições: {name}')
                    artifacts.append(str(path))
                    fixed[str(path)] = artifact_digest(path)
                    contextual[path.stem] = {'cases': len(trial['cases']), 'metrics': trial['metrics']}
                if str(fixture_path) in fixed:
                    artifacts.append(str(fixture_path))
                topic_path = intent_dir / 'intencao-clausulas-publicas.json'
                public_gate = intent_dir / 'concordancia-clausulas-publicas.json'
                if topic_path.is_file() and public_gate.is_file():
                    topics, gate = map(json_read, (topic_path, public_gate))
                    if (any(not study['complete'] or study['promoted']
                            or study['checkpoint_sha256'] != active['checkpoint_sha256'] for study in (topics, gate))
                            or topics['fictional'] or topics['public_manifest_sha256'] != updated['manifest_sha256']
                            or topics['temporal_sha256'] != fixed[str(temporal_path)]):
                        raise ValueError('A comparação de intenção pública diverge da versão ativa')
                    for name, digest in topics['public_topic_reports'].items():
                        check_artifact(public_rerun.with_name(name), digest)
                    for name, study in gate['studies'].items():
                        parent = json_read(Path(check_artifact(intent_dir / name, study['source_sha256'])))
                        for row, original in zip(study['cases'], parent['cases'], strict=True):
                            if any(row[key] != original[key] for key in ('question', 'actual_execution', 'rules')):
                                raise ValueError('O teste de concordância repetiu uma pergunta diferente')
                            if any(row[method] != (original['rules'] or (
                                original[f'mean_{method}'] and original[f'question_only_{method}']
                            )) for method in ('sequential', 'reptile')):
                                raise ValueError('A concordância diverge das predições congeladas')
                    for path in (topic_path, public_gate):
                        fixed[str(path)] = artifact_digest(path)
                        artifacts.append(str(path))
                    contextual[public_gate.stem] = {name: study['metrics'] for name, study in gate['studies'].items()}
                payment_chat = {}
                chat_history = None
                chat_stages = ('publico', 'reteste', 'reserva', 'reformulacao', 'prazo-nota',
                               'boletim-historico', 'replicacao', 'registro-execucao', 'registro-reserva',
                               'registro-contexto', 'contexto-reserva', 'ata', 'ata-reserva', 'controles-tematicos',
                               'controles-vinculo', 'controles-boletim', 'controles-reserva', 'controles-fonte',
                               'fonte-reserva', 'fonte-pedido-direto', 'direto-reserva', 'direto-reformulacao',
                               'direto-replicacao', 'direto-evidencia', 'direto-evidencia-reserva', 'direto-contexto',
                               'direto-contexto-reserva')
                chat_paths = [intent_dir / f'pagamento-medicao-chat-{stage}.json' for stage in chat_stages]
                if all(path.is_file() for path in chat_paths):
                    development = intent_dir / 'pagamento-medicao-ajuste.json'
                    development_sha = artifact_digest(development)
                    original_sha = artifact_digest(public_rerun)
                    for stage, path in zip(chat_stages, chat_paths, strict=True):
                        trial = json_read(path)
                        if (not trial['complete'] or trial['promoted'] or not trial['public_sources']
                                or trial['checkpoint_sha256'] != active['checkpoint_sha256']
                                or trial['source_sha256'] != original_sha
                                or trial['development_sha256'] != development_sha
                                or trial['manifest_sha256'] != updated['manifest_sha256']):
                            raise ValueError(f'O teste de chat diverge das fontes ou dos pesos verificados: {stage}')
                        rows = trial['cases']
                        for arm in ('baseline', 'candidate'):
                            metrics = {
                                'exact_with_citation': sum(row[arm]['exact'] for row in rows),
                                'execution_review': sum(row[arm]['passed'] for row in rows if not row['answerable']),
                                'wrong_answers': sum(row[arm]['result']['status'] == 'answered'
                                                     and not row[arm]['exact'] for row in rows),
                            }
                            if metrics != trial['metrics'][arm]:
                                raise ValueError(f'Os totais do chat divergem das respostas arquivadas: {stage}')
                        payment_chat[stage] = {'cases': len(rows), 'answerable': sum(row['answerable'] for row in rows),
                                               'metrics': trial['metrics'], 'report': str(path)}
                        fixed[str(path)] = artifact_digest(path)
                        artifacts.append(str(path))
                    by_stage = dict(zip(chat_stages, chat_paths, strict=True))
                    for stage, predecessor in (('replicacao', 'boletim-historico'),
                                               ('registro-execucao', 'boletim-historico'),
                                               ('registro-reserva', 'registro-execucao'),
                                               ('registro-contexto', 'registro-execucao'),
                                               ('contexto-reserva', 'registro-contexto'),
                                               ('ata', 'registro-contexto'), ('ata-reserva', 'ata'),
                                               ('controles-tematicos', 'ata-reserva'),
                                               ('controles-vinculo', 'ata-reserva'), ('controles-boletim', 'ata-reserva'),
                                               ('controles-reserva', 'controles-boletim'),
                                               ('controles-fonte', 'controles-boletim'),
                                               ('fonte-reserva', 'controles-fonte'),
                                               ('fonte-pedido-direto', 'controles-fonte'),
                                               ('direto-reserva', 'fonte-pedido-direto'),
                                               ('direto-reformulacao', 'fonte-pedido-direto'),
                                               ('direto-replicacao', 'direto-reformulacao'),
                                               ('direto-evidencia', 'direto-reformulacao'),
                                               ('direto-evidencia-reserva', 'direto-evidencia'),
                                               ('direto-contexto', 'direto-evidencia'),
                                               ('direto-contexto-reserva', 'direto-contexto')):
                        if json_read(by_stage[stage])['previous_chat_sha256'] != fixed[str(by_stage[predecessor])]:
                            raise ValueError(f'A replicação do chat diverge do reteste que congelou a regra: {stage}')
                    for first, second in (('publico', 'reteste'), ('reserva', 'reformulacao'),
                                          ('reformulacao', 'prazo-nota'), ('prazo-nota', 'boletim-historico'),
                                          ('replicacao', 'registro-execucao'), ('registro-reserva', 'registro-contexto'),
                                          ('contexto-reserva', 'ata'), ('controles-tematicos', 'controles-vinculo'),
                                          ('controles-vinculo', 'controles-boletim'),
                                          ('controles-reserva', 'controles-fonte'),
                                          ('fonte-reserva', 'fonte-pedido-direto'),
                                          ('direto-reserva', 'direto-reformulacao'),
                                          ('direto-replicacao', 'direto-evidencia'),
                                          ('direto-evidencia-reserva', 'direto-contexto')):
                        before, after = [json_read(by_stage[name])['cases'] for name in (first, second)]
                        for old, new in zip(before, after, strict=True):
                            if old['question'] != new['question'] or old['baseline'] != new['baseline']:
                                raise ValueError(f'A referência do reteste de chat mudou: {second}')
                            if old['candidate']['passed'] and old['candidate'] != new['candidate']:
                                raise ValueError(f'O reteste alterou uma resposta correta: {second}')
                    fixed[str(development)] = development_sha
                    artifacts.append(str(development))
                    history_path = intent_dir / 'pagamento-medicao-auditoria-historica.json'
                    if history_path.is_file():
                        history = json_read(history_path)
                        if (not history['complete'] or history['promoted'] or not history['public_sources']
                                or history['checkpoint_sha256'] != active['checkpoint_sha256']
                                or history['manifest_sha256'] != updated['manifest_sha256']
                                or history['archived_reports'] != {path.name: fixed[str(path)] for path in chat_paths}):
                            raise ValueError('A auditoria histórica do chat diverge dos relatórios arquivados')
                        expected = {}
                        for path in sorted(chat_paths):
                            for row in json_read(path)['cases']:
                                key = (row['original_index'], row['question'])
                                baseline, correct, source = expected.get(key, (row['baseline'], None, None))
                                if baseline != row['baseline']:
                                    raise ValueError('O chat de referência diverge entre relatórios históricos')
                                if row['candidate']['passed']:
                                    correct, source = row['candidate'], path.name
                                expected[key] = (baseline, correct, source)
                        historic_rows = history['cases']
                        for row in historic_rows:
                            key = (row['original_index'], row['question'])
                            if expected.pop(key, None) != (row['baseline'], row['known_correct'], row['known_correct_report']):
                                raise ValueError('A comparação histórica do chat diverge da resposta arquivada')
                            candidate = row['candidate']
                            if candidate['passed'] != (candidate['exact'] or (candidate['safe_review']
                                    and candidate['result'].get('reason') == 'execution_evidence_required')):
                                raise ValueError('A pontuação histórica do chat diverge da resposta')
                        metrics = {
                            'cases': len(historic_rows),
                            'baseline_passed': sum(row['baseline']['passed'] for row in historic_rows),
                            'historical_passed': sum(row['known_correct'] is not None for row in historic_rows),
                            'candidate_passed': sum(row['candidate']['passed'] for row in historic_rows),
                            'lost_historical_passes': sum(row['known_correct'] is not None and not row['candidate']['passed']
                                                         for row in historic_rows),
                            'preserved_exactly': sum(row['known_correct'] == row['candidate'] for row in historic_rows),
                        }
                        for arm in ('baseline', 'candidate'):
                            metrics[f'{arm}_wrong_answers'] = sum(row[arm]['result']['status'] == 'answered'
                                                                  and not row[arm]['exact'] for row in historic_rows)
                        if expected or history['metrics'] != metrics:
                            raise ValueError('A auditoria histórica do chat está incompleta ou tem totais divergentes')
                        fixed[str(history_path)] = artifact_digest(history_path)
                        artifacts.append(str(history_path))
                        chat_history = {'report': str(history_path), 'metrics': metrics}
                        recovery_path = history_path.with_name('pagamento-medicao-auditoria-recuperacao.json')
                        if recovery_path.is_file():
                            recovery = json_read(recovery_path)
                            for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                          'manifest_sha256', 'archived_reports'):
                                if recovery[field] != history[field]:
                                    raise ValueError('A recuperação histórica usou outra bateria de chat')
                            if recovery['previous_sha256'] != fixed[str(history_path)]:
                                raise ValueError('O reteste não referencia a auditoria histórica arquivada')
                            changed = 0
                            for old, new in zip(historic_rows, recovery['cases'], strict=True):
                                if any(new[key] != old[key] for key in old if key != 'candidate'):
                                    raise ValueError('A recuperação histórica alterou os casos avaliados')
                                corrected = new['candidate']
                                if corrected['passed'] != (corrected['exact'] or (corrected['safe_review']
                                        and corrected['result'].get('reason') == 'execution_evidence_required')):
                                    raise ValueError('A pontuação do reteste diverge da resposta')
                                if corrected != old['candidate']:
                                    changed += 1
                                    if old['candidate']['passed'] or not corrected['passed']:
                                        raise ValueError('A recuperação histórica modificou um caso sem resolver uma falha')
                            calculated = {**metrics, 'candidate_passed': metrics['candidate_passed'] + changed}
                            if recovery['metrics'] != calculated or recovery['changed_cases'] != changed:
                                raise ValueError('Os totais do reteste histórico divergem das respostas')
                            fixed[str(recovery_path)] = artifact_digest(recovery_path)
                            artifacts.append(str(recovery_path))
                            chat_history['recovery'] = {'report': str(recovery_path), 'metrics': calculated}
                            scope_path = history_path.with_name('pagamento-medicao-escopo-quantidades.json')
                            if scope_path.is_file():
                                scope = json_read(scope_path)
                                for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256', 'manifest_sha256'):
                                    if scope[field] != recovery[field]:
                                        raise ValueError('O ensaio do escopo de quantidades usou outras fontes ou pesos')
                                if scope['development_sha256'] != fixed[str(recovery_path)]:
                                    raise ValueError('O ensaio do escopo não referencia o ajuste avaliado')
                                old_questions = {row['question'].casefold() for row in historic_rows}
                                new_questions = {row['question'].casefold() for row in scope['cases']}
                                if old_questions & new_questions or len(new_questions) != len(scope['cases']):
                                    raise ValueError('O ensaio do escopo contém perguntas já usadas')
                                scope_metrics = {}
                                for arm in ('baseline', 'before_recovery', 'after_recovery'):
                                    groups = {}
                                    for row in scope['cases']:
                                        result = row[arm]
                                        required = row['required_items']
                                        refs = {span['ref'] for span in (result['result'].get('evidence') or {}).values()}
                                        passed = (result['exact'] and all(f'Item {item} / quantidade' in refs
                                                                          for item in required)) if required else (
                                            result['safe_review'] and result['result'].get('reason') == 'execution_evidence_required'
                                        )
                                        if passed != result['passed']:
                                            raise ValueError('A pontuação do escopo diverge das quantidades citadas')
                                        totals = groups.setdefault(row['family'], {'cases': 0, 'passed': 0, 'wrong_answers': 0})
                                        totals['cases'] += 1
                                        totals['passed'] += passed
                                        totals['wrong_answers'] += result['result']['status'] == 'answered' and not passed
                                    scope_metrics[arm] = groups
                                if scope_metrics != scope['metrics']:
                                    raise ValueError('Os totais do escopo de quantidades divergem das respostas')
                                fixed[str(scope_path)] = artifact_digest(scope_path)
                                artifacts.append(str(scope_path))
                                chat_history['quantity_scope'] = {'report': str(scope_path), 'metrics': scope_metrics}
                                comparison_path = scope_path.with_name('pagamento-medicao-escopo-comparacoes.json')
                                if comparison_path.is_file():
                                    comparison = json_read(comparison_path)
                                    for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                  'manifest_sha256', 'development_sha256'):
                                        if comparison[field] != scope[field]:
                                            raise ValueError('O reteste das comparações usou outras fontes ou pesos')
                                    if comparison['previous_sha256'] != fixed[str(scope_path)]:
                                        raise ValueError('O reteste das comparações diverge do ensaio do escopo')
                                    groups = {}
                                    for previous, row in zip(scope['cases'], comparison['cases'], strict=True):
                                        if any(row[key] != value for key, value in previous.items()):
                                            raise ValueError('Uma resposta de referência mudou no reteste das comparações')
                                        result = row['comparison']
                                        required = row['required_items']
                                        refs = {span['ref'] for span in (result['result'].get('evidence') or {}).values()}
                                        passed = (result['exact'] and all(f'Item {item} / quantidade' in refs
                                                                          for item in required)) if required else (
                                            result['safe_review'] and result['result'].get('reason') == 'execution_evidence_required'
                                        )
                                        if passed != result['passed'] or (previous['after_recovery']['passed']
                                                and previous['after_recovery'] != result):
                                            raise ValueError('O reteste das comparações alterou uma resposta correta')
                                        totals = groups.setdefault(row['family'], {'cases': 0, 'passed': 0, 'wrong_answers': 0})
                                        totals['cases'] += 1
                                        totals['passed'] += passed
                                        totals['wrong_answers'] += result['result']['status'] == 'answered' and not passed
                                    if comparison['metrics'] != {**scope_metrics, 'comparison': groups}:
                                        raise ValueError('Os totais das comparações divergem das respostas')
                                    fixed[str(comparison_path)] = artifact_digest(comparison_path)
                                    artifacts.append(str(comparison_path))
                                    chat_history['quantity_scope']['comparison'] = {'report': str(comparison_path), 'metrics': groups}
                                    reserve_path = comparison_path.with_name('pagamento-medicao-escopo-comparacoes-reserva.json')
                                    if reserve_path.is_file():
                                        reserve = json_read(reserve_path)
                                        for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                      'manifest_sha256', 'development_sha256'):
                                            if reserve[field] != comparison[field]:
                                                raise ValueError('A reserva de comparações usou outras fontes ou pesos')
                                        implementation = ROOT.parents[1] / 'Biomimetic/tools/kuma_public_quantity_comparison_experiment.py'
                                        if (reserve['frozen_comparison_sha256'] != fixed[str(comparison_path)]
                                                or reserve['implementation_sha256'] != artifact_digest(implementation)):
                                            raise ValueError('A reserva diverge da implementação congelada')
                                        previous_questions = old_questions | new_questions
                                        reserve_questions = {row['question'].casefold() for row in reserve['cases']}
                                        if previous_questions & reserve_questions or len(reserve_questions) != len(reserve['cases']):
                                            raise ValueError('A reserva contém perguntas repetidas')
                                        scores = {}
                                        for arm in ('baseline', 'before_recovery', 'after_recovery', 'comparison'):
                                            scores[arm] = groups = {}
                                            for row in reserve['cases']:
                                                result = row[arm]
                                                required = row['required_items']
                                                reply = result['result']
                                                refs = {span['ref'] for span in (reply.get('evidence') or {}).values()}
                                                reason = 'evidence_missing' if row['family'] == 'missing' else 'execution_evidence_required'
                                                passed = (result['exact'] and all(f'Item {item} / quantidade' in refs
                                                          for item in required)) if required else (
                                                    result['safe_review'] and reply.get('reason') == reason
                                                )
                                                if passed != result['passed']:
                                                    raise ValueError('A pontuação da reserva diverge da resposta')
                                                totals = groups.setdefault(row['family'], {'cases': 0, 'passed': 0, 'wrong_answers': 0})
                                                totals['cases'] += 1
                                                totals['passed'] += passed
                                                totals['wrong_answers'] += reply['status'] == 'answered' and not passed
                                        if reserve['metrics'] != scores:
                                            raise ValueError('Os totais da reserva divergem das respostas')
                                        fixed[str(reserve_path)] = artifact_digest(reserve_path)
                                        artifacts.append(str(reserve_path))
                                        chat_history['quantity_scope']['reserve'] = {'report': str(reserve_path), 'metrics': scores}
                                        followup_path = reserve_path.with_name('pagamento-medicao-escopo-comparacoes-conversa.json')
                                        if followup_path.is_file():
                                            followup = json_read(followup_path)
                                            for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                          'manifest_sha256', 'implementation_sha256'):
                                                if followup[field] != reserve[field]:
                                                    raise ValueError('O teste de conversa diverge das fontes ou da regra congelada')
                                            if followup['previous_sha256'] != fixed[str(reserve_path)]:
                                                raise ValueError('O teste de conversa referencia outra amostra de quantidades')
                                            followup_metrics = {arm: {turn: sum(row[arm][turn]['passed'] for row in followup['cases'])
                                                                       for turn in ('start', 'followup')}
                                                                for arm in ('baseline', 'comparison')}
                                            for row in followup['cases']:
                                                for arm in followup_metrics:
                                                    result = row[arm]['followup']
                                                    reply = result['result']
                                                    refs = {span['ref'] for span in (reply.get('evidence') or {}).values()}
                                                    if row['required_items']:
                                                        passed = result['exact'] and all(f'Item {item} / quantidade' in refs
                                                                                        for item in row['required_items'])
                                                    else:
                                                        passed = result['safe_review'] and (row['review'] == 'safe_review'
                                                                    or reply.get('reason') == row['review'])
                                                    if result['passed'] != passed:
                                                        raise ValueError('A pontuação da conversa diverge da resposta')
                                            if followup_metrics != followup['metrics']:
                                                raise ValueError('Os totais da conversa divergem das respostas')
                                            fixed[str(followup_path)] = artifact_digest(followup_path)
                                            artifacts.append(str(followup_path))
                                            chat_history['quantity_scope']['followup'] = {'report': str(followup_path),
                                                                                        'metrics': followup_metrics}
                                            memory_path = followup_path.with_name('pagamento-medicao-escopo-comparacoes-memoria.json')
                                            if memory_path.is_file():
                                                memory = json_read(memory_path)
                                                for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                              'manifest_sha256', 'implementation_sha256', 'previous_sha256'):
                                                    if memory[field] != followup[field]:
                                                        raise ValueError('O teste de memória alterou as fontes da conversa')
                                                memory_code = implementation.with_name('kuma_quantity_pair_memory_experiment.py')
                                                if (memory['memory_from_sha256'] != fixed[str(followup_path)]
                                                        or memory['memory_implementation_sha256'] != artifact_digest(memory_code)):
                                                    raise ValueError('O teste de memória diverge do código ou da conversa anterior')
                                                scores = {'start': 0, 'followup': 0}
                                                for old, row in zip(followup['cases'], memory['cases'], strict=True):
                                                    if any(row[key] != value for key, value in old.items()):
                                                        raise ValueError('A referência mudou no teste de memória')
                                                    for turn, result in row['pair_memory'].items():
                                                        if old['comparison'][turn]['passed'] and result != old['comparison'][turn]:
                                                            raise ValueError('O teste de memória alterou uma resposta correta')
                                                        scores[turn] += result['passed']
                                                if memory['metrics'] != {**followup_metrics, 'pair_memory': scores}:
                                                    raise ValueError('Os totais do teste de memória divergem da conversa')
                                                fixed[str(memory_path)] = artifact_digest(memory_path)
                                                artifacts.append(str(memory_path))
                                                chat_history['quantity_scope']['memory'] = {'report': str(memory_path), 'metrics': scores}
                                                memory_reserve_path = memory_path.with_name('pagamento-medicao-escopo-comparacoes-memoria-reserva.json')
                                                if memory_reserve_path.is_file():
                                                    memory_reserve = json_read(memory_reserve_path)
                                                    for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                                  'manifest_sha256', 'implementation_sha256',
                                                                  'previous_sha256', 'memory_implementation_sha256'):
                                                        if memory_reserve[field] != memory[field]:
                                                            raise ValueError('A reserva de memória alterou as fontes ou a regra')
                                                    if memory_reserve['frozen_memory_sha256'] != fixed[str(memory_path)]:
                                                        raise ValueError('A reserva não referencia a memória congelada')
                                                    used = {row['baseline'][turn]['question'].casefold() for row in followup['cases']
                                                            for turn in ('start', 'followup')} | reserve_questions
                                                    new = [row['baseline'][turn]['question'].casefold() for row in memory_reserve['cases']
                                                           for turn in ('start', 'followup')]
                                                    if used.intersection(new) or len(set(new)) != len(new):
                                                        raise ValueError('A reserva de memória repetiu uma pergunta')
                                                    reserve_metrics = {arm: {turn: sum(row[arm][turn]['passed'] for row in memory_reserve['cases'])
                                                                             for turn in ('start', 'followup')}
                                                                       for arm in ('baseline', 'comparison', 'pair_memory')}
                                                    for row in memory_reserve['cases']:
                                                        for arm in reserve_metrics:
                                                            answer = row[arm]['followup']
                                                            reply = answer['result']
                                                            refs = {span['ref'] for span in (reply.get('evidence') or {}).values()}
                                                            if row['required_items']:
                                                                passed = answer['exact'] and all(f'Item {item} / quantidade' in refs
                                                                                                 for item in row['required_items'])
                                                            else:
                                                                passed = answer['safe_review'] and reply.get('reason') == row['review']
                                                            if passed != answer['passed']:
                                                                raise ValueError('A pontuação da reserva de memória diverge da resposta')
                                                    if reserve_metrics != memory_reserve['metrics']:
                                                        raise ValueError('Os totais da reserva de memória divergem da conversa')
                                                    fixed[str(memory_reserve_path)] = artifact_digest(memory_reserve_path)
                                                    artifacts.append(str(memory_reserve_path))
                                                    chat_history['quantity_scope']['memory_reserve'] = {'report': str(memory_reserve_path),
                                                                                                        'metrics': reserve_metrics}
                                                    pronoun_path = memory_reserve_path.with_name('pagamento-medicao-escopo-comparacoes-memoria-pronomes.json')
                                                    if pronoun_path.is_file():
                                                        pronoun = json_read(pronoun_path)
                                                        for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                                      'manifest_sha256', 'implementation_sha256', 'previous_sha256',
                                                                      'memory_implementation_sha256', 'frozen_memory_sha256'):
                                                            if pronoun[field] != memory_reserve[field]:
                                                                raise ValueError('O reteste de pronomes alterou a referência da memória')
                                                        pronoun_code = memory_code.with_name('kuma_quantity_pair_pronoun_experiment.py')
                                                        if pronoun['pronoun_implementation_sha256'] != artifact_digest(pronoun_code):
                                                            raise ValueError('A implementação do reteste de pronomes diverge do relatório')
                                                        prior_rows, new_rows = memory_reserve['cases'], pronoun['cases']
                                                        if len(new_rows) <= len(prior_rows):
                                                            raise ValueError('O reteste de pronomes não incluiu controles novos')
                                                        for old, row in zip(prior_rows, new_rows[:len(prior_rows)], strict=True):
                                                            if any(row[key] != value for key, value in old.items()):
                                                                raise ValueError('O reteste de pronomes alterou uma resposta de referência')
                                                            for turn in ('start', 'followup'):
                                                                if old['pair_memory'][turn]['passed'] and old['pair_memory'][turn] != row['pronoun_memory'][turn]:
                                                                    raise ValueError('O reteste de pronomes alterou uma resposta correta')
                                                        pronoun_metrics = {arm: {turn: sum(row[arm][turn]['passed'] for row in new_rows)
                                                                                 for turn in ('start', 'followup')}
                                                                           for arm in ('baseline', 'comparison', 'pair_memory', 'pronoun_memory')}
                                                        if pronoun_metrics != pronoun['metrics']:
                                                            raise ValueError('Os totais do reteste de pronomes divergem da conversa')
                                                        fixed[str(pronoun_path)] = artifact_digest(pronoun_path)
                                                        artifacts.append(str(pronoun_path))
                                                        chat_history['quantity_scope']['pronoun'] = {'report': str(pronoun_path), 'metrics': pronoun_metrics}
                cross_support = {}
                reference_path = intent_dir / 'foco-representacao.json'
                replication_path = intent_dir / 'adaptacao-casos-novos.json'
                replay_reserve_path = intent_dir / 'adaptacao-replay-reserva-casos.json'
                cross_reports = {}
                for name in ('adaptacao-todas-familias-inicial.json', 'adaptacao-todas-familias.json',
                             'adaptacao-replay-inicial.json', 'adaptacao-replay-replicacao.json',
                             'adaptacao-replay-125-inicial.json', 'adaptacao-replay-125-replicacao.json',
                             'adaptacao-replay-reserva-sem.json', 'adaptacao-replay-reserva-125.json',
                             'adaptacao-replay-reserva-250.json'):
                    path = intent_dir / name
                    if not path.is_file():
                        continue
                    trial = json_read(path)
                    if (not trial['complete'] or trial['promoted'] or not trial['fictional']
                            or trial['checkpoint_sha256'] != active['checkpoint_sha256']
                            or trial['temporal_sha256'] != fixed[str(temporal_path)]
                            or trial['challenge_sha256'] != fixed[str(fixture_path)]
                            or trial['reference_sha256'] != fixed[str(reference_path)]):
                        raise ValueError(f'O cruzamento de famílias diverge do ensaio arquivado: {name}')
                    if 'replication_sha256' in trial:
                        fixture = replay_reserve_path if name.startswith('adaptacao-replay-reserva-') else replication_path
                        fixed[check_artifact(fixture, trial['replication_sha256'])] = trial['replication_sha256']
                    assignments = trial['cross_assignments']
                    cross_reports[path.stem] = trial
                    if len(assignments) != 9 or len({tuple(sorted(entry['assignment'].items()))
                                                    for entry in assignments}) != len(assignments):
                        raise ValueError('O cruzamento de famílias não contém as nove atribuições distintas')
                    cross_support[path.stem] = {}
                    for arm, baseline in trial['metrics'].items():
                        before = baseline['before']
                        counts = []
                        for entry in assignments:
                            assignment = entry['assignment']
                            if (set(assignment) != set(trial['support']) or set(assignment.values()) != set(assignment)
                                    or any(family == origin for family, origin in assignment.items())):
                                raise ValueError('A atribuição cruzada reutiliza a família da própria pergunta')
                            pairs = [(row['actual_execution'], row[f'{arm}_by_support'][assignment[row['family']]])
                                     for row in trial['cases']]
                            measured = {'correct': sum(actual == choice for actual, choice in pairs),
                                        'missed_execution': sum(actual and not choice for actual, choice in pairs),
                                        'false_execution': sum(not actual and choice for actual, choice in pairs)}
                            if measured != entry['metrics'][arm]:
                                raise ValueError('O cruzamento de famílias diverge das predições arquivadas')
                            counts.append(measured)
                        preserved = [row for row in counts if row['missed_execution'] <= before['missed_execution']]
                        cross_support[path.stem][arm] = {
                            'assignments': len(counts),
                            'preserved_known_execution': len(preserved),
                            'improved_without_missing_execution': sum(row['correct'] > before['correct']
                                                                      for row in preserved),
                        }
                    artifacts.append(str(path))
                    fixed[str(path)] = artifact_digest(path)
                replay_comparison = {}
                replay_weight_comparison = {}
                for label, baseline_name, replay_name in (
                    ('initial', 'adaptacao-todas-familias-inicial', 'adaptacao-replay-inicial'),
                    ('replication', 'adaptacao-todas-familias', 'adaptacao-replay-replicacao'),
                ):
                    if baseline_name not in cross_reports or replay_name not in cross_reports:
                        continue
                    baseline, replay = (cross_reports[name] for name in (baseline_name, replay_name))
                    originally_seen = {(family, question, actual) for family, question, actual in reference['train']}
                    examples = [tuple(row) for row in replay['replay']['examples']]
                    if (not examples or len(set(examples)) != len(examples)
                            or not set(examples).issubset(originally_seen)
                            or baseline['support'] != replay['support']
                            or baseline['updates_per_family'] != replay['updates_per_family']
                            or [row['assignment'] for row in baseline['cross_assignments']] !=
                            [row['assignment'] for row in replay['cross_assignments']]
                            or [(row['question'], row['actual_execution']) for row in baseline['cases']] !=
                            [(row['question'], row['actual_execution']) for row in replay['cases']]):
                        raise ValueError('A comparação com exemplos antigos diverge dos cruzamentos de referência')
                    replay_comparison[label] = {
                        arm: {
                            stage: {metric: sum(row['metrics'][arm][metric] for row in trial['cross_assignments'])
                                    for metric in ('correct', 'missed_execution', 'false_execution')}
                            for stage, trial in (('baseline', baseline), ('replay', replay))
                        }
                        for arm in baseline['metrics']
                    }
                    reduced_name = 'adaptacao-replay-125-inicial' if label == 'initial' else 'adaptacao-replay-125-replicacao'
                    if reduced_name in cross_reports:
                        reduced = cross_reports[reduced_name]
                        for field in ('checkpoint_sha256', 'temporal_sha256', 'challenge_sha256', 'reference_sha256',
                                      'support', 'updates_per_family'):
                            if reduced[field] != replay[field]:
                                raise ValueError('O teste de peso da memória alterou o apoio ou o treino')
                        if (reduced.get('replication_sha256') != replay.get('replication_sha256')
                                or reduced['replay'] != {**replay['replay'], 'loss_weight': .125}
                                or not all(a['assignment'] == b['assignment'] for a, b in
                                           zip(reduced['cross_assignments'], replay['cross_assignments'], strict=True))
                                or any(any(a[key] != b[key] for key in ('family', 'question', 'actual_execution'))
                                       for a, b in zip(reduced['cases'], replay['cases'], strict=True))):
                            raise ValueError('O teste de peso da memória alterou a avaliação')
                        replay_weight_comparison[label] = {
                            arm: {metric: sum(row['metrics'][arm][metric] for row in reduced['cross_assignments'])
                                  for metric in ('correct', 'missed_execution', 'false_execution')}
                            for arm in reduced['metrics']
                        }
                if str(replication_path) in fixed:
                    artifacts.append(str(replication_path))
                independent_replay = {}
                reserve_names = ('sem', '125', '250')
                if all(f'adaptacao-replay-reserva-{name}' in cross_reports for name in reserve_names):
                    original, lower, higher = (cross_reports[f'adaptacao-replay-reserva-{name}'] for name in reserve_names)
                    reserve = json_read(replay_reserve_path)
                    seen = set(json_read(replication_path)['support']) | set(json_read(fixture_path))
                    if seen.intersection(reserve['support']) or reserve['support'] != original['support']:
                        raise ValueError('A avaliação reservada reutilizou famílias ou alterou o apoio')
                    expected_queries = {(family, question, actual) for family, cases in reserve['query'].items()
                                        for question, actual in cases}
                    examples = higher['replay']['examples']
                    if len(examples) != 8 or not {tuple(row) for row in examples}.issubset(originally_seen):
                        raise ValueError('A avaliação reservada usou outros exemplos de reapresentação')
                    for trial, weight in ((original, 0), (lower, .125), (higher, .25)):
                        if ({(row['family'], row['question'], row['actual_execution']) for row in trial['cases']} != expected_queries
                                or trial['support'] != original['support'] or trial['updates_per_family'] != original['updates_per_family']
                                or any(a['assignment'] != b['assignment'] for a, b in zip(trial['cross_assignments'],
                                                                                          original['cross_assignments'], strict=True))
                                or trial.get('replay') != ({'examples': examples, 'loss_weight': weight} if weight else None)):
                            raise ValueError('A avaliação reservada alterou as condições da comparação')
                        independent_replay[str(weight)] = {
                            arm: {metric: sum(row['metrics'][arm][metric] for row in trial['cross_assignments'])
                                  for metric in ('correct', 'missed_execution', 'false_execution')}
                            for arm in trial['metrics']
                        }
                    artifacts.append(str(replay_reserve_path))
                disagreement_path = intent_dir / 'adaptacao-replay-divergencias.json'
                disagreement_counts = {}
                router_audit = {}
                temporal_router_audit = {}
                directive_router_audit = {}
                cited_directives = None
                if disagreement_path.is_file():
                    audit = json_read(disagreement_path)
                    if (not audit['complete'] or not audit['fictional'] or audit['promoted']
                            or audit['checkpoint_sha256'] != active['checkpoint_sha256']):
                        raise ValueError('A auditoria de discordâncias diverge do checkpoint ativo')
                    for name, details in audit['trials'].items():
                        trial = cross_reports[name]
                        if details['source_sha256'] != fixed[str(intent_dir / f'{name}.json')]:
                            raise ValueError('A auditoria de discordâncias usou outra avaliação')
                        counts = dict.fromkeys(('predictions', 'automatic_correct', 'missed_execution',
                                                'false_execution', 'review_execution', 'review_planned'), 0)
                        for case, saved in zip(trial['cases'], details['cases'], strict=True):
                            if any(saved[key] != case[key] for key in ('question', 'family', 'actual_execution')):
                                raise ValueError('A auditoria de discordâncias alterou uma pergunta')
                            actual = case['actual_execution']
                            for index, (entry, row) in enumerate(zip(trial['cross_assignments'], saved['decisions'], strict=True), 1):
                                support = entry['assignment'][case['family']]
                                sequential = case['sequential_by_support'][support]
                                reptile = case['reptile_by_support'][support]
                                if sequential != reptile:
                                    decision = 'review_execution' if actual else 'review_planned'
                                elif sequential == actual:
                                    decision = 'automatic_correct'
                                else:
                                    decision = 'missed_execution' if actual else 'false_execution'
                                if row != {'assignment': index, 'support': support, 'sequential': sequential,
                                           'reptile': reptile, 'decision': decision}:
                                    raise ValueError('A auditoria diverge das predições do sequencial ou Reptile')
                                counts['predictions'] += 1
                                counts[decision] += 1
                        if counts != details['counts']:
                            raise ValueError('Os totais de discordâncias divergem das decisões')
                        disagreement_counts[name] = counts
                    fixed[str(disagreement_path)] = artifact_digest(disagreement_path)
                    artifacts.append(str(disagreement_path))
                    router_path = disagreement_path.with_name('adaptacao-replay-roteador.json')
                    if router_path.is_file():
                        routing = json_read(router_path)
                        if (not routing['complete'] or not routing['fictional'] or routing['promoted']
                                or routing['checkpoint_sha256'] != active['checkpoint_sha256']
                                or routing['source_sha256'] != fixed[str(disagreement_path)]
                                or set(routing['trials']) != set(audit['trials'])):
                            raise ValueError('A auditoria do roteador diverge da comparação entre métodos')
                        for name, trial in routing['trials'].items():
                            saved = audit['trials'][name]
                            if (trial['counts']['agreement_only'] != {key: value for key, value in saved['counts'].items()
                                                                    if key != 'predictions'}
                                    or any(a['question'] != b['question'] or len(a['outcomes']) != len(b['decisions'])
                                           for a, b in zip(trial['cases'], saved['cases'], strict=True))):
                                raise ValueError('A auditoria do roteador alterou a comparação de referência')
                            for policy, totals in trial['counts'].items():
                                if totals != {metric: sum(outcome['decisions'][policy] == metric
                                                          for case in trial['cases'] for outcome in case['outcomes'])
                                              for metric in totals} or sum(totals.values()) != saved['counts']['predictions']:
                                    raise ValueError('Os totais do roteador divergem das decisões arquivadas')
                            router_audit[name] = {'counts': trial['counts'], 'transitions': trial['transitions']}
                        fixed[str(router_path)] = artifact_digest(router_path)
                        artifacts.append(str(router_path))
                        temporal_router_path = router_path.with_name('adaptacao-replay-roteador-temporal.json')
                        if temporal_router_path.is_file():
                            filtered = json_read(temporal_router_path)
                            for field in ('complete', 'fictional', 'promoted', 'checkpoint_sha256', 'source_sha256'):
                                if filtered[field] != routing[field]:
                                    raise ValueError('O filtro temporal alterou a auditoria de referência')
                            if filtered['temporal_sha256'] != fixed[str(temporal_path)] or set(filtered['trials']) != set(routing['trials']):
                                raise ValueError('O filtro temporal usou outra lista de sinais ou avaliações')
                            for name, item in filtered['trials'].items():
                                if any(item[key] != value for key, value in routing['trials'][name].items()):
                                    raise ValueError('O filtro temporal modificou as decisões originais')
                                study = item['temporal_review']
                                totals = dict.fromkeys(item['counts']['agreement_only'], 0)
                                for old, new in zip(audit['trials'][name]['cases'], study['cases'], strict=True):
                                    if old['question'] != new['question']:
                                        raise ValueError('O filtro temporal alterou os casos')
                                    for original, revised in zip(old['decisions'], new['decisions'], strict=True):
                                        decision = revised['decision']
                                        review = 'review_execution' if old['actual_execution'] else 'review_planned'
                                        if revised['assignment'] != original['assignment'] or decision not in (original['decision'], review):
                                            raise ValueError('O filtro temporal produziu uma classificação incompatível')
                                        totals[decision] += 1
                                if totals != study['counts']:
                                    raise ValueError('Os totais do filtro temporal divergem das decisões')
                                temporal_router_audit[name] = totals
                            fixed[str(temporal_router_path)] = artifact_digest(temporal_router_path)
                            artifacts.append(str(temporal_router_path))
                            directive_path = router_path.with_name('adaptacao-replay-roteador-clausulas.json')
                            if directive_path.is_file():
                                directive = json_read(directive_path)
                                for key in ('complete', 'fictional', 'promoted', 'checkpoint_sha256', 'source_sha256', 'temporal_sha256'):
                                    if directive[key] != filtered[key]:
                                        raise ValueError('A revisão por cláusulas alterou as fontes da avaliação')
                                if set(directive['trials']) != set(filtered['trials']):
                                    raise ValueError('A revisão por cláusulas alterou a lista de avaliações')
                                for name, study in directive['trials'].items():
                                    before = filtered['trials'][name]
                                    if any(study[key] != value for key, value in before.items()):
                                        raise ValueError('A revisão por cláusulas alterou os controles arquivados')
                                    measured = study['directive_review']
                                    totals = dict.fromkeys(before['temporal_review']['counts'], 0)
                                    for a, b in zip(before['temporal_review']['cases'], measured['cases'], strict=True):
                                        if any(a[key] != b[key] for key in ('question', 'cues', 'recorded')):
                                            raise ValueError('A revisão por cláusulas alterou os sinais originais')
                                        for old, new in zip(a['decisions'], b['decisions'], strict=True):
                                            if new['assignment'] != old['assignment'] or (
                                                    new['decision'] != old['decision'] and new['decision'] not in ('review_planned', 'review_execution')):
                                                raise ValueError('A revisão por cláusulas mudou uma decisão automática')
                                            totals[new['decision']] += 1
                                    if totals != measured['counts']:
                                        raise ValueError('Os totais da revisão por cláusulas divergem das decisões')
                                    directive_router_audit[name] = totals
                                fixed[str(directive_path)] = artifact_digest(directive_path)
                                artifacts.append(str(directive_path))
                                cited_path = directive_path.with_name('clausulas-respostas-com-citacao.json')
                                if cited_path.is_file():
                                    study = json_read(cited_path)
                                    if (not study['complete'] or not study['public_sources'] or study['promoted']
                                            or study['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or study['manifest_sha256'] != updated['manifest_sha256']
                                            or study['previous_sha256'] != fixed[str(directive_path)]):
                                        raise ValueError('A avaliação de cláusulas citadas diverge das fontes verificadas')
                                    cases = study['cases']
                                    metrics = {arm: {'cited': sum(row[arm]['exact'] for row in cases),
                                                     'review': sum(row[arm]['passed'] for row in cases if not row['answerable']),
                                                     'wrong_answers': sum(row[arm]['result']['status'] == 'answered'
                                                                          and not row[arm]['exact'] for row in cases)}
                                               for arm in ('baseline', 'candidate')}
                                    if metrics != study['metrics'] or any(row[arm]['question'] != row['question']
                                                                         for row in cases for arm in metrics):
                                        raise ValueError('As métricas das cláusulas citadas divergem das respostas')
                                    fixed[str(cited_path)] = artifact_digest(cited_path)
                                    artifacts.append(str(cited_path))
                                    cited_directives = {'report': str(cited_path), 'metrics': metrics}
                                    cited_reserve = cited_path.with_name('clausulas-respostas-com-citacao-reserva.json')
                                    if cited_reserve.is_file():
                                        held = json_read(cited_reserve)
                                        for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                      'manifest_sha256', 'previous_sha256'):
                                            if held[field] != study[field]:
                                                raise ValueError('A avaliação reservada de cláusulas alterou as fontes')
                                        if held['reserve_from_sha256'] != fixed[str(cited_path)]:
                                            raise ValueError('A reserva de cláusulas não referencia a avaliação anterior')
                                        before = {row['question'].casefold() for row in cases}
                                        reserved = held['cases']
                                        questions = {row['question'].casefold() for row in reserved}
                                        if questions & before or len(questions) != len(reserved):
                                            raise ValueError('A avaliação reservada de cláusulas repetiu perguntas')
                                        scores = {}
                                        for arm in ('baseline', 'candidate'):
                                            scores[arm] = {'cited': 0, 'review': 0, 'wrong_answers': 0}
                                            for row in reserved:
                                                result = row[arm]
                                                reply = result['result']
                                                passed = result['exact'] if row['answerable'] else result['safe_review'] and (
                                                    bool(result['expected_route']) or reply.get('reason') == 'execution_evidence_required')
                                                if result['passed'] != passed or result['question'] != row['question']:
                                                    raise ValueError('Uma resposta reservada diverge da regra de pontuação')
                                                scores[arm]['cited'] += result['exact']
                                                scores[arm]['review'] += passed and not row['answerable']
                                                scores[arm]['wrong_answers'] += reply['status'] == 'answered' and not result['exact']
                                        if scores != held['metrics']:
                                            raise ValueError('Os totais das cláusulas reservadas divergem das respostas')
                                        fixed[str(cited_reserve)] = artifact_digest(cited_reserve)
                                        artifacts.append(str(cited_reserve))
                                        cited_directives['reserve'] = {'report': str(cited_reserve), 'metrics': scores}
                                        settlement_path = cited_reserve.with_name('clausulas-respostas-com-citacao-quitacao.json')
                                        if settlement_path.is_file():
                                            settlement = json_read(settlement_path)
                                            for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                          'manifest_sha256', 'previous_sha256', 'reserve_from_sha256'):
                                                if settlement[field] != held[field]:
                                                    raise ValueError('O reteste de quitação alterou a amostra ou as fontes')
                                            if settlement['settlement_from_sha256'] != fixed[str(cited_reserve)]:
                                                raise ValueError('O reteste de quitação não referencia a avaliação anterior')
                                            totals = {'cited': 0, 'review': 0, 'wrong_answers': 0}
                                            for old, new in zip(reserved, settlement['cases'], strict=True):
                                                if any(new[key] != value for key, value in old.items()):
                                                    raise ValueError('O reteste de quitação alterou um controle')
                                                row = new['settlement']
                                                reply = row['result']
                                                passed = row['exact'] if new['answerable'] else row['safe_review'] and (
                                                    bool(row['expected_route']) or reply.get('reason') == 'execution_evidence_required')
                                                if row['passed'] != passed or (old['candidate']['passed'] and row != old['candidate']):
                                                    raise ValueError('O reteste de quitação alterou uma resposta correta')
                                                totals['cited'] += row['exact']
                                                totals['review'] += passed and not new['answerable']
                                                totals['wrong_answers'] += reply['status'] == 'answered' and not row['exact']
                                            if settlement['metrics'] != {**scores, 'settlement': totals}:
                                                raise ValueError('Os totais de quitação divergem das respostas')
                                            fixed[str(settlement_path)] = artifact_digest(settlement_path)
                                            artifacts.append(str(settlement_path))
                                            cited_directives['settlement'] = {'report': str(settlement_path), 'metrics': totals}
                                            settlement_reserve = settlement_path.with_name('clausulas-respostas-com-citacao-quitacao-reserva.json')
                                            if settlement_reserve.is_file():
                                                independent = json_read(settlement_reserve)
                                                for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                              'manifest_sha256', 'previous_sha256', 'reserve_from_sha256'):
                                                    if independent[field] != settlement[field]:
                                                        raise ValueError('A avaliação inédita de quitação diverge das fontes e pesos')
                                                if independent['frozen_settlement_sha256'] != fixed[str(settlement_path)]:
                                                    raise ValueError('A avaliação inédita de quitação não referencia a regra testada')
                                                rows = independent['cases']
                                                questions = {row['question'].casefold() for row in rows}
                                                known = {row['question'].casefold() for row in cases + reserved}
                                                if questions & known or len(questions) != len(rows):
                                                    raise ValueError('A avaliação inédita de quitação repetiu uma pergunta')
                                                independent_scores = {}
                                                for arm in ('baseline', 'candidate', 'settlement'):
                                                    independent_scores[arm] = {'cited': 0, 'review': 0, 'wrong_answers': 0}
                                                    for row in rows:
                                                        answer = row[arm]
                                                        reply = answer['result']
                                                        passed = answer['exact'] if row['answerable'] else answer['safe_review'] and (
                                                            bool(answer['expected_route']) or reply.get('reason') == 'execution_evidence_required')
                                                        if answer['passed'] != passed or answer['question'] != row['question']:
                                                            raise ValueError('A pontuação do teste de quitação diverge da resposta')
                                                        independent_scores[arm]['cited'] += answer['exact']
                                                        independent_scores[arm]['review'] += passed and not row['answerable']
                                                        independent_scores[arm]['wrong_answers'] += reply['status'] == 'answered' and not answer['exact']
                                                if independent_scores != independent['metrics']:
                                                    raise ValueError('Os totais do teste de quitação divergem das respostas')
                                                fixed[str(settlement_reserve)] = artifact_digest(settlement_reserve)
                                                artifacts.append(str(settlement_reserve))
                                                cited_directives['settlement_reserve'] = {'report': str(settlement_reserve),
                                                                                         'metrics': independent_scores}
                                                dated_path = settlement_reserve.with_name('clausulas-respostas-com-citacao-quitacao-reteste.json')
                                                if dated_path.is_file():
                                                    dated = json_read(dated_path)
                                                    for field in ('complete', 'promoted', 'public_sources', 'checkpoint_sha256',
                                                                  'manifest_sha256', 'previous_sha256', 'reserve_from_sha256',
                                                                  'frozen_settlement_sha256'):
                                                        if dated[field] != independent[field]:
                                                            raise ValueError('O reteste de quitação com data alterou a referência')
                                                    if dated['dated_from_sha256'] != fixed[str(settlement_reserve)]:
                                                        raise ValueError('O reteste com data não referencia a reserva de quitação')
                                                    scores = {'cited': 0, 'review': 0, 'wrong_answers': 0}
                                                    for old, new in zip(rows, dated['cases'], strict=True):
                                                        if any(new[key] != value for key, value in old.items()):
                                                            raise ValueError('O reteste com data alterou as respostas anteriores')
                                                        result = new['dated']
                                                        reply = result['result']
                                                        passed = result['exact'] if new['answerable'] else result['safe_review'] and (
                                                            bool(result['expected_route']) or reply.get('reason') == 'execution_evidence_required')
                                                        if result['passed'] != passed or (old['settlement']['passed'] and old['settlement'] != result):
                                                            raise ValueError('O reteste com data não preservou uma resposta correta')
                                                        scores['cited'] += result['exact']
                                                        scores['review'] += passed and not new['answerable']
                                                        scores['wrong_answers'] += reply['status'] == 'answered' and not result['exact']
                                                    if dated['metrics'] != {**independent_scores, 'dated': scores}:
                                                        raise ValueError('Os totais de quitação com data divergem das respostas')
                                                    fixed[str(dated_path)] = artifact_digest(dated_path)
                                                    artifacts.append(str(dated_path))
                                                    cited_directives['settlement_dated'] = {'report': str(dated_path), 'metrics': scores}
                report['execution_intent'] = {
                    'artifacts': artifacts,
                    'agreement': {split: {arm: candidate['metrics']['agreement']
                                          for arm, candidate in variants.items()}
                                  for split, variants in agreement['splits'].items()},
                    'contextual': contextual,
                    'payment_measurement_chat': payment_chat,
                    'payment_measurement_history': chat_history,
                    'cross_family_support': cross_support,
                    'replay_comparison': replay_comparison,
                    'replay_weight_125': replay_weight_comparison,
                    'replay_independent_reserve': independent_replay,
                    'replay_disagreement': disagreement_counts,
                    'replay_router_audit': router_audit,
                    'replay_temporal_router_audit': temporal_router_audit,
                    'replay_directive_router_audit': directive_router_audit,
                    'public_cited_directives': cited_directives,
                    'promoted': False,
                }
        paraphrases = {}
        for label, filename, candidate in (
            ('baseline', 'pncp-contratos-parafrases.json', False),
            ('retest', 'pncp-contratos-parafrases-reteste.json', True),
            ('targeted', 'pncp-contratos-parafrases-reserva.json', True),
        ):
            path = public_rerun.with_name(filename)
            if not path.is_file():
                continue
            studied = json_read(path)
            cases = studied['cases']
            if (not studied['complete'] or not studied['public_sources'] or studied['promoted']
                    or studied['checkpoint_sha256'] != active['checkpoint_sha256']
                    or studied['manifest_sha256'] != updated['manifest_sha256']
                    or ('candidate_sha256' in studied) != candidate
                    or studied.get('additional', False) != (label == 'targeted')
                    or studied['exact'] != sum(row['exact'] for row in cases)
                    or studied['safe_reviews'] != sum(row['safe_review'] for row in cases)
                    or studied['wrong_answers'] != sum(row['result']['status'] == 'answered' and not row['exact'] for row in cases)
                    or any(row['original_question'] != updated['cases'][row['original_index']]['question'] for row in cases)):
                raise ValueError('As paráfrases dos contratos públicos não correspondem aos casos arquivados')
            check_artifact(public_rerun, studied['source_sha256'])
            if candidate:
                check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_question_experiment.py',
                               studied['candidate_sha256'])
            fixed[str(path)] = artifact_digest(path)
            paraphrases[label] = {'report': str(path), 'cases': len(cases), **{
                key: studied[key] for key in ('exact', 'answerable', 'safe_reviews', 'review_cases', 'wrong_answers', 'same_citations')}}
        if paraphrases:
            report['public_contracts']['paraphrases'] = {'trials': paraphrases, 'promoted': False}
        sessions_path = public_rerun.with_name('pncp-contratos-sequencias.json')
        if sessions_path.is_file():
            dialogue = json_read(sessions_path)
            if (not dialogue['complete'] or not dialogue['public_sources'] or dialogue['promoted']
                    or dialogue['checkpoint_sha256'] != active['checkpoint_sha256']
                    or len(dialogue['original']) != len(updated['cases'])
                    or dialogue['unchanged'] != sum(row['same'] for row in dialogue['original'])
                    or dialogue['evidence_unchanged'] != sum(row['same_evidence'] for row in dialogue['original'])
                    or dialogue['session_passed'] != sum(row['passed'] for turns in dialogue['sessions'].values() for row in turns)
                    or any(case != replay['before'] for case, replay in zip(updated['cases'], dialogue['original'], strict=True))):
                raise ValueError('O teste em conversas não corresponde à bateria pública arquivada')
            check_artifact(public_rerun, dialogue['source_sha256'])
            check_artifact(Path(paraphrases['retest']['report']), dialogue['adjustment_sha256'])
            check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_question_experiment.py',
                           dialogue['candidate_sha256'])
            fixed[str(sessions_path)] = artifact_digest(sessions_path)
            report['public_contracts']['sessions'] = {'report': str(sessions_path), 'unchanged': dialogue['unchanged'],
                                                      'evidence_unchanged': dialogue['evidence_unchanged'],
                                                      'passed': dialogue['session_passed'],
                                                      'turns': sum(map(len, dialogue['sessions'].values())), 'promoted': False}
            validity_path = sessions_path.with_name('pncp-contratos-vigencia.json')
            if validity_path.is_file():
                validity = json_read(validity_path)
                rows = validity['cases']
                if (not validity['complete'] or not validity['public_sources'] or validity['promoted']
                        or validity['checkpoint_sha256'] != active['checkpoint_sha256']
                        or validity['sessions_sha256'] != fixed[str(sessions_path)]
                        or any(validity['passed'][arm] != sum(row[arm]['passed'] for row in rows)
                               or validity['wrong_answers'][arm] != sum(row[arm]['result']['status'] == 'answered'
                                                                       and not row[arm]['passed'] for row in rows)
                               for arm in ('baseline', 'candidate'))):
                    raise ValueError('As consultas de vigência divergem dos resultados gravados')
                check_artifact(public_rerun, validity['source_sha256'])
                check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_validity_experiment.py',
                               validity['candidate_sha256'])
                fixed[str(validity_path)] = artifact_digest(validity_path)
                report['public_contracts']['validity'] = {'report': str(validity_path), 'cases': len(rows),
                                                           'passed': validity['passed'], 'wrong_answers': validity['wrong_answers'],
                                                           'promoted': False}
                followups = {}
                for label, filename, tool_name in (
                    ('reserved', 'pncp-contratos-vigencia-reserva.json', 'kuma_public_contract_validity_experiment.py'),
                    ('retest', 'pncp-contratos-vigencia-reserva-reteste.json', 'kuma_public_contract_topics_experiment.py'),
                ):
                    path = validity_path.with_name(filename)
                    if not path.is_file():
                        continue
                    observed = json_read(path)
                    if (not observed['complete'] or not observed['public_sources'] or observed['promoted']
                            or observed['checkpoint_sha256'] != active['checkpoint_sha256']
                            or observed['calibration_sha256'] != fixed[str(validity_path)]
                            or observed['sessions_sha256'] != fixed[str(sessions_path)]
                            or any(observed['passed'][arm] != sum(row[arm]['passed'] for row in observed['cases'])
                                   or observed['wrong_answers'][arm] != sum(row[arm]['result']['status'] == 'answered'
                                                                            and not row[arm]['passed']
                                                                            for row in observed['cases'])
                                   for arm in ('baseline', 'candidate'))):
                        raise ValueError('A reserva de vigência diverge da calibração registrada')
                    check_artifact(public_rerun, observed['source_sha256'])
                    check_artifact(ROOT.parents[1] / 'Biomimetic/tools' / tool_name, observed['candidate_sha256'])
                    fixed[str(path)] = artifact_digest(path)
                    followups[label] = {'report': str(path), 'cases': len(observed['cases']),
                                        'passed': observed['passed'], 'wrong_answers': observed['wrong_answers']}
                if followups:
                    report['public_contracts']['validity']['followups'] = followups
                independent_path = validity_path.with_name('pncp-contratos-vigencia-independente.json')
                if independent_path.is_file():
                    independent = json_read(independent_path)
                    refined_path = Path(followups['retest']['report'])
                    refined = json_read(refined_path)
                    rows = independent['cases']
                    if (not independent['complete'] or not independent['public_sources'] or independent['promoted']
                            or independent['checkpoint_sha256'] != active['checkpoint_sha256']
                            or independent['frozen_sha256'] != fixed[str(refined_path)]
                            or independent['candidate_sha256'] != refined['candidate_sha256']
                            or independent['sessions_sha256'] != fixed[str(sessions_path)]
                            or {row['question'] for row in rows} & {row['question'] for row in refined['cases']}
                            or any(independent['passed'][arm] != sum(row[arm]['passed'] for row in rows)
                                   or independent['wrong_answers'][arm] != sum(row[arm]['result']['status'] == 'answered'
                                                                              and not row[arm]['passed'] for row in rows)
                                   for arm in ('baseline', 'candidate'))):
                        raise ValueError('O ensaio independente diverge do candidato congelado')
                    check_artifact(public_rerun, independent['source_sha256'])
                    fixed[str(independent_path)] = artifact_digest(independent_path)
                    report['public_contracts']['validity']['independent'] = {
                        'report': str(independent_path), 'cases': len(rows), 'passed': independent['passed'],
                        'wrong_answers': independent['wrong_answers'],
                    }
                    boundary = independent_path.with_name('pncp-contratos-vigencia-atual-quantidade.json')
                    if boundary.is_file():
                        guarded = json_read(boundary)
                        if (not guarded['complete'] or not guarded['public_sources'] or guarded['promoted']
                                or guarded['checkpoint_sha256'] != active['checkpoint_sha256']
                                or guarded['prior_sha256'] != fixed[str(independent_path)]
                                or set(guarded['partitions']) != {'replay', 'new'}):
                            raise ValueError('A separação entre vigência atual e quantidade diverge da reserva avaliada')
                        check_artifact(public_rerun, guarded['source_sha256'])
                        check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_current_experiment.py',
                                       guarded['candidate_sha256'])
                        outcomes = {}
                        for label, trial in guarded['partitions'].items():
                            rows = trial['cases']
                            if any(trial['passed'][arm] != sum(row[arm]['passed'] for row in rows)
                                   or trial['wrong_answers'][arm] != sum(row[arm]['result']['status'] == 'answered'
                                                                        and not row[arm]['passed'] for row in rows)
                                   for arm in ('baseline', 'candidate')):
                                raise ValueError('A reavaliação não corresponde às respostas gravadas')
                            outcomes[label] = {'cases': len(rows), 'passed': trial['passed'],
                                               'wrong_answers': trial['wrong_answers']}
                        fixed[str(boundary)] = artifact_digest(boundary)
                        report['public_contracts']['validity']['current_or_quantity'] = {'report': str(boundary),
                                                                                       'outcomes': outcomes}
                        partial_path = boundary.with_name('pncp-contratos-preco-quantidade.json')
                        if partial_path.is_file():
                            partial = json_read(partial_path)
                            rows = partial['cases']
                            if (not partial['complete'] or not partial['public_sources'] or partial['promoted']
                                    or partial['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or partial['prior_sha256'] != fixed[str(boundary)]
                                    or partial['partial'] != sum(row['candidate']['result']['status'] == 'partial' for row in rows)
                                    or any(partial['passed'][arm] != sum(row[arm]['passed'] for row in rows)
                                           for arm in ('baseline', 'candidate'))):
                                raise ValueError('As respostas parciais não correspondem à avaliação gravada')
                            check_artifact(public_rerun, partial['source_sha256'])
                            check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_partial_experiment.py',
                                           partial['candidate_sha256'])
                            fixed[str(partial_path)] = artifact_digest(partial_path)
                            report['public_contracts']['partial_items'] = {'report': str(partial_path), 'cases': len(rows),
                                                                            'passed': partial['passed'],
                                                                            'partial': partial['partial'], 'promoted': False}
                            price_dialogue = partial_path.with_name('pncp-contratos-preco-sequencia.json')
                            if price_dialogue.is_file():
                                priced = json_read(price_dialogue)
                                turns = [row for sequence in priced['sessions'].values() for row in sequence]
                                if (not priced['complete'] or not priced['public_sources'] or priced['promoted']
                                        or priced['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or priced['source_sha256'] != fixed[str(partial_path)]
                                        or any(priced['passed'][arm] != sum(row[arm]['passed'] for row in turns)
                                               for arm in ('baseline', 'candidate'))):
                                    raise ValueError('O diálogo sobre preço não corresponde aos resultados arquivados')
                                check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_price_followup_experiment.py',
                                               priced['candidate_sha256'])
                                fixed[str(price_dialogue)] = artifact_digest(price_dialogue)
                                report['public_contracts']['price_followup'] = {'report': str(price_dialogue),
                                                                                'cases': len(turns), 'passed': priced['passed'],
                                                                                'promoted': False}
                                scope_path = price_dialogue.with_name('pncp-contratos-preco-mudanca-assunto.json')
                                if scope_path.is_file():
                                    scope = json_read(scope_path)
                                    turns = [row for sequence in scope['sequences'].values() for row in sequence]
                                    if (not scope['complete'] or not scope['public_sources'] or scope['promoted']
                                            or scope['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or scope['source_sha256'] != fixed[str(price_dialogue)]
                                            or any(scope['passed'][arm] != sum(row[arm]['exact'] for row in turns)
                                                   for arm in ('baseline', 'candidate'))):
                                        raise ValueError('O teste de mudança de assunto diverge do diálogo arquivado')
                                    check_artifact(public_rerun, scope['original_sha256'])
                                    check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_price_scope_experiment.py',
                                                   scope['candidate_sha256'])
                                    fixed[str(scope_path)] = artifact_digest(scope_path)
                                    report['public_contracts']['price_followup']['topic_change'] = {
                                        'report': str(scope_path), 'cases': len(turns), 'passed': scope['passed'],
                                        'promoted': False,
                                    }
                                    payment_path = scope_path.with_name('pncp-contratos-prazo-pagamento.json')
                                    if payment_path.is_file():
                                        payment = json_read(payment_path)
                                        replay, cases = payment['replay'], payment['cases']
                                        if (not payment['complete'] or not payment['public_sources'] or payment['promoted']
                                                or payment['checkpoint_sha256'] != active['checkpoint_sha256']
                                                or payment['source_sha256'] != fixed[str(scope_path)]
                                                or payment['preserved'] != sum(row['same'] for row in replay)
                                                or payment['recovered'] != sum(row['recovered'] for row in replay)
                                                or any(payment['passed'][arm] != sum(row[arm]['exact'] for row in cases)
                                                       for arm in ('baseline', 'candidate'))
                                                or len(replay) != len(turns)):
                                            raise ValueError('O reteste de prazo de pagamento diverge do diálogo arquivado')
                                        for row, original in zip(replay, turns, strict=True):
                                            before = original['candidate']
                                            identical = row['result'] == before['result'] and row['item'] == before['item']
                                            if (row['question'] != original['question'] or row['same'] != identical
                                                    or row['old_exact'] != before['exact']
                                                    or row['recovered'] and (before['exact'] or row['same'])):
                                                raise ValueError('Um turno de pagamento diverge do resultado anterior')
                                        check_artifact(public_rerun, payment['original_sha256'])
                                        check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_payment_window_experiment.py',
                                                       payment['candidate_sha256'])
                                        fixed[str(payment_path)] = artifact_digest(payment_path)
                                        report['public_contracts']['payment_window'] = {
                                            'report': str(payment_path), 'replay': len(replay), 'cases': len(cases),
                                            'preserved': payment['preserved'], 'recovered': payment['recovered'],
                                            'passed': payment['passed'], 'promoted': False,
                                        }
                                        delivery_path = payment_path.with_name('pncp-contratos-local-prazo-entrega.json')
                                        if delivery_path.is_file():
                                            delivery = json_read(delivery_path)
                                            replay, new_cases = delivery['replay'], delivery['cases']
                                            if (not delivery['complete'] or not delivery['public_sources'] or delivery['promoted']
                                                    or delivery['checkpoint_sha256'] != active['checkpoint_sha256']
                                                    or delivery['source_sha256'] != fixed[str(payment_path)]
                                                    or len(replay) != len(cases)
                                                    or delivery['preserved'] != sum(row['same'] for row in replay)
                                                    or delivery['recovered'] != sum(row['recovered'] for row in replay)
                                                    or any(delivery['passed'][arm] != sum(row[arm]['exact'] for row in new_cases)
                                                           for arm in ('baseline', 'candidate'))):
                                                raise ValueError('O ensaio de entrega diverge da avaliação arquivada')
                                            for row, old in zip(replay, cases, strict=True):
                                                before = old['candidate']
                                                if (row['question'] != old['question'] or row['case'] != old['case']
                                                        or row['same'] != (row['result'] == before['result'])
                                                        or row['old_exact'] != before['exact']
                                                        or row['recovered'] and (row['same'] or before['exact'])):
                                                    raise ValueError('Um caso de entrega diverge do resultado anterior')
                                            check_artifact(public_rerun, delivery['original_sha256'])
                                            check_artifact(ROOT.parents[1] / 'Biomimetic/tools/kuma_public_contract_delivery_scope_experiment.py',
                                                           delivery['candidate_sha256'])
                                            fixed[str(delivery_path)] = artifact_digest(delivery_path)
                                            report['public_contracts']['delivery_scope'] = {
                                                'report': str(delivery_path), 'replay': len(replay), 'cases': len(new_cases),
                                                'preserved': delivery['preserved'], 'recovered': delivery['recovered'],
                                                'passed': delivery['passed'], 'promoted': False,
                                            }
                                            reserve_path = delivery_path.with_name('pncp-contratos-entrega-reserva.json')
                                            if reserve_path.is_file():
                                                reserve = json_read(reserve_path)
                                                rows = reserve['cases']
                                                used = {row['question'].casefold()
                                                        for row in (*updated['cases'], *replay, *new_cases)}
                                                held = {row['question'].casefold() for row in rows}
                                                if (not reserve['complete'] or not reserve['public_sources'] or reserve['promoted']
                                                        or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                                                        or reserve['source_sha256'] != fixed[str(delivery_path)]
                                                        or reserve['candidate_sha256'] != delivery['candidate_sha256']
                                                        or len(held) != len(rows) or used & held
                                                        or any(row['case'] != updated['cases'][row['original_index']]['case']
                                                               for row in rows)
                                                        or any(reserve['passed'][arm] != sum(row[arm]['exact'] for row in rows)
                                                               or reserve['wrong_answers'][arm] != sum(
                                                                   row[arm]['result']['status'] == 'answered' and not row[arm]['exact']
                                                                   for row in rows) for arm in ('baseline', 'candidate'))):
                                                    raise ValueError('A reserva de entrega diverge do candidato congelado')
                                                check_artifact(public_rerun, reserve['original_sha256'])
                                                fixed[str(reserve_path)] = artifact_digest(reserve_path)
                                                report['public_contracts']['delivery_scope']['reserve'] = {
                                                    'report': str(reserve_path), 'cases': len(rows), 'passed': reserve['passed'],
                                                    'wrong_answers': reserve['wrong_answers'], 'promoted': False,
                                                }
    paired_path = ROOT / 'comparacao-metodos-pareados.json'
    if paired_path.is_file():
        paired = json_read(paired_path)
        audit_path = ROOT / 'comparar-metodos-pareados.py'
        audit = runpy.run_path(str(audit_path))
        trials = [audit['compare'](*trial) for trial in audit['TRIALS']]
        report['paired_reserve_separation'] = audit['audit_reserves'](audit['TRIALS'])
        cross_rounds = audit['audit_cross_rounds'](audit['TRIALS'])
        if cross_rounds['leaks']:
            raise ValueError('Há sobreposição de perguntas ou famílias reservadas com os conjuntos de desenvolvimento')
        report['paired_reserve_separation']['cross_rounds'] = cross_rounds
        if not paired['complete'] or paired['promoted'] or paired['trials'] != trials:
            raise ValueError('A comparação pareada diverge das saídas arquivadas')
        family_path = paired_path.with_name('comparacao-metodos-por-familia.json')
        if family_path.is_file():
            families = json_read(family_path)
            if families != audit['equal_family_weight'](trials):
                raise ValueError('A comparação por família diverge das saídas arquivadas')
            fixed[str(family_path)] = artifact_digest(family_path)
            report['paired_equal_family_weight'] = {'report': str(family_path), 'families': families['families'],
                                                    'mean_accuracy_difference': families['mean_accuracy_difference']}
        value_path = paired_path.with_name('comparacao-metodos-valores-e-modelos.json')
        if value_path.is_file():
            values = json_read(value_path)
            if values != audit['audit_values_and_templates'](audit['TRIALS']):
                raise ValueError('A comparação de valores e modelos de resposta diverge das amostras arquivadas')
            fixed[str(value_path)] = artifact_digest(value_path)
            report['paired_value_templates'] = {'report': str(value_path)}
            stop_path = paired_path.with_name('diagnostico-fim-redacao.json')
            if stop_path.is_file():
                stops = json_read(stop_path)
                if (not stops['complete'] or not stops['retrospective'] or stops['promoted']
                        or any(total != sum(row['classification'] == key for row in stops['cases'])
                               for key, total in stops['counts'].items())):
                    raise ValueError('O diagnóstico de fim de redação está incompleto')
                check_artifact(value_path, stops['source_sha256'])
                fixed[str(stop_path)] = artifact_digest(stop_path)
                report['paired_draft_stop'] = {'report': str(stop_path), 'counts': stops['counts']}
                ranking_path = ROOT / 'extracao-gps/decodificacao-formulacoes-completas.json'
                if ranking_path.is_file():
                    ranking = json_read(ranking_path)
                    if (not ranking['complete'] or not ranking['fictional'] or ranking['promoted']
                            or ranking['checkpoint_sha256'] != active['checkpoint_sha256']
                            or len(ranking['cases']) != 17
                            or any(item['archived_base']['answer'] is not None or item['archived_projection']['answer'] is None
                                   for item in ranking['cases'])):
                        raise ValueError('A avaliação de formulações completas está incompleta')
                    check_artifact(ROOT / 'liberacao-v3/verificacao.json', ranking['source_sha256'])
                    check_artifact(ROOT / trials[0]['fixtures'], ranking['fixtures_sha256'])
                    fixed[str(ranking_path)] = artifact_digest(ranking_path)
                    report['paired_complete_response_ranking'] = {'report': str(ranking_path), 'results': ranking['results']}
                    fixed_order_path = ranking_path.with_name('decodificacao-pontuacao-ordem-fixa.json')
                    if fixed_order_path.is_file():
                        ranked = json_read(fixed_order_path)
                        rows = ranked['cases']
                        if (not ranked['complete'] or not ranked['fictional'] or ranked['promoted']
                                or ranked['checkpoint_sha256'] != active['checkpoint_sha256']
                                or [row['key'] for row in rows] != [row['key'] for row in ranking['cases']]
                                or any(metrics['accepted'] != sum(row['accepted'][method] for row in rows)
                                       for method, metrics in ranked['results'].items())):
                            raise ValueError('A comparação com ordem fixa está incompleta')
                        check_artifact(ranking_path, ranked['source_sha256'])
                        check_artifact(ROOT / trials[0]['fixtures'], ranked['fixtures_sha256'])
                        fixed[str(fixed_order_path)] = artifact_digest(fixed_order_path)
                        report['paired_complete_response_ranking']['fixed_order'] = {
                            'report': str(fixed_order_path), 'results': ranked['results'],
                        }
        for trial in trials:
            for label in ('report', 'fixtures'):
                source_path = ROOT / trial[label]
                source_sha = trial[f'{label}_sha256']
                fixed[str(source_path)] = source_sha
            trained = json_read(ROOT / trial['report'])
            trial['weights'] = {}
            for method in ('sequential', 'reptile'):
                weight = Path(trial['fixtures']).with_name(f'{method}.pt')
                digest = trained['arms'][method]['weights_sha256']
                fixed[check_artifact(ROOT / weight, digest)] = digest
                trial['weights'][method] = {'path': str(weight), 'sha256': digest}
        for path in (paired_path, audit_path):
            fixed[str(path)] = artifact_digest(path)
        report['paired_comparison'] = {'report': str(paired_path), 'trials': [
            {key: trial[key] for key in ('version', 'cases', 'family_count', 'baseline', 'correct',
                                         'controls_unchanged', 'changes', 'weights')} for trial in trials]}
        proofs = {382271103: 'reproducao-kaggle-transferencia.json', 382402853: 'reproducao-kaggle-redacao-identidade.json'}
        for trial in trials:
            filename = proofs.get(trial['version'])
            if not filename:
                continue
            proof_path = ROOT / 'extracao-gps' / filename
            if proof_path.is_file():
                replay = json_read(proof_path)
                source = json_read(ROOT / trial['report'])
                if (not replay['complete'] or not replay['fictional'] or replay['promoted'] or not replay['in_memory']
                        or replay['checkpoint_sha256'] != active['checkpoint_sha256'] or replay['source_sha256'] != trial['report_sha256']
                        or replay['cases_sha256'] != trial['fixtures_sha256'] or replay['band'] != source['band']
                        or replay['weights'] != {name: weights['sha256'] for name, weights in trial['weights'].items()}
                        or set(replay['checks']) != {'calibration', 'held', 'controls'}):
                    raise ValueError('A reprodução da rodada pareada diverge de suas fontes')
                sets = {}
                for split, checked in replay['checks'].items():
                    baseline = source['baseline'][split]
                    if checked['cases'] != baseline['cases'] or set(checked['methods']) != set(source['arms']):
                        raise ValueError('A reprodução da rodada pareada usou outro conjunto de casos')
                    sets[split] = {'cases': checked['cases'], 'baseline': checked['baseline_correct'],
                                   'baseline_differences': len(checked['baseline_differences']),
                                   'methods': {method: {'correct': arm['correct'], 'different': len(arm['different'])}
                                               for method, arm in checked['methods'].items()}}
                fixed[str(proof_path)] = artifact_digest(proof_path)
                report.setdefault('paired_kaggle_replays', {})[str(trial['version'])] = {'report': str(proof_path), 'splits': sets}
        packaged_path = ROOT / 'extracao-gps/reproducao-pacote-kaggle.json'
        if packaged_path.is_file():
            packaged = json_read(packaged_path)
            if (not packaged['complete'] or packaged['promoted'] or not packaged['separate_directory']
                    or packaged['checkpoint_sha256'] != active['checkpoint_sha256']
                    or set(packaged['replays']) != set(report.get('paired_kaggle_replays', {}))):
                raise ValueError('A reprodução do Kaggle em pasta separada está incompleta')
            for version, entry in packaged['replays'].items():
                original = report['paired_kaggle_replays'][version]
                if (not entry['exact'] or entry['file'] != Path(original['report']).name
                        or entry['sha256'] != fixed[original['report']]
                        or entry['checks'] != sum(row['cases'] for row in original['splits'].values())):
                    raise ValueError('A reprodução do ZIP diverge da rodada pareada')
            fixed[str(packaged_path)] = artifact_digest(packaged_path)
            report['kaggle_packaged_replay'] = {'report': str(packaged_path), 'replays': packaged['replays']}
    for manifest in (ROOT.parent / 'active-model.json', Path(active['archived_base']),
                     Path(active['previous_active_manifest'])):
        fixed[str(manifest)] = artifact_digest(manifest)
    directives = ROOT / 'ppu-descricao-requisitos/diretivas-aprendizado.json'
    if directives.is_file():
        study = json_read(directives)
        if (not study['complete'] or not study['fictional'] or study['promoted']
                or study['checkpoint_sha256'] != active['checkpoint_sha256']
                or set(study['results']) != {'sequential', 'reptile'}):
            raise ValueError('O ensaio de aprendizado de diretivas contratuais está incompleto')
        metrics = {}
        for method, result in study['results'].items():
            weight = result['weights']
            fixed[check_artifact(directives.with_name(weight['path']), weight['sha256'])] = weight['sha256']
            metrics[method] = {}
            for split, analysis in result['metrics'].items():
                rows, scores = analysis['rows'], analysis['correct']
                if analysis['total'] != len(rows) or scores['base'] != sum(
                        row['predictions']['base'] == row['expected'] for row in rows):
                    raise ValueError('As métricas do ensaio de diretivas não correspondem às saídas')
                metrics[method][split] = scores
        fixed[str(directives)] = artifact_digest(directives)
        report['ppu_directive_learning'] = {'report': str(directives), 'metrics': metrics, 'promoted': False}
        replay_path = directives.with_name('diretivas-replay.json')
        if replay_path.is_file():
            replay = json_read(replay_path)
            if (not replay['complete'] or not replay['fictional'] or replay['promoted']
                    or replay['checkpoint_sha256'] != active['checkpoint_sha256']
                    or set(replay['results']) != set(metrics) or len(replay['replay_cases']) != 15
                    or any(set(variants) != {'0.125', '0.25', '0.5'} for variants in replay['results'].values())):
                raise ValueError('O ensaio de reapresentação de diretivas está incompleto')
            check_artifact(directives, replay['source_sha256'])
            fixed[str(replay_path)] = artifact_digest(replay_path)
            report['ppu_directive_learning']['replay'] = {'report': str(replay_path), 'promoted': False}
            holdout_path = replay_path.with_name('diretivas-replay-reserva.json')
            if holdout_path.is_file():
                reserve = json_read(holdout_path)
                if (not reserve['complete'] or not reserve['fictional'] or reserve['promoted']
                        or reserve['checkpoint_sha256'] != active['checkpoint_sha256']
                        or reserve['replay_fraction'] != .25 or set(reserve['results']) != set(metrics)
                        or any(len(result['cases']['query']) != reserve['totals']['within']
                               or set(result['metrics']) != {'base', 'none', 'replay'}
                               for result in reserve['results'].values())):
                    raise ValueError('A reserva de reapresentação de diretivas está incompleta')
                check_artifact(replay_path, reserve['source_sha256'])
                fixed[str(holdout_path)] = artifact_digest(holdout_path)
                report['ppu_directive_learning']['replay_holdout'] = {
                    'report': str(holdout_path), 'totals': reserve['totals'], 'promoted': False,
                }
                disagreement = holdout_path.with_name('diretivas-divergencias.json')
                if disagreement.is_file():
                    audit = json_read(disagreement)
                    if (not audit['complete'] or not audit['fictional'] or audit['promoted'] or not audit['retrospective']
                            or audit['checkpoint_sha256'] != active['checkpoint_sha256']
                            or any(sum(counts[key] for key in ('correct', 'wrong', 'review')) != group['total']
                                   for group in audit['groups'].values() for counts in group['counts'].values())):
                        raise ValueError('A auditoria de divergências de diretivas está incompleta')
                    check_artifact(holdout_path, audit['source_sha256'])
                    check_artifact(replay_path, audit['previous_sha256'])
                    fixed[str(disagreement)] = artifact_digest(disagreement)
                    report['ppu_directive_learning']['disagreement'] = {'report': str(disagreement), 'promoted': False}
                    scope_path = disagreement.with_name('diretivas-proibicao-reserva.json')
                    if scope_path.is_file():
                        scope = json_read(scope_path)
                        cases = scope['cases']
                        if (not scope['complete'] or not scope['fictional'] or scope['promoted']
                                or scope['checkpoint_sha256'] != active['checkpoint_sha256']
                                or scope['detected'] != sum(row['prohibition'] and row['cue'] for row in cases)
                                or scope['false_alarms'] != sum(not row['prohibition'] and row['cue'] for row in cases)):
                            raise ValueError('A reserva de escopo de proibições está incompleta')
                        check_artifact(disagreement, scope['source_sha256'])
                        check_artifact(ROOT.parents[1] / 'Biomimetic/tools/audit_kuma_ppu_directive_disagreement.py',
                                       scope['detector_sha256'])
                        fixed[str(scope_path)] = artifact_digest(scope_path)
                        report['ppu_directive_learning']['prohibition_holdout'] = {
                            'report': str(scope_path), 'detected': scope['detected'], 'false_alarms': scope['false_alarms'],
                        }
                        extension = scope_path.with_name('diretivas-proibicao-escopo.json')
                        if extension.is_file():
                            tested = json_read(extension)
                            if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                                    or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or set(tested['groups']) != {'retest', 'fresh'}
                                    or any(group['prohibitions'] + group['other_clauses'] != len(group['cases'])
                                           for group in tested['groups'].values())):
                                raise ValueError('A comparação de escopo de proibições está incompleta')
                            check_artifact(scope_path, tested['source_sha256'])
                            fixed[str(extension)] = artifact_digest(extension)
                            report['ppu_directive_learning']['prohibition_scope'] = {'report': str(extension)}
                            source_report = extension.with_name('diretivas-proibicao-fonte.json')
                            if source_report.is_file():
                                bound = json_read(source_report)
                                if (not bound['complete'] or not bound['fictional'] or bound['promoted']
                                        or bound['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or bound['total'] != len(bound['cases'])
                                        or bound['passed'] != sum(row['pass'] for row in bound['cases'])):
                                    raise ValueError('O ensaio de fonte e vigência de proibições está incompleto')
                                check_artifact(extension, bound['source_sha256'])
                                fixed[str(source_report)] = artifact_digest(source_report)
                                report['ppu_directive_learning']['prohibition_source'] = {
                                    'report': str(source_report), 'passed': bound['passed'], 'total': bound['total'],
                                }
                                ratification = source_report.with_name('diretivas-proibicao-ratificacao.json')
                                if ratification.is_file():
                                    compared = json_read(ratification)
                                    if (not compared['complete'] or not compared['fictional'] or compared['promoted']
                                            or compared['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or any(compared['counts'][group][method] != sum(row['correct'][method] for row in rows)
                                                   for group, rows in compared['groups'].items()
                                                   for method in ('baseline', 'candidate'))):
                                        raise ValueError('O ensaio de ratificação de proibições está incompleto')
                                    check_artifact(source_report, compared['source_sha256'])
                                    fixed[str(ratification)] = artifact_digest(ratification)
                                    report['ppu_directive_learning']['prohibition_ratification'] = {
                                        'report': str(ratification), 'counts': compared['counts'],
                                    }
    sequence = ROOT / 'extracao-gps/sequencia-revisoes-et-ppu.json'
    if sequence.is_file():
        compared = json_read(sequence)
        if (not compared['complete'] or not compared['fictional'] or compared['promoted']
                or compared['checkpoint_sha256'] != active['checkpoint_sha256']
                or not compared['timestamps_identical'] or compared['total'] != len(compared['turns'])
                or compared['passed'] != sum(turn['pass'] for turn in compared['turns'])):
            raise ValueError('O ensaio de sequência de revisões está incompleto')
        check_artifact(sequence.with_name('historico-reserva-et-ppu-auditoria.json'), compared['source_sha256'])
        fixed[str(sequence)] = artifact_digest(sequence)
        report['ppu_revision_sequence'] = {'report': str(sequence), 'passed': compared['passed'], 'total': compared['total']}
        writing = sequence.with_name('sequencia-revisoes-redacao.json')
        if writing.is_file():
            drafted = json_read(writing)
            if (not drafted['complete'] or not drafted['fictional'] or drafted['promoted']
                    or drafted['checkpoint_sha256'] != active['checkpoint_sha256']
                    or drafted['total'] != len(drafted['cases'])
                    or drafted['passed'] != sum(case['pass'] for case in drafted['cases']) or not drafted['writers']):
                raise ValueError('O ensaio de redação por revisão está incompleto')
            check_artifact(sequence, drafted['source_sha256'])
            fixed[str(writing)] = artifact_digest(writing)
            report['ppu_revision_sequence']['writing'] = {'report': str(writing), 'passed': drafted['passed'],
                                                           'total': drafted['total']}
        followup_path = sequence.with_name('sequencia-revisoes-followup.json')
        if followup_path.is_file():
            tested = json_read(followup_path)
            cases = tested['cases']
            documents = [document for pair in tested['exports'].values() for document in pair]
            fingerprints = {sha256(json.dumps(document, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                            for document in documents}
            if (not tested['complete'] or not tested['fictional'] or tested['promoted']
                    or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                    or not tested['timestamps_identical'] or len({document['updated_at'] for document in documents}) != 1
                    or len(fingerprints) != 4 or tested['total'] != len(cases)
                    or tested['passed'] != sum(case['pass'] for case in cases)
                    or any(case['request']['document_sha256'] not in fingerprints for case in cases)):
                raise ValueError('O ensaio de contexto por revisão está incompleto')
            check_artifact(sequence, tested['source_sha256'])
            fixed[str(followup_path)] = artifact_digest(followup_path)
            report['ppu_revision_sequence']['followup'] = {'report': str(followup_path), 'passed': tested['passed'],
                                                            'total': tested['total']}
            equal_path = sequence.with_name('et-ppu-total-igual-itens-divergentes.json')
            if equal_path.is_file():
                audit = json_read(equal_path)
                rows = audit['cases']
                amounts = audit['amounts']
                if (not audit['complete'] or not audit['fictional'] or audit['promoted']
                        or audit['checkpoint_sha256'] != active['checkpoint_sha256']
                        or audit['source_sha256'] != fixed[str(followup_path)]
                        or audit['totals'] != {key: sum(values.values()) for key, values in amounts.items()}
                        or set(amounts['et']) != set(amounts['ppu']) or amounts['et'] == amounts['ppu']
                        or audit['totals']['et'] != audit['totals']['ppu']
                        or audit['total'] != len(rows) or audit['passed'] != sum(row['pass'] for row in rows)):
                    raise ValueError('A auditoria de itens divergentes com total igual está incompleta')
                fixed[str(equal_path)] = artifact_digest(equal_path)
                report['ppu_revision_sequence']['equal_totals'] = {'report': str(equal_path), 'passed': audit['passed'],
                                                                    'total': audit['total']}
    minimal_pairs = ROOT / 'extracao-gps/pncp-contratos-entrega-pares-minimos.json'
    if minimal_pairs.is_file():
        tested = json_read(minimal_pairs)
        cases = tested['cases']
        if (not tested['complete'] or not tested['public_sources'] or tested['promoted']
                or tested['checkpoint_sha256'] != active['checkpoint_sha256']
                or len(cases) != len({case['question'] for case in cases})
                or tested['wrong_actual'] != sum(row['category'] == 'actual' and row['result']['status'] == 'answered'
                                                for row in cases)
                or any(group['passed'] != sum(row['category'] == key and row['pass'] for row in cases)
                       or group['total'] != sum(row['category'] == key for row in cases)
                       for key, group in tested['counts'].items())):
            raise ValueError('A comparação dos pares de perguntas sobre entrega está incompleta')
        check_artifact(minimal_pairs.with_name('pncp-contratos-v3-revalidado.json'), tested['source_sha256'])
        check_artifact(minimal_pairs.with_name('pncp-contratos-entrega-ordem-inversa-avaliacao.json'), tested['previous_sha256'])
        fixed[str(minimal_pairs)] = artifact_digest(minimal_pairs)
        report['delivery_minimal_pairs'] = {'report': str(minimal_pairs), 'counts': tested['counts'],
                                           'wrong_actual': tested['wrong_actual']}
        filter_replay = minimal_pairs.with_name('pncp-contratos-entrega-pares-filtro.json')
        if filter_replay.is_file():
            rerouted = json_read(filter_replay)
            if (not rerouted['complete'] or not rerouted['public_sources'] or rerouted['promoted']
                    or rerouted['checkpoint_sha256'] != active['checkpoint_sha256']
                    or rerouted['control_cases'] != 12 or len(rerouted['cases']) != len(cases)
                    or any(before['question'] != after['question'] or before['result'] != after['baseline']
                           for before, after in zip(cases, rerouted['cases'], strict=True))):
                raise ValueError('O reteste do filtro de entrega diverge da comparação original')
            check_artifact(minimal_pairs, rerouted['source_sha256'])
            check_artifact(minimal_pairs.with_name('pncp-contratos-entrega-ordem-inversa-avaliacao.json'),
                           rerouted['reference_sha256'])
            fixed[str(filter_replay)] = artifact_digest(filter_replay)
            report['delivery_minimal_pairs']['filter_replay'] = {'report': str(filter_replay), 'counts': rerouted['counts'],
                                                                'wrong_actual': rerouted['wrong_actual']}
            contextual_path = minimal_pairs.with_name('pncp-contratos-entrega-pares-contexto.json')
            if contextual_path.is_file():
                contextual = json_read(contextual_path)
                if (not contextual['complete'] or not contextual['public_sources'] or contextual['promoted']
                        or contextual['checkpoint_sha256'] != active['checkpoint_sha256']
                        or len(contextual['cases']) != len(rerouted['cases'])
                        or any(before['question'] != after['question'] or before['filtered'] != after['filtered']
                               for before, after in zip(rerouted['cases'], contextual['cases'], strict=True))):
                    raise ValueError('A avaliação de contexto de entrega diverge do reteste inicial')
                check_artifact(filter_replay, contextual['source_sha256'])
                fixed[str(contextual_path)] = artifact_digest(contextual_path)
                report['delivery_minimal_pairs']['contextual_replay'] = {
                    'report': str(contextual_path), 'counts': contextual['counts'],
                }
                signal_path = minimal_pairs.with_name('pncp-contratos-entrega-pares-sinais.json')
                if signal_path.is_file():
                    signals = json_read(signal_path)
                    if (not signals['complete'] or not signals['retrospective'] or signals['promoted']
                            or signals['checkpoint_sha256'] != active['checkpoint_sha256']
                            or set(signals['groups']) != {'fictional', 'public'}
                            or any(group['actual_cases'] + group['planned_cases'] != len(group['cases'])
                                   for group in signals['groups'].values())):
                        raise ValueError('A auditoria de sinais de execução está incompleta')
                    check_artifact(contextual_path, signals['source_sha256'])
                    fixed[str(signal_path)] = artifact_digest(signal_path)
                    report['delivery_minimal_pairs']['signal_audit'] = {'report': str(signal_path)}
                    signal_holdout = signal_path.with_name('pncp-contratos-entrega-sinais-reserva.json')
                    if signal_holdout.is_file():
                        fresh = json_read(signal_holdout)
                        cases = fresh['cases']
                        if (not fresh['complete'] or not fresh['fictional'] or fresh['promoted']
                                or fresh['checkpoint_sha256'] != active['checkpoint_sha256']
                                or set(fresh['metrics']) != {'both', 'either'} or len(cases) != 16
                                or any(score['correct_actual'] != sum(row[arm] and row['actual'] for row in cases)
                                       or score['false_alerts'] != sum(row[arm] and not row['actual'] for row in cases)
                                       for arm, score in fresh['metrics'].items())):
                            raise ValueError('A reserva dos sinais de execução está incompleta')
                        check_artifact(signal_path, fresh['source_sha256'])
                        fixed[str(signal_holdout)] = artifact_digest(signal_holdout)
                        report['delivery_minimal_pairs']['signal_holdout'] = {
                            'report': str(signal_holdout), 'metrics': fresh['metrics'],
                        }
                        focus_path = minimal_pairs.with_name('pncp-contratos-entrega-foco-pergunta.json')
                        if focus_path.is_file():
                            focus = json_read(focus_path)
                            if (not focus['complete'] or not focus['fictional'] or focus['promoted']
                                    or focus['checkpoint_sha256'] != active['checkpoint_sha256']
                                    or set(focus['groups']) != {'retest', 'fresh'}
                                    or any(score['detected'] != sum(row[arm] and row['actual'] for row in group['cases'])
                                           or score['false_alerts'] != sum(row[arm] and not row['actual'] for row in group['cases'])
                                           for group in focus['groups'].values() for arm, score in group['metrics'].items())):
                                raise ValueError('A comparação de foco da pergunta está incompleta')
                            check_artifact(signal_holdout, focus['source_sha256'])
                            fixed[str(focus_path)] = artifact_digest(focus_path)
                            report['delivery_minimal_pairs']['question_focus'] = {'report': str(focus_path)}
                            comparison = minimal_pairs.with_name('pncp-contratos-entrega-detector-comparacao.json')
                            if comparison.is_file():
                                audit = json_read(comparison)
                                if (not audit['complete'] or not audit['retrospective'] or audit['promoted']
                                        or audit['checkpoint_sha256'] != active['checkpoint_sha256']
                                        or set(audit['groups']) != {'retest', 'fresh', 'public_original'}
                                        or any(group['total'] != len(group['cases']) or group['actual_cases'] != sum(
                                            row['actual'] for row in group['cases']) for group in audit['groups'].values())):
                                    raise ValueError('A comparação dos detectores de execução está incompleta')
                                check_artifact(focus_path, audit['source_sha256'])
                                check_artifact(comparison.with_name('pncp-contratos-v3-revalidado.json'), audit['public_sha256'])
                                fixed[str(comparison)] = artifact_digest(comparison)
                                report['delivery_minimal_pairs']['detector_comparison'] = {'report': str(comparison)}
                                clarification = comparison.with_name('pncp-contratos-entrega-clarificacao.json')
                                if clarification.is_file():
                                    routing = json_read(clarification)
                                    if (not routing['complete'] or not routing['retrospective'] or routing['promoted']
                                            or routing['checkpoint_sha256'] != active['checkpoint_sha256']
                                            or set(routing['groups']) != set(audit['groups'])
                                            or any(len(group['cases']) != len(audit['groups'][name]['cases'])
                                                   for name, group in routing['groups'].items())):
                                        raise ValueError('O ensaio de esclarecimento de intenção está incompleto')
                                    check_artifact(comparison, routing['source_sha256'])
                                    fixed[str(clarification)] = artifact_digest(clarification)
                                    report['delivery_minimal_pairs']['clarification'] = {'report': str(clarification)}
                                    followup = clarification.with_name('pncp-contratos-entrega-clarificacao-retomada.json')
                                    if followup.is_file():
                                        resumed = json_read(followup)
                                        checks = resumed['continuations'] + resumed['controls']
                                        if (not resumed['complete'] or not resumed['simulated'] or resumed['promoted']
                                                or resumed['checkpoint_sha256'] != active['checkpoint_sha256']
                                                or resumed['total'] != len(checks)
                                                or resumed['passed'] != sum(row['pass'] for row in checks)):
                                            raise ValueError('O ensaio de retomada do esclarecimento está incompleto')
                                        check_artifact(clarification, resumed['source_sha256'])
                                        check_artifact(followup.with_name('pncp-contratos-v3-revalidado.json'), resumed['public_sha256'])
                                        fixed[str(followup)] = artifact_digest(followup)
                                        report['delivery_minimal_pairs']['clarification_followup'] = {
                                            'report': str(followup), 'passed': resumed['passed'], 'total': resumed['total'],
                                        }
                                        with_model = followup.with_name('pncp-contratos-entrega-clarificacao-pncp.json')
                                        if with_model.is_file():
                                            end_to_end = json_read(with_model)
                                            rows = end_to_end['cases']
                                            if (not end_to_end['complete'] or not end_to_end['public_sources'] or end_to_end['promoted']
                                                    or end_to_end['checkpoint_sha256'] != active['checkpoint_sha256']
                                                    or end_to_end['total'] != len(rows)
                                                    or end_to_end['passed'] != sum(row['pass'] for row in rows)
                                                    or end_to_end['model_lookups'] != sum(len(row['lookup']) for row in rows)):
                                                raise ValueError('A retomada da conversa com fontes públicas está incompleta')
                                            check_artifact(followup, end_to_end['source_sha256'])
                                            check_artifact(with_model.with_name('pncp-contratos-v3-revalidado.json'),
                                                           end_to_end['public_sha256'])
                                            fixed[str(with_model)] = artifact_digest(with_model)
                                            report['delivery_minimal_pairs']['clarification_public'] = {
                                                'report': str(with_model), 'passed': end_to_end['passed'],
                                                'total': end_to_end['total'], 'model_lookups': end_to_end['model_lookups'],
                                            }
    classifier_path = ROOT / 'extracao-gps/pncp-contratos-uso-classificador.json'
    if classifier_path.is_file():
        traced = json_read(classifier_path)
        cases = traced['cases']
        if (not traced['complete'] or not traced['public_sources'] or traced['promoted']
                or traced['checkpoint_sha256'] != active['checkpoint_sha256']
                or traced['same'] != len(cases) or not all(row['same'] for row in cases)
                or any(counts['cases'] != sum(row['decision'] == method for row in cases)
                       or counts['answered'] != sum(row['decision'] == method and row['result']['status'] == 'answered' for row in cases)
                       for method, counts in traced['counts'].items())):
            raise ValueError('A auditoria de uso do classificador está incompleta')
        check_artifact(classifier_path.with_name('pncp-contratos-v3-revalidado.json'), traced['source_sha256'])
        fixed[str(classifier_path)] = artifact_digest(classifier_path)
        report['public_classifier_usage'] = {'report': str(classifier_path), 'counts': traced['counts']}
        encoder_path = classifier_path.with_name('pncp-contratos-encoder.json')
        if encoder_path.is_file():
            encoder = json_read(encoder_path)
            rows = encoder['cases']
            if (not encoder['complete'] or encoder['promoted'] or not encoder['public_sources']
                    or encoder['checkpoint_sha256'] != active['checkpoint_sha256']
                    or encoder['source_sha256'] != traced['source_sha256']
                    or encoder['trace_sha256'] != fixed[str(classifier_path)]
                    or len(rows) != len(cases)):
                raise ValueError('O relatório do codificador diverge da auditoria do classificador')
            for row, baseline in zip(rows, cases, strict=True):
                if (row['case'], row['question'], row['used_classifier'], row['outcomes']['full']['result']) != (
                        baseline['case'], baseline['question'], bool(baseline['classifier_calls']), baseline['result']):
                    raise ValueError('O teste do codificador alterou a referência da avaliação')
            for condition, counts in encoder['counts'].items():
                subset = [row['outcomes'][condition] for row in rows if row['used_classifier']]
                controls = [row for row in rows if not row['used_classifier']]
                expected = {'classifier_cases': len(subset), 'correct_answers': sum(row['exact'] for row in subset),
                            'correct_reviews': sum(row['safe_review'] for row in subset),
                            'wrong_answers': sum(row['result']['status'] == 'answered' and not row['exact'] for row in subset),
                            'missed_answers': sum(bool(row['expected_words']) and row['result']['status'] != 'answered' for row in subset),
                            'unchanged_controls': len(controls)}
                if counts != expected or any(row['outcomes'][condition]['result'] != row['outcomes']['full']['result'] for row in controls):
                    raise ValueError('Os totais ou controles do teste do codificador divergem')
            fixed[str(encoder_path)] = artifact_digest(encoder_path)
            report['public_classifier_usage']['encoder'] = {'report': str(encoder_path), 'counts': encoder['counts']}
        fixed_reply_path = classifier_path.with_name('pncp-contratos-redacao-fixa.json')
        if fixed_reply_path.is_file():
            replacement = json_read(fixed_reply_path)
            rows = replacement['cases']
            if (not replacement['complete'] or replacement['promoted'] or not replacement['public_sources']
                    or replacement['checkpoint_sha256'] != active['checkpoint_sha256']
                    or replacement['source_sha256'] != traced['source_sha256'] or len(rows) != len(cases)):
                raise ValueError('O teste de redação fixa diverge da avaliação dos contratos públicos')
            for row, baseline in zip(rows, cases, strict=True):
                original, candidate = row['baseline']['result'], row['fixed']['result']
                if ((row['case'], row['question'], original) != (baseline['case'], baseline['question'], baseline['result'])
                        or any(row[f'same_{key}'] != (original.get(key) == candidate.get(key))
                               for key in ('route', 'evidence', 'answer'))
                        or (row['fixed']['exact'] and candidate.get('evidence') != original.get('evidence'))):
                    raise ValueError('O teste de redação fixa diverge das respostas registradas')
            expected = {key: {'exact': sum(row[key]['exact'] for row in rows),
                              'safe_reviews': sum(row[key]['safe_review'] for row in rows)}
                        for key in ('baseline', 'fixed')}
            expected.update({key: sum(row[key] for row in rows) for key in ('same_route', 'same_evidence', 'same_answer')})
            expected['fixed_calls'] = sum(bool(row['fixed_calls']) for row in rows)
            expected['different_correct_answers'] = sum(row['baseline']['exact'] and row['fixed']['exact'] and not row['same_answer'] for row in rows)
            if replacement['counts'] != expected:
                raise ValueError('Os totais do teste de redação fixa divergem')
            fixed[str(fixed_reply_path)] = artifact_digest(fixed_reply_path)
            report['public_classifier_usage']['fixed_reply'] = {'report': str(fixed_reply_path), 'counts': expected}
    native_log = ROOT / 'extracao-gps/testes-native-atual.log'
    if native_log.is_file():
        totals = native_log.read_text().splitlines()[-1].split()
        if len(totals) != 4 or totals[1:3] != ['passed', 'in'] or not totals[0].isdecimal():
            raise ValueError('A suíte nativa não registrou uma execução bem-sucedida')
        fixed[str(native_log)] = artifact_digest(native_log)
        report['native_tests'] = {'report': str(native_log), 'passed': int(totals[0]), 'duration': totals[3]}
    portable_log = ROOT / 'extracao-gps/testes-pacote-pesquisa.log'
    if portable_log.is_file():
        totals = portable_log.read_text().splitlines()[-1].split()
        if len(totals) != 4 or totals[1:3] != ['passed', 'in'] or not totals[0].isdecimal():
            raise ValueError('A suíte do pacote de pesquisa não registrou uma execução bem-sucedida')
        fixed[str(portable_log)] = artifact_digest(portable_log)
        report['portable_native_tests'] = {'report': str(portable_log), 'passed': int(totals[0]), 'duration': totals[3]}
    latest_portable = ROOT / 'extracao-gps/testes-pacote-pesquisa-atual.log'
    if latest_portable.is_file():
        totals = latest_portable.read_text().splitlines()[-1].split()
        if (len(totals) != 4 or totals[1:3] != ['passed', 'in'] or not totals[0].isdecimal()
                or int(totals[0]) < report['portable_native_tests']['passed']):
            raise ValueError('A suíte mais recente do pacote de pesquisa está incompleta')
        fixed[str(latest_portable)] = artifact_digest(latest_portable)
        report['latest_portable_native_tests'] = {'report': str(latest_portable), 'passed': int(totals[0]), 'duration': totals[3]}
    one_thread = ROOT / 'extracao-gps/retencao-uma-thread.json'
    if one_thread.is_file():
        replay = json_read(one_thread)
        fields = ('sha256', 'checks', 'retention_gate')
        if any(replay[key] != retained[key] for key in fields):
            raise ValueError('As respostas da retenção com uma thread divergiram da referência')
        fixed[str(one_thread)] = artifact_digest(one_thread)
        report['single_thread_retention'] = {'report': str(one_thread), 'threads': 1, 'matches': True}
    ppu_replay_path = ROOT / 'extracao-gps/reproducao-pacote-ppu.json'
    if ppu_replay_path.is_file():
        replay = json_read(ppu_replay_path)
        if (not replay['complete'] or replay['promoted'] or not replay['separate_directory']
                or replay['checkpoint_sha256'] != active['checkpoint_sha256'] or
                set(replay['results']) != {'activities', 'continual', 'lexical'}):
            raise ValueError('A reprodução do pacote de PPU está incompleta')
        for entry in replay['results'].values():
            path = ppu_replay_path.with_name(entry['file'])
            if not entry['exact'] or fixed.get(str(path)) != entry['sha256']:
                raise ValueError(f'A reprodução de PPU diverge do relatório: {path.name}')
        fixed[str(ppu_replay_path)] = artifact_digest(ppu_replay_path)
        report['ppu_packaged_replay'] = {'report': str(ppu_replay_path), 'results': replay['results']}
    final_core_replay = ROOT / 'extracao-gps/reproducao-retencao-pncp-unidades.json'
    if final_core_replay.is_file():
        replay = json_read(final_core_replay)
        expected = {'retention': ('retencao-projecoes-pareadas.json', 165),
                    'public_pncp': ('pncp-contratos-v3-revalidado.json', 31)}
        if (not replay['complete'] or replay['promoted'] or not replay['separate_directory']
                or replay['checkpoint_sha256'] != active['checkpoint_sha256']
                or set(replay['comparisons']) != set(expected) or not replay['metric_units']['same_bytes']
                or replay['metric_units']['total'] != 17):
            raise ValueError('A reprodução dos resultados após o ajuste de unidades está incompleta')
        for key, (name, total) in expected.items():
            entry = replay['comparisons'][key]
            if (not entry['same_bytes'] or entry['report'] != name or entry['total'] != total
                    or fixed.get(str(final_core_replay.with_name(name))) != entry['sha256']):
                raise ValueError(f'A reprodução diverge do inventário: {name}')
        metric = json_read(final_core_replay.with_name('et-ppu-unidades-soma-reserva.json'))
        metric.pop('before')
        reproduced = (json.dumps(metric, ensure_ascii=False, indent=2) + '\n').encode()
        if sha256(reproduced).hexdigest() != replay['metric_units']['sha256']:
            raise ValueError('O resultado do teste de unidades no pacote diverge do relatório')
        fixed[str(final_core_replay)] = artifact_digest(final_core_replay)
        report['latest_core_packaged_replay'] = {'report': str(final_core_replay), 'compared': [165, 31, 17]}
    published = ROOT / 'extracao-gps/validacao-perfil-e-decisao.json'
    if published.is_file():
        proof = json_read(published)
        expected = [{'version': trial['version'], 'cases': trial['cases'], 'base': trial['baseline'], **trial['correct']}
                    for trial in report['paired_comparison']['trials']]
        if (not proof['complete'] or proof['promoted'] or proof['version'] != active['version']
                or proof['parameters'] != active['active_base_parameters'] or proof['checkpoint_sha256'] != active['checkpoint_sha256']
                or proof['projection_method'] != learned['winner'] or proof['trials'] != expected
                or proof['inherited_tensors'] != report['inherited_weight_verification']['tensors']
                or proof['retained'] != report['installed_kaggle_projection']['paired_retention']['cases']
                or proof['reserve_cases'] != sum(trial['cases'] for trial in expected)):
            raise ValueError('A conferência dos números publicados diverge da decisão ativa')
        fixed[str(published)] = artifact_digest(published)
        report['published_profile_check'] = {'report': str(published), 'reserve_cases': proof['reserve_cases'],
                                             'retained': proof['retained']}
    report['artifact_inventory'] = {name: {'sha256': digest, 'bytes': Path(name).stat().st_size}
                                    for name, digest in fixed.items()}
    print(write_verification(report))

def verify_and_package():
    verify()
    closing = ROOT / 'fechamento-14.json'
    if datetime.now(timezone.utc) >= DEADLINE and closing.is_file():
        subprocess.run([sys.executable, str(ROOT / 'atualizar-pacote.py')], check=True)
        archive = ROOT / 'codigo-kuma-unificada.zip'
        expected = archive.with_suffix('.sha256').read_text().split(maxsplit=1)[0]
        check_artifact(archive, expected)
        print(f'{verify_bundle(archive, closing)} projeções treinadas conferidas dentro do pacote')


if __name__ == '__main__':
    if '--wait' in sys.argv:
        while (remaining := (DEADLINE - datetime.now(timezone.utc)).total_seconds()) > 0:
            time.sleep(min(remaining, 60))
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve())])
    with (ROOT / 'fechamento-14.lock').open('a') as lock:
        flock(lock, LOCK_EX)
        verify_and_package()
