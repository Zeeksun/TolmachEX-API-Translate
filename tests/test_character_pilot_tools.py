"""The pilot must reject stale or unapproved data without creating editorial decisions."""
import pytest

from character_pilot_blind import compare, generation_settings, packet
from character_pilot_review import frozen_file, write
from character_pilot_run import checkpoint, restore_checkpoint


def test_external_pilot_settings_keep_low_and_output_budget():
    run = {'api_format':'responses', 'model':'example', 'reasoning_effort':'low'}
    body = {'input':'source', 'model':'example', 'max_output_tokens':8192, 'reasoning':{'effort':'low'}}
    settings = generation_settings(run, body)
    assert generation_settings(run, {**body,'input':'source with characters'}) == settings
    assert generation_settings(run, {**body,'max_output_tokens':128}) != settings
    for changes in ({'reasoning':{'effort':'high'}}, {'prompt':'unexpected'}, {'model':'other'}, {'input':''}):
        with pytest.raises(ValueError,match='Inconsistent external request'):
            generation_settings(run, {**body,**changes})


def test_rehearsal_cannot_be_blinded(tmp_path):
    a=tmp_path/'a.json';b=tmp_path/'b.json'
    write(a,{'arm':'baseline','rehearsal':True});write(b,{'arm':'cards','rehearsal':True})
    dest=tmp_path/'packets'
    with pytest.raises(ValueError,match='Real translations'):
        packet(tmp_path,a,b,dest)
    assert not dest.exists()


def test_blank_or_same_editors_cannot_generate_an_assessment(tmp_path):
    private=tmp_path/'private';private.mkdir();write(private/'key.json',{})
    editors=[tmp_path/'editor-1',tmp_path/'editor-2']
    for editor in editors:editor.mkdir()
    report=tmp_path/'report.json'
    for name in ('','same-test-id'):
        for editor in editors:(editor/'reviewer.txt').write_text(name,encoding='utf-8')
        with pytest.raises(ValueError,match='Two identified independent editors'):
            compare(tmp_path,report)
        assert not report.exists()


def test_changed_frozen_input_is_rejected(tmp_path):
    write(tmp_path/'input.json',{})
    with pytest.raises(ValueError,match='hash mismatch'):
        frozen_file(tmp_path,{'files':{'input.json':'invalid'}},'input.json')


def test_coverage_keeps_namesakes_unresolved_and_measures_scene_tokens():
    from character_pilot_blind import scene_diagnostics
    book={'scenes':[{'s1':'fixture'}]}
    gold=[{'scene':'s1','book':'book','referents':['x','y','z','external_unknown']}]
    people={'x':{'name':'one'},'y':{'name':'same'},'z':{'name':'three'}}
    baseline={'map':[0],'calls':[{'input_tokens':7,'output_tokens':2}]}
    candidate={**baseline,'card_names':{'1':'one','2':'same','3':'same','4':'three'},
               'character_usage':[{'scene':'s1','facts':[{'character':'1','facts':[['1','agreement']]}]}]}
    data=scene_diagnostics('book',book,gold,people,baseline,candidate)['s1']
    assert data['included']==['x'] and data['without_hint']==['z'] and data['unresolved_identity']==['y']
    assert data['model_tokens']['baseline']=={'input_tokens':7,'output_tokens':2}


def test_checkpoint_requires_matching_settings_and_complete_book(tmp_path):
    path=tmp_path/'partial.json'
    header={'model_digest':'fixture','seed':1,'books':{},'scenes':{}}
    saved={**header,'books':{'book':{}},'scenes':{'s1':'fixture'}}
    checkpoint(path,saved)
    assert restore_checkpoint(path,header,{'book':['s1']})==saved
    with pytest.raises(ValueError,match='changed'):
        restore_checkpoint(path,{**header,'seed':2},{'book':['s1']})
    with pytest.raises(ValueError,match='Incomplete committed book'):
        restore_checkpoint(path,header,{'book':['s1','s2']})


