(function (requested) {
    function visible(element) {
        if (!element.getClientRects().length || element.closest('[hidden], [inert], [aria-hidden="true"]')) {
            return false;
        }
        let style = getComputedStyle(element);
        return style.visibility === 'visible' && style.opacity !== '0';
    }

    const dialogs = [...document.querySelectorAll('.ipsDialog, [role="dialog"], dialog[open]')]
        .filter(visible);
    const scope = dialogs.length ? dialogs[dialogs.length - 1] : document;
    const confirmation = /\b(accept|agree|consent|confirm|verify|sign\s*in|log\s*in)\b|동의|본인\s*인증|로그인/i;
    const blockingControl = 'input[type="password"], input[type="checkbox"][required], [name="cf-turnstile-response"], [name="g-recaptcha-response"], iframe[src*="challenges.cloudflare.com"], iframe[src*="/recaptcha/"]';
    const blocked = [...document.querySelectorAll(blockingControl)].some(visible)
        || (scope !== document && [...scope.querySelectorAll('button, a, input[type="submit"]')]
            .some(control => visible(control) && confirmation.test(control.innerText || control.value || control.getAttribute('aria-label') || '')));
    if (blocked) {
        return requested === null ? [] : false;
    }

    const options = [];
    for (const link of scope.querySelectorAll('a[href]')) {
        if (!visible(link) || link.getAttribute('aria-disabled') === 'true') {
            continue;
        }
        const url = new URL(link.href, document.baseURI);
        const actions = url.searchParams.getAll('do');
        if (!['loverslab.com', 'www.loverslab.com'].includes(url.host.toLowerCase())
            || url.protocol !== 'https:' || url.username || url.password
            || actions.length !== 1 || actions[0] !== 'download') {
            continue;
        }
        const labels = [link.innerText, link.title, link.getAttribute('aria-label')];
        if (labels.some(label => label && confirmation.test(label))) {
            continue;
        }
        const names = [
            ...labels,
            link.getAttribute('download'),
            link.getAttribute('data-filename'),
            link.closest('[data-filename]')?.getAttribute('data-filename')
        ].filter(Boolean).map(name => name.trim().slice(0, 300));
        options.push({link, href: url.href, names});
        if (options.length > 100) {
            return requested === null ? [] : false;
        }
    }
    const snapshot = options.map(({href, names}) => [href, ...names]);
    if (requested === null) {
        return snapshot;
    }
    if (JSON.stringify(snapshot) !== JSON.stringify(requested.links)) {
        return false;
    }
    const chosen = options.find(option => option.href === requested.href);
    if (!chosen) {
        return false;
    }
    chosen.link.click();
    return true;
})
