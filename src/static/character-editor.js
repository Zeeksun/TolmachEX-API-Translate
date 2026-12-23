/* The library at the left controls both terminology and shared characters. */
(() => {
    const by = id => document.getElementById('char-' + id);
    const tr = key => i18n.t('characters.' + key);
    const {node,button,editor,displayFact}=cardFields;
    let active=null, edited=false, serial=0, writing=false, page=0, data=null, collect;
    let order='name', direction=1;
    const visible = () => !document.getElementById('character-panel').hidden;
    const mayLeave = () => !writing && (!edited || confirm(i18n.t('glossary.discard_all_unsaved_changes_in_this')));
    const selected = () => current ? scope(current) : null;
    const root = '/api/characters';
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
    const exchangeReset=characterExchange({fetchData,post,run,mayLeave,status,reload,exchangeScope(){
        const picked=selected();
        return new URLSearchParams({shared:picked.name,sourceLanguage:picked.sourceLanguage,targetLanguage:picked.targetLanguage});
    }});
    function render() {
        const query=by('find').value.trim().toLocaleLowerCase(),filter=by('filter').value;
        const rows=(data?.cards||[]).map(c=>{
            const grammar=k=>displayFact(k,c.facts[k]?.value||'');
            return {c,name:c.name,translation:c.translations?.[c.name]||'',agreement:grammar('agreement'),
                number:grammar('number'),aliases:c.aliases.join(' · ')};
        }).filter(r=>{
            if(filter==='missing' && r.translation && !r.c.missingShortForms?.length)return false;
            if(filter==='grammar' && (r.agreement || r.number || r.c.facts.pronouns))return false;
            return [r.name,r.aliases,...Object.values(r.c.translations||{})].join(' ').toLocaleLowerCase().includes(query);
        });
        rows.sort((a,b)=>direction*a[order].localeCompare(b[order]) || a.name.localeCompare(b.name));
        for(const sort of by('table').querySelectorAll('[data-sort]'))
            sort.parentElement.setAttribute('aria-sort',sort.dataset.sort!==order?'none':direction===1?'ascending':'descending');
        const size=50;
        page=Math.min(page,Math.max(0,Math.ceil(rows.length/size)-1));
        const first=page*size;
        by('position').textContent=rows.length?(first+1)+'–'+Math.min(first+size,rows.length)+' / '+rows.length:i18n.t('cards.noMatch');
        by('prev').disabled=!page;by('next').disabled=first+size>=rows.length;
        by('list').replaceChildren(...rows.slice(first,first+size).map(r=>{
            const row=node('tr'), cell=node('td');
            const choose=()=>{if(mayLeave())openCard(r.c);};
            cell.append(button(r.name,choose));row.append(cell);
            row.onclick=e=>{if(!e.target.closest('button'))choose();};
            if(active?.id===r.c.id)row.setAttribute('aria-current','true');
            for(const v of [r.translation,r.aliases,r.agreement,r.number]){
                const cell=node('td',v||'—');cell.title=v;row.append(cell);
            }
            return row;
        }));
    }
    function close(){
        edited=false;active=collect=null;by('form').hidden=true;by('fields').replaceChildren();render();
    }
    function openCard(card) {
        close();active=card;by('form').hidden=false;by('delete').hidden=!card;
        const terms=Object.fromEntries(current.entries.map(t=>[t.source.toLowerCase(),t.target]));
        collect=editor(by('fields'),card,{terms,changed:()=>{edited=true;}});
        if(card?.missingShortForms?.length)by('fields').append(node('p',tr('short_form_glossary')+' '+card.missingShortForms.join(', ')));
        render();by('form').scrollTop=0;by('name').focus();
    }
    async function reload(reset=false) {
        const seq=++serial;
        data=null;close();exchangeReset();by('exchange').open=false;
        if(reset){page=0;by('find').value=by('filter').value='';}
        by('scope').textContent=current?.name || i18n.t('glossary.open_a_shared_glossary_or_create');
        by('content').hidden=by('new-shared').hidden=!current;by('new-shared').disabled=true;
        if(!current)return;
        const response=await fetchData(root+'/shared?'+new URLSearchParams(selected()));
        if(seq!==serial)return;
        data=response;by('new-shared').disabled=false;render();
    }
    async function save(deleting=false){
        if(!data || writing)return;
        const payload=deleting?{}:collect();
        if(!payload)return;
        if(deleting && !confirm(active.name+'\n'+tr('deleteShared')))return;
        const modifiesTerms=Object.keys(payload.termEdits||{}).length;
        if(modifiesTerms && dirty)throw Error(i18n.t('home.unsaved_changes'));
        writing=true;
        const seq=serial;
        try {
            const action=deleting?'delete':active?'save':'create';
            const result=await fetchData(root+'/shared/'+action+'?'+new URLSearchParams(selected()),
                post({id:active?.id,collection:data.collection,termRevision:data.sharedRevision,...payload}));
            if(seq!==serial)return;
            edited=false;
            if(modifiesTerms)await refreshTerms();
            if(seq!==serial)return;
            await reload();
            const saved=data?.cards.find(c=>c.id===result.id);
            if(saved)openCard(saved);
            status(tr('saved'));
        } finally {writing=false;}
    }
    by('new-shared').onclick=()=>{if(mayLeave())openCard(null);};
    by('close').onclick=()=>{if(mayLeave())close();};
    by('form').onsubmit=run(()=>save());
    by('delete').onclick=run(()=>save(true));
    by('refresh').onclick=run(async()=>{if(mayLeave())await reload();});
    by('find').oninput=by('filter').onchange=()=>{page=0;render();};
    by('prev').onclick=()=>{page--;render();};
    by('next').onclick=()=>{page++;render();};
    for(const sort of by('table').querySelectorAll('[data-sort]'))sort.onclick=()=>{
        direction=order===sort.dataset.sort?-direction:1;order=sort.dataset.sort;page=0;render();
    };
    async function refreshTerms(){
        if(!current || dirty)return;
        const before=current, fresh=await api('open',selected());
        if(current!==before || dirty)return;
        current=fresh;draft=fresh.entries.map(row=>({...row}));renderTerms();await refreshLibrary();
    }
    function tab(on) {
        if(!mayLeave())return;
        document.getElementById('character-panel').hidden=!on;
        document.getElementById('editor').hidden=on || !current;
        document.getElementById('welcome').hidden=on || !!current;
        by('tab').setAttribute('aria-pressed',String(on));by('terms').setAttribute('aria-pressed',String(!on));
        if(on)run(()=>reload(true))(); else {++serial;close();}
    }
    document.addEventListener('tolmach:language',()=>{
        if(visible()){render();if(!edited && !by('form').hidden)openCard(active);}
    });
    by('tab').onclick=()=>tab(true);by('terms').onclick=()=>tab(false);
    window.characterEditor={mayLeave,selectionChanged(){if(visible()){edited=false;tab(true);}}};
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
        tab(true);
    })();
})();
