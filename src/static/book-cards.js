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
    const filters=['all','confirmed','pending','inherited','aiApproved','partial','conflict','attention','optional'];
    const {displayFact,button}=cardFields;
    let dirty=false, queue=null;
    const mayLeave=()=>!dirty || confirm(i18n.t('glossary.discard_all_unsaved_changes_in_this'));
    const collection=()=>page.collection?{id:page.collection,revision:page.collectionRevision}:null;
    const localUrl=()=>'/api/characters/books/'+encodeURIComponent(overview.book);
    const visibleCards=()=>page?.cards.filter(c=>!c.inherited || !c.parent) || [];
    const resetExchange=characterExchange({fetchData:request,post,run,mayLeave,status:alert,
        exchangeScope:()=>new URLSearchParams({book:overview.book}),
        reload:()=>{dialog.close();refresh();}});
    function checkScope(){
        if(key!==scope() || !overview?.book || !page)throw Error(character('stale'));
    }
    function review(){
        queue=null;
        if(!page?.groups.some(g=>!g.optionalOnly)){
            by('cardFilter').value='all';by('cardQuery').value='';render();by('cardQuery').focus();return;
        }
        queue=new Set();
        next();
    }
    function next(){
        const group=page.groups.find(g=>!g.optionalOnly && !queue.has(g.id));
        if(!group){
            queue=null;dialog.close();return;
        }
        show(group,group.card);
        by('bookCardHeading').prepend((page.groups.filter(g=>!g.optionalOnly && !queue.has(g.id)).length)+' · ');
        action(character('skip'),()=>{queue.add(group.id);next();});
    }
    async function afterDecision(){
        if(queue){
            const initial=key;
            const response=await request(url('/cards'));
            if(initial!==scope() || !queue)return;
            page=response;render();next();
        } else dialog.close();
        refresh();
    }
    async function witness(g,q,decision) {
        checkScope();
        await request(url('/witness'),post({revision:page.revision,job:page.job,collection:collection(),
            proposal:g.id,etag:g.etag,witness:q.witness,decision}));
        await afterDecision();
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
        dirty=false;by('char-exchange').hidden=true;
        by('bookCardHeading').textContent=title;
        dialog.scrollTop=detail.scrollTop=0;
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
        if(group?.optionalOnly)return ['optional'];
        if(group) return ['pending',...(group.issues.length?['attention']:[]),...(group.issues.includes('conflict')?['conflict']:[])];
        return [card.inherited?'inherited':card.verified?'aiApproved':'confirmed',...(card.partial?['partial']:[]),...(!card.inherited?[card.linked?'linked':'localCard']:[]),
            ...(card.additions?['additions']:[]),...(card.conflicts || card.bindingConflict?['conflict','attention']:[])];
    }
    async function submit(groups,kind,extra={}) {
        if(key!==scope() || !page)throw Error(character('stale'));
        await request(url('/cards'),post({collection:page.collection,job:page.job,action:kind,
            items:Object.fromEntries(groups.map(g=>[g.id,g.etag])),...extra}));
        await afterDecision();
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
    function reviewReason(reason) {
        if(reason==='conflict')return tr('conflict');
        if(reason==='draftReview')return tr('draftReview');
        if(['ambiguous_owner','unproven_link','unconfirmed_target','part_conflict','different_people',
            'protected','context_limit','identity_link','evidence'].includes(reason))return character(reason);
        return reason;
    }
    function effective(facts,box) {
        if(!facts)return;
        const view=el('section');view.className='trace-result';
        view.append(el('strong',tr('effective')));
        for(const [k,f] of Object.entries(facts)){
            if(k==='identity')continue;
            const range=f.outsideOnly?tr('outside'):f.passage?character('passage'):
                f.start && f.scope!=='book'?'§ '+f.start+'–'+f.end:character('book');
            view.append(el('p',[character(k),displayFact(k,f.value),i18n.t('trace.'+f.origin),range,
                f.outside?tr('outside')+' · '+displayFact(k,f.outside):''].filter(Boolean).join(' · ')));
        }
        if(view.children.length===1)view.append(el('p',tr('noGrammar')));
        box.append(view);
    }
    function show(group,card,pending=[]) {
        open([card.name,group?.translation || card.translations?.[card.name] || card.localTranslation].filter(Boolean).join(' · '));
        detail.append(el('p',tags(group,card).map(tr).join(' · ')));
        const partial=!!group?.current;
        const questions=!!(group?.questions?.length || group?.disputes?.length);
        const prior=partial?page.cards.find(c=>c.id===group.target):null;
        effective(group?.current || card.effective,detail);
        if(card.collective)detail.append(el('p',tr('collective')));
        if(group?.reviewReason)detail.append(el('p',group.reviewReason==='conflict'?tr('reviewValue'):reviewReason(group.reviewReason)));
        if(group?.explanation && group.explanation!==group.reviewReason)detail.append(el('p',group.explanation));
        for(const [k,f] of Object.entries(group?.suggestion||{}))
            detail.append(el('p',[tr('suggested'),character(k),displayFact(k,f.value),character(f.scope||'book')].join(' · ')));
        if(partial)detail.append(el('h3',questions?tr('witnessDecision'):tr('pendingAdditions')));
        const locked=overview.locked;
        let name,aliases;
        for(const k of card.muted||[])detail.append(el('p',character(k)+' · '+tr('mute')));
        const values={},choices={},selection={};
        if(group && !partial) {
            name=field(character('name'),card.name);aliases=field(character('aliases'),card.aliases.join('\n'),true);
        } else if(card.aliases.length) detail.append(el('p',card.aliases.join(' · ')));
        for(const [k,f] of Object.entries(card.facts)) {
            const label=character(k)+(f.scope==='book'?' · '+character('book'):f.from?' · § '+f.from+'–'+f.to:'')+(f.override?' · '+character('override'):'')+(f.spans?' · '+character('passage'):'');
            if(k==='identity' && !group){
                const box=el('details','');box.append(el('summary',character('additional')),el('p',label+' · '+displayFact(k,f.value)));
                detail.append(box);continue;
            }
            if(group){
                if(partial && prior?.facts[k]){
                    detail.append(el('p',[character(k),displayFact(k,f.value),tr('useEditor')].join(' · ')));
                    continue;
                }
                values[k]=field(label,displayFact(k,f.value));
            }
            else detail.append(el('p',label+' · '+displayFact(k,f.value)));
        }
        const scoped=[];
        for(const f of card.scopedForms || []) {
            const info='§ '+f.chapter+' · '+f.form+' · '+f.quote;
            if(group) {
                const check=document.createElement('input');check.type='checkbox';check.checked=!partial;
                entry(info,check);scoped.push([f,check]);
            } else detail.append(el('p',info));
        }
        if(group?.hints?.length)detail.append(el('p',tr('lookupHints')+' · '+group.hints.join(' · ')));
        if(group?.issues.length && !partial)detail.append(el('p',group.issues.map(k=>k==='evidence'?character(k):tr(k)).join(' · ')));
        for(const k of group?.conflictFields||[]){
            const rows=(group.sources||[]).filter(s=>s.field===k);
            if(values[k]||!rows.length||prior?.facts[k])continue;
            choices[k]={rows,select:select(character(k),[['',tr('noChange')],...rows.map((r,i)=>[String(i),
                displayFact(k,r.value)+' · § '+r.chapter+' · '+r.offset])])};
        }
        for(const q of group?.sources || []) {
            detail.append(el('p',[character(q.field),displayFact(q.field,q.value),'§ '+q.chapter].join(' · ')),
                          el('blockquote',q.quote));
        }
        for(const dispute of [...(group?.disputes||[]),...(group?.checks||[]).map(anchor=>({anchor}))]) {
            const a=dispute.anchor;
            detail.append(el('p',i18n.t('cards.identityQuestion',{name:group.name})+' · § '+a.chapter),
                          el('blockquote',a.quote));
            if(dispute.reason)detail.append(el('p',dispute.reason));
            if(dispute.witness && group.target){
                for(const [label,decision] of [['acceptProof','accept'],['rejectProof','reject']]){
                    if(decision==='accept' && !a.quote.includes(group.name))continue;
                    const b=button(character(label),run(()=>witness(group,dispute,decision)));
                    b.disabled=locked;detail.append(b);
                }
            }
        }
        if(group?.extraProofs?.length) {
            const more=el('details','');
            more.append(el('summary',tr('optional')+' · '+group.extraProofs.length));
            for(const fact of group.extraProofs){
                more.append(el('p',character(fact.field)+' · '+displayFact(fact.field,fact.value)+' · § '+fact.chapter),el('blockquote',fact.quote));
                if(prior && !prior.inherited)for(const [label,decision] of [['acceptProof','accept'],['rejectProof','reject']]){
                    const b=button(character(label),run(()=>witness(group,fact,decision)));
                    b.disabled=locked;more.append(b);
                }
            }
            detail.append(more);
        }
        const questionsByValue=new Map();
        for(const fact of group?.questions || []) {
            const key=JSON.stringify([fact.field,fact.value,fact.scope,fact.effect]);
            if(!questionsByValue.has(key))questionsByValue.set(key,[]);
            questionsByValue.get(key).push(fact);
        }
        for(const facts of questionsByValue.values()) {
            const first=facts[0];
            detail.append(el('h4',[tr('attention'),character(first.field),displayFact(first.field,first.value),facts.length].join(' · ')));
            for(const fact of facts) {
            detail.append(el('p','§ '+fact.chapter),el('blockquote',fact.quote));
            if(fact.witness && group.target && page.cards.some(c=>!c.inherited && c.id===group.target)) {
                const effect=fact.effect;
                detail.append(el('p',tr(effect==='conflict'?'useEditor':effect==='proof'?'proofOnly':'witnessEffect')));
                if(effect==='extend'||effect==='new')
                    detail.append(el('p',[character('acceptProof'),displayFact(fact.field,fact.result),
                        character('book')].join(' · ')));
                for(const [label,decision] of [['acceptProof','accept'],['rejectProof','reject']]){
                    if(decision==='accept' && effect==='conflict')continue;
                    const b=button(character(label),run(()=>witness(group,fact,decision)));
                    b.disabled=locked;detail.append(b);
                }
            }
        }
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
        evidence(card);
        if(pending.length){
            detail.append(el('h3',tr('pendingAdditions')));
            for(const g of pending){
                const summary=[...new Set([...Object.keys(g.card.facts),...g.differences.map(x=>x.field),
                    ...(g.questions||[]).map(x=>x.field),...(g.conflictFields||[])])].map(k=>character(k));
                const button=el('button',[g.name,...summary].join(' · '));
                button.type='button';button.onclick=()=>show(g,g.card);
                detail.append(button);
            }
        }
        if(group) {
            if(partial && prior)action(tr('appliedFacts'),()=>show(null,prior,[group]));
            const candidates=group.contextual && !group.choices.length
                ? page.cards.filter(c=>!c.parent && !c.bindingConflict) : group.choices;
            const available=candidates.filter(c=>c.approved!==false);
            if(available.length<candidates.length){
                detail.append(el('p',tr('approveTarget')));
                for(const c of candidates.filter(c=>c.approved===false))
                    detail.append(el('p',[c.name,c.sample].filter(Boolean).join(' · ')));
            }
            const choice=group.issues.includes('ambiguous') && candidates.length && !group.target?select(character('prep_target'),[
                ['','—'],...(group.contextual?[]:[['new',character('new')]]),
                ...available.map(c=>[c.id,[c.name,c.sample || c.aliases?.join(', ') || tr('confirmed')].join(' · ')])]):null;
            const scopeBox=el('div','');
            let nameScope;
            if(choice){
                detail.append(scopeBox);
                choice.onchange=()=>{
                    const target=available.find(c=>c.id===choice.value);
                    nameScope=null;
                    scopeBox.replaceChildren();
                    if(!target)return;
                    if(target.bookMentions){
                        const label=el('label',tr('nameScope')+' · '+target.bookMentions+' ');
                        nameScope=el('select','');
                        nameScope.append(new Option(tr('wholeBook'),'book'),new Option(character('passage'),'passage'));
                        label.append(nameScope);scopeBox.append(label);
                    } else scopeBox.append(el('p',tr('limitedName')));
                };
            }
            function editedCard() {
                const revised={...card,name:partial?card.name:name.value.trim(),
                    aliases:partial?[]:aliases.value.split('\n').map(s=>s.trim()).filter(Boolean),
                    scopedForms:scoped.filter(([f,check])=>check.checked).map(([f])=>f),
                    nameScoped:!partial && card.nameScoped && name.value.trim()===card.name,facts:{},evidence:[...card.evidence]};
                for(const [k,input] of Object.entries(values)){
                    const v=input.value.trim(), original=card.facts[k];
                    if(v)revised.facts[k]={...original,value:v===displayFact(k,original.value)?original.value:v};
                }
                for(const [k,item] of Object.entries(choices)){
                    if(!item.select.value)continue;
                    const q=item.rows[Number(item.select.value)];
                    const a={quote:q.quote,chapter:q.chapter,offset:q.offset};
                    revised.facts[k]={value:q.value,scope:'book'};
                    revised.evidence.push({...a,field:k});
                }
                if(partial)revised.evidence=revised.evidence.filter(e=>revised.facts[e.field]);
                return revised;
            }
            const editable=!partial || !questions && (Object.keys(values).length || Object.keys(choices).length || scoped.length);
            if(editable)action(tr('saveDraft'),()=>submit([group],'edit',{card:editedCard()}),locked);
            if(editable)action(partial?tr('applyBook'):character('accept_proposal'),async()=>{
                if(choice && !choice.value)throw Error(character('prep_target'));
                await submit([group],'accept',{card:editedCard(),resolve:true,nameScope:nameScope?.value,
                    separate:choice?.value==='new',target:choice?.value==='new'?null:choice?.value});
            },locked || group.contextual && !candidates.length);
            if(group.issues.length)action(tr('verifyOne'),()=>verify(group.id),locked || overview.busy);
            action(partial?tr('keep'):character('prep_reject'),()=>submit([group],'reject'),locked);
        } else if(!card.inherited) {
            action(tr('editCard'),()=>edit({card:card.id}),locked);
            if(page.collection && !card.excluded && !card.parent){
                const snapshot=page;
                let notes;
                if(['identity','address'].some(k=>card.facts[k]?.author==='user' && !card.facts[k].override &&
                    !card.facts[k].spans && !['chapter','passage'].includes(card.facts[k].scope) &&
                    card.facts[k].from===1 && card.facts[k].to===page.chapters)){
                    notes=document.createElement('input');notes.type='checkbox';entry(character('share_notes'),notes);
                }
                action(tr(card.sharedId?'updateOne':'addOne'),()=>{
                    if(confirm(card.name+' · '+tr('commitSeries')+'?'))return publish(card.id,snapshot,!!notes?.checked,selection);
                },locked);
            }
            if(card.conflicts)detail.append(el('p',card.conflicts.map(character).join(' · ')));
            if(card.sharedId)action(tr('sharedCard'),()=>showCommon(card));
            if(page.collection && !card.parent)action(character('links'),()=>links(card),locked);
            if(card.diffs?.length)diffs(card,detail,selection);
            if(card.parent)detail.append(el('p','↳ '+page.cards.find(x=>x.id===card.parent)?.name));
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
        const cards=visibleCards();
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
            const translated=g?.translation || c.translations?.[c.name] || c.localTranslation;
            const forms=[...new Set([c,...pending.map(p=>p.card)].flatMap(x=>[...x.aliases,...(x.scopedForms||[]).map(s=>s.form)]))];
            const names=[c.name,translated,...pending.flatMap(p=>[p.name,p.translation]),...forms];
            if(filter.value!=='all' && !status.includes(filter.value) || !names.join(' ').toLocaleLowerCase().includes(query))continue;
            const button=el('button',[c.name,translated].filter(Boolean).join(' → '));button.type='button';
            const facts=c.effective||c.facts;
            const grammar=['agreement','pronouns','number'].filter(k=>facts[k]).map(k=>displayFact(k,facts[k].value));
            button.append(el('small',[...status.map(tr),...grammar,...forms.slice(0,3)].filter(Boolean).join(' · ')));
            button.onclick=()=>show(g,c,pending);list.append(button);
        }
        by('bookCardCount').textContent=all.length?i18n.t('cards.showCount',{visible:list.children.length,total:all.length}):'';
        if(!list.children.length)list.append(el('p',tr(all.length?'noMatch':'empty')));
        by('acceptBookCards').hidden=!groups.some(g=>!g.issues.length);
        by('acceptBookCards').disabled=overview?.locked || by('acceptBookCards').hidden;
        by('bookExchange').disabled=!overview?.book || overview.locked;
        by('openCharacterCards').disabled=!overview?.book;
        const active=groups.filter(g=>!g.optionalOnly);
        by('openCharacterCards').textContent=character('home_review')+(active.length?' ('+active.length+')':'');
        const summary=new Map();
        for(const g of groups){
            const type=g.optionalOnly?'optional':g.issues.includes('conflict')?'conflict':
                g.disputes?.length || ['unproven_link','ambiguous_owner','different_people','identity_link'].includes(g.reviewReason)?'identity_link':
                g.recheck?'attention':'pending';
            summary.set(type,(summary.get(type)||0)+1);
        }
        by('cardIssueCounts').textContent=[...summary].map(([k,n])=>tr(k)+' '+n).join(' · ');
        const extra=by('expandedBookCards');
        extra.hidden=!groups.some(g=>g.optionalOnly);
        extra.disabled=!!(overview?.locked || overview?.busy);
        const repeat=by('repeatBookCards'), pending=groups.filter(g=>g.recheck).length;
        repeat.textContent=tr('repeat')+' ('+pending+')';
        repeat.hidden=!page?.job;
        repeat.disabled=!pending || overview?.locked || overview?.busy;
        by('verifyBookCards').disabled=!active.length || overview?.locked || overview?.busy;
        by('verificationReports').hidden=!page?.reports?.length;
        by('sourceCoverage').hidden=!page?.job;
        const locks=by('characterLocks');
        locks.replaceChildren();locks.hidden=!page?.locks?.length;
        for(const lock of page?.locks||[]){
            const title=lock.filename+' (#'+lock.id+')';
            const row=el('div',character(lock.status==='stage1_completed'?'awaiting':'locked')+' '+title);
            if(lock.local && lock.status==='interrupted')row.append(' ',button(character('unlock'),run(async()=>{
                checkScope();
                if(!confirm(character('unlock')+' · '+title+'?'))return;
                await request('/api/characters/runs/'+lock.id+'/release',post({}));
                refresh();
            })));
            locks.append(row);
        }
        by('compareBookCards').disabled=!overview?.book || !page?.collection;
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
    by('closeBookCard').onclick=()=>{if(mayLeave())dialog.close();};
    dialog.oncancel=e=>{if(!mayLeave())e.preventDefault();};
    dialog.onclose=()=>{queue=null;dirty=false;resetExchange();};
    by('bookExchange').onclick=()=>{
        open(character('exchange'));resetExchange();
        by('char-exchange').hidden=false;by('char-exchange').open=true;
    };
    by('cardFilter').onchange=render;by('cardQuery').oninput=render;
    by('addBookCard').onclick=run(()=>edit({add:'1'}));
    by('acceptBookCards').onclick=()=>{
        const ready=page.groups.filter(g=>!g.issues.length);
        open(tr('acceptAll'));
        detail.append(el('p',ready.map(g=>g.name).join(' · ')));
        const remaining=page.groups.filter(g=>!g.optionalOnly && g.issues.length);
        if(remaining.length)detail.append(el('p',tr('attention')+' ('+remaining.length+') · '+remaining.map(g=>g.name).join(' · ')));
        action(character('accept_proposal')+' ('+ready.length+')',()=>submit(ready,'accept'));
    };
    function editLocal(options){
        checkScope();
        const card=page.cards.find(c=>c.id===options.card && !c.inherited);
        if(!card && !options.add)throw Error(character('stale'));
        const revision=page.revision, termRevision=page.termRevision, source=overview.book;
        open(card?.name||tr('newLocal'));
        const collect=cardFields.editor(detail,card,{chapters:page.chapters,changed:()=>{dirty=true;},
            chapter:n=>request(localUrl()+'/chapter/'+n)});
        async function mutate(kind,payload){
            checkScope();
            if(source!==overview.book)throw Error(character('stale'));
            await request(localUrl()+'/'+kind,post({id:card?.id,revision,termRevision,...payload}));
            dirty=false;dialog.close();
            if(Object.keys(payload.termEdits||{}).length && source===overview?.book)await rebindWorkspaceGlossaryToCurrentLanguages();
            refresh();
        }
        action(i18n.t('glossary.save'),async()=>{
            const payload=collect();
            if(payload)await mutate(card?'save':'create',payload);
        },overview.locked);
        if(!card)return;
        if(card.parent)action(character('split'),()=>{if(mayLeave())return mutate('split',{});},overview.locked);
        else {
            const targets=page.cards.filter(c=>c.id!==card.id && !c.inherited && !c.parent);
            if(!targets.length)return;
            const parent=select(character('merge'),[['','—'],...targets.map(c=>[c.id,c.name+' · '+c.id.slice(0,8)])]);
            action(character('merge'),()=>{
                if(parent.value && mayLeave() && confirm(character('merge')+' · '+parent.selectedOptions[0].text+'?'))
                    return mutate('merge',{parent:parent.value});
            },overview.locked);
        }
    }
    const sharedUrl=()=>'/api/characters/shared?'+new URLSearchParams({...sharedGlossaryPair(),name:sharedGlossaryName()});
    async function links(card) {
        checkScope();
        const state={id:card.id,collection:collection(),revision:page.revision},source=overview.book;
        const shared=await request(sharedUrl());
        if(source!==overview?.book || shared.collection.id!==state.collection.id ||
           shared.collection.revision!==state.collection.revision)throw Error(character('stale'));
        open(card.name+' · '+character('links'));
        const choices=new Set((card.candidates||[]).map(c=>c.id));
        const rows=shared.cards.sort((a,b)=>Number(choices.has(b.id))-Number(choices.has(a.id)) || a.name.localeCompare(b.name));
        const search=field(character('find'),'');
        const target=select(tr('sharedCard'),[]);
        const summary=el('section','');detail.append(summary);
        function describe(){
            const c=rows.find(x=>x.id===target.value);
            summary.replaceChildren();
            if(c)summary.append(el('p',[c.name,...c.aliases,...Object.entries(c.facts).map(([k,f])=>displayFact(k,f.value))].join(' · ')));
        }
        search.oninput=()=>{
            const q=search.value.toLocaleLowerCase();
            target.replaceChildren(new Option('—',''),...rows.filter(c=>[c.name,...c.aliases].join(' ').toLocaleLowerCase().includes(q))
                .map(c=>new Option((choices.has(c.id)?'• ':'')+c.name+' · '+c.id.slice(0,8),c.id)));
            describe();
        };
        search.oninput();target.onchange=describe;
        if(card.sharedId || choices.size===1){target.value=card.sharedId || [...choices][0];describe();}
        for(const kind of ['link','distinct','unlink']){
            if(kind==='unlink' && !card.sharedId)continue;
            action(character(kind),async()=>{
                checkScope();
                const id=kind==='unlink'?card.sharedId:target.value;
                if(source!==overview.book || !id)throw Error(character('prep_target'));
                if(!confirm(character(kind)+' · '+card.name+' / '+rows.find(c=>c.id===id).name+'?'))return;
                await request(url('/link'),post({...state,action:kind,target:id}));
                dialog.close();refresh();
            });
        }
    }
    async function showCommon(c){
        const shared=await request(sharedUrl());
        const found=shared.cards.find(x=>x.id===c.sharedId);
        if(!found || shared.collection.id!==page.collection)throw Error(character('stale'));
        show(null,found);
        action(tr('localCard'),()=>show(null,c));
    }
    function diffs(c,box,selection=null) {
        for(const d of c.diffs||[]){
            const row=el('div','');row.className='card-diff '+d.kind;
            const f=c.facts[d.field];
            const label=[character(d.field),d.form,f?.from && f.scope!=='book' && '§ '+f.from+'–'+f.to,
                f?.spans && character('passage'),f?.override && character('override')].filter(Boolean).join(' · ');
            row.append(el('b',label+' · '+character('delta_'+d.kind)),
                el('span',character('book')+' · '+(displayFact(d.field,d.local)||'—')),
                el('span',tr('sharedCard')+' · '+(displayFact(d.field,d.shared)||'—')));
            if(d.reason)row.append(el('small',tr('transfer_'+d.reason)));
            if(selection && (d.selectable||d.canReplace)){
                const label=el('label',tr(d.canReplace?'replaceCanon':'fillCanon'));
                const input=el('input','');input.type='checkbox';
                input.checked=d.canReplace ? selection[c.id]?.[d.field]==='replace' : selection[c.id]?.[d.field]!=='skip';
                input.onchange=()=>{
                    const fields=selection[c.id]??={};
                    if(input.checked===!!d.canReplace)fields[d.field]=d.canReplace?'replace':'skip';
                    else delete fields[d.field];
                };
                label.prepend(input);row.append(label);
            }
            box.append(row);
        }
        for(const f of c.scopedForms||[])box.append(el('p',character('local')+' · § '+f.chapter+' · '+f.form));
    }
    by('compareBookCards').onclick=run(async()=>{
        checkScope();
        const initial=key,source=overview.book;
        const failed=await flushWorkspaceGlossarySave();
        if(failed && failed===workspaceGlossaryContext)throw Error(character('stale'));
        const fresh=await request(url('/cards'));
        if(initial!==scope() || source!==overview?.book)throw Error(character('stale'));
        page=fresh;render();
        open(tr('compare')+' · '+sharedGlossaryName());
        const cards=visibleCards().filter(c=>!c.inherited), groups=page.groups;
        const same=new Set(cards.filter(c=>c.linked && !c.diffs?.length && !c.scopedForms?.length && !c.partial && !c.excluded));
        const plan=page.comparison, selection={};
        const transferCards=cards.filter(c=>c.diffs?.some(d=>d.selectable||d.canReplace));
        detail.append(el('p',tr('transferHint')));
        const counts=[
            ['delta_new',cards.filter(c=>c.diffs?.some(d=>d.kind==='new')).length],
            ['delta_add',cards.flatMap(c=>c.diffs||[]).filter(d=>d.selectable).length],
            ['delta_conflict',cards.flatMap(c=>c.diffs||[]).filter(d=>d.canReplace).length],
            ['delta_local',plan.skipped+cards.flatMap(c=>c.diffs||[]).filter(d=>d.reason).length]];
        detail.append(el('p',counts.map(([k,n])=>character(k)+' · '+n).join('   ')));
        detail.append(el('p',character('same')+' · '+same.size),
            el('p',i18n.t('cards.report',{...plan,conflicts:plan.conflicts.length})));
        const search=field(character('find'),'');
        const list=el('section','');detail.append(list);
        const changes=cards.filter(c=>!same.has(c)).sort((a,b)=>Number(!!b.conflicts)-Number(!!a.conflicts));
        function draw(){
            const q=search.value.toLocaleLowerCase();
            list.replaceChildren();
            for(const c of changes){
                if(![c.name,...c.aliases].join(' ').toLocaleLowerCase().includes(q))continue;
                const box=el('details','');box.open=!!c.conflicts;
                const types=new Set((c.diffs||[]).map(d=>character('delta_'+d.kind)));
                if(c.excluded || c.scopedForms?.length)types.add(character('local'));
                if(c.partial)types.add(tr('pending'));
                box.append(el('summary',[c.name,...types].join(' · ')));effective(c.effective,box);diffs(c,box,selection);
                box.append(button(tr('localCard'),()=>show(null,c,groups.filter(g=>g.target===c.id))));
                if(c.sharedId)box.append(button(tr('sharedCard'),run(()=>showCommon(c))));
                list.append(box);
            }
            for(const g of groups)if(g.name.toLocaleLowerCase().includes(q))
                list.append(button(g.name+' · '+tr('pending'),()=>show(g,g.card)));
        }
        search.oninput=draw;draw();
        if(plan.added+plan.updated || transferCards.length)action(tr('commitSeries'),()=>publish(undefined,fresh,false,selection),overview.locked||overview.busy);
    });
    async function publish(id,snapshot=page,publishNotes=false,selection={}){
        const replacements=[];
        for(const c of snapshot.cards)for(const d of c.diffs||[]){
            if(selection[c.id]?.[d.field]==='replace')
                replacements.push(c.name+' · '+character(d.field)+' · '+displayFact(d.field,d.shared)+' → '+displayFact(d.field,d.local));
        }
        if(replacements.length && !confirm(tr('replaceCanon')+'?\n'+replacements.join('\n')))return;
        const initial=key, source=overview.book;
        checkScope();
        const failed=await flushWorkspaceGlossarySave();
        if(initial!==scope() || source!==overview?.book || failed && failed===workspaceGlossaryContext)throw Error(character('stale'));
        const report=await request(url('/publish'),post({id,publishNotes,selection,revision:snapshot.revision,stamp:snapshot.publishStamp,
            collection:{id:snapshot.collection,revision:snapshot.collectionRevision}}));
        if(initial!==scope() || source!==overview?.book)return;
        const changed=report.added+report.updated;
        open(character(changed?(report.conflicts.length || report.skipped?'partialSaved':'saved'):'nothingSaved'));
        detail.append(el('p',i18n.t('cards.report',{...report,conflicts:report.conflicts.length})));
        for(const d of report.fields||[]){
            const name=snapshot.cards.find(c=>c.id===d.id)?.name;
            const status=['add','shared','local','conflict'].includes(d.status)?character('delta_'+d.status):tr('transfer_'+d.status);
            detail.append(el('p',[name,character(d.field),status].join(' · ')));
        }
        for(const issue of report.conflicts){
            const row=el('section','');
            row.append(el('h3',issue.name));
            const c=snapshot.cards.find(x=>x.id===issue.id);
            if(c){
                diffs(c,row);
                row.append(button(tr('localCard'),()=>show(null,c)));
                if(c.sharedId)row.append(button(tr('sharedCard'),run(()=>showCommon(c))));
                if(!c.parent)row.append(button(character('links'),run(()=>links(c))));
            }
            detail.append(row);
        }
        refresh();
    }
    by('publishBookCards').onclick=()=>by('compareBookCards').click();
    async function verify(only=null,mode='normal') {
        const initial=key, expectedJob=page?.job;
        const config={...characterVerificationSettings(),mode};
        const {apiKey,...settings}=config;
        const preview=await request(url('/verification/preview'),post({...settings,only}));
        if(initial!==scope() || expectedJob!==page?.job)return;
        open(tr(mode==='expanded'?'expanded':mode==='unresolved'?'repeat':'verify'));
        detail.append(el('p',[preview.provider,preview.model,preview.effort].filter(Boolean).join(' · ')),el('p',i18n.t('cards.verifyPlan',preview)));
        if(preview.effort)detail.append(el('p',tr('effortHelp')));
        if(config.provider!=='ollama' && preview.requests)detail.append(el('p',tr('externalCheck')));
        if(preview.reason)detail.append(el('p',characterPreparationReason(preview.reason)));
        if(preview.saved)action([tr('savedOnly'),...(!preview.localCurrent?preview.savedProfile:[])].filter(Boolean).join(' · '),async()=>{
            if(initial!==scope() || expectedJob!==page?.job)throw Error(character('stale'));
            await request(url('/verification/start'),post({...settings,only,localOnly:true,localCurrent:preview.localCurrent,collection:preview.collection,stamp:preview.localStamp}));
            dialog.close();refresh();
        }).id='applySavedVerification';
        const send=async continueOnly=>{
            if(!continueOnly && preview.retry && await confirmCharacterRequest(preview.model,true,false,true)!=='start')return;
            if(initial!==scope() || expectedJob!==page?.job)throw Error(character('stale'));
            await request(url('/verification/start'),post({...config,only,stamp:preview.stamp,collection:preview.collection,
                confirmExternal:config.provider!=='ollama',continueOnly,retry:continueOnly?null:preview.retry}));
            dialog.close();refresh();
        };
        if(preview.retry)detail.append(el('p',character('retry_decision')));
        if(preview.retry || preview.answeredCount) {
            detail.append(el('p',i18n.t('cards.remaining',preview)));
            if(preview.remaining && (!preview.saved || preview.localCurrent))
                action(tr('safeOnly'),()=>send(true)).id='continueUnsent';
        }
        action(tr(preview.retry?'payAgain':'verify'),()=>send(false),!preview.requests).id='confirmBookVerification';
    }
    by('verifyBookCards').onclick=run(()=>verify());
    by('repeatBookCards').onclick=run(()=>verify(null,'unresolved'));
    by('expandedBookCards').onclick=run(()=>verify(null,'expanded'));
    by('sourceCoverage').onclick=run(async()=>{
        checkScope();
        const job=page.job;
        const report=await request(url());
        if(!job || job!==page?.job || job!==report.job)throw Error(character('stale'));
        open(character('prep_coverage'));
        for(const p of report.packets)detail.append(el('p','§ '+p.chapter+' ['+p.start+', '+p.stop+') · '+
            character('prep_'+p.state)+(p.rejected?' · '+character('prep_excluded')+' '+p.rejected:'')));
    });
    by('verificationReports').onclick=()=>{
        open(tr('reports'));
        for(const item of page.reports){
            const report=item.report,box=el('details','');
            box.append(el('summary',i18n.t(report.protocol==='cast-v2'?'cards.projectCounts':'cards.verifyCounts',report)));
            if(report.profile){
                const p=report.profile;
                box.append(el('p',[tr(report.mode==='expanded'?'expanded':report.mode==='unresolved'?'repeat':'verify'),p.provider,p.model,p.effort].filter(Boolean).join(' · ')));
                if(p.effort)box.append(el('small',tr('effortHelp')));
            }
            if(report.protocol==='cast-v2')box.append(el('p',i18n.t('cards.identityCounts',report)));
            if(report.changedFields!=null)box.append(el('p',i18n.t('cards.changes',report)));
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
                        if(d.suggested && d.suggested!==d.action)
                            log.append(el('p',tr('suggested')+' · '+d.name+' · '+tr('decision_'+d.suggested)));
                        const change=d.before!==d.after?displayFact(d.field,d.before)+' → '+displayFact(d.field,d.after):'';
                        log.append(el('p',[d.name,tr('decision_'+d.action),'§ '+d.chapter,change,
                            d.optionalOnly?tr('optional'):d.technical?characterPreparationReason(d.technical):reviewReason(d.reason)].filter(Boolean).join(' · ')));
                        if(d.explanation && d.explanation!==d.reason)log.append(el('p',d.explanation));
                        if(d.proof)log.append(el('blockquote',d.proof));
                        for(const q of d.excluded||[])log.append(el('p',tr('excludedObservation')+' · '+character(q.field)+' · '+q.mention),el('blockquote',q.anchor.quote));
                        for(const q of d.disputes||[])log.append(el('p',q.reason),el('blockquote',q.anchor.quote));
                        for(const fact of d.grammar||[]){
                            log.append(el('p',[character(fact.field),displayFact(fact.field,fact.value),
                                fact.proofOnly?tr('optional'):fact.applied?tr('appliedFacts'):tr('attention'),fact.applied?fact.reason:characterPreparationReason(fact.reason)].filter(Boolean).join(' · ')));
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
    return {load,clear,render,editLocal,review,counts:()=>({cards:page?visibleCards().filter(c=>!c.parent).length:null,groups:page?.groups?.filter(g=>!g.optionalOnly).length??0,conflicts:page ?
        page.groups.filter(g=>g.issues.includes('conflict')).length + page.cards.filter(c=>c.conflicts).length : 0})};
}
