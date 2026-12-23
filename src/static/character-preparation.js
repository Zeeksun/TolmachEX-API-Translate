// Gateway shared by the home page and editor. The dialog defaults to cancellation.
async function confirmCharacterRequest(model, uncertain, canSplit, retry=false) {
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
    form.append(message,cancel,button('acceptCharacterRequest','start',retry || !model?'cards.payAgain':'characters.home_prepare'));
    if(canSplit)form.append(button('splitCharacterRequest','smaller','cards.splitRetry'));
    dialog.append(form);
    document.body.append(dialog);
    try {
        const closed = new Promise(resolve => dialog.addEventListener('close', resolve, {once:true}));
        dialog.showModal();
        await closed;
        return dialog.returnValue;
    } finally { dialog.remove(); }
}

function getGlossaryApiSettings() {
    const baseUrl = tolmachPrefs.getItem('glossaryApiBaseUrl') || defaultApiBase;
    const apiFormat = tolmachPrefs.getItem('glossaryApiFormat') || 'chat_completions';
    return {
        baseUrl,
        apiFormat,
        model: tolmachPrefs.getItem('glossaryApiModel') || 'gpt-6-luna',
        reasoningEffort: tolmachPrefs.getItem('glossaryApiReasoningEffort') || 'auto',
        apiKey: browserApiKey('glossary', baseUrl, apiFormat),
    };
}

function castChoice(role) {
    const choice=document.getElementById(role)?.value;
    if(choice!=='ollama')return choice || tolmachPrefs.getItem(role) || '';
    const option=document.getElementById(role+'Local')?.selectedOptions[0];
    if(!option || option.disabled)throw Error(i18n.t('cards.unavailable'));
    return 'ollama:'+option.value;
}

function characterVerificationSettings() {
    const choice=castChoice('characterReviewer');
    if(choice.startsWith('ollama:'))return {provider:'ollama',model:choice.slice(7)};
    return {...frontierReviewSettings('frontier'), timeoutSeconds:tolmachPrefs.getItem('characterTimeout') || 'auto'};
}

function characterPreparationModel(localModel) {
    const choice=castChoice('characterExtractor');
    if(choice.startsWith('ollama:'))return choice.slice(7);
    if(choice==='api')return tolmachPrefs.getItem('glossaryApiModel') || 'gpt-6-luna';
    return tolmachPrefs.getItem('glossaryBackend') === 'custom_api'
        ? tolmachPrefs.getItem('glossaryApiModel') || 'gpt-6-luna'
        : localModel || tolmachPrefs.getItem('generalInstructModel') || '';
}

function characterPreparationReason(code) {
    if(code==='different_people')return i18n.t('characters.different_people');
    if(['different_agreement','different_pronouns','different_number','different_address','different_identity'].includes(code))
        return i18n.t('characters.'+code.slice(10))+' · '+i18n.t('cards.manualProtected');
    if (['auth','billing','temporary','timeout','network','http_json','api_error','reasoning_unsupported',
         'filtered','refusal','truncated','incomplete','empty','process_interrupted','damaged','cancelled'].includes(code))
        return i18n.t('prepare.reason.'+code);
    const key='characters.'+code;
    const translated=i18n.t(key);
    return translated===key ? i18n.t('characters.invalid') : translated;
}

async function characterPreparationRequest(collection, preparation, localModel) {
    if (tolmachPrefs.getItem('useCharacterCards') !== 'true') throw Error(i18n.t('cards.enable'));
    const choice=castChoice('characterExtractor');
    const provider=choice ? (choice==='api'?'custom_api':'ollama') : tolmachPrefs.getItem('glossaryBackend') || 'ollama';
    const body = {provider, collection, model:characterPreparationModel(localModel)};
    if (provider === 'custom_api') {
        const api = getGlossaryApiSettings();
        const pending = preparation?.packets?.find(packet => packet.state === 'sent');
        const choice=await confirmCharacterRequest(body.model, Boolean(pending && preparation.uncertain), preparation?.canSplit);
        if (!['start','smaller'].includes(choice)) return null;
        if (choice==='smaller') body.smallerRetry=true;
        Object.assign(body, {baseUrl:api.baseUrl, format:api.apiFormat, effort:api.reasoningEffort,
            key:api.apiKey, confirmExternal:true});
        if (pending) body.retry = [preparation.job,pending.seq];
    }
    if (!body.model) throw Error(i18n.t('characters.provider'));
    return body;
}
