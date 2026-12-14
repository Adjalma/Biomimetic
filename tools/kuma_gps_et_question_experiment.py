"""Normalize two scoped ET question forms before reading the selected revision."""

import re


PERIOD_AND_START = re.compile(
    r'(?:quantos dias (?:úteis |corridos )?(?:a ET|a especificação técnica) (?:prevê|estabelece)|'
    r'qual (?:é )?a duração (?:prevista )?na (?:ET|especificação técnica)) e '
    r'(?:a partir de qual evento se conta o prazo de execução|qual (?:é )?o marco inicial (?:da contagem|do prazo))\?',
    re.I,
)
TEAM_REQUIREMENT = re.compile(
    r'(?:qual|que) (?:profissional|função) (?:a ET|a especificação técnica) '
    r'(?:pede|exige|prevê) para (?:compor|integrar) a equipe\?', re.I,
)


def normalize_et_question(question):
    text = ' '.join(question.split())
    if PERIOD_AND_START.fullmatch(text):
        return 'Qual é o prazo de execução da ET?'
    if TEAM_REQUIREMENT.fullmatch(text):
        return 'Qual é a composição da equipe prevista na ET?'
    return question