@pytest.mark.parametrize('bad', [
    'S01-01', 'P01-a', 'Exact evidence phrase', 'Примечание проверяющего',
    'Эталонный перевод сцены', 'В сцене S01 нужен женский род',
])
def test_wire_rejects_reviewer_material_outside_the_original(bad):
    import json
    from character_pilot_wire import _envelope, audit_request
    source = 'Exact evidence phrase'
    before, after = _envelope(False, source, 'fiction', '')
    payload = {'model':'fixture','prompt':before+after,'stream':False,'think':False,
               'options':{'num_ctx':8192,'seed':1,'temperature':0.6}}
    args = dict(model='fixture',seed=1,scene='S01',source=source,previous='',genre='fiction',terms=[],cards=[])
    audit_request(json.dumps(payload).encode(),**args)
    with pytest.raises(ValueError,match='Unrecognized material'):
        audit_request(json.dumps({**payload,'prompt':before+bad+after}).encode(),**args)
    with pytest.raises(ValueError,match='parameters'):
        audit_request(json.dumps({**payload,'system':bad}).encode(),**args)


def test_pilot_projection_excludes_evidence_and_unreviewable_hints():
    from character_pilot_review import AGREEMENT, project_card
    p={'name':'Vale','aliases':[], 'agreement':AGREEMENT['F'], 'primary_quote':'private',
       'reviewer':'private', 'comment':'private'}
    card=project_card(p,['Vale arrived.'])
    assert card=={'name':'Vale','aliases':[], 'facts':{'agreement':{'value':AGREEMENT['F']}},'evidence':[]}
    with pytest.raises(ValueError,match='general agreement'):
        project_card({**p,'agreement':'S03: give this answer'},['Vale arrived.'])


def test_paired_coverage_and_no_baseline_denominator():
    from character_pilot_blind import paired_points
    rows=[{'id':i,'scene':'s'} for i in ['x','y','z']]
    decisions={'verdicts.csv|'+i+'|'+v:{'verdict':t} for i,a,b in
               [('x','wrong','correct'),('y','correct','wrong'),('z','wrong','unscorable')] for v,t in [('A',a),('B',b)]}
    result=paired_points(rows,decisions,{'s':'A'})
    assert result==dict(total=3,paired=2,unscorable=1,baseline_wrong=1,cards_wrong=1,improved=1,worsened=1,relative_error_reduction=0)
    assert paired_points(rows[1:2],decisions,{'s':'A'})['relative_error_reduction'] is None


@pytest.mark.parametrize('english,russian,surname', [('Alex Morgan','Алекс Морган','Morgan'),('Robin Park','Робин Парк','Park')])
def test_unknown_gender_exact_requires_visible_full_source(english,russian,surname):
    from terminology import GlossaryTerm, TerminologyManager
    manager=TerminologyManager([GlossaryTerm(english,russian,'exact')])
    for source in ('They arrived.',surname+' arrived.'):
        assert manager.prompt_context(source)=='' and manager.exact_violations(source,'Удалось приехать.')==[]
    assert manager.enforce_exact_source_forms('Удалось приехать.')==('Удалось приехать.',[])
    assert manager.exact_violations(english+' arrived.','Удалось приехать.')
    assert manager.enforce_exact_source_forms(english+' здесь.')[0]==russian+' здесь.'


def test_feminine_surnames_are_not_inflected_by_glossary_postprocessing():
    from terminology import GlossaryTerm, TerminologyManager
    manager=TerminologyManager([GlossaryTerm('Eve Noor','Ева Нур'),GlossaryTerm('Sarah Carter','Сара Картер')])
    translated='С Евой Нур поговорили о Саре Картер.'
    assert manager.exact_violations('Eve Noor and Sarah Carter',translated)==[]
    assert manager.enforce_exact_source_forms(translated)==(translated,[])
    # The glossary does not serve as a Russian morphology checker either.
    assert manager.enforce_exact_source_forms('с Евой Нуром')==('с Евой Нуром',[])


def test_owner_decision_is_separate_and_bound_to_the_complete_input(tmp_path):
    from character_pilot_review import owner_approval
    receipt = {'type':'project_owner_corpus_approval','basis':'ai_audits','scope':'all_attached_records',
               'archive_sha256':'test-archive','review_sha256':'test-review','record_count':2,
               'authority':'fixture','statement':'fixture'}
    path=tmp_path/'receipt.json'
    write(path,receipt)
    assert owner_approval(path,'test-archive','test-review',2)==path.read_bytes()
    for archive,review,count in [('changed','test-review',2),('test-archive','changed',2),('test-archive','test-review',1)]:
        with pytest.raises(ValueError,match='Owner decision'):
            owner_approval(path,archive,review,count)
