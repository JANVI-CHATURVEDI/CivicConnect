'use strict';

(function () {
    const page = document.querySelector('.public-explorer-page');
    if (!page) return;

    const forms = [...page.querySelectorAll('[data-explorer-form]')];
    const loadingStatus = document.createElement('p');
    loadingStatus.className = 'sr-only';
    loadingStatus.setAttribute('role', 'status');
    page.append(loadingStatus);

    function resetLoadingState() {
        forms.forEach(form => form.removeAttribute('aria-busy'));
        loadingStatus.textContent = '';
    }

    forms.forEach(form => {
        form.addEventListener('submit', () => {
            form.setAttribute('aria-busy', 'true');
            loadingStatus.textContent = 'Loading public reports…';
        });
    });
    window.addEventListener('pageshow', resetLoadingState);

    const trend = page.querySelector('.explorer-trend');
    const bars = [...page.querySelectorAll('.explorer-trend-bar')];
    if (trend && bars.length) {
        const readout = page.querySelector('.trend-readout');
        const scrubber = document.createElement('input');
        scrubber.type = 'range';
        scrubber.min = 0;
        scrubber.max = bars.length - 1;
        scrubber.setAttribute('aria-label', 'Reports by period');
        trend.append(scrubber);
        readout.hidden = false;
        let selected;
        function showPeriod(index) {
            if (selected === bars[index]) return;
            selected?.classList.remove('is-current');
            selected = bars[index];
            selected.classList.add('is-current');
            scrubber.value = index;
            scrubber.setAttribute('aria-valuetext', selected.dataset.label);
            readout.textContent = selected.dataset.label;
        }
        showPeriod(bars.length - 1);
        scrubber.addEventListener('input', () => showPeriod(scrubber.valueAsNumber));
        scrubber.addEventListener('pointermove', event => {
            if (event.pointerType !== 'mouse' || event.buttons) return;
            const index = Math.floor(event.offsetX / scrubber.clientWidth * bars.length);
            showPeriod(Math.max(0, Math.min(index, bars.length - 1)));
        });
    }

    const { gsap, ScrollTrigger } = window;
    if (!gsap || !ScrollTrigger) return;
    gsap.registerPlugin(ScrollTrigger);

    const hero = page.querySelector('[data-explorer-hero]');
    const motion = gsap.matchMedia();
    const motionEase = 'power2.out';

    function enterExplorer() {
        if (!hero || location.hash || window.scrollY > 1 || performance.now() > 1800) return;
        if (performance.getEntriesByType('navigation')[0]?.type === 'back_forward') return;

        const line = document.createElement('span');
        line.className = 'explorer-entrance-line';
        line.setAttribute('aria-hidden', 'true');
        hero.append(line);
        const title = hero.querySelector('h1');
        const curtain = hero.querySelector('.explorer-hero-photo');
        const copy = hero.querySelector('.explorer-hero-inner p');
        const timeline = gsap.timeline({ defaults: { ease: motionEase }, onComplete: () => line.remove() });
        timeline
            .fromTo(line, { scaleX: 0 }, { scaleX: 1, opacity: 0, duration: .75 }, 0)
            .from(curtain || hero.querySelector('.explorer-hero-inner'), {
                clipPath: 'inset(0 0 100% 0)', duration: .72, clearProps: 'clipPath',
            }, .04)
            .from(page.querySelectorAll('.site-header .city-nav a'), {
                opacity: .35, y: -5, stagger: .025, duration: .31, clearProps: 'opacity,transform',
            }, .1)
            .from(title.children.length ? title.children : title, {
                clipPath: 'inset(0 0 100% 0)', y: 9, duration: .48, stagger: .08, clearProps: 'clipPath,transform',
            }, .19)
            .from(copy, { opacity: .4, y: 7, duration: .34, clearProps: 'opacity,transform' }, .38);
        function finishEntrance() {
            timeline.progress(1);
        }
        page.addEventListener('focusin', finishEntrance, { once: true });
        page.addEventListener('pointerdown', finishEntrance, { once: true });
        return () => {
            page.removeEventListener('focusin', finishEntrance);
            page.removeEventListener('pointerdown', finishEntrance);
            line.remove();
        };
    }

    function animateMetric(metric) {
        const displayValue = metric.textContent.trim();
        const match = displayValue.match(/^(\d[\d,]*(?:\.\d+)?)([%h]?)$/);
        if (!match) return;
        const value = Number(match[1].replaceAll(',', ''));
        if (!Number.isFinite(value) || value <= 0) return;
        const visual = document.createElement('span');
        visual.setAttribute('aria-hidden', 'true');
        visual.textContent = displayValue;
        const accessible = document.createElement('span');
        accessible.className = 'sr-only';
        accessible.textContent = displayValue;
        metric.replaceChildren(visual, accessible);
        const counter = { value: 0 };
        const places = (match[1].split('.')[1] || '').length;
        gsap.to(counter, {
            value,
            duration: .62,
            ease: motionEase,
            scrollTrigger: { trigger: metric, start: 'top 93%', once: true },
            onUpdate() {
                visual.textContent = counter.value.toLocaleString('en-IN', {
                    minimumFractionDigits: places,
                    maximumFractionDigits: places,
                }) + match[2];
            },
            onComplete() { visual.textContent = displayValue; },
        });
        return () => { metric.textContent = displayValue; };
    }

    motion.add('(prefers-reduced-motion: no-preference)', () => {
        const clearEntrance = enterExplorer();
        const metricCleanups = [...page.querySelectorAll('[data-count-up]')].map(animateMetric);
        const metrics = page.querySelector('.explorer-metrics');
        if (metrics) {
            gsap.from(metrics.querySelectorAll('.pulse-stat-icon'), {
                scale: .55, rotation: -18, y: 10, duration: .72, stagger: .06,
                ease: 'back.out(1.65)', clearProps: 'transform',
                scrollTrigger: { trigger: metrics, start: 'top 92%', once: true },
            });
        }
        if (bars.length) {
            gsap.from(bars, {
                scaleY: 0, duration: .46, stagger: { amount: .25 }, ease: motionEase,
                scrollTrigger: { trigger: trend, start: 'top 90%', once: true },
                clearProps: 'transform',
            });
        }
        page.querySelectorAll('.explorer-analytics .breakdown').forEach(breakdown => {
            gsap.from(breakdown.querySelectorAll('.explorer-breakdown-bar span'), {
                scaleX: 0, duration: .44, stagger: .045, ease: motionEase,
                scrollTrigger: { trigger: breakdown, start: 'top 94%', once: true },
                clearProps: 'transform',
            });
        });
        const rows = page.querySelectorAll('.explorer-report-row');
        if (rows.length) {
            ScrollTrigger.batch(rows, {
                start: 'top 98%', once: true, interval: .06, batchMax: 5,
                onEnter: group => gsap.from(group, {
                    y: 14, opacity: .6, stagger: .055, duration: .55,
                    ease: 'power3.out', clearProps: 'opacity,transform',
                }),
            });
        }
        const skyline = page.querySelector('[data-skyline]');
        if (skyline) {
            const length = skyline.getTotalLength();
            gsap.fromTo(skyline, { strokeDasharray: length, strokeDashoffset: length },
                { strokeDashoffset: 0, duration: .78, ease: motionEase, scrollTrigger: { trigger: skyline, once: true } });
        }
        return () => {
            clearEntrance?.();
            metricCleanups.forEach(cleanup => cleanup?.());
        };
    });

    motion.add('(min-width: 940px) and (prefers-reduced-motion: no-preference)', () => {
        const image = hero?.querySelector('.explorer-hero-photo img');
        if (image) {
            gsap.to(image, {
                yPercent: 7, ease: 'none',
                scrollTrigger: { trigger: hero, start: 'top top', end: 'bottom top', scrub: .25 },
            });
        }
    });

    window.addEventListener('pagehide', event => {
        if (!event.persisted) motion.revert();
    });
})();
