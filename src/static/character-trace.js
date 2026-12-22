// Historical stage-one receipts are loaded locally, only on request.
window.characterTraceView=(()=>{
    const by=id=>document.getElementById(id), node=cardFields.node;
    const t=k=>i18n.t('trace.'+k), ch=k=>i18n.t('characters.'+k);
    const dialog=by('characterTrace'), index=by('traceIndex'), person=by('tracePerson'), detail=by('traceDetails');
    let job=null, data;
    function bind(id){
        job=id;
        if(dialog.open)dialog.close();
        by('openCharacterTrace').hidden=by('reviewCharacterTrace').hidden=!id;
    }
    function render(){
        const item=data.chunks[Number(index.value)-1], who=person.value;
        detail.replaceChildren();
        if(!item)return;
        const hits=item.included.filter(r=>!who || r.id===who);
        const omissions=item.omitted.filter(([id])=>!who || id===who);
        const attempts=item.attempts.map(a=>[t(a.state),a.http?'HTTP '+a.http:'',
            ['timeout','network','billing','empty','api_error','filtered','truncated'].includes(a.reason)?
                i18n.t('prepare.reason.'+a.reason):''].filter(Boolean).join(' · ')).join(' → ');
        detail.append(node('p',[item.chapter?'§ '+item.chapter:'',attempts||t(item.state),
            item.verified && item.block?t('verified'):'',item.matched===false?t('mismatch'):''].filter(Boolean).join(' · ')));
        if(who){
            const places=data.chunks.filter(c=>c.included.some(r=>r.id===who)).map(c=>c.index+1);
            function links(label,positions){
                const summary=node('details');
                summary.append(node('summary',label+' · '+positions.length));
                for(const position of positions){
                    const jump=node('button',String(position));
                    jump.type='button';
                    jump.onclick=()=>{index.value=position;render();};
                    summary.append(jump);
                }
                detail.append(summary);
            }
            links(t('included'),places);
            const reasons=new Map();
            for(const chunk of data.chunks){
                for(const reason of new Set(chunk.omitted.filter(([id])=>id===who).map(r=>r[1]))){
                    if(!reasons.has(reason))reasons.set(reason,[]);
                    reasons.get(reason).push(chunk.index+1);
                }
            }
            for(const [reason,positions] of reasons)links(t(reason),positions);
        }
        for(const hit of hits){
            const box=node('section');box.className='trace-result';
            box.append(node('strong',hit.form+(hit.occurrence?
                ' · '+i18n.t('trace.occurrence',{position:hit.occurrence}):'')));
            for(const f of hit.facts){
                const range=f.passage?ch('passage'):f.start && f.scope!=='book'?'§ '+f.start+'–'+f.end:t('wholeBook');
                box.append(node('p',[ch(f.field),cardFields.displayFact(f.field,f.value),t(f.origin),range].join(' · ')));
            }
            detail.append(box);
        }
        if(!hits.length && !['pending','empty'].includes(item.state))
            detail.append(node('p',who&&!omissions.length?t('unmatched'):t('none')));
        if(omissions.length){
            const why=node('details');why.open=!!who || !hits.length;
            why.append(node('summary',t('omitted')+' · '+omissions.length));
            for(const [id,reason,k,form] of omissions)
                why.append(node('p',[data.names[id],form,k?ch(k):'',t(reason)].filter(Boolean).join(' · ')));
            detail.append(why);
        }
        if(item.free!=null)detail.append(node('p',t('space')+' · '+(item.used||0)+' / '+Math.max(0,item.free)));
        if(item.window){
            const sources={'ollama.ps':t('running'),'ollama.model':t('configured'),'ollama.default':t('localDefault'),
                manual:t('manual'),openai:'OpenAI'};
            detail.append(node('p',i18n.t('trace.budgetInfo',{window:item.window,source:sources[item.windowSource]||t('estimated'),
                tokens:item.estimatedInput,bytes:item.inputBytes,reserve:item.outputReserve,removed:item.previousRemoved})));
        }
        if(item.block){
            const raw=node('details');
            raw.append(node('summary',item.verified?t('block'):t('reconstructed')),node('pre',item.block));
            detail.append(raw);
        }
    }
    async function open(at){
        const id=job;
        if(!id)return;
        try{
            const r=await fetch('/translations/'+id+'/character-context');
            if(!r.ok)throw Error();
            const result=await r.json();
            if(id!==job)return;
            data=result;
            const s=data.summary;
            by('traceSummary').textContent=[t('included')+' '+s.withHints+' / '+s.processed,
                t('snapshot')+' '+data.stamp,'v'+data.rules,t('stage')].join(' · ');
            person.replaceChildren(new Option(i18n.t('cards.all'),''),
                ...Object.entries(data.names).sort((a,b)=>a[1].localeCompare(b[1])).map(([k,v])=>new Option(v,k)));
            index.max=data.chunks.length;
            index.value=Math.max(1,Math.min(data.chunks.length,Number(at||0)+1));
            render();dialog.showModal();
        }catch{alert(ch('invalid'));}
    }
    function step(dir){
        let n=Number(index.value)-1;
        for(let i=0;i<data.chunks.length;i++){
            n=(n+dir+data.chunks.length)%data.chunks.length;
            if(!person.value || data.chunks[n].included.some(r=>r.id===person.value)){
                index.value=n+1;render();return;
            }
        }
    }
    by('tracePrev').onclick=()=>step(-1);
    by('traceNext').onclick=()=>step(1);
    index.oninput=person.onchange=render;
    document.addEventListener('tolmach:language',()=>{
        if(dialog.open && data){person.options[0].text=i18n.t('cards.all');render();}
    });
    by('openCharacterTrace').onclick=()=>open(0);
    by('reviewCharacterTrace').onclick=()=>open(selectedReviewChunkIndex);
    dialog.onclose=()=>{detail.replaceChildren();person.replaceChildren();data=null;};
    return {bind};
})();
