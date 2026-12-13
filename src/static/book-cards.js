// Review remains local to the selected book. Only explicit actions publish approved book records.
function bookCardsPanel({request, scope, edit, refresh}) {
    const by=id=>document.getElementById(id);
    const tr=k=>i18n.t('cards.'+k), character=k=>i18n.t('characters.'+k);
    const el=(tag,text)=>{const node=document.createElement(tag);node.textContent=text;return node;};
    const post=body=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const dialog=by('bookCardDialog'), detail=by('bookCardDetail'), actions=by('bookCardActions');
    let page=null, overview=null, key='', operation=false;
    const url=(suffix='')=>'/api/characters/books/'+encodeURIComponent(overview.book)+'/preparation'+suffix+
        '?'+new URLSearchParams({shared:sharedGlossaryName()});
    const filters=['all','confirmed','pending','inherited','aiApproved','partial','conflict','attention'];
    const agreementNames=new Map([
        ['Use feminine grammatical agreement where expressed.','feminine'],
        ['Use masculine grammatical agreement where expressed.','masculine'],
        ['Prefer natural neutral wording; personal gender is unspecified.','neutral'],
        ['Use collective agreement appropriate to the visible designation.','collective'],
        ['Use grammatical agreement with the visible designation of the device or object.','inanimate']
    ]);
    function displayFact(field,value) {
        const code=field==='agreement'?agreementNames.get(value):value;
        const values=field==='agreement'?['feminine','masculine','neutral','collective','inanimate']:
            field==='number'?['singular','plural','collective']:field==='identity'?['woman','man','nonbinary','unspecified','device','collective']:[];
        return values.includes(code)?character('v_'+code):value;
    }
    function run(action) {
        return async()=>{
            if(operation)return;
            operation=true;
            try { await action(); } catch(error){alert(error.message);}
            finally {operation=false;}
        };
    }
    function open(title) {
        by('bookCardHeading').textContent=title;
        actions.replaceChildren();detail.replaceChildren();
        if(!dialog.open)dialog.showModal();
    }
    function action(label,fn,disabled=false) {
        const button=el('button',label);button.type='button';button.disabled=disabled;
        button.onclick=run(fn);actions.append(button);return button;
    }
    function entry(label,node) {
        const wrap=el('label',label+' ');wrap.append(node);detail.append(wrap);return node;
    }
    function field(label,value,multi=false) {
        const n=document.createElement(multi?'textarea':'input');n.value=value;
        return entry(label,n);
    }
    function select(label,values) {
        const n=document.createElement('select');
        values.forEach(([v,l])=>n.add(new Option(l,v)));return entry(label,n);
    }
    function tags(group,card) {
        if(group) return ['pending',...(group.issues.length?['attention']:[]),...(group.issues.includes('conflict')?['conflict']:[])];
        return [card.inherited?'inherited':card.verified?'aiApproved':'confirmed',...(card.partial?['partial']:[]),...(!card.inherited?[card.linked?'linked':'localCard']:[]),
            ...(card.additions?['additions']:[]),...(card.conflicts || card.bindingConflict?['conflict','attention']:[])];
    }
    async function submit(groups,kind,extra={}) {
        if(key!==scope() || !page)throw Error(character('stale'));
        await request(url('/cards'),post({collection:page.collection,job:page.job,action:kind,
            items:Object.fromEntries(groups.map(g=>[g.id,g.etag])),...extra}));
        dialog.close();refresh();
    }
    function evidence(card) {
        const box=document.createElement('details');
        box.append(el('summary',character('quote')+' · '+card.evidence.length));
        for(const q of card.evidence) {
            const line=el('button','§ '+q.chapter+' · '+q.offset+' · '+q.quote);line.type='button';
            line.onclick=run(async()=>{
                if(key!==scope())throw Error(character('stale'));
                const data=await request('/api/characters/books/'+overview.book+'/chapter/'+q.chapter);
                const source=el('blockquote',''), chars=Array.from(data.text);
                const end=q.offset+Array.from(q.quote).length;
                source.append(chars.slice(Math.max(0,q.offset-160),q.offset).join(''),el('mark',q.quote),chars.slice(end,end+160).join(''));
                line.after(source);line.disabled=true;
            });box.append(line);
        }
        detail.append(box);
    }
    function show(group,card,pending=[]) {
        open([card.name,group?.translation || card.translations?.[card.name]].filter(Boolean).join(' · '));
        detail.append(el('p',tags(group,card).map(tr).join(' · ')));
        const locked=overview.locked;
        let name,aliases;
        const values={};
        if(group) {
            name=field(character('name'),card.name);aliases=field(character('aliases'),card.aliases.join('\n'),true);
        } else if(card.aliases.length) detail.append(el('p',card.aliases.join(' · ')));
        for(const [k,f] of Object.entries(card.facts)) {
            const label=character(k)+(f.from?' · § '+f.from+'–'+f.to:'');
            if(group)values[k]=field(label,displayFact(k,f.value));
            else detail.append(el('p',label+' · '+displayFact(k,f.value)));
        }
        const scoped=[];
        for(const f of card.scopedForms || []) {
            const info='§ '+f.chapter+' · '+f.form+' · '+f.quote;
            if(group) {
                const check=document.createElement('input');check.type='checkbox';check.checked=true;
                entry(info,check);scoped.push([f,check]);
            } else detail.append(el('p',info));
        }
        if(group?.hints?.length)detail.append(el('p',tr('lookupHints')+' · '+group.hints.join(' · ')));
        if(group?.issues.length)detail.append(el('p',group.issues.map(tr).join(' · ')));
        for(const fact of group?.questions || []) {
            detail.append(el('p',[tr('attention'),character(fact.field),displayFact(fact.field,fact.value),'§ '+fact.chapter].join(' · ')),
                          el('blockquote',fact.quote));
        }
        for(const row of group?.differences || []) {
            detail.append(el('p',[character(row.field==='alias'?'aliases':row.field),displayFact(row.field,row.previous),displayFact(row.field,row.value),'§ '+row.chapter].filter(Boolean).join(' · ')),
                          el('blockquote',row.quote));
        }
        for(const link of group?.links || [])detail.append(el('p',link.reason),el('blockquote',link.previous.quote),el('blockquote',link.current.quote));
        if(group?.advice) {
            const a=group.advice;
            detail.append(el('p',(group.choices.find(c=>c.id===a.target)?.name || tr('unresolved'))+' · '+a.reason));
            a.quotes.forEach(q=>detail.append(el('blockquote',q)));
        }
        if(!group && !['agreement','pronouns','number'].some(k=>card.facts[k]))detail.append(el('p',tr('noGrammar')));
        evidence(card);
        if(pending.length){
            detail.append(el('h3',tr('pendingAdditions')));
            for(const g of pending){
                const summary=[...new Set([...Object.keys(g.card.facts),...g.differences.map(x=>x.field)])].map(k=>character(k));
                const button=el('button',[g.name,...summary].join(' · '));
                button.type='button';button.onclick=()=>{show(g,g.card);action(tr('appliedFacts'),()=>show(null,card,pending));};
                detail.append(button);
            }
        }
        if(group) {
            const candidates=group.contextual && !group.choices.length
                ? page.cards.filter(c=>!c.parent && !c.bindingConflict) : group.choices;
            const choice=group.issues.includes('ambiguous') && candidates.length?select(character('prep_target'),[
                ['','—'],...(group.contextual?[]:[['new',character('new')]]),...candidates.map(c=>[c.id,c.name+' · '+c.id.slice(0,8)])]):null;
            function editedCard() {
                const revised={...card,name:name.value.trim(),aliases:aliases.value.split('\n').map(s=>s.trim()).filter(Boolean),
                    scopedForms:scoped.filter(([f,check])=>check.checked).map(([f])=>f),nameScoped:card.nameScoped && name.value.trim()===card.name,facts:{}};
                for(const [k,input] of Object.entries(values)){
                    const v=input.value.trim(), original=card.facts[k];
                    if(v)revised.facts[k]={...original,value:v===displayFact(k,original.value)?original.value:v};
                }
                return revised;
            }
            action(i18n.t('glossary.save'),()=>submit([group],'edit',{card:editedCard()}),locked);
            action(character('accept_proposal'),async()=>{
                if(choice && !choice.value)throw Error(character('prep_target'));
                await submit([group],'accept',{card:editedCard(),resolve:true,target:choice?.value==='new'?null:choice?.value});
            },locked || group.contextual && !candidates.length);
            if(group.issues.length)action(tr('verifyOne'),()=>verify(group.id),locked || overview.busy);
            action(character('prep_reject'),()=>submit([group],'reject'),locked);
        } else if(!card.inherited) {
            action(tr('editCard'),()=>edit({card:card.id}),locked);
            if(page.collection && !card.excluded && !card.parent)
                action(tr(card.sharedId?'updateOne':'addOne'),()=>publish(card.id),locked);
            if(card.conflicts)detail.append(el('p',card.conflicts.map(character).join(' · ')));
            if(card.sharedId)action(tr('sharedCard'),()=>edit({card:card.sharedId}));
            action(i18n.t('portable.remove_2'),async()=>{
                if(!confirm(card.name+' · '+tr('deleteLocal')))return;
                await request('/api/characters/books/'+overview.book+'/delete',post({id:card.id,revision:page.revision}));
                dialog.close();refresh();
            },locked);
        }
    }
    function render() {
        const filter=by('cardFilter'),saved=filter.value;
        filter.replaceChildren(...filters.map(k=>new Option(tr(k),k)));filter.value=saved || 'all';
        const list=by('bookCardList'), query=by('cardQuery').value.toLocaleLowerCase();
        list.replaceChildren();
        const groups=page?.groups || [];
        const cards=page?.cards || [];
        const identities=new Set(cards.map(c=>c.id)), attached=new Map(), all=[];
        for(const g of groups){
            const id=g.target;
            if(identities.has(id)){
                if(!attached.has(id))attached.set(id,[]);
                attached.get(id).push(g);
            } else all.push({group:g,card:g.card,pending:[]});
        }
        for(const card of cards)all.push({group:null,card,pending:attached.get(card.id)||[]});
        for(const {group:g,card:c,pending} of all){
            const status=[...new Set([...tags(g,c),...pending.flatMap(p=>tags(p,p.card))])];
            const translated=g?.translation || c.translations?.[c.name];
            const forms=[...new Set([c,...pending.map(p=>p.card)].flatMap(x=>[...x.aliases,...(x.scopedForms||[]).map(s=>s.form)]))];
            const names=[c.name,translated,...pending.flatMap(p=>[p.name,p.translation]),...forms];
            if(filter.value!=='all' && !status.includes(filter.value) || !names.join(' ').toLocaleLowerCase().includes(query))continue;
            const button=el('button',[c.name,translated].filter(Boolean).join(' → '));button.type='button';
            const grammar=['agreement','pronouns','number'].filter(k=>c.facts[k]).map(k=>displayFact(k,c.facts[k].value));
            button.append(el('small',[...status.map(tr),...grammar,...forms.slice(0,3)].filter(Boolean).join(' · ')));
            button.onclick=()=>show(g,c,pending);list.append(button);
        }
        if(!list.children.length)list.append(el('p',tr(all.length?'noMatch':'empty')));
        by('acceptBookCards').disabled=overview?.locked || !groups.some(g=>!g.issues.length);
        by('verifyBookCards').disabled=!groups.length || overview?.locked || overview?.busy;
        by('verificationReports').hidden=!page?.reports?.length;
        for(const id of ['compareBookCards','pullBookCards','publishBookCards'])by(id).disabled=!page?.collection;
        by('publishBookCards').disabled=!page?.collection || !overview?.book || overview.locked || overview.busy;
        by('addBookCard').disabled=overview?.locked || !(overview?.book || selectedFile || by('textInput')?.value.trim());
    }
    async function load(value,newKey,isCurrent) {
        const samePoll=value?.book && value.book===overview?.book && value.state===overview.state &&
            ['running','pausing'].includes(value.state) && newKey===key;
        overview=value;
        if(samePoll && page)return;
        if(!value?.book){
            const shared=value?.collection && await request('/api/characters/shared?'+new URLSearchParams({...sharedGlossaryPair(),name:sharedGlossaryName()}));
            if(!isCurrent())return;
            page=shared?{cards:shared.cards,groups:[],collection:shared.collection.id}:null;key=newKey;render();return;
        }
        const response=await request(url('/cards'));
        if(!isCurrent())return;
        page=response;key=newKey;render();
    }
    function clear() {page=overview=null;key='';dialog.close();render();}
    by('closeBookCard').onclick=()=>dialog.close();
    by('cardFilter').onchange=render;by('cardQuery').oninput=render;
    by('addBookCard').onclick=run(()=>edit({add:'1'}));
    by('acceptBookCards').onclick=()=>{
        const ready=page.groups.filter(g=>!g.issues.length);
        open(tr('acceptAll'));
        detail.append(el('p',ready.map(g=>g.name).join(' · ')));
        const remaining=page.groups.filter(g=>g.issues.length);
        if(remaining.length)detail.append(el('p',tr('attention')+' ('+remaining.length+') · '+remaining.map(g=>g.name).join(' · ')));
        action(character('accept_proposal')+' ('+ready.length+')',()=>submit(ready,'accept'));
    };
    by('compareBookCards').onclick=run(async()=>{
        const shared=await request('/api/characters/shared?'+new URLSearchParams({...sharedGlossaryPair(),name:sharedGlossaryName()}));
        if(shared.collection.id!==page.collection)throw Error(character('stale'));
        open(tr('compare'));
        for(const [label,cards] of [[character('book'),page.cards.filter(c=>!c.inherited)],[sharedGlossaryName(),shared.cards]]) {
            detail.append(el('h3',label));
            for(const c of cards)detail.append(el('p',[c.name,...c.aliases,...Object.values(c.facts).map(f=>f.value)].join(' · ')));
            if(!cards.length)detail.append(el('p',tr('empty')));
        }
    });
    by('pullBookCards').onclick=run(async()=>{by('cardFilter').value='inherited';refresh();});
    async function publish(id){
        const initial=key, source=overview.book;
        if(initial!==scope())throw Error(character('stale'));
        const failed=await flushWorkspaceGlossarySave();
        if(initial!==scope() || source!==overview?.book || failed && failed===workspaceGlossaryContext)throw Error(character('stale'));
        const report=await request(url('/publish'),post({id,revision:page.revision,
            collection:{id:page.collection,revision:page.collectionRevision}}));
        if(initial!==scope() || source!==overview?.book)return;
        open(tr('publish'));
        detail.append(el('p',i18n.t('cards.report',{...report,conflicts:report.conflicts.length})));
        for(const issue of report.conflicts){
            const row=el('p',[issue.name,...issue.fields.map(character)].join(' · '));
            for(const [target,label] of [[issue.id,'localCard'],[issue.sharedId,'sharedCard']]){
                if(!target)continue;
                const button=el('button',tr(label));button.type='button';
                button.onclick=run(()=>edit({card:target}));row.append(' ',button);
            }
            detail.append(row);
        }
        refresh();
    }
    by('publishBookCards').onclick=run(()=>publish());
    async function verify(only=null) {
        const initial=key, expectedJob=page?.job;
        const config=characterVerificationSettings();
        const {apiKey,...settings}=config;
        const preview=await request(url('/verification/preview'),post({...settings,only}));
        if(initial!==scope() || expectedJob!==page?.job)return;
        open(tr('verify'));
        detail.append(el('p',preview.provider+' · '+preview.model),el('p',i18n.t('cards.verifyPlan',preview)));
        if(config.provider!=='ollama' && preview.requests)detail.append(el('p',tr('externalCheck')));
        if(preview.reason)detail.append(el('p',characterPreparationReason(preview.reason)));
        if(preview.saved)action(tr('savedOnly'),async()=>{
            if(initial!==scope() || expectedJob!==page?.job)throw Error(character('stale'));
            await request(url('/verification/start'),post({...settings,only,localOnly:true,localCurrent:preview.localCurrent,collection:preview.collection,stamp:preview.localStamp}));
            dialog.close();refresh();
        }).id='applySavedVerification';
        if(preview.retry)detail.append(el('p',character('retry_decision')));
        action(tr('verify'),async()=>{
            if(initial!==scope() || expectedJob!==page?.job)throw Error(character('stale'));
            await request(url('/verification/start'),post({...config,only,stamp:preview.stamp,collection:preview.collection,
                confirmExternal:config.provider!=='ollama',retry:preview.retry}));
            dialog.close();refresh();
        },!preview.requests).id='confirmBookVerification';
    }
    by('verifyBookCards').onclick=run(()=>verify());
    by('verificationReports').onclick=()=>{
        open(tr('reports'));
        for(const item of page.reports){
            const report=item.report,box=el('details','');
            box.append(el('summary',i18n.t('cards.verifyCounts',report)));
            for(const [code,count] of Object.entries(report.issues||{}))box.append(el('p',characterPreparationReason(code)+' · '+count));
            if(report.withGrammar!=null)box.append(el('p',i18n.t('cards.grammarCounts',report)));
            if(item.state==='undone')box.append(el('p',tr('undone')));
            if(report.input!=null || report.output!=null)box.append(el('p',i18n.t('home.glossary_api_usage',{input:report.input??'—',output:report.output??'—'})));
            const log=el('section','');
            box.append(log);
            let loading=false,loaded=false;
            const reportUrl=url('/verification/'+encodeURIComponent(item.id)+'/report');
            box.ontoggle=async()=>{
                if(!box.open || loading || loaded)return;
                loading=true;
                try {
                    const data=await request(reportUrl);
                    log.replaceChildren();
                    for(const d of data.decisions){
                        const change=d.before!==d.after?displayFact(d.field,d.before)+' → '+displayFact(d.field,d.after):'';
                        log.append(el('p',[d.name,tr('decision_'+d.action),'§ '+d.chapter,change,
                            d.technical?characterPreparationReason(d.technical):d.reason==='identity_link'?character('identity_link'):d.reason==='evidence'?character('evidence'):d.reason==='conflict'?tr('conflict'):d.reason].filter(Boolean).join(' · ')));
                        if(d.proof)log.append(el('blockquote',d.proof));
                        for(const fact of d.grammar||[]){
                            log.append(el('p',[character(fact.field),displayFact(fact.field,fact.value),
                                fact.applied?tr('appliedFacts'):tr('attention'),fact.applied?fact.reason:characterPreparationReason(fact.reason)].filter(Boolean).join(' · ')));
                            if(fact.quote)log.append(el('blockquote','§ '+fact.chapter+' · '+fact.quote));
                        }
                    }
                    loaded=true;
                } catch(error){log.textContent=error.message;} finally{loading=false;}
            };
            if(['completed','completed_with_issues'].includes(item.state)){
                const undo=el('button',tr('undo'));undo.disabled=overview.locked || overview.busy;
                undo.onclick=run(async()=>{
                    if(!confirm(tr('undo')+'?'))return;
                    await request(url('/verification/undo'),post({job:item.id}));
                    dialog.close();refresh();
                });box.append(undo);
            }
            detail.append(box);
        }
    };
    return {load,clear,render,counts:()=>({groups:page?.groups?.length??0,conflicts:page ?
        page.groups.filter(g=>g.issues.includes('conflict')).length + page.cards.filter(c=>c.conflicts).length : 0})};
}
