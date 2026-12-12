// Read only the counts for the selected book and glossary. Registration and model calls require a click.
(() => {
    const by = id => document.getElementById(id);
    const start = by('prepareCharacters');
    const review = by('openCharacterCards');
    let serial = 0, timer, current = null, currentKey = null, submitting = false;
    const scope = () => new URLSearchParams({...sharedGlossaryPair(), shared:sharedGlossaryName(),
        fingerprint:selectedDocumentFingerprint || ''});
    const editorUrl = book => {
        const q = new URLSearchParams({...sharedGlossaryPair(), name:sharedGlossaryName(),
            fingerprint:selectedDocumentFingerprint || '', review:'1'});
        if (book) q.set('book',book);
        return '/glossary-manager.html?' + q + '#characters';
    };
    async function request(url, init) {
        const response = await fetch(url,init);
        const data = await response.json();
        if (!response.ok) {
            const code = data.error_code || 'invalid';
            throw Error(i18n.t('characters.' + (['shared_missing','locked','stale','provider','busy','storage',
                'incompatible','retry_decision','confirm_external'].includes(code) ? code : 'invalid')));
        }
        return data;
    }
    function render() {
        const url = new URL(editorUrl(current?.book), location.origin);
        if (current?.collection) url.searchParams.set('collection',current.collection);
        review.href = url;
        const shared = sharedGlossaryName();
        i18n.write(by('characterCollection'), shared ? i18n.message('characters.home_collection',{name:shared})
            : i18n.message('characters.local'));
        const state = current?.state;
        const running = state === 'running' || state === 'pausing';
        start.disabled = submitting || !current || current.locked || running || state === 'completed'
            || !(current.book || selectedFile || by('textInput')?.value.trim());
        if (current) i18n.write(by('characterCounts'), i18n.message('characters.home_status',{
            state:i18n.message('characters.prep_' + state), cards:current.cards, pending:current.pending}));
    }
    async function refresh(seq, key) {
        try {
            const result = await request('/api/characters/overview?' + key);
            if (seq !== serial || key !== scope().toString()) return;
            current = result;
            currentKey = key;
            render();
            if (['running','pausing'].includes(result.state)) timer = setTimeout(()=>refresh(seq,key),1500);
        } catch (error) {
            if (seq !== serial) return;
            current = null; render(); by('characterCounts').textContent = error.message;
        }
    }
    function changed() {
        const seq = ++serial, key = scope().toString();
        clearTimeout(timer);
        // A click can give the window focus before the button receives the click event.
        // Keep a valid view for the same scope while refreshing it in the background.
        if (key !== currentKey) {
            current = null; by('characterCounts').textContent = ''; render();
        }
        timer = setTimeout(()=>refresh(seq,key),100);
    }
    window.characterHome = {changed};
    by('sharedGlossaryName').addEventListener('input',changed);
    by('textInput')?.addEventListener('input',changed);
    window.addEventListener('pageshow',changed);
    window.addEventListener('focus',changed);
    document.addEventListener('tolmach:language',render);

    async function action(prepare) {
        if (submitting) return;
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
                const url = new URL(editorUrl(book),location.origin);
                if (overview.collection) url.searchParams.set('collection',overview.collection);
                location.assign(url);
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
    review.addEventListener('click',event=>{
        if (event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault(); action(false);
    });
    changed();
})();
