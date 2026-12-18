// Common field vocabulary and editor. The host owns the scope and the write operation.
const cardFields = (() => {
    const character=k=>i18n.t('characters.'+k);
    const agreementNames=new Map([
        ['Use feminine grammatical agreement where expressed.','feminine'],
        ['Use masculine grammatical agreement where expressed.','masculine'],
        ['Prefer natural neutral wording; personal gender is unspecified.','neutral'],
        ['Use collective agreement appropriate to the visible designation.','collective'],
        ['Use grammatical agreement with the visible designation of the device or object.','inanimate']
    ]);
    function displayFact(field,value) {
        const code=field==='agreement'?(agreementNames.get(value)||value):value;
        const values=field==='agreement'?['feminine','masculine','neutral','collective','inanimate']:
            field==='number'?['singular','plural','collective']:field==='identity'?['woman','man','nonbinary','unspecified','device','collective']:[];
        return values.includes(code)?character('v_'+code):value;
    }

    const keys=['agreement','number','pronouns','identity','address'];
    function node(tag,text='') {
        const n=document.createElement(tag); n.textContent=text; return n;
    }
    function button(label,fn) {
        const n=node('button',label);n.type='button';n.onclick=fn;return n;
    }
    function label(parent,text,input) {
        const box=node('label',text);box.append(input);parent.append(box);return input;
    }
    function field(parent,text,value='',type='text') {
        const n=node('input');n.type=type;n.dir='auto';n.defaultValue=value;n.value=value;n.maxLength=300;
        return label(parent,text,n);
    }
    function options(parent,text,values,selected) {
        const n=node('select');
        values.forEach(([v,l])=>n.add(new Option(l,v)));
        n.value=selected;
        return label(parent,text,n);
    }
    function extra(parent,title) {
        const box=node('details');box.append(node('summary',title));parent.append(box);return box;
    }
    function editor(parent,original,{chapters=0,changed,chapter,terms={}}) {
        const c=original || {name:'',facts:{},aliases:[]};
        const root=node('div');root.className='card-inputs';parent.append(root);
        root.oninput=e=>{if(!e.target.closest('#char-sources'))changed();};
        const pairs=[];
        const translations=(chapters?c.localTranslations:c.translations)||{};
        function pair(form,first=false) {
            const row=node('div');row.className='card-pair';names.append(row);
            const name=field(row,character(first?'name':'variant'),form);
            name.maxLength=180; name.required=true;
            const target=field(row,character('translation'),translations[form]||'');
            if(first){name.id='char-name';target.id='char-translation';}
            else row.append(button('×',()=>{row.remove();changed();}));
            pairs.push({row,name,target,form});
            return name;
        }
        const names=node('section');root.append(names);
        const main=pair(c.name,true);c.aliases.forEach(a=>pair(a));
        root.append(button('+ '+character('variant'),()=>pair('').focus()));
        const fields=node('div');fields.className='fact-grid';root.append(fields);
        const more=extra(root,character('additional'));
        const readers=[], muted=new Set(c.muted||[]);
        for(const k of keys) {
            const holder=node('div'), f=c.facts[k]||{}, initial=f.value || '';
            (['identity','address'].includes(k)?more:fields).append(holder);
            const values=k==='agreement'?[...agreementNames.values()]:k==='number'?['singular','plural','collective']:
                k==='identity'?['woman','man','nonbinary','unspecified','device','collective']:[];
            const value=field(holder,character(k),displayFact(k,initial));
            value.id='cf-'+k;
            if(values.length) {
                const variants=node('datalist');variants.id='options-'+k;
                for(const v of values)variants.append(new Option(character('v_'+v),character('v_'+v)));
                value.setAttribute('list',variants.id);holder.append(variants);
            }
            if(k==='address')holder.append(node('small',character('addressHelp')));
            let start,end,override,scope;
            const grammar=['agreement','number','pronouns'].includes(k);
            if(chapters && grammar) {
                const shared=c.common?.facts[k]?.value;
                const origin=shared&&!f.override?'shared':f.override?'override':'local';
                const options=extra(holder,i18n.t('trace.'+origin)+' · '+character('book'));
                const hide=field(options,i18n.t('cards.mute'),'','checkbox');
                hide.checked=muted.has(k);
                options.open=hide.checked || !!f.override;
                if(shared){
                    options.append(node('small',i18n.t('cards.sharedCard')+' · '+displayFact(k,shared)));
                    override=field(options,character('override'),'','checkbox');
                    override.checked=!!f.override;
                    value.placeholder=displayFact(k,shared);
                    value.addEventListener('input',()=>{
                        override.checked=!!value.value.trim() && value.value.trim()!==displayFact(k,shared);
                        options.open=true;
                    });
                    options.append(button(i18n.t('cards.useShared'),()=>{
                        override.checked=hide.checked=false;changed();
                    }));
                }
                readers.push(()=>{if(hide.checked)muted.add(k);else muted.delete(k);});
            } else if(chapters) {
                const range=extra(holder,character(f.override?'override':'scope')+' · '+
                    (f.spans?character('passage'):'§ '+(f.from||1)+'–'+(f.to||chapters)));
                override=field(range,character('override'),'','checkbox');override.checked=!!f.override;
                if(c.common?.facts[k]){
                    const shared=c.common.facts[k].value;
                    range.append(node('small',i18n.t('cards.sharedCard')+' · '+displayFact(k,shared)));
                    range.append(button(i18n.t('cards.useShared'),()=>{
                        override.checked=false;
                        range.open=true;
                        changed();
                    }));
                    if(initial && displayFact(k,shared)!==displayFact(k,initial))range.open=true;
                    value.oninput=()=>{range.open=true;};
                }
                if(!f.spans) {
                    const choices=[['book',character('book')],['chapter',character('rangeLabel')]];
                    if(f.spans)choices.unshift(['passage',character('passage')]);
                    scope=options(range,character('scope'),choices,f.spans?'passage':f.scope || (f.from>1 || f.to<chapters?'chapter':'book'));
                    start=field(range,character('from'),f.from||1,'number');
                    end=field(range,character('to'),f.to||chapters,'number');
                    for(const n of [start,end]){n.min=1;n.max=chapters;}
                    scope.onchange=()=>{start.disabled=end.disabled=scope.value!=='chapter';};
                    scope.onchange();
                }
                for(const q of f.spans||[])range.append(node('small','§ '+q.chapter+' · '+q.quote));
            }
            readers.push(facts=>{
                let v=value.value.trim();
                if(!v)return;
                const code=values.find(a=>v===character('v_'+a));
                if(v===displayFact(k,initial))v=initial;
                else if(code)v=k==='agreement'?[...agreementNames].find(([,a])=>a===code)[0]:code;
                const next={...f,value:v};
                if(chapters) {
                    if(grammar)next.scope='book';
                    if(scope && scope.value!=='passage'){
                        delete next.spans;
                        next.from=scope.value==='book'?1:Number(start.value);
                        next.to=scope.value==='book'?chapters:Number(end.value);
                        if(f.scope || f.spans || scope.value==='chapter')next.scope=scope.value;
                    }
                    if(override?.checked)next.override=true;else delete next.override;
                }
                facts[k]=next;
            });
        }
        const quotes=[...(c.evidence||[])], scoped=[...(c.scopedForms||[])];
        if(chapters) {
            const box=extra(root,character('quote')+' · '+quotes.length);box.id='char-sources';
            const index=field(box,character('from'),1,'number');index.min=1;index.max=chapters;
            const content=node('textarea');content.rows=6;content.readOnly=true;content.id='char-source-text';content.dir='auto';
            label(box,character('quote'),content);
            const choice=options(box,character('field_label'),['mention',...keys,'variant'].map(k=>[k,character(k)]),'mention');
            let loaded=0;
            async function load(){
                const n=Number(index.value);loaded=0;content.value='';
                try {const data=await chapter(n);if(n===Number(index.value)){content.value=data.text;loaded=n;}}
                catch(e){alert(e.message);}
            }
            index.onchange=load;box.ontoggle=()=>{if(box.open && !loaded)load();};
            const list=node('section');list.id='char-evidence';
            function render(){
                list.replaceChildren();
                for(const rows of [quotes,scoped])rows.forEach((q,i)=>{
                    const row=node('div');
                    row.append(button('§ '+q.chapter+' · '+(q.form||character(q.field||'mention'))+' · '+q.quote,async()=>{
                        index.value=q.chapter;await load();
                        const start=Array.from(content.value).slice(0,q.offset).join('').length;
                        content.focus();content.setSelectionRange(start,start+q.quote.length);
                    }),button('×',()=>{rows.splice(i,1);changed();render();}));
                    list.append(row);
                });
            }
            const anchor=button(character('anchor'),()=>{
                const quote=content.value.slice(content.selectionStart,content.selectionEnd);
                if(!loaded || !quote.trim())return alert(character('evidence'));
                const q={chapter:loaded,quote,offset:Array.from(content.value.slice(0,content.selectionStart)).length};
                if(choice.value==='variant')scoped.push({...q,scope:'passage',kind:'alias',form:quote.trim()});
                else quotes.push({...q,field:choice.value});
                changed();render();
            });
            anchor.id='char-anchor';box.append(anchor,list);render();
        }
        return ()=>{
            const aliases=[],facts={},edits=[],confirmations=[];
            readers.forEach(fn=>fn(facts));
            for(const {row,name,target,form} of pairs){
                if(!names.contains(row))continue;
                const key=name.value.trim(), next=target.value.trim();
                if(main!==name)aliases.push(key);
                if(!next && target.defaultValue)throw Error(i18n.t('cards.keepTerm'));
                if(!next || key===form && next===target.defaultValue)continue;
                const old=translations[key] || terms[key.toLowerCase()];
                if(old && next!==old)confirmations.push([key,old]);
                edits.push([key,next]);
            }
            if(!chapters) {
                const changed=['agreement','number','pronouns'].filter(k=>c.facts?.[k] &&
                    c.facts[k].value!==facts[k]?.value).map(k=>character(k)+' · '+
                    displayFact(k,c.facts[k].value)+' → '+(facts[k]?displayFact(k,facts[k].value):'—'));
                if(changed.length && !confirm(i18n.t('cards.replaceCanon')+'?\n'+changed.join('\n')))return;
            }
            const termEdits=Object.fromEntries(edits);
            if(confirmations.length && !confirm(character('confirmTerm')+'\n'+confirmations.map(([k,v])=>k+' · '+v+' → '+termEdits[k]).join('\n')))return;
            return {card:{name:main.value.trim(),aliases,facts,evidence:quotes,scopedForms:scoped,muted:[...muted],
                nameScoped:c.nameScoped && main.value.trim()===c.name},termEdits,confirmedTerms:Object.fromEntries(confirmations)};
        };
    }
    return {editor,displayFact,node,button};
})();

function characterExchange({fetchData,post,run,mayLeave,exchangeScope,reload,status}) {
    const root='/api/characters',by=id=>document.getElementById('char-'+id);
    const tr=k=>i18n.t('characters.'+k);
    let serial=0;
    let exchange = null;
    function clearExchange() {
        exchange=null; by('exchange-view').replaceChildren(); by('exchange-file').value='';
        by('exchange-action').hidden=true; by('exchange-cross').hidden=true; by('copy-ok').checked=false;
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
    return ()=>{++serial;clearExchange();};
}
