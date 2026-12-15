"""Synthetic book and series. Never call a model."""
from test_character_database import PAIR, character_project, create, enroll, manager, view  # noqa: F401


def test_additive_publish_conflict_and_independent_deletion(project):
    client, _ = project
    book = enroll(client)
    manager(client, 'create', 'Series')
    scope = dict(PAIR, name='Series')
    root = '/api/characters/'
    url = root + 'books/' + book + '/'
    series = lambda: client.get(root+'shared', query_string=scope).json

    def change(action, **data):
        state = series()
        return client.post(root+'shared/'+action, query_string=scope, json=dict(
            collection=state['collection'], termRevision=state['sharedRevision'], **data))

    def publish(**extra):
        state = view(client, book, 'Series')
        return client.post(url+'preparation/publish?shared=Series', json=dict(
            collection=state['collection'], revision=state['revision'], **extra)).json

    shared = change('create', card=dict(name='Ren', aliases=['R']), translation='Рен').json['id']
    assert change('save', id=shared, card=dict(name='Ren', aliases=['R'], facts={'number':{'value':'singular'}}),
                  translation='Рэн').status_code == 409
    assert change('save', id=shared, card=dict(name='Ren', aliases=['R'], facts={'number':{'value':'singular'}}),
                  translation='Рэн',confirmedTerms={'Ren':'Рен'}).json['id'] == shared
    ren = create(client, book, aliases=['Captain','Admiral','Renny'], facts={
        'pronouns':{'value':'she'}, 'agreement':{'value':'local','spans':[dict(chapter=1,offset=8,quote='Ren')]}})
    # A name alone no longer silently joins a book record to the series.
    assert publish(id=ren)['conflicts'][0]['fields']==['name']
    state=view(client,book,'Series')
    assert client.post(url+'preparation/link?shared=Series',json=dict(
        id=ren,target=shared,action='link',collection=state['collection'],revision=state['revision'])).status_code==200
    assert publish(id=ren)['updated']==1
    card, = series()['cards']
    assert card['id']==shared and card['translations']['Ren']=='Рэн'
    assert set(card['facts'])=={'number','pronouns'} and card['aliases']==['R','Renny']
    assert publish()['unchanged']==1
    assert change('save', id=shared, card=dict(name='Ren',facts={'pronouns':{'value':'he'}})).status_code==200
    other = create(client, book, name='Adel')
    result = publish()
    assert result['added']==1 and result['conflicts'][0]['fields']==['pronouns']
    assert publish()['unchanged']==1 and len(series()['cards'])==2
    assert change('delete', id=shared).status_code==200
    assert view(client,book)['cards'][0]['id']==ren
    assert client.post(url+'delete',json=dict(id=other,revision=view(client,book)['revision'])).status_code==200
    assert series()['cards'][0]['name']=='Adel'
    assert any(c.get('inherited') and c['name']=='Adel' for c in view(client,book,'Series')['cards'])


def test_verified_partial_publication_and_manual_protection(project, monkeypatch):
    from test_character_verification import api, answer, fixture, finish, start, CONFIG

    client, path = project
    manager(client, 'create', 'Series')
    book, _, post, root = fixture(client, monkeypatch, 'Series')
    monkeypatch.setattr(api, 'provider', lambda *_: (api.profile(CONFIG), answer))
    response, _ = start(post)
    finish(path, response.json['job'], 'completed_with_issues')
    page = client.get(root+'/cards?shared=Series').json
    card, = page['cards']
    assert card['verified'] and card['partial']
    payload = dict(collection=view(client,book,'Series')['collection'], revision=page['revision'])
    assert post('/publish',payload).json['added']==1
    assert post('/publish',payload).status_code==409
    shared, = client.get('/api/characters/shared',query_string=dict(PAIR,name='Series')).json['cards']
    assert 'pronouns' not in shared['facts'] and shared['facts']['agreement']['author']=='verification'
    card['facts']['agreement']['value']='manual'
    result = client.post('/api/characters/books/'+book+'/save',json=dict(
        id=card['id'], revision=page['revision'], card=card, translation='Nora'))
    assert result.status_code==200
    updated, = client.get(root+'/cards?shared=Series').json['cards']
    assert not updated.get('verified') and updated['localTranslation']=='Nora'
    assert updated['facts']['agreement']['author']=='user' and updated['facts']['agreement']['protected']
    assert 'agreement' in updated['conflicts']
