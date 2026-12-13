/* The library at the left controls both terminology and shared characters. */
(() => {
    const by = id => document.getElementById('char-' + id);
    const tr = key => i18n.t('characters.' + key);
    const fields = ['identity', 'pronouns', 'agreement', 'number', 'address'];
    let book = null, active = null, quotes = [], serial = 0, edited = false;
    let chapterRequest = 0, loadedChapter = 0, writing = false;
    const visible = () => !document.getElementById('character-panel').hidden;
    const mayLeave = () => !edited || confirm(i18n.t('glossary.discard_all_unsaved_changes_in_this'));
    const selected = () => current ? scope(current) : null;
    const root = '/api/characters';
    const bookUrl = () => root + '/books/' + encodeURIComponent(book.id);
    const params = () => new URLSearchParams(current ? {shared: current.name} : {});
    function status(text) { document.getElementById('status').textContent = text; }
    async function fetchData(url, init) {
        const response = await fetch(url, init);
        const data = await response.json();
        if (!response.ok) {
            const code = data.error_code;
            throw new Error(characterPreparationReason(code || 'invalid'));
        }
        return data;
    }
    const post = data => ({method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
    function run(action) {
        return async event => {
            event?.preventDefault();
            try { await action(); } catch (e) { status(e.message); }
        };
    }
    function selectOptions(control, values) {
        control.replaceChildren(...values.map(([value, name]) => new Option(name, value)));
    }
    function cardsList(cards) {
        const query = by('find').value.trim().toLocaleLowerCase();
        const all = cards.filter(c => [c.name,...c.aliases].join(' ').toLocaleLowerCase().includes(query));
        by('list').replaceChildren(...all.map(card => {
            const item = document.createElement('li');
            const button = document.createElement('button');
            const parent = cards.find(c => c.id === card.parent);
            button.textContent = [card.name, card.translations?.[card.name], ...card.aliases.map(form =>
                card.translations?.[form] ? form + ' → ' + card.translations[form] : form),
                parent && '↳ ' + parent.name, kind(card), card.additions && label('additions'), card.conflicts && conflictText(card.conflicts)].filter(Boolean).join(' · ');
            button.type = 'button';
            button.onclick = run(async () => { if (!mayLeave()) return;
                openCard(card);
            });
            item.append(button);
            if (card.missingShortForms?.length) {
                const note = document.createElement('small');
                note.textContent = ' ' + tr('short_form_glossary') + ' ' + card.missingShortForms.join(', ');
                item.append(note);
            }
            return item;
        }));
    }
    let displayed = [], sharedMode=false, collection=null, sharedRevision=null;
    const label = k=>i18n.t('cards.'+k);
    const kind = c=>label(c?.inherited?'sharedCard':c?.linked?'linked':'localCard');
    const conflictText = fields=>label('conflict')+' · '+fields.map(tr).join(', ');

    let prepPage=0, prepTimer, prepState=null;
    const prepBox=by('preparation');
    const prepUrl=action=>bookUrl()+'/preparation'+action+'?'+new URLSearchParams({...Object.fromEntries(params()),page:prepPage});
    const prepScope=()=>book.collection?.id || '';
    const prepText=(tag,value)=>{const node=document.createElement(tag);node.textContent=value;return node;};
    function prepButton(label,action) {
        const node=prepText('button',label);
        node.type='button';node.onclick=run(action);return node;
    }
    function clearPreparation() {
        clearTimeout(prepTimer);prepState=null;prepPage=0;prepBox.hidden=true;
        by('prep-results').replaceChildren();by('prep-progress').textContent='';
    }
    const vocab = {
        identity:['woman','man','nonbinary','unspecified','device','collective'],
        agreement:['feminine','masculine','neutral','collective','inanimate'],
        number:['singular','plural','collective']
    };
    const fieldLabel = key => tr(key==='alias'?'aliases':key);
    const valueLabel = (field,value) => vocab[field]?.includes(value) ? tr('v_'+value) : value;
    function proposalEditor(row, save) {
        const panel=document.createElement('details');
        panel.append(prepText('summary',tr('edit_proposal')));
        const label=(title,control)=>{
            const el=prepText('label',title+' ');el.append(control);panel.append(el);
        };
        const input=(key,title)=>{
            const el=document.createElement('input');el.value=row[key];el.maxLength=180;el.dir='auto';
            label(title,el);return el;
        };
        const name=input('name',tr('name')), mention=input('mention',tr('mention'));
        const field=document.createElement('select');
        selectOptions(field,['mention','alias','identity','pronouns','number','agreement'].map(k=>[k,fieldLabel(k)]));
        field.value=row.field;label(tr('field_label'),field);
        const holder=prepText('label',tr('value_label')+' ');panel.append(holder);
        let value;
        function selectField(){
            value?.remove();
            const options=vocab[field.value];
            value=document.createElement(options?'select':'input');
            if(options)selectOptions(value,options.map(k=>[k,valueLabel(field.value,k)]));
            if(field.value===row.field)value.value=row.value;
            else if(field.value==='alias')value.value=mention.value;
            value.disabled=field.value==='mention';value.maxLength=300;
            holder.hidden=value.disabled;holder.append(value);
        }
        field.onchange=selectField;selectField();
        panel.append(prepButton(i18n.t('glossary.save'),()=>save({name:name.value,mention:mention.value,field:field.value,value:value.value})));
        return panel;
    }
    async function refreshPreparation() {
        clearTimeout(prepTimer);
        if (!book || !visible() || !prepBox.open) return;
        const seq=serial, data=await fetchData(prepUrl(''));
        if (seq!==serial || !book || !prepBox.open) return;
        prepState=data;
        const packets=data.packets || [], accepted=packets.filter(p=>p.state==='accepted').length;
        const running=['running','pausing'].includes(data.state);
        by('prep-progress').textContent=tr('prep_'+data.state)+' · '+(data.profile || characterPreparationModel() || '—')+(packets.length?' · '+accepted+' / '+packets.length:'')
            +(data.reason?' · '+characterPreparationReason(data.reason):'')+(data.counts?.invalid?' · '+tr('prep_excluded')+' '+data.counts.invalid:'');
        by('prep-start').hidden=running || data.state==='completed';
        const enabled=tolmachPrefs.getItem('useCharacterCards')==='true';
        by('prep-start').disabled=!enabled || Boolean(book.locks?.some(l=>l.local));
        if(!enabled)by('prep-progress').textContent+=' · '+i18n.t('cards.enable');
        by('prep-pause').hidden=data.state!=='running';
        by('prep-coverage').textContent=packets.map(p=>'§ '+p.chapter+' ['+p.start+', '+p.stop+') · '+tr('prep_'+p.state)+(p.rejected?' · '+tr('prep_excluded')+' '+p.rejected:'')).join('\n');
        const list=by('prep-results');list.replaceChildren();
        const local=book.cards.filter(c=>!c.parent && !c.inherited && !c.bindingConflict);
        if(data.cast && data.counts?.pending)list.append(prepText('p',i18n.t('cards.inWorkspace')));
        for(const row of running || data.cast ? [] : data.proposals || []) {
            const box=document.createElement('fieldset');
            box.append(prepText('legend',row.name+' · '+fieldLabel(row.field)+' · '+tr('prep_'+row.basis)));
            box.append(prepText('p',row.mention+(row.value?' → '+valueLabel(row.field,row.value):'')),prepText('blockquote','§ '+row.chapter+' · '+row.quote));
            const target=document.createElement('select');
            target.setAttribute('aria-label',tr('prep_target'));
            selectOptions(target,[['','— '+tr('prep_target')+' —'],['new',tr('new')],...local.map(c=>[c.id,c.name+' · '+c.id.slice(0,8)])]);
            const all=document.createElement('input');all.type='checkbox';
            const scopeLabel=document.createElement('label');scopeLabel.append(all,' '+tr('prep_all'));
            async function decide(action,changes) {
                if(seq!==serial || !mayLeave())return;
                if(action==='accept' && !target.value)throw Error(tr('prep_target'));
                await fetchData(prepUrl('/review'),post({job:data.job,collection:prepScope(),revision:book.revision,
                    proposal:row.id,etag:row.etag,action,changes,target:target.value==='new'?null:target.value,bookWide:all.checked}));
                await reload();
            }
            box.append(target);
            if(['agreement','pronouns','identity','number'].includes(row.field))box.append(scopeLabel);
            box.append(prepButton(tr('accept_proposal'),()=>decide('accept')),prepButton(tr('prep_reject'),()=>decide('reject')));
            if(row.original)box.append(prepText('p',tr('model_proposal')+' · '+row.original.name+' · '+
                fieldLabel(row.original.field)+' · '+valueLabel(row.original.field,row.original.value)));
            box.append(proposalEditor(row,changes=>decide('edit',changes)));
            if(!enabled || book.locks?.some(lock=>lock.local)) box.disabled=true;
            list.append(box);
        }
        const total=data.cast?0:data.counts?.pending || 0;
        by('prep-back').hidden=prepPage===0;
        by('prep-next').hidden=(prepPage+1)*20>=total;
        if(running)prepTimer=setTimeout(()=>run(refreshPreparation)(),1800);
    }
    prepBox.ontoggle=run(refreshPreparation);
    by('prep-back').onclick=run(async()=>{prepPage=Math.max(0,prepPage-1);await refreshPreparation();});
    by('prep-next').onclick=run(async()=>{prepPage++;await refreshPreparation();});
    by('prep-pause').onclick=run(async()=>{
        if(!prepState)return;
        await fetchData(prepUrl('/pause'),post({job:prepState.job,collection:prepScope()}));await refreshPreparation();
    });
    by('prep-start').onclick=run(async()=>{
        if(!book || !mayLeave())return;
        const seq = serial;
        const body = await characterPreparationRequest(prepScope(), prepState);
        if (!body || seq !== serial) return;
        await fetchData(prepUrl('/start'),post(body));await refreshPreparation();
    });
    let homeActionPending=true;
    async function reload(preferred = by('book').value) {
        const attempt = ++serial;
        clearExchange();
        by('new-shared').hidden=true;
        clearPreparation();
        ++chapterRequest;
        book = active = null; edited = false; displayed = [];
        by('form').hidden = true; by('list').replaceChildren(); by('locks').replaceChildren(); by('new').disabled = true;
        const chosen = selected();
        by('scope').textContent = chosen?.name || tr('local');
        const options = await fetchData(root + '/books');
        if (attempt !== serial) return;
        const available = options.books.filter(b => !chosen || (b.source_lang === chosen.sourceLanguage && b.target_lang === chosen.targetLanguage));
        const query = new URLSearchParams(location.search);
        if (attempt===1 && !preferred && query.has('book')) preferred = query.get('book');
        if (attempt===1 && !preferred && query.get('fingerprint')) preferred = available.find(b=>
            b.fingerprint===query.get('fingerprint') && b.source_lang===query.get('sourceLanguage')
            && b.target_lang===query.get('targetLanguage'))?.id;
        selectOptions(by('book'), [['','—'], ...available.map(b=>[b.id,b.title + ' · ' + b.source_lang + ' → ' + b.target_lang])]);
        selectOptions(by('source'), Object.entries(options.languages));
        selectOptions(by('target'), Object.entries(options.languages));
        by('source').value = chosen?.sourceLanguage || 'en'; by('target').value = chosen?.targetLanguage || 'ru';
        by('source').disabled = by('target').disabled = Boolean(chosen);
        if (available.some(b => b.id === preferred)) by('book').value = preferred;
        const id = by('book').value;
        const selection = id ? await fetchData(root + '/books/' + id + '?' + params()) :
            chosen ? await fetchData(root + '/shared?' + new URLSearchParams(chosen)) : {cards:[]};
        if (attempt !== serial) return;
        book = id ? selection : null;
        collection=selection.collection;sharedRevision=selection.sharedRevision;
        displayed=selection.cards;
        if(book && chosen){
            const series=await fetchData(root+'/shared?'+new URLSearchParams(chosen));
            if(attempt!==serial)return;
            if(series.collection.id!==collection.id || series.collection.revision!==collection.revision)throw Error(tr('stale'));
            displayed=[...book.cards.filter(c=>!c.inherited),...series.cards];
        }
        cardsList(displayed);
        by('new-shared').hidden=!chosen;
        by('new').hidden=!book && !!chosen;
        let localLocked=false;
        for (const lock of selection.locks || []) {
            const row=document.createElement('p');
            row.textContent=tr(lock.status==='stage1_completed'?'awaiting':'locked')+' '+lock.filename+' (#'+lock.id+')';
            if(lock.status==='interrupted') {
                const release=document.createElement('button');release.type='button';release.textContent=tr('unlock');
                release.onclick=run(async()=>{if(confirm(tr('apply'))) {await fetchData(root+'/runs/'+lock.id+'/release',post({}));await reload();}});
                row.append(' ',release);
            }
            by('locks').append(row);
        }
        localLocked = Boolean(book && selection.locks?.some(l=>l.local));
        by('new').disabled = !book || localLocked;
        prepBox.hidden=!book;
        if(book && prepBox.open)await refreshPreparation();
        const q=new URLSearchParams(location.search);
        if(book && homeActionPending && q.get('book')===book.id) {
            const selected=displayed.find(c=>c.id===q.get('card'));
            homeActionPending=false;
            if(q.get('add')==='1' && !localLocked)openCard(null);
            if(selected)openCard(selected);
        }
    }
    function openCard(card, shared=!!card?.inherited) {
        sharedMode=shared;
        by('kind').textContent=[shared?label('sharedCard')+' · '+current.name:kind(card)+' · '+book.title,
            card?.conflicts && conflictText(card.conflicts),card?.additions && label('additions')].filter(Boolean).join(' · ');
        by('translation').value=(shared?card?.translations?.[card.name]:card?.localTranslation) || '';
        by('translation').defaultValue=by('translation').value;
        by('delete').hidden=!card;
        for(const id of ['sources','parent','merge','split'])by(id).hidden=shared;
        by('sync').hidden=by('sync-notes').parentElement.hidden=shared || !card || !current || !!card.excluded;
        i18n.bind(by('sync'),card?.sharedId?'cards.updateOne':'cards.addOne');

        active = card; edited = false; status(''); by('sync-notes').checked=false;
        by('form').hidden = false; by('name').value = card?.name || ''; by('aliases').value = (card?.aliases || []).join('\n');
        by('facts').replaceChildren(...fields.map(key => {
            const fact = card?.facts[key];
            const box = document.createElement('fieldset');
            const legend = document.createElement('legend'); i18n.bind(legend,'characters.'+key); box.append(legend);
            const value = document.createElement('input'); value.id='cf-'+key; value.maxLength=300;
            value.value=fact?.value || ''; value.setAttribute('aria-label',tr(key)); box.append(value);
            if(shared)return box;
            for (const [kind,label,n] of [['from','from',fact?.from || 1],['to','to',fact?.to || book.chapterCount]]) {
                const el = document.createElement('label'); el.append(tr(label)+' ');
                const input=document.createElement('input'); input.type='number'; input.id='cf-'+key+'-'+kind;
                input.min=1; input.max=book.chapterCount; input.value=n; el.append(input); box.append(el);
            }
            return box;
        }));
        quotes = (card?.evidence || []).map(q=>({...q}));
        by('form').scrollIntoView({block:'nearest'});
        if(shared)return;
        selectOptions(by('field'), ['mention',...fields].map(k=>[k,tr(k)]));
        by('chapter').max = book.chapterCount; by('chapter').value=1; loadedChapter=0;
        by('source-text').value=''; by('sources').open=false;
        showQuotes();
        selectOptions(by('parent'), book.cards.filter(c => !c.inherited && !c.parent && c.id !== card?.id).map(c=>[c.id,c.name]));
        by('merge').disabled = !card || !!card.parent || !by('parent').value;
        by('split').disabled = !card?.parent; by('sync').disabled = !current || !card;
    }
    async function loadChapter() {
        const seq = ++chapterRequest, n = Number(by('chapter').value);
        loadedChapter=0;
        const data = await fetchData(bookUrl()+'/chapter/'+n);
        if (seq !== chapterRequest) return false;
        by('source-text').value=data.text; loadedChapter=n; return true;
    }
    function showQuotes() {
        by('evidence').replaceChildren(...quotes.map((q,i) => {
            const li=document.createElement('li'), go=document.createElement('button'), remove=document.createElement('button');
            go.type=remove.type='button'; go.textContent=q.chapter+' · '+tr(q.field)+' · '+q.quote;
            go.onclick=run(async()=>{by('chapter').value=q.chapter;
                if (await loadChapter()) {
                    const el=by('source-text'); const start=Array.from(el.value).slice(0,q.offset).join('').length;
                    el.focus(); el.setSelectionRange(start,start+q.quote.length);
                }
            });
            remove.textContent='×'; remove.setAttribute('aria-label',i18n.t('portable.remove_2')+' · '+q.quote);
            remove.onclick=()=>{quotes.splice(i,1);edited=true;showQuotes();};li.append(go,remove);return li;
        }));
    }
    async function mutate(action,extra) {
        if(writing || !book && !sharedMode) return;
        const targetBook=book?.id || '', version=serial;
        writing=true;
        try {
            const shared=sharedMode;
            if(shared && dirty && extra.translation)throw Error(i18n.t('home.unsaved_changes'));
            const url=shared?root+'/shared/'+action+'?'+new URLSearchParams(selected()):bookUrl()+'/'+action;
            const data=await fetchData(url,post({revision:book?.revision,collection,id:active?.id,
                termRevision:shared?sharedRevision:book?.termRevision,previousName:active?.name,...extra}));
            if(version !== serial) return;
            edited=false; await reload(targetBook);
            const saved=displayed.find(c=>c.id===data.id); if(saved) openCard(saved);
            if(shared && extra.translation)await refreshTerms();
        } finally {writing=false;}
    }
    by('form').addEventListener('input',event=>{if(event.target!==by('sync-notes'))edited=true;});
    by('form').onsubmit=run(async()=>{
        const facts={};
        for(const k of fields) {
            const val=document.getElementById('cf-'+k).value.trim();
            if(val) facts[k]=sharedMode?{value:val}:{...active?.facts[k],value:val,from:Number(document.getElementById('cf-'+k+'-from').value),to:Number(document.getElementById('cf-'+k+'-to').value)};
        }
        const t=by('translation'), translation=t.value.trim();
        const changed=translation!==t.defaultValue || translation && by('name').value.trim()!==active?.name;
        if(changed && !translation)throw Error(label('keepTerm'));
        await mutate(active?'save':'create',{...(changed?{translation}:{}),card:{name:by('name').value, aliases:by('aliases').value.split('\n').map(s=>s.trim()).filter(Boolean), facts,scopedForms:active?.scopedForms || [],nameScoped:active?.nameScoped && by('name').value===active.name,evidence:quotes}});
    });
    by('upload').onsubmit=run(async()=>{
        if(!mayLeave()) return;
        const form=new FormData(); form.append('file',by('file').files[0]); form.append('sourceLanguage',by('source').value);form.append('targetLanguage',by('target').value);
        const data=await fetchData(root+'/books',{method:'POST',body:form});await reload(data.id);
    });
    by('book').onchange=run(async()=>{if(mayLeave()) await reload();else by('book').value=book?.id || '';});
    by('local').onclick=run(async()=>{if(canLeave()) {loadDraft(null);}});
    by('refresh').onclick=run(async()=>{if(mayLeave()) await reload();});
    by('find').oninput=()=>cardsList(displayed);
    by('new-shared').onclick=()=>{if(mayLeave())openCard(null,true);};
    by('delete').onclick=run(async()=>{
        if(confirm(active.name+' · '+label(sharedMode?'deleteShared':'deleteLocal')))await mutate('delete',{});
    });
    by('new').onclick=()=>{if(mayLeave())openCard(null);};
    by('chapter').onchange=run(loadChapter);
    by('sources').ontoggle=run(async()=>{if(by('sources').open && !loadedChapter)await loadChapter();});
    by('anchor').onclick=run(async()=>{
        const el=by('source-text'),quote=el.value.slice(el.selectionStart,el.selectionEnd);
        if(!loadedChapter || !quote.trim() || quote.length>1000)throw new Error(tr('invalid'));
        quotes.push({chapter:loadedChapter,offset:Array.from(el.value.slice(0,el.selectionStart)).length,quote,field:by('field').value});edited=true;showQuotes();
    });
    by('merge').onclick=run(async()=>{if(mayLeave() && confirm(tr('apply')))await mutate('merge',{parent:by('parent').value});});
    by('split').onclick=run(async()=>{if(mayLeave() && confirm(tr('apply')))await mutate('split',{});});
    by('sync').onclick=run(async()=>{
        if(edited || dirty)throw Error(i18n.t('home.unsaved_changes'));
        const id=active.id, seq=serial;
        const result=await fetchData(bookUrl()+'/preparation/publish?'+params(),post({
            id,revision:book.revision,collection:book.collection,publishNotes:by('sync-notes').checked}));
        if(seq!==serial)return;
        await reload();
        openCard(displayed.find(c=>c.id===id));
        status(result.conflicts.length ? conflictText(result.conflicts[0].fields) :
            result.added || result.updated ? i18n.t('cards.report', {...result,conflicts:0}) : tr('up_to_date'));
        await refreshTerms();
    });
    async function refreshTerms(){
        if(!current || dirty)return;
        const before=current, fresh=await api('open',selected());
        if(current!==before || dirty)return;
        current=fresh;draft=fresh.entries.map(row=>({...row}));renderTerms();await refreshLibrary();
    }
    let exchange = null;
    function clearExchange() {
        exchange=null; by('exchange-view').replaceChildren(); by('exchange-file').value='';
        by('exchange-action').hidden=true; by('exchange-cross').hidden=true; by('copy-ok').checked=false;
    }
    function exchangeScope() {
        const picked=selected();
        if(picked) return new URLSearchParams({shared:picked.name,sourceLanguage:picked.sourceLanguage,targetLanguage:picked.targetLanguage});
        if(book) return new URLSearchParams({book:book.id});
        throw Error(tr('invalid'));
    }
    function entryPreview(title, content) {
        const box=document.createElement('details'), label=document.createElement('summary'), body=document.createElement('pre');
        label.textContent=title; body.textContent=JSON.stringify(content,null,2); box.append(label,body);
        return box;
    }
    by('exchange-export').onclick=run(async()=>{
        if(!mayLeave())return;
        const suffix=exchangeScope(), seq=serial;
        clearExchange();
        const packet=await fetchData(root+'/exchange/export?'+suffix);
        if(seq!==serial)return;
        exchange={packet,exporting:true};
        by('exchange-view').append(document.createTextNode(packet.scope.name+' · '+packet.cards.length));
        for(const c of packet.cards) by('exchange-view').append(entryPreview(c.name,c));
        by('exchange-action').hidden=false;by('exchange-action').textContent=tr('download_cards');
    });
    by('exchange-file').onchange=run(async()=>{
        const file=by('exchange-file').files[0];
        if(!file||!mayLeave())return;
        const seq=serial,suffix=exchangeScope();
        clearExchange();
        const packet=JSON.parse(await file.text());
        const review=await fetchData(root+'/exchange/preview?'+suffix,post({packet}));
        if(seq!==serial)return;
        exchange={packet,review,suffix}; by('exchange-cross').hidden=!review.independentCopy;
        by('exchange-view').append(document.createTextNode(review.origin.name+' → '+review.scope.name));
        for(const change of review.changes) {
            const row=document.createElement('div'), label=document.createElement('label'), box=document.createElement('input');
            box.type='checkbox';box.value=change.id;box.checked=change.state==='new'&&!change.homonym;box.disabled=change.state==='same';
            label.append(box,' '+change.after.name+' · '+tr('exchange_'+change.state));
            if(change.homonym) label.append(' · '+tr('homonyms'));
            row.append(label,entryPreview(tr('preview'),{[tr('before_check')]:change.before,[tr('after_check')]:change.after}));
            by('exchange-view').append(row);
        }
        by('exchange-action').hidden=review.changes.every(c=>c.state==='same');
        by('exchange-action').textContent=tr('import_selected');
    });
    by('exchange-action').onclick=run(async()=>{
        if(!exchange)return;
        const {packet,review,suffix,exporting}=exchange;
        if(exporting) {
            const url=URL.createObjectURL(new Blob([JSON.stringify(packet,null,2)],{type:'application/json'}));
            const a=document.createElement('a');a.href=url;a.download='TolmachEX-characters-'+packet.scope.id+'.json';
            a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);return;
        }
        const selected=Array.from(by('exchange-view').querySelectorAll('input:checked'),el=>el.value);
        if(!selected.length || (review.independentCopy&&!by('copy-ok').checked)) {status(tr('select_import'));return;}
        if(!confirm(tr('apply')))return;
        const seq=serial;
        await fetchData(root+'/exchange/apply?'+suffix,post({packet,selected,confirmation:review.confirmation,copyConfirmed:by('copy-ok').checked}));
        if(seq===serial)await reload();
    });
    function tab(on) {
        if(!mayLeave())return;
        document.getElementById('character-panel').hidden=!on;
        document.getElementById('editor').hidden=on || !current;
        document.getElementById('welcome').hidden=on || !!current;
        by('tab').setAttribute('aria-pressed',String(on));by('terms').setAttribute('aria-pressed',String(!on));
        if(on)run(reload)(); else {++serial;edited=false;}
    }
    document.addEventListener('tolmach:language',()=>{
        if(!visible())return;
        cardsList(displayed);
        if(book && prepBox.open && !by('prep-results').querySelector('details[open]'))run(refreshPreparation)();
    });
    by('tab').onclick=()=>tab(true);by('terms').onclick=()=>tab(false);
    window.characterEditor={mayLeave,selectionChanged(){if(visible())tab(true);}};
    if(location.hash==='#characters') run(async () => {
        const q=new URLSearchParams(location.search);
        if(q.get('name')) {
            const selectedGlossary=await api('open',{name:q.get('name'),sourceLanguage:q.get('sourceLanguage'),targetLanguage:q.get('targetLanguage')});
            if (q.has('collection')) {
                const info = await fetchData(root + '/overview?' + new URLSearchParams({
                    ...scope(selectedGlossary), shared:selectedGlossary.name}));
                if (info.collection !== q.get('collection')) throw Error(tr('stale'));
            }
            loadDraft(selectedGlossary);
        }
        if (q.get('review') === '1' && !q.has('card') && !q.has('add')) prepBox.open = true;
        tab(true);
    })();
})();
