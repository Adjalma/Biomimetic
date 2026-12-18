"""Compose technical prose while preserving the exact facts bound to the draft."""

from .gps_contract import gps_document_sha256
from .model import ByteCodec


_OPENINGS = {
    '1': ('Esta especificação descreve a contratação a seguir.', 'A contratação é apresentada nos termos a seguir.'),
    '2': ('O escopo da contratação está delimitado a seguir.', 'Os limites da prestação de serviços são descritos a seguir.'),
    '3': ('A contratação adota as referências indicadas a seguir.', 'Os documentos de referência da contratação são indicados a seguir.'),
    '4': ('A terminologia técnica da contratação segue as definições abaixo.', 'As definições aplicáveis à contratação são apresentadas a seguir.'),
    '5': ('O local de execução segue a indicação abaixo.', 'A prestação dos serviços abrange o local indicado a seguir.'),
    '7': ('A execução deve observar os requisitos técnicos a seguir.', 'Os requisitos técnicos da execução são indicados abaixo.'),
    '8': ('As exigências para a equipe estão descritas a seguir.', 'A composição e a qualificação da equipe seguem as condições abaixo.'),
    '9': ('As condições de prazo e execução são indicadas a seguir.', 'A execução segue as condições de prazo apresentadas a seguir.'),
    '10': ('A subcontratação segue a condição indicada abaixo.', 'A condição aplicável à subcontratação é apresentada a seguir.'),
    '12': ('A contratada assume as obrigações a seguir.', 'As responsabilidades da contratada estão descritas abaixo.'),
    '13': ('A contratante assume as obrigações a seguir.', 'As responsabilidades da contratante estão descritas abaixo.'),
}


def prose_prompt(sections):
    preview = sections[1]['content'].splitlines()[0][:200]
    return ('Escolha o estilo para a especificação: A = direto, B = descritivo. '
            f'Escopo: {preview}\nResposta:')


def select_style(runtime, prompt):
    """Score two styles in one pass; facts are never decoded by the model."""
    import torch

    model = runtime.model
    tokens = [ByteCodec.bos, *ByteCodec.encode(prompt)]
    if len(tokens) > model.cfg.context:
        raise ValueError('O contexto da Kuma não comporta a seleção de redação.')
    ids = torch.tensor([tokens], device=model.embedding.weight.device)
    with runtime.lock, model.active('generator'), torch.inference_mode():
        logits, _ = model.forward_inference(ids, capacity=len(tokens))
        return int(logits[0, -1, ByteCodec.encode('AB')].argmax().item())


def write_tender_prose(draft, style):
    et = draft['et']
    sections = et['content']['sections']
    count = len(draft['ppu']['document']['content']['ppu_items'])
    for row in sections:
        number = row['number']
        if number == '6':
            introduction = ('A planilha prevê uma parcela com medição própria.' if count == 1 else
                            f'A planilha prevê {count} parcelas com medição própria.')
        elif number == '11':
            introduction = 'Para aceitar a medição, confira o evento e o comprovante descritos para cada item.'
        else:
            introduction = _OPENINGS[number][style]
        row['content'] = introduction + '\n\n' + row['content']
    revision = gps_document_sha256(et['content'])
    et.update(id=f'et-{revision[:16]}', updated_at=revision)
    draft['ppu']['document'].update(id=f'ppu-{revision[:16]}', updated_at=revision)
    draft['ppu']['source_et'].update(id=et['id'], updated_at=et['updated_at'], document_sha256=gps_document_sha256(et))
    draft['writing'] = {'mode': 'evidence_bound', 'sections': len(sections), 'neural_style': ('direct', 'descriptive')[style]}
