"""Evaluate an operator-reviewed audit policy bound to an exact procedures snapshot."""
from hashlib import sha256
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .gps_contract import gps_evidence_lines, gps_sections
from .gps_review_criteria import CHECKLIST, LABOR


CRITERIA = {
    'p1_estrutura': {str(i) for i in range(1, 14)} | {'conteudo'},
    'p2_quantitativos': {'vinculos', 'prazo'},
    'p3_checklist': {row[0] for row in CHECKLIST},
    'p4_riscos_mo': {row[0] for row in LABOR},
    'p5_especialista': {'coerencia', 'precos', 'riscos'},
}

PROCEDURE_HEADER = re.compile(r'^### PROCEDIMENTO: (.+)\nCategoria: [^\n]+\n', re.MULTILINE)


class AuditRule(BaseModel):
    model_config = ConfigDict(extra='forbid')

    opinion: Literal['p1_estrutura', 'p2_quantitativos', 'p3_checklist', 'p4_riscos_mo', 'p5_especialista']
    criterion: str = Field(min_length=1, max_length=80)
    rule_quote: str = Field(min_length=1)
    source: str | None = Field(default=None, min_length=1, max_length=256)
    document_title: str | None = Field(default=None, min_length=1, max_length=512)
    operation: Literal['existing_check', 'required_clause', 'not_applicable', 'rollup', 'reference_required']
    required_reference: str | None = Field(default=None, min_length=1, max_length=256)
    severity: Literal['ALTA', 'MÉDIA', 'BAIXA'] = 'ALTA'
    sections: list[str] = Field(default_factory=list)
    clauses: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_evidence(self):
        if self.operation == 'required_clause':
            if (not self.sections or not self.clauses or len(set(self.sections)) != len(self.sections)
                    or len(set(self.clauses)) != len(self.clauses)
                    or any(not clause.strip() or '\n' in clause or '\r' in clause for clause in self.clauses)):
                raise ValueError('Uma cláusula exigida precisa de texto literal e números de seção distintos.')
        elif self.sections or self.clauses:
            raise ValueError('Apenas cláusulas exigidas recebem seções e cláusulas esperadas.')
        if (self.operation == 'reference_required') != (self.required_reference is not None):
            raise ValueError('Informe uma referência requerida somente nas regras de fonte pendente.')
        if self.operation == 'rollup' and (self.opinion, self.criterion) != ('p5_especialista', 'riscos'):
            raise ValueError('A consolidação pertence ao critério final do especialista.')
        if self.criterion not in CRITERIA[self.opinion]:
            raise ValueError('Critério desconhecido para o parecer.')
        if (self.opinion, self.criterion) == ('p5_especialista', 'riscos') and self.operation not in ('rollup', 'reference_required'):
            raise ValueError('O critério final do especialista deve consolidar os demais critérios.')
        if self.opinion == 'p2_quantitativos' and self.operation != 'existing_check':
            raise ValueError('Os critérios quantitativos usam a conferência por cálculo.')
        return self


class AuditPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid')

    contract: str | None = Field(min_length=1, max_length=100)
    family: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=256)
    procedures: str = Field(min_length=1, max_length=2_000_000)
    rules: list[AuditRule] = Field(min_length=1, max_length=200)

    @model_validator(mode='after')
    def validate_rules(self):
        if self.contract is None and (self.family == 'revisão técnica' or any(
                rule.operation == 'not_applicable' for rule in self.rules)):
            raise ValueError('Uma política de família exige classificação e critérios reutilizáveis; a inaplicabilidade exige uma demanda específica.')
        keys = [(rule.opinion, rule.criterion) for rule in self.rules]
        if len(keys) != len(set(keys)):
            raise ValueError('O procedimento tem critérios duplicados.')
        lines = set(self.procedures.splitlines())
        if any(rule.rule_quote not in lines for rule in self.rules):
            raise ValueError('A regra deve citar uma linha literal do procedimento.')
        if 'CONTEÚDO INTEGRAL NÃO VERIFICADO' in self.procedures:
            raise ValueError('A política exige o conteúdo integral dos procedimentos.')
        titles = {rule.document_title for rule in self.rules if rule.document_title is not None}
        if titles:
            snapshot = self.procedures.replace('\r\n', '\n')
            headers = list(PROCEDURE_HEADER.finditer(snapshot))
            documents = {}
            for index, header in enumerate(headers):
                title = header[1]
                if title not in titles:
                    continue
                if title in documents:
                    raise ValueError('O título da fonte deve identificar um único documento do GPS.')
                stop = headers[index + 1].start() if index + 1 < len(headers) else len(snapshot)
                body = snapshot[header.end():stop].rstrip('\n').removesuffix('\n---')
                documents[title] = set(body.splitlines())
            if any(rule.rule_quote not in documents.get(rule.document_title, ()) for rule in self.rules
                   if rule.document_title is not None):
                raise ValueError('A linha citada deve pertencer ao documento do GPS identificado pela regra.')
        return self

    @property
    def digest(self):
        return sha256(self.procedures.encode('utf-8')).hexdigest()


