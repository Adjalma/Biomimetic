"""Build evidence-backed review packets from the same pinned draft pair."""
from .gps_contract import gps_document_sha256
from .gps_focused_audit import focused_gps_audit


def review_packets(et, ppu, *, et_version, ppu_version):
    audit = focused_gps_audit(et, ppu, et_version=et_version, ppu_version=ppu_version)
    sections = {row['number']: row['content'] for row in et['content']['sections'] if row['content']}
    evidence = []
    for number in ('6', '11', '12'):
        lines = sections.get(number, '').splitlines()
        if lines:
            evidence.append({'source': 'ET', 'ref': number, 'quote': lines[0]})
    by_ref = {entry['ref']: entry for entry in evidence}
    linked = audit['matched_quantities'] == audit['items'] == audit['measurement_links'] and not audit['findings']
    reports = [
        ('p1_estrutura', '13 seções preenchidas' if audit['sections'] == 13 else 'estrutura incompleta', '6',
         ['clareza e conteúdo mínimo aplicável de cada seção']),
        ('p2_quantitativos', f"{audit['matched_quantities']}/{audit['items']} quantidades e "
          f"{audit['measurement_links']} vínculos de medição", '6', ['plausibilidade de quantidades contínuas']),
        ('p3_checklist', 'Critério de aceite localizado' if '11' in by_ref else 'Critério de aceite pendente', '11',
         ['SMS, indicadores, interfaces, documentos aplicáveis e garantias']),
        ('p4_riscos_mo', 'Cláusula da contratada localizada' if '12' in by_ref else 'Cláusula da contratada pendente', '12',
         ['aplicabilidade e checagem dos riscos trabalhistas requeridos pelo GPS']),
        ('p5_especialista', 'Vínculos ET/PPU conferidos' if linked else 'Vínculos ET/PPU requerem revisão', '11',
         ['coerência técnica transversal, riscos de execução e veredito de liberação']),
    ]
    return [{'id': key, 'result': result, 'status': 'partial', 'pending': pending,
             'evidence': by_ref.get(ref), 'findings': audit['findings'] if key in ('p2_quantitativos', 'p5_especialista') else []}
            for key, result, ref, pending in reports]


def draft_review_packets(draft):
    et, ppu = draft['et'], draft['ppu']
    if not et or not ppu:
        return None
    working_et = {**et, 'status': 'approved', 'content': {**et['content'], 'sections': [
        {'number': row['number'], 'content': row['content']} for row in et['content']['sections'] if row['content']]}}
    ppu_doc = ppu['document']

    def version(doc):
        return {'expected_id': doc['id'], 'expected_updated_at': doc['updated_at'],
                'expected_document_sha256': gps_document_sha256(doc), 'source': doc['document_type']}

    return review_packets(working_et, ppu_doc, et_version=version(working_et), ppu_version=version(ppu_doc))
