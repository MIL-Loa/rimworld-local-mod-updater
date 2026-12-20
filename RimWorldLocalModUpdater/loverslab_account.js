(() => {
    // Return only the sign-in state and a short display name, never a page or link.
    const allowed = ['https://www.loverslab.com', 'https://loverslab.com'];
    if (!allowed.includes(location.origin) || document.readyState === 'loading')
        return {state: 'loading'};
    const path = location.pathname.replace(/\/+$/, '').toLowerCase();
    if (!['', '/index.php', '/login', '/settings', '/forums'].includes(path)
        && !path.startsWith('/settings/')) return {state: 'unknown'};
    const find = selector => document.querySelector(selector);
    const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
    if (find('#challenge-running, #challenge-stage, form#challenge-form') ||
        /just a moment|security verification|attention required/i.test(document.title))
        return {state: 'verification'};

    // Restrict account links to the site's navigation. Post authors and links in
    // comments must never be interpreted as the current user.
    const nav = '#elUserNav, #elUserLink_menu, #elUserLinkMenu, [data-role="userMenu"], body > header, [role="banner"], #ipsLayout_header, #elMobileDrawer, #elMobileNav';
    const links = [...document.querySelectorAll(':is(' + nav + ') a[href]')];
    function localPath(link) {
        try {
            const target = new URL(link.href);
            return allowed.includes(target.origin) ? target.pathname.toLowerCase().replace(/\/+$/, '') : '';
        } catch { return ''; }
    }
    const logout = links.some(link => localPath(link) === '/logout');
    const signIn = links.some(link => localPath(link) === '/login' && visible(link));
    const loginForm = [...document.querySelectorAll('input[type="password"]')].some(visible)
        && (path === '/login' || !!find('form[action*="/login/"], #elLoginForm'));
    if (loginForm) return {state: 'guest'};
    const user = find('#elUserLink, #elUserLink_mobile') ||
        find('#elUserNav [data-role="userLink"], [data-role="userMenu"] [data-role="userName"]');
    const memberProfile = links.find(link => link.closest('#elUserNav, #elUserLink_menu, [data-role="userMenu"]')
        && localPath(link).startsWith('/profile/'));
    const label = node => (node?.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 90);
    const name = label(user) || label(memberProfile);
    const userProfile = user?.matches('a[href]') && localPath(user).startsWith('/profile/');
    const guestLabel = /^(sign in|log in|login|guest|로그인|손님|회원가입)$/i.test(name);
    if (logout || (!signIn && !guestLabel && (name || memberProfile || userProfile))) {
        return {state: 'member', name: guestLabel ? '' : name};
    }
    if (signIn || guestLabel) return {state: 'guest'};
    return {state: 'unknown'};
})()
