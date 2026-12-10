// All network checks and file operations are owned by the Portable process.
if (portableMode) document.addEventListener('DOMContentLoaded', async () => {
    const picker = document.querySelector('.brand .language-picker');
    if (!picker) return;

    const wait = () => new Promise(resolve => setTimeout(resolve, 600));
    async function request(action = '', data = {}) {
        const response = await fetch(portableApi + '/update' + (action ? '/' + action : ''), action ? {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
        } : {});
        if (response.status === 404 || response.status === 503) throw new Error('unavailable');
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'unavailable');
        return result;
    }

    const statusKeys = {
        downloading: 'update.downloading', verifying: 'update.verifying', ready: 'update.ready',
        restarting: 'update.restarting', cancelled: 'update.cancelled', busy: 'update.busy',
        space: 'update.space', files: 'update.files', integrity: 'update.integrity',
        archive: 'update.archive', network: 'update.network', unavailable: 'update.unavailable',
    };
    const preparing = phase => ['downloading', 'verifying'].includes(phase);
    const megabytes = bytes => new Intl.NumberFormat(i18n.locale, {
        style: 'unit', unit: 'megabyte', maximumFractionDigits: 1,
    }).format(bytes / 1000000);

    function showDialog(initial, rolledBack = false) {
        let state = initial;
        let phase = state.phase;
        let working = false;
        let cancelling = false;
        let cancellationRequested = false;
        const release = state.available;
        const dialog = document.createElement('dialog');
        dialog.className = 'portable-update-dialog';
        dialog.setAttribute('aria-labelledby', 'portable-update-title');
        const title = document.createElement('h2');
        title.id = 'portable-update-title';
        i18n.bind(title, 'update.title');
        const content = document.createElement('div');
        const details = document.createElement('p');
        const bytes = document.createElement('p');
        if (release) {
            const heading = document.createElement('h3');
            i18n.bind(heading, 'update.notes');
            const notes = document.createElement('div');
            notes.className = 'portable-release-notes';
            notes.dir = 'auto';
            if (release.notes.trim()) notes.textContent = release.notes;
            else i18n.bind(notes, 'update.no_notes');
            notes.tabIndex = 0;
            const restart = document.createElement('p');
            i18n.bind(restart, 'update.notice');
            const data = document.createElement('p');
            i18n.bind(data, 'update.data');
            content.append(details, bytes, heading, notes, restart, data);
        }
        const progress = document.createElement('progress');
        progress.max = release?.size || 1;
        i18n.bind(progress, 'update.progress', {}, 'aria-label');
        const status = document.createElement('p');
        status.setAttribute('role', 'status');
        const actions = document.createElement('div');
        actions.className = 'portable-update-actions';
        const start = document.createElement('button');
        start.className = 'update-primary';
        const cancel = document.createElement('button');
        actions.append(start, cancel);
        dialog.append(title, content, progress, status, actions);

        function render() {
            if (release) {
                i18n.bind(details, 'update.versions', {current: `v${state.current}`, available: `v${release.version}`});
                i18n.bind(bytes, 'update.size', {size: megabytes(release.size)});
            }
            const ready = phase === 'ready' || phase === 'busy' || state.phase === 'ready';
            start.hidden = !release || working || phase === 'restarting';
            i18n.bind(start, ready ? 'update.restart' : 'update.download_install');
            i18n.bind(cancel, phase === 'restarting' || ready || !release ? 'update.close' : 'update.cancel');
            cancel.disabled = phase === 'restarting' || cancelling || (working && !preparing(phase));
            progress.hidden = !preparing(phase);
            progress.value = state.received;
            if (cancelling) i18n.bind(status, 'update.cancelling');
            else if (rolledBack && !working && phase === 'idle') i18n.bind(status, 'update.rolled_back');
            else if (statusKeys[phase]) {
                i18n.bind(status, statusKeys[phase], {
                    received: megabytes(state.received), total: megabytes(release?.size || 0),
                });
            } else status.textContent = '';
        }

        async function poll(installWhenReady) {
            working = true;
            render();
            try {
                while (preparing(state.phase) && dialog.open) {
                    await wait();
                    state = await request();
                    phase = state.phase;
                    if (!preparing(phase)) cancelling = false;
                    render();
                }
                if (state.phase === 'ready' && installWhenReady && !cancellationRequested && dialog.open) {
                    if (window.tolmachCanLeaveSettings && !await window.tolmachCanLeaveSettings()) return;
                    state = await request('install', {confirmed: true});
                    phase = state.phase;
                }
            } catch (error) {
                phase = error.message in statusKeys ? error.message : 'unavailable';
            } finally {
                cancelling = false;
                working = false;
                render();
            }
        }

        start.onclick = async () => {
            cancellationRequested = false;
            start.disabled = true;
            cancel.disabled = true;
            try {
                if (state.phase !== 'ready') {
                    state = await request('download', {confirmed: true, version: release.version});
                    phase = state.phase;
                }
                await poll(true);
            } catch (error) {
                phase = error.message in statusKeys ? error.message : 'unavailable';
                render();
            } finally {
                start.disabled = false;
            }
        };
        async function dismiss() {
            if (phase === 'restarting' || cancelling) return;
            if (!preparing(phase)) {
                if (!working) dialog.close();
                return;
            }
            cancelling = true;
            cancellationRequested = true;
            render();
            try {
                state = await request('cancel');
                phase = state.phase;
            } catch {
                cancelling = false;
                render();
            }
        }
        cancel.onclick = dismiss;
        dialog.addEventListener('cancel', event => {
            event.preventDefault();
            dismiss();
        });
        dialog.addEventListener('close', () => {
            document.removeEventListener('tolmach:language', render);
            dialog.remove();
        }, {once: true});
        document.addEventListener('tolmach:language', render);
        document.body.append(dialog);
        render();
        dialog.showModal();
        if (preparing(phase)) void poll(false);
    }

    try {
        let state = await request();
        if (state.validating) {
            if (document.readyState !== 'complete') {
                await new Promise(resolve => window.addEventListener('load', resolve, {once: true}));
            }
            if (!document.querySelector('.brand-version') || !document.getElementById('translationForm')) return;
            await request('boot');
        }
        const rolledBack = state.rolledBack;
        while (state.phase === 'checking') {
            await wait();
            state = await request();
        }
        if (state.available) {
            const group = document.createElement('div');
            group.className = 'portable-update-tools';
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'portable-update-button';
            const icon = document.createElement('span');
            icon.setAttribute('aria-hidden', 'true');
            icon.textContent = '⤓';
            const label = document.createElement('span');
            i18n.bind(label, 'update.button', {version: `v${state.available.version}`});
            button.append(icon, label);
            button.onclick = async () => {
                button.disabled = true;
                try { showDialog(await request()); }
                catch { showDialog({...state, phase: 'unavailable'}); }
                finally { button.disabled = false; }
            };
            picker.replaceWith(group);
            group.append(picker, button);
        }
        if (rolledBack) showDialog(state, true);
    } catch (error) {
        console.debug('TolmachEX update status is unavailable', error);
    }
}, {once: true});
