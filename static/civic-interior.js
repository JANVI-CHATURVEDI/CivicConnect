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
        if (introduction) animate(introduction, [{ opacity: .4, translate: '0 5px' }, { opacity: 1, translate: '0 0' }], 310, 100);
        const photo = stage.querySelector('.faq-hero-photo');
        if (photo) animate(photo, [{ clipPath: 'inset(0 18% 0 0)' }, { clipPath: 'inset(0)' }], 480);
    }

    const skyline = document.querySelector('.city-footer [data-skyline]');
    const sections = content.querySelectorAll('.faq-group > h2, .privacy-record-card, .profile-settings > .panel, .analytics-volume .analytics-trend');
    const observer = new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const element = entry.target;
            observer.unobserve(element);
            if (element === skyline) {
                const length = skyline.getTotalLength();
                animate(skyline, [
                    { strokeDasharray: length, strokeDashoffset: length },
                    { strokeDasharray: length, strokeDashoffset: 0 },
                ], 800);
            } else if (element.classList.contains('analytics-trend')) {
                const bars = element.querySelectorAll('.trend-bar:not(.analytics-trend-empty)');
                bars.forEach((bar, index) => animate(bar, [{ scale: '1 .05' }, { scale: '1 1' }], 400, index * 12));
            } else if (!element.contains(document.activeElement)) {
                animate(element, [{ opacity: .6, translate: '0 6px' }, { opacity: 1, translate: '0 0' }], 330);
            }
        }
    }, { threshold: .16 });
    sections.forEach(section => observer.observe(section));
    if (skyline) observer.observe(skyline);

    function finishAnimations() {
        for (const animation of running) animation.finish();
    }
    function stopMotion() {
        observer.disconnect();
        finishAnimations();
    }
    content.addEventListener('focusin', finishAnimations);
    reducedMotion.addEventListener('change', stopMotion, { once: true });
    window.addEventListener('pagehide', stopMotion, { once: true });
})();
