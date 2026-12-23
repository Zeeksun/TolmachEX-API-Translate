// Read only the counts for the selected book and glossary. Registration and model calls require a click.
(() => {
    const by = id => document.getElementById(id);
    const start = by('prepareCharacters');
    const review = by('openCharacterCards');
    const toggle=by('useCharacterCards');
    let savedMode=tolmachPrefs.getItem('useCharacterCards')==='true';
    let loaded=null, disconnected=false;
    toggle.checked=savedMode;
    let serial = 0, timer, current = null, currentKey = null, submitting = false;
    const scope = () => new URLSearchParams({...sharedGlossaryPair(), shared:sharedGlossaryName(),
        fingerprint:selectedDocumentFingerprint || ''});
    async function request(url, init) {
        const response = await fetch(url,init);
        const data = await response.json();
        if (!response.ok) {
            const code = data.error_code || 'invalid';
            throw Error(characterPreparationReason(code));
        }
        return data;
    }
    const panel=bookCardsPanel({request,scope:()=>scope().toString(),edit:options=>action(false,options),refresh:changed});
    const apiModels=new Map();
    function modelChoices() {
        const source=by('generalInstructModel');
        const local=Array.from(source.options).filter(o=>o.value && !/:cloud$|translategemma/i.test(o.value));
        for(const role of ['characterExtractor','characterReviewer']){
            const select=by(role), prep=role==='characterExtractor', list=by(role+'Local'), info=by(role+'Info');
            const saved=tolmachPrefs.getItem(role);
            const provider=getFrontierProvider();
            const model=prep ? tolmachPrefs.getItem('glossaryApiModel') || 'gpt-6-luna'
                : tolmachPrefs.getItem('frontierModel:'+provider) || apiModels.get(provider) || i18n.t('settings.provider_default');
            const effort=tolmachPrefs.getItem((prep?'glossary':'frontier')+'ApiReasoningEffort') || 'auto';
            const useApi=prep ? tolmachPrefs.getItem('glossaryBackend')==='custom_api'
                : Boolean(tolmachPrefs.getItem('frontierProvider'));
            const localName=local.find(o=>o.value===source.value)?.value || local[0]?.value;
            const selected=saved || (useApi || !localName?'api':'ollama:'+localName);
            const chosen=selected.startsWith('ollama:')?selected.slice(7):localName;
            select.replaceChildren(new Option('API','api'),new Option('Ollama','ollama'));
            select.value=selected==='api'?'api':'ollama';
            select.options[1].disabled=!local.length;
            list.replaceChildren(...local.map(o=>new Option(o.value,o.value)));
            if(chosen && !local.some(o=>o.value===chosen)) {
                const missing=new Option(chosen+' · '+i18n.t('cards.unavailable'),chosen);
                missing.disabled=true;list.add(missing);
            }
            list.value=chosen || '';
            info.textContent=[prep?'API':provider,model,effort==='auto'?i18n.t('settings.provider_default'):effort].join(' · ')+' ⚙';
            list.hidden=select.value==='api';info.hidden=!list.hidden;
            select.onchange=list.onchange=()=>{
                if(select.value==='ollama' && list.selectedOptions[0]?.disabled && localName)list.value=localName;
                try {tolmachPrefs.setItem(role,select.value==='api'?'api':'ollama:'+list.value);}
                catch(error){alert(error.message);}
                modelChoices();render();
            };
        }
    }
    const modelList=by('generalInstructModel');
    new MutationObserver(modelChoices).observe(modelList,{childList:true});
    modelList.addEventListener('change',modelChoices);
    modelChoices();
    fetch('/frontier-providers').then(r=>r.json()).then(({providers})=>{
        for(const p of providers)apiModels.set(p.id,p.model);
        modelChoices();
    }).catch(()=>{}); // A temporary failure must not change the selected source.
    let preparationClock;
    function renderPreparationDetail() {
        clearTimeout(preparationClock);
        const stage = watchedPreparation;
        if (stage?.state !== 'running') return;
        const parts = [], cp = stage.checkpoint, usage = stage.glossary_api_usage;
        if (cp?.excerpt_total) parts.push(cp.excerpts+' / '+cp.excerpt_total);
        if (stage.started_at) {
            const elapsed = Math.max(0, Math.floor(Date.now()/1000)-stage.started_at);
            parts.push(Math.floor(elapsed/60)+':'+String(elapsed%60).padStart(2,'0'));
            preparationClock = setTimeout(renderPreparationDetail, 1000);
        }
        if (usage) parts.push(i18n.t('home.glossary_api_usage',{input:usage.input_tokens,output:usage.output_tokens}));
        by('operationDetail').textContent = parts.join(' · ');
    }
    function render() {
        const shared = sharedGlossaryName();
        i18n.write(by('characterCollection'), shared ? i18n.message('characters.home_collection',{name:shared})
            : i18n.message('characters.local'));
        const state = current?.state;
        const verification=current?.verification;
        const running = [state,verification?.state].some(s=>s==='running' || s==='pausing');
        const lockedTranslation=loaded?.id===currentTranslationId && (loaded.running || ['paused','stage1_completed','in_progress'].includes(loaded.status));
        toggle.disabled=disconnected || submitting || liveStreamAttached || lockedTranslation || !!current?.locked || running || !current;
        toggle.checked=lockedTranslation ? Boolean(loaded.character_status) : Boolean(current?.locked || savedMode);
        by('characterWorkspace').inert=!toggle.checked;
        by('characterExtractor').disabled=!toggle.checked || running || submitting || state==='completed';
        by('characterReviewer').disabled=!toggle.checked || running || submitting;
        by('characterModel').hidden=!running;
        review.inert=!toggle.checked;
        const active=verification && ['running','pausing'].includes(verification.state)?verification:current?.progress;
        by('characterModel').textContent=[i18n.t('settings.model_name'),active?.provider,active?.model,active?.effort].filter(Boolean).join(' · ');
        start.disabled = !toggle.checked || submitting || !current || current.locked || running || state === 'completed'
            || !(current.book || selectedFile || by('textInput')?.value.trim());
        if(current) {
            const counts=panel.counts();
            const groups=state==='completed'?counts.groups:0;
            by('characterCounts').textContent=i18n.t('characters.home_status',{
                state:i18n.t('characters.prep_'+state),cards:counts.cards??current.cards,pending:groups})+' · '+i18n.t('cards.conflict')+' '+counts.conflicts;
            by('seriesCounts').textContent=shared?i18n.t('cards.series',{terms:current.terms,cards:current.series}):'';
        } else by('seriesCounts').textContent='';
        const terms=watchedPreparation?.state==='running';
        start.disabled=start.disabled || terms || !!current?.busy;
        const p=verification || current?.progress;
        const operationState=verification?.state || state;
        const show=terms || p?.job;
        by('bookOperation').hidden=!show;
        by('pauseBookCards').hidden=!running || terms;
        if(show) {
            const meter=by('operationMeter'),parts=[];
            by('operationName').textContent=terms?i18n.t('prepare.stage.'+watchedPreparation.stage):i18n.t(verification && !running?'cards.lastCheck':verification?.mode==='unresolved'?'cards.repeat':verification?'cards.verify':'cards.title');
            if(terms && Number.isFinite(watchedPreparation.progress)) meter.value=watchedPreparation.progress;
            else if(!terms && p.total) meter.value=100*p.done/p.total;
            else meter.removeAttribute('value');
            if(terms) {
                renderPreparationDetail();
            } else {
                parts.push(verification && operationState==='undone'?i18n.t('cards.undone'):i18n.t('characters.prep_'+operationState),p.done+' / '+p.total);
                if(verification)parts.push(i18n.t('cards.checked',{count:p.checked}));
                if(operationState==='running' && p.stage)parts.push(i18n.t('cards.'+p.stage));
                if(p.reason)parts.push(characterPreparationReason(p.reason));
                if(p.uncertain)parts.push(i18n.t('characters.retry_decision'));
                if(disconnected)parts.push(i18n.t('log.reconnecting'));
                if(p.elapsed!=null)parts.push(Math.floor(p.elapsed/60)+':'+String(p.elapsed%60).padStart(2,'0'));
                if(p.input!=null || p.output!=null)parts.push(i18n.t('cards.tokens',{input:p.input??'—',output:p.output??'—'}));
                by('operationDetail').textContent=parts.join(' · ');
            }
        }
        const rail=by('characterRail');
        rail.hidden=terms || !p?.job || !!currentJobId || liveStreamAttached || !!currentTranslationId;
        if(!rail.hidden) {
            rail.querySelector('progress').value=by('operationMeter').value;
            rail.querySelector('p').textContent=by('operationDetail').textContent;
        }
        setPrepareEnabled(Boolean(selectedFile || by('textInput')?.value.trim()));
    }
    async function refresh(seq, key) {
        try {
            const result = await request('/api/characters/overview?' + key);
            if (seq !== serial || key !== scope().toString()) return;
            disconnected=false;
            current = result;
            currentKey = key;
            if(result.collection && selectedDocumentFingerprint)tolmachPrefs.setItem(sharedGlossaryStorageKey()+':id:'+selectedDocumentFingerprint,result.collection);
            await panel.load(result,key,()=>seq===serial && key===scope().toString());
            if(seq!==serial || key!==scope().toString())return;
            render();
            if (result.busy || ['running','pausing'].includes(result.state)) timer = setTimeout(()=>refresh(seq,key),1500);
        } catch (error) {
            if (seq !== serial) return;
            disconnected=true;
            render(); toggle.disabled=true; start.disabled=true;
            by('characterCounts').textContent=i18n.t('log.reconnecting');
            timer=setTimeout(()=>refresh(seq,key),5000);
        }
    }
    function changed() {
        const seq = ++serial, key = scope().toString();
        clearTimeout(timer);
        // A click can give the window focus before the button receives the click event.
        // Keep a valid view for the same scope while refreshing it in the background.
        if (key !== currentKey) {
            disconnected=false;
            current = null; panel.clear(); by('characterCounts').textContent = ''; render();
        }
        timer = setTimeout(()=>refresh(seq,key),100);
    }
    by('generalInstructModel').addEventListener('change',render);
    toggle.addEventListener('change',()=>{
        if(toggle.disabled){render();return;}
        try { tolmachPrefs.setItem('useCharacterCards',String(toggle.checked)); savedMode=toggle.checked; }
        catch(e){alert(e.message);}
        render();
    });
    window.characterHome = {changed,render,loadedTranslation(t){loaded=t;render();},busy:()=>Boolean(current?.busy && watchedPreparation?.state!=='running')};
    by('pauseBookCards').onclick=async()=>{
        const op=current?.verification || current?.progress;
        if(!op?.job)return;
        try{await request('/api/characters/books/'+current.book+'/preparation/'+(current.verification?'verification/':'')+'pause?'+new URLSearchParams({shared:sharedGlossaryName()}),
            {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({collection:current.collection,job:op.job})});changed();}
        catch(e){alert(e.message);}
    };
    by('sharedGlossaryName').addEventListener('input',changed);
    by('textInput')?.addEventListener('input',changed);
    window.addEventListener('pageshow',changed);
    window.addEventListener('focus',changed);
    document.addEventListener('tolmach:language',()=>{panel.render();render();});

    async function action(prepare,options={}) {
        if (submitting || !toggle.checked) return;
        const selection = selectedFile, pasted = by('textInput')?.value;
        const file = selection || fileFromPastedText();
        const key = scope().toString();
        const same = () => key === scope().toString() && selectedFile === selection && (selection || pasted === by('textInput')?.value);
        submitting = true; render();
        try {
            const overview = await request('/api/characters/overview?' + key);
            if (!same()) return;
            let book = overview.book;
            if (!book && file) {
                const form = new FormData();
                form.append('file',file);
                for (const [name,value] of Object.entries(sharedGlossaryPair())) form.append(name,value);
                book = (await request('/api/characters/books',{method:'POST',body:form})).id;
                if (!same()) return;
            }
            if (!prepare) {
                const failedDraft = await flushWorkspaceGlossarySave();
                if (!same()) return;
                if (failedDraft && failedDraft === workspaceGlossaryContext) throw Error(i18n.t('prepare.reason.storage'));
                if(!book)return;
                const view=overview.book?overview:await request('/api/characters/overview?'+key);
                if(!same() || view.book!==book)throw Error(i18n.t('characters.stale'));
                await panel.load(view,key,same);
                if(same())panel.editLocal(options);
                return;
            }
            if (!book || overview.locked || ['running','pausing','completed'].includes(overview.state)) return;
            const url = '/api/characters/books/' + encodeURIComponent(book) + '/preparation';
            const query = '?' + new URLSearchParams({shared:sharedGlossaryName()});
            const preparation = await request(url + query);
            if (!same() || ['running','pausing','completed'].includes(preparation.state)) return;
            const body = await characterPreparationRequest(overview.collection,preparation,by('generalInstructModel').value);
            if (body && same()) await request(url + '/start' + query,{method:'POST',headers:{'Content-Type':'application/json'},
                body:JSON.stringify(body)});
        } catch (error) {
            if (same()) alert(error.message);
        } finally { submitting = false; render(); changed(); }
    }
    start.addEventListener('click',()=>action(true));
    review.addEventListener('click',()=>panel.review());
    changed();
})();
