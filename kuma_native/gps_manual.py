"""Answer explicitly scoped procedural questions from curated local notes."""
from dataclasses import asdict
from hashlib import sha256
import re

from .contract_clauses import asks_execution_status
from .contract_intent import gps_question_focus, requested_quantity_sources
from .research_sources import obsidian_passages, ranked_passages


_DOCUMENT_QUESTION = re.compile(
    r'\b(?:it(?:em|ens)\s+(?:(?:n[.°º]|n[úu]mero|#)\.?\s*)?\d+|contrato\s+\d+|'
    r'nes(?:te|se)\s+contrato|documento\s+selecionado|'
    r'(?:ET|PPU|especificação técnica|planilha de preços(?: unitários)?)\s+(?:selecionada|desta contratação))\b',
    re.I,
)
_EXECUTION_QUESTION = re.compile(
    r'\b(?:assinou|assinaram|pagou|pagaram|mediu|mediram|atestou|atestaram|recebeu|receberam|'
    r'foi\s+(?:assinad[oa]|pag[oa]|medid[oa]|recebid[oa]|atestad[oa]))\b', re.I,
)
_NAMED_QUANTITY = re.compile(
    r'^\s*(?:qual(?:\s+é)?\s+(?:[ao]\s+)?(?:quantidade|quantitativo)|quant[oa]s?\b)', re.I,
)


class GpsManual:
    def __init__(self, directory):
        self.passages = tuple(obsidian_passages(directory))

    def answer(self, question):
        if not isinstance(question,str) or not question.strip() or len(question.encode())>512:
            return {'status':'review','reason':'invalid_procedure_question','answer':'Envie uma dúvida breve sobre o procedimento.'}
        focus = gps_question_focus(question)
        if focus.casefold().startswith(('se ', 'caso ', 'quando ')) and ',' in focus:
            focus = focus.split(',', 1)[1].lstrip()
        if (asks_execution_status(question) or _EXECUTION_QUESTION.search(focus) or _DOCUMENT_QUESTION.search(question)
                or (_NAMED_QUANTITY.search(focus) and requested_quantity_sources(focus))):
            return {'status':'review','reason':'gps_document_required',
                    'answer':'Selecione o documento e a revisão da contratação para conferir esse dado.'}
        matches=ranked_passages(question,self.passages)
        first=matches[0][0] if matches else 0
        second=matches[1][0] if len(matches)>1 else 0
        if first<4 or first-second<2:
            return {'status':'review','reason':'procedure_evidence_uncertain',
                    'answer':'Qual etapa do GPS você quer consultar? Preciso de mais contexto para localizar a orientação.',
                    'candidates':[asdict(passage) for _,passage in matches[:3]]}
        passage=matches[0][1]
        return {'status':'answered','answer':passage.text,
                'evidence':{**asdict(passage),'passage_sha256':sha256(passage.text.encode()).hexdigest()}}
