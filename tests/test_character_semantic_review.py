"""Fresh-book tests for packet-local citations, narrative identity links and reviewed grammar."""
import json

import pytest

import character_prepare as prep
import character_prepare_api as extract
import character_review_packet as packet
import character_semantics as semantics
import character_verify_api as api
from test_character_database import character_project, enroll, view  # noqa:F401
from test_character_drafts import entity, fact
from test_character_preparation import await_job
from test_character_verification import CONFIG, finish, start
import character_context as context
import character_store as store


def test_narrative_identity_and_grammar(project,monkeypatch):
    client,path=project
    a='Mira Fen unlocked the archive and signed the ledger.'
    b='Captain Fen continued signing as she waved the courier inside.'
    c='Fen finished the final line and put down the pen.'
    source=' '.join((a,b,c))
    book=enroll(client,source)
    people=[entity('Mira Fen',[fact('mention','Mira Fen','',a)]),
            entity('Captain Fen',[fact('mention','Captain Fen','',b),fact('pronouns','Captain Fen','she',b,'passage'),
                                  fact('title','Captain','Captain',b,'passage')]),
            entity('Fen',[fact('mention','Fen','',c)])]
    route=f'/api/characters/books/{book}/preparation'
    def post(suffix,data):return client.post(route+suffix,json=data)
    monkeypatch.setattr(extract,'provider',lambda *_:({'provider':'ollama','model':'extract'},lambda _:json.dumps(dict(entities=people))))
    assert post('/start',{'collection':''}).status_code==200
    await_job(client,route,'completed')
    def send(prompt):
        m=json.loads(prompt.split('\n')[-1])
        ids={p['name']:p['project'] for p in m['projects']}
        refs={t:k for k,(_,_,t) in m['evidence'].items()}
        assert len(refs)==len(m['evidence'])
        decisions=[];links=[];grammar=[]
        for p in m['projects']:
            for r in p['rows']:
                assert r['id'].startswith('r') and len(r['id'])<=3
                decisions.append(dict(id=r['id'],action='approve',name='',value='',target='',support='coreference',
                                      reason='The person signing the same ledger continues her action.',
                                      proof=[r['proof'],refs[a],refs[b]]))
                if p['name']=='Mira Fen':
                    for field,value in [('agreement','feminine'),('number','singular')]:
                        grammar.append(dict(row=r['id'],field=field,value=value,scope='book',proof=[refs[a],refs[b]],
                                            reason='The signer is referred to in the singular as she.',support='coreference'))
            if p['name']!='Mira Fen':
                links.append(dict(source=p['project'],target=ids['Mira Fen'],proof=[refs[a],refs[b if p['name']=='Captain Fen' else c]],
                                  reason='The same writer finishes the ledger entry.',support='continuity'))
        return json.dumps(dict(decisions=decisions,links=links,grammar=grammar)),{}
    monkeypatch.setattr(api,'provider',lambda *_:(api.profile(CONFIG),send))
    res,preview=start(post);assert preview['requests']==1
    receipt=finish(path,res.json['job'],'completed')
    assert json.loads(receipt['report'])['merged']==2
    card,=view(client,book)['cards']
    assert card['name']=='Mira Fen' and not card['aliases']
    assert card['facts']['pronouns']['value']=='she' and card['facts']['number']['value']=='singular'
    assert card['facts']['agreement']['value']==prep.AGREEMENT['feminine']
    assert {'Captain','Captain Fen','Fen'}<={f['form'] for f in card['scopedForms']}
    assert all(f['scope']=='passage' for f in card['scopedForms'])
    assert {e['quote'] for e in card['evidence']}>={a,b,c}
    report=json.loads(receipt['report'])
    assert report['withGrammar']==1 and report['identityOnly']==0
    with store.connection(path) as db:
        row=store.book_row(db,book)
        job=db.execute("INSERT INTO translations(filename,source_lang,target_lang,model,status) VALUES('t','en','ru','local','in_progress')").lastrowid
        snap=context.freeze(db,job,row['fingerprint'],'en','ru','t',[source],None,[])
    scenes=context.Scenes(snap,[source],[a,b,c],[0,0,0])
    hints=scenes.select(2,c,'','')[0]
    assert 'feminine' in hints and 'Fen' in hints and 'Mira' not in hints and 'Captain' not in hints
    assert 'she' in hints and card['facts']['pronouns']['scope']=='book'
    assert 'spans' not in card['facts']['pronouns']



def anchor(text,pos=0,chapter=1):
    return dict(chapter=chapter,offset=pos,quote=text)


@pytest.mark.parametrize('other,alias',[('Rina Moss','Moss'),('Captain Linden','Captain')])
def test_ambiguous_names_and_offices(other,alias):
    target='Anya Moss'
    review=dict(support='continuity',reason='The letter is handed over.')
    proofs=[anchor('Anya Moss opened the letter.'),anchor(alias+' handed over the stamped letter.',40)]
    people={'other':dict(name=other,card={'aliases':[]})}
    assert not semantics.contextual_link(review,proofs,alias,target,people,set())


def test_remote_link_requires_independent_corroboration():
    review=dict(support='continuity',reason='Model suspects the officer.')
    a=anchor('Mara Reed tucked the copper sextant away.')
    b=anchor('Finch sat beside the engine.',chapter=7)
    assert not semantics.contextual_link(review,[a,b],'Finch','Mara Reed',{},set())
    b=anchor('Finch still carried the copper sextant.',chapter=7)
    assert semantics.contextual_link(dict(review,support='distinctive'),[a,b],'Finch','Mara Reed',{},set())
    assert not semantics.contextual_link(review,[a,a],'Reed','Mara Reed',{},set())


def test_extraction_preserves_unique_whitespace_and_rejects_repeated_quote():
    row=dict(name='Orin',field='title',mention='Orin',value='Captain',basis='inferred',offset=None,quote='Captain Orin crossed the bridge.')
    text='Captain Orin\r\ncrossed the bridge.'
    found=prep.anchored(row,text,2,100,'en')
    assert found['quote']==text and found['offset']==100 and found['mention']=='Captain'
    with pytest.raises(ValueError,match='ambiguous'):
        prep.anchored(row,text+'\n'+text,2,100,'en')


def test_partial_pronoun_proposal_requires_review_and_existing_reference():
    text='She hurried to the door.'
    row=dict(name='Mae Reed',field='pronouns',mention='Mae Reed',value='she/her',basis='direct',offset=None,quote=text)
    found=prep.anchored(row,text,3,200,'en',catalog_name=True)
    assert (found['mention'],found['value'],found['basis'])==('She','she','inferred')
    with pytest.raises(ValueError,match='unanchored name'):
        prep.anchored(row,text,3,200,'en')


def test_unattributed_object_and_unrelated_remote_gender():
    decision=dict(reason='The reviewer chose an actor.',support='coreference')
    a=anchor('Ira waved at her.')
    assert not semantics.grammar_supported('pronouns','her',decision,[a],'Ira','en')
    assert not semantics.grammar_supported('agreement','feminine',decision,[a],'Ira','en')
    distant=anchor('The woman called Eva spoke.',chapter=9)
    assert not semantics.grammar_supported('agreement','feminine',decision,[a,distant],'Ira','en')
    continuation=anchor('Ira dropped the scarf she was wearing.',52)
    assert semantics.grammar_supported('agreement','feminine',decision,[a,continuation],'Ira','en')
