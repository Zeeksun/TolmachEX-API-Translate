/* User-selected checks run separately from the saved draft and its refinement. */
(() => {
    const by = id => document.getElementById('cc-' + id);
    const tr = (key, args) => i18n.t('characters.' + key, args);
    let job = null, serial = 0, packet = null, refreshAfterApply = null;
    const message = text => { by('feedback').textContent = text; };
    function show(translation) {
        if (refreshAfterApply && translation?.id === refreshAfterApply && job === refreshAfterApply) return;
        ++serial;
        job = translation?.id || null;
        packet = null;
        by('scope').replaceChildren(); by('results').replaceChildren();
        by('run').hidden = true; by('prepare').disabled = false; message('');
        by('panel').hidden = !(translation?.status === 'completed' &&
            translation.character_status?.changed && !translation.character_status.archived);
    }
    function element(tag, value) {
        const node = document.createElement(tag);
        node.textContent = value;
        return node;
    }
    async function request(url, method, payload) {
        const res = await fetch(url,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
        const body = await res.json();
        if (!res.ok) throw Error(body.error_code === 'local_reviewer' ? tr('local_reviewer') :
            res.status === 409 ? tr('stale') : body.error || tr('invalid'));
        return body;
    }
    by('prepare').onclick = async () => {
        const epoch = ++serial, url = '/translations/'+job+'/character-checks';
        by('prepare').disabled = true;
        by('scope').replaceChildren(); by('results').replaceChildren(); by('run').hidden=true;
        try {
            const result = await request(url,'POST',{});
            if (epoch !== serial) return;
            packet = result;
            message(tr('check_count',{count:result.chunks.length}));
            for (const chunk of result.chunks) {
                const label = element('label',''), box = document.createElement('input');
                box.type='checkbox'; box.value=chunk.index;
                box.onchange=()=>{by('run').disabled=!by('scope').querySelector(':checked');};
                label.append(box,' '+(chunk.index+1)+' · '+(chunk.forms.join(', ') || tr('mention')));
                by('scope').append(label,document.createElement('br'));
            }
            by('run').hidden = !result.chunks.length; by('run').disabled = true;
        } catch(e) { if (epoch===serial) message(e.message); }
        finally { if (epoch===serial) by('prepare').disabled=false; }
    };
    function display(check, chunk, proposal, stamp, epoch) {
        const article = document.createElement('article');
        article.append(element('strong',tr('fragment',{count:chunk+1})));
        if (proposal.ambiguous.length) article.append(element('p',tr('ambiguous_change')+' '+proposal.ambiguous.join(' · ')));
        if (proposal.base === proposal.text) { if (!proposal.ambiguous.length) article.append(element('p',tr('up_to_date'))); }
        else {
            for (const key of ['old','new']) {
                const facts=proposal.facts[key].map(row=>Object.entries(row)
                    .map(([k,v])=>k==='mention'?v:tr(k)+' '+v).join(' · ')).join('\n');
                article.append(element('p',tr(key==='old'?'before_check':'after_check')+' '+(facts||'—')));
            }
            article.append(element('blockquote',proposal.base),element('blockquote',proposal.text));
            for (const issue of proposal.issues) article.append(element('p',issue.span+' → '+issue.replacement));
            const apply=element('button',tr('apply_change')); apply.type='button';
            apply.onclick=async()=>{
                if (epoch!==serial || !confirm(tr('apply'))) return;
                apply.disabled=true;
                try {
                    await request('/translations/'+check+'/review-chunks/'+chunk,'PATCH',
                        {character_check:{stamp,token:proposal.token},expected_revision:proposal.revision});
                    if (epoch===serial) {
                        article.append(element('p',tr('applied')));
                        // Refresh the normal review desk and export controls only after explicit Apply.
                        refreshAfterApply=check;
                        try {await loadTranslationIntoWorkspace(check,{scroll:false,silent:true,reviewSelection:chunk});}
                        finally {refreshAfterApply=null;}
                    }
                } catch(e) { if (epoch===serial) {message(e.message);apply.disabled=false;} }
            };
            article.append(apply);
        }
        by('results').append(article);
    }
    by('run').onclick=async()=>{
        if (!packet || !job) return;
        const epoch=serial, check=job, stamp=packet.stamp;
        const selected=Array.from(by('scope').querySelectorAll('input:checked'),el=>Number(el.value));
        const model=document.getElementById('refinementModel').value || document.getElementById('model').value;
        by('results').replaceChildren(); by('prepare').disabled=by('run').disabled=true;
        try {
            for(const chunk of selected) {
                const proposal=await request('/translations/'+check+'/character-checks/'+stamp+'/'+chunk,'POST',{model});
                if (epoch!==serial) return;
                display(check,chunk,proposal,stamp,epoch);
            }
            if(epoch===serial) message(tr('check_count',{count:selected.length}));
        } catch(e) {if(epoch===serial) message(e.message);}
        finally {if(epoch===serial) by('prepare').disabled=by('run').disabled=false;}
    };
    window.characterRecheck={show};
})();
