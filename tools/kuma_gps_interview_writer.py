"""Render a verified GPS interview question with an approved research writer."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.gps_interview import FIELDS, next_interview_question
from kuma_native.gps_interview_checkpoint import load_interview_checkpoint
from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_growth import ProcedureGrowth
from kuma_native.unified import UnifiedKuma
from tools.benchmark_growth_meta import merge_adapters
from tools.train_gps_workflow_writer import Case, FACTS, HEADERS, NAMES, WORDING, evaluate, normalize_historical_case
from tools.train_natural_contract_qa import load_adapted


_LEARNED_ACTIONS = {'resolve_conflict': 'conflict', 'confirm_historical_reference': 'historic'}


def load_writer(profile):
    settings=json.loads(profile.read_bytes())
    artifacts=settings['artifacts']
    files={name:Path(role['path']) for name,role in artifacts.items()}
    if any(file_hash(path)!=artifacts[name]['sha256'] for name,path in files.items()):
        raise ValueError('An interview archive differs from the validated profile')
    proof=json.loads(files['confirmation'].read_bytes())
    if (settings['route']!='resolve_conflict' or proof['target']!='conflict'
            or proof['decision']['approved_for_research'] is not True
            or proof['reference_sha256']!=artifacts['initial_writer']['sha256']
            or proof['candidate_sha256']!=artifacts['growth']['sha256']):
        raise ValueError('The selected weights require a paired positive research confirmation')
    base,adapter=files['base'],files['adapter']
    model=merge_adapters(load_adapted(base,adapter)).requires_grad_(False).eval()
    ref,candidate=(torch.load(files[role],weights_only=True,map_location='cpu') for role in ('initial_writer','growth'))
    foundation=(artifacts['base']['sha256'],artifacts['adapter']['sha256'])
    if any((checkpoint['base_sha256'],checkpoint['adapter_sha256'])!=foundation for checkpoint in (ref,candidate)):
        raise ValueError('The confirmed writer belongs to a different frozen model')
    if (candidate['source_sha256']!=artifacts['initial_writer']['sha256']
            or tuple(candidate['actions'])!=(NAMES.index('conflict'),)):
        raise ValueError('The residual must match the confirmed writer and conflict route')
    parent=ConditionedProcedure(model.norm,model.cfg.width,ref['rank'],ref['routes']).eval()
    parent.load_state_dict(ref['state'],strict=True)
    writer=ProcedureGrowth(parent,model.cfg.width,candidate['width'],candidate['actions']).eval()
    writer.load_state_dict(candidate['state'],strict=True)
    model.norm=writer
    return model,writer,artifacts['growth']['sha256']


def short_text(value, default):
    return ' '.join(value.split())[:125] if isinstance(value,str) and value.strip() else default


def interview_case(action, context, key='interview'):
    state = _LEARNED_ACTIONS[action['action']]
    is_history = state == 'historic'
    group=NAMES.index(state)
    family=short_text(context.get('family'),'especificação técnica')
    header=HEADERS['test'][0].format(family=family,
                                     place=short_text(context.get('place'),'unidade da demanda'))
    prompt=f'{header}\n{FACTS[group][0]}\nRedija a orientação técnica em português usando apenas as referências.\nResposta:'
    fields={'F':FIELDS[action['field']][0]}
    if is_history:
        fields['H'] = action['historical']['value']
    else:
        fields.update(A=action['confirmed']['value'], B=action['proposal']['value'])
    return Case(key, family, group, prompt, WORDING[group][0], fields)


def write_unified_interviews(runtime, actions, checkpoint_sha256, *, normalize_history=False):
    """Render selected actions while preserving verified values and fallback questions."""
    cases = [interview_case(action, context, key=f'interview-{index}') for index, (action, context) in enumerate(actions)]
    prepared = [normalize_historical_case(case) if normalize_history and NAMES[case.group] == 'historic' else case
                for case in cases]
    answers = runtime.write(prepared, evaluate, NAMES)['answers']
    pending = [normalize_historical_case(case) for case in cases
               if not normalize_history and NAMES[case.group] == 'historic' and answers[case.key]['answer'] is None]
    if pending:
        answers.update(runtime.evaluate_writer(pending, evaluate))
    return [{**action, 'question': rendered, 'writing': 'verified_learned_writer', 'writer_sha256': checkpoint_sha256}
            if (rendered := answers[case.key]['answer']) else {**action, 'writing': 'verified_reference_question'}
            for (action, _), case in zip(actions, cases, strict=True)]


def write_interview(action, context, profile, *, normalize_history=False):
    case = interview_case(action, context)
    group, prompt, fields = case.group, case.prompt, case.values
    is_history = NAMES[group] == 'historic'
    settings=json.loads(profile.read_bytes())
    if settings.get('format') == 'kuma-unified-profile-v1':
        runtime=UnifiedKuma.from_profile(profile, settings)
        result, = write_unified_interviews(runtime, [(action, context)], settings['checkpoint_sha256'],
                                           normalize_history=normalize_history)
        return result
    elif is_history:
        return {**action, 'writing': 'verified_reference_question'}
    else:
        model,writer,digest=load_writer(profile)
        with torch.inference_mode(), writer.activate(group):
            draft,=model.generate_many([prompt],168,valid_utf8=True,prefix_ok=exact_reply_prefix(WORDING[group]))
        rendered=render_reply(draft,fields) if draft.strip().casefold() in {text.casefold() for text in WORDING[group]} else None
    return ({**action,'question':rendered,'writing':'verified_learned_writer','writer_sha256':digest} if rendered else
            {**action,'writing':'verified_reference_question'})


def write_conflict(action, context, profile):
    return write_interview(action, context, profile)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('state',type=Path)
    parser.add_argument('profile',type=Path)
    parser.add_argument('--resume-interview', nargs=3, metavar=('INTERVIEW_ID', 'REVISION', 'SHA256'))
    parser.add_argument('--normalize-history', action='store_true')
    args=parser.parse_args()
    torch.set_num_threads(2)
    if args.resume_interview:
        identity, revision, checksum = args.resume_interview
        try:
            state = load_interview_checkpoint(args.state, interview_id=identity, revision=int(revision),
                                              expected_sha256=checksum)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    else:
        state=json.loads(args.state.read_bytes())
    result=next_interview_question(state['fields'],state['checklist'])
    if result['action']['action'] in _LEARNED_ACTIONS:
        context=state.get('context',{})
        if not isinstance(context,dict):
            raise ValueError('Interview context must be provided as an object')
        result['action']=write_interview(result['action'],context,args.profile, normalize_history=args.normalize_history)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