def load_audit_policies(paths):
    policies = {}
    for path in paths:
        policy = AuditPolicy.model_validate_json(Path(path).read_bytes())
        key = (policy.digest, policy.family, policy.contract)
        if key in policies:
            raise ValueError('Há duas políticas para a mesma revisão, família e demanda.')
        policies[key] = policy
    return policies


def select_audit_policy(policies, digest, family, contract):
    if not digest or not contract:
        return None
    return policies.get((digest, family, contract)) or policies.get((digest, family, None))


def apply_audit_policy(policy, et, packets, *, catalog_policy=None):
    """Apply machine-checkable rules. Preserve every local finding and unresolved check."""
    sections = {}
    for number, section in gps_sections(et['content']):
        content = section.get('content')
        if (section.get('status') in (None, 'complete', 'approved', 'published') and isinstance(content, str)):
            sections.setdefault(number, set()).update(gps_evidence_lines(content))
    rules = {(rule.opinion, rule.criterion): rule for rule in policy.rules}
    if catalog_policy:
        for rule in catalog_policy.rules:
            key = (rule.opinion, rule.criterion)
            existing = rules.get(key)
            if (rule.document_title and rule.operation in ('required_clause', 'not_applicable', 'reference_required')
                    and (existing is None or existing.operation == 'reference_required')):
                rules[key] = rule
    snapshot_has_conflict = any(finding['code'] == 'conflicting_et_section' for packet in packets for finding in packet['findings'])
    if snapshot_has_conflict:
        return
    consolidation = None
    for packet in packets:
        for criterion in packet['criteria']:
            rule = rules.get((packet['id'], criterion['id']))
            if not rule:
                continue
            criterion['rule'] = {'source': rule.source or rule.document_title or policy.source, 'quote': rule.rule_quote}
            if criterion['result'] == 'finding':
                criterion['severity'] = rule.severity
                continue
            if rule.operation == 'reference_required':
                criterion.update(result='pending', required_reference=rule.required_reference,
                                 conclusion='A referência citada precisa de conferência integral para concluir este critério.')
                continue
            if rule.operation == 'not_applicable':
                if criterion['result'] == 'pending' and not criterion['evidence']:
                    criterion.update(result='not_applicable', conclusion='O procedimento da demanda declara este critério inaplicável.')
            elif rule.operation == 'required_clause':
                matches = [{'source': 'ET', 'ref': number, 'quote': clause}
                           for clause in rule.clauses for number in rule.sections if clause in sections.get(number, ())]
                found = {row['quote'] for row in matches}
                if len(found) == len(rule.clauses):
                    criterion.update(result='verified', conclusion='As cláusulas literais exigidas constam da revisão.', evidence=matches)
                else:
                    missing = [clause for clause in rule.clauses if clause not in found]
                    criterion.update(result='finding', severity=rule.severity, conclusion='A regra exige cláusula literal nas seções ' +
                                     ', '.join(rule.sections) + '. Ausente: ' + ' / '.join(missing), evidence=matches)
            elif rule.operation == 'rollup':
                consolidation = criterion
    if consolidation is not None:
        upstream = {(packet['id'], row['id']): row for packet in packets for row in packet['criteria']
                    if row is not consolidation}
        expected = {(opinion, criterion) for opinion, criteria in CRITERIA.items() for criterion in criteria}
        expected.remove(('p5_especialista', 'riscos'))
        if expected <= upstream.keys() and all(row.get('rule') and row['result'] != 'pending' for row in upstream.values()):
            has_findings = any(row['result'] == 'finding' for row in upstream.values()) or any(packet['findings'] for packet in packets)
            consolidation.update(result='finding' if has_findings else 'verified',
                                 conclusion='Encaminhamento técnico: NÃO LIBERAR enquanto houver achados.' if has_findings else
                                 'Os critérios da política deste cenário foram conferidos. Encaminhar para decisão humana.')
    for packet in packets:
        packet['pending'] = [row['title'] for row in packet['criteria'] if row['result'] == 'pending' or not row.get('rule')]
        packet['status'] = 'partial' if packet['pending'] else 'complete'
