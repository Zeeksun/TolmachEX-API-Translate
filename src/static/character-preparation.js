// Gateway shared by the home page and editor. The dialog defaults to cancellation.
async function confirmCharacterRequest(model, uncertain) {
    const dialog = document.createElement('dialog');
    dialog.className = 'character-confirm';
    dialog.setAttribute('aria-labelledby','characterConfirmMessage');
    const form = document.createElement('form');
    form.method = 'dialog';
    const message = document.createElement('p');
    message.id = 'characterConfirmMessage';
    message.textContent = [uncertain && i18n.t('characters.retry_decision'),
        i18n.t('characters.confirm_external'), model].filter(Boolean).join('\n');
    const button = (id, value, label) => {
        const node = document.createElement('button');
        node.id = id; node.type = 'submit'; node.value = value; node.textContent = i18n.t(label);
        return node;
    };
    const cancel = button('cancelCharacterRequest','cancel','home.cancel');
    cancel.autofocus = true;
    form.append(message,cancel,button('acceptCharacterRequest','start','characters.home_prepare'));
    dialog.append(form);
    document.body.append(dialog);
    try {
        const closed = new Promise(resolve => dialog.addEventListener('close', resolve, {once:true}));
        dialog.showModal();
        await closed;
        return dialog.returnValue === 'start';
    } finally { dialog.remove(); }
}

async function characterPreparationRequest(collection, preparation, localModel) {
    const provider = tolmachPrefs.getItem('glossaryBackend') || 'ollama';
    const body = {provider, collection, model:localModel || tolmachPrefs.getItem('generalInstructModel')};
    if (provider === 'custom_api') {
        const baseUrl = tolmachPrefs.getItem('glossaryApiBaseUrl') || defaultApiBase;
        const format = tolmachPrefs.getItem('glossaryApiFormat') || 'chat_completions';
        body.model = tolmachPrefs.getItem('glossaryApiModel') || 'gpt-6-luna';
        const pending = preparation?.packets?.find(packet => packet.state === 'sent');
        if (!await confirmCharacterRequest(body.model, Boolean(pending))) return null;
        Object.assign(body, {baseUrl, format, effort:tolmachPrefs.getItem('glossaryApiReasoningEffort') || 'auto',
            key:browserApiKey('glossary',baseUrl,format), confirmExternal:true});
        if (pending) body.retry = [preparation.job,pending.seq];
    }
    if (!body.model) throw Error(i18n.t('characters.provider'));
    return body;
}
