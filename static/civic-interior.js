'use strict';

(() => {
    const content = document.querySelector('main#content');
    if (!content) return;

    const sectionNav = content.querySelector('[data-report-section-nav]');
    if (sectionNav && 'IntersectionObserver' in window) {
        const sectionLinks = new Map();
        for (const link of sectionNav.querySelectorAll('a[href^="#"]')) {
            const section = document.getElementById(link.hash.slice(1));
            if (section) sectionLinks.set(section, link);
        }
        const currentSection = new IntersectionObserver(entries => {
            const activeSection = entries.find(entry => entry.isIntersecting)?.target;
            if (!activeSection) return;
            for (const [section, link] of sectionLinks) {
                if (section === activeSection) link.setAttribute('aria-current', 'location');
                else link.removeAttribute('aria-current');
            }
        }, { rootMargin: '-20% 0px -60% 0px' });
        for (const section of sectionLinks.keys()) currentSection.observe(section);
    }

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    if (reducedMotion.matches || typeof content.animate !== 'function' || !('IntersectionObserver' in window)) return;

    const running = new Set();
    const easing = 'cubic-bezier(.2,.68,.24,1)';

    function animate(element, keyframes, duration, delay = 0) {
        const animation = element.animate(keyframes, { duration, delay, easing, fill: 'backwards' });
        running.add(animation);
        function forgetAnimation() { running.delete(animation); }
        animation.addEventListener('finish', forgetAnimation, { once: true });
        animation.addEventListener('cancel', forgetAnimation, { once: true });
        return animation;
    }

    const heading = content.querySelector('h1');
    const stage = heading?.closest('.page-header, .dash-head, .auth-aside, .faq-hero, .privacy-hero, .terms-hero, .guide-hero');
    if (stage && !location.hash && !content.contains(document.activeElement)) {
        animate(heading, [
            { clipPath: 'inset(0 0 28% 0)', opacity: .75, transform: 'translateY(7px)' },
            { clipPath: 'inset(0)', opacity: 1, transform: 'translateY(0)' },
        ], 390);
        const introduction = stage.querySelector('p');
        if (introduction) animate(introduction, [{ translate: '0 5px' }, { translate: '0 0' }], 310, 100);
        const photo = stage.querySelector('.faq-hero-photo');
        if (photo) animate(photo, [{ clipPath: 'inset(0 18% 0 0)' }, { clipPath: 'inset(0)' }], 480);
    }

    const entrances = new Map();
    function register(selector, direction = 'up') {
        document.querySelectorAll(selector).forEach(element => entrances.set(element, direction));
    }

    register(`
        .city-metrics > div, .city-journey-header, .city-impact-band dl > div,
        .city-callout .shell > a, .city-footer-main > *, .city-copyright,
        .explorer-toolbar, .explorer-metrics .stat, .explorer-directory-results .explorer-panel-heading,
        .explorer-analyst, .weekly-briefing, .explorer-method,
        .metric-cards .stat, .briefing, .queue-filters, .field-queue-map,
        .page .panel, .form-section, .workspace-report-row, .faq-tools, .faq-group, .terms-articles > *,
        .privacy-processing, .privacy-service, .analytics-volume .analytics-trend
    `);
    register(`
        .city-categories > div:first-child, .city-map-intro, .updates-intro,
        .city-feedback > div:first-child, .city-callout .shell > div,
        .explorer-preview-intro, .explorer-map .explorer-panel-heading,
        .auth-points > li, .profile-identity, .privacy-record-card:first-child, .analytics-charts > :nth-child(odd)
    `, 'left');
    register(`
        .category-stage, .city-journey-steps li > div, .city-map-area,
        .city-feedback-content, .explorer-analytics > section, .explorer-preview-search,
        .auth-card, .profile-settings > .panel, .privacy-record-private, .analytics-charts > :nth-child(even)
    `, 'right');
    register('.city-impact-band > img, .city-callout > img', 'photo');

    const skyline = document.querySelector('body:not(.home-page, .public-explorer-page) .city-footer [data-skyline]');
    if (skyline) entrances.set(skyline, 'skyline');

    function reveal(element, direction, delay, rect) {
        if (direction === 'skyline') {
            const length = element.getTotalLength();
            animate(element, [
                { strokeDasharray: length, strokeDashoffset: length },
                { strokeDasharray: length, strokeDashoffset: 0 },
            ], 800);
            return;
        }
        if (element.classList.contains('analytics-trend')) {
            const bars = element.querySelectorAll('.trend-bar:not(.analytics-trend-empty)');
            bars.forEach((bar, index) => animate(bar, [{ scale: '1 .05' }, { scale: '1 1' }], 400, index * 12));
            return;
        }
        if (direction === 'photo') {
            animate(element, [
                { clipPath: 'inset(0 0 36% 0)', scale: '1.06' },
                { clipPath: 'inset(0)', scale: '1' },
            ], 950, delay);
            return;
        }

        const compact = window.innerWidth < 760;
        const distance = compact ? 18 : 52;
        let x = 0;
        if (direction === 'left') x = -Math.min(distance, Math.max(0, rect.left));
        if (direction === 'right') x = Math.min(distance, Math.max(0, document.documentElement.clientWidth - rect.right));
        const y = x ? 10 : compact ? 24 : 38;
        animate(element, [
            { opacity: .12, translate: x + 'px ' + y + 'px' },
            { opacity: 1, translate: '0 0' },
        ], compact ? 560 : 760, delay);
    }

    const observer = new IntersectionObserver(entries => {
        const siblings = new Map();
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const element = entry.target;
            observer.unobserve(element);
            if (element.contains(document.activeElement) || element.matches(':target, :target *')) continue;
            if (element.closest('dialog, [hidden]') || element.querySelector(':target')) continue;
            const parent = element.parentElement;
            const order = siblings.get(parent) || 0;
            siblings.set(parent, order + 1);
            reveal(element, entrances.get(element), Math.min(order, 3) * 75, entry.boundingClientRect);
        }
    }, { rootMargin: '0px 0px -28px 0px' });
    entrances.forEach((direction, element) => observer.observe(element));

    function finishAnimations() {
        for (const animation of running) animation.finish();
    }
    function stopMotion() {
        observer.disconnect();
        finishAnimations();
    }
    document.addEventListener('focusin', finishAnimations);
    document.addEventListener('pointerdown', finishAnimations, { passive: true });
    reducedMotion.addEventListener('change', stopMotion, { once: true });
    window.addEventListener('pagehide', event => {
        if (!event.persisted) stopMotion();
    });
})();
