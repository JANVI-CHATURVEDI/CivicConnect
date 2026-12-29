'use strict';

(function () {
    const home = document.querySelector('[data-editorial-home]');
    const { gsap, ScrollTrigger, SplitText, Flip } = window;
    if (!home || !gsap || !ScrollTrigger || !SplitText) return;

    gsap.registerPlugin(ScrollTrigger, SplitText);
    if (Flip) gsap.registerPlugin(Flip);
    const motion = gsap.matchMedia();
    const hero = home.querySelector('.city-hero');
    const nav = document.querySelector('.site-header .header-inner');
    const photo = hero.querySelector('.city-scene picture');
    const headlines = hero.querySelectorAll('h1 > span');
    const liveCard = hero.querySelector('.city-live');
    const navigation = performance.getEntriesByType('navigation')[0];

    motion.add('(min-width: 1060px) and (hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)', () => {
        const stage = home.querySelector('.category-stage');
        const toggle = home.querySelector('.category-motion');
        if (!stage || !toggle) return;
        const grid = stage.querySelector('.city-category-grid');
        const links = [...grid.children];
        if (links.length !== 8) return;

        const copies = links.map(link => {
            const copy = link.cloneNode(true);
            copy.setAttribute('aria-hidden', 'true');
            copy.tabIndex = -1;
            const image = copy.querySelector('img');
            if (image) {
                image.addEventListener('load', () => image.setAttribute('data-photo-ready', ''), { once: true });
                if (image.complete && image.naturalWidth) image.setAttribute('data-photo-ready', '');
            }
            return copy;
        });
        grid.append(...copies);
        const icon = toggle.querySelector('use');
        const sprite = icon.getAttribute('href').split('#')[0];
        function setMoving(moving) {
            stage.classList.toggle('is-moving', moving);
            toggle.querySelector('span').textContent = moving ? 'Pause motion' : 'Play motion';
            icon.setAttribute('href', sprite + (moving ? '#pause' : '#play'));
        }
        function toggleMotion() {
            setMoving(!stage.classList.contains('is-moving'));
        }
        function revealFocusedCard(event) {
            if (event.target.matches(':focus-visible')) setMoving(false);
        }
        const visibility = new IntersectionObserver(([entry]) => {
            stage.classList.toggle('in-view', entry.isIntersecting);
        });
        visibility.observe(stage);
        toggle.hidden = false;
        setMoving(!stage.contains(document.activeElement));
        toggle.addEventListener('click', toggleMotion);
        grid.addEventListener('focusin', revealFocusedCard);
        return () => {
            visibility.disconnect();
            toggle.removeEventListener('click', toggleMotion);
            grid.removeEventListener('focusin', revealFocusedCard);
            toggle.hidden = true;
            stage.classList.remove('is-moving', 'in-view');
            copies.forEach(copy => copy.remove());
        };
    });

    function playEntrance() {
        if (location.hash || window.scrollY > 1 || navigation?.type === 'back_forward' || performance.now() > 2200) return;
        const entrance = gsap.timeline({ defaults: { ease: 'power3.out' } });
        entrance
            .fromTo(hero, { clipPath: 'inset(0 0 94% 0)' }, {
                clipPath: 'inset(0 0 0% 0)',
                duration: .82,
                clearProps: 'clipPath',
            })
            .from(nav, { y: -13, opacity: .15, duration: .4, clearProps: 'transform,opacity' }, .14)
            .from(photo.querySelector('img'), { scale: 1.06, duration: .88, clearProps: 'transform' }, 0)
            .from(headlines, {
                yPercent: 23, clipPath: 'inset(0 0 100% 0)',
                duration: .55, stagger: .12, clearProps: 'clipPath,transform',
            }, .2)
            .from(liveCard, { opacity: .25, y: 12, duration: .35, clearProps: 'opacity,transform' }, .49);
        const finish = () => entrance.progress(1);
        document.addEventListener('focusin', finish, { once: true });
        document.addEventListener('pointerdown', finish, { once: true });
        return () => {
            document.removeEventListener('focusin', finish);
            document.removeEventListener('pointerdown', finish);
        };
    }

    function animateJourney() {
        const journey = home.querySelector('[data-journey]');
        const wheel = journey.querySelector('.journey-wheel');
        const ring = wheel.querySelector('.journey-ring');
        const steps = [...journey.querySelectorAll('[data-journey-step]')];
        const cards = steps.map(step => step.querySelector('img'));
        ring.append(...cards);
        const count = journey.querySelector('.journey-count');
        const arrows = journey.querySelectorAll('[data-turn]');
        const status = journey.querySelector('[role="status"]');
        const controller = new AbortController();
        const options = { signal: controller.signal };
        const clamp = gsap.utils.clamp(0, steps.length - 1);
        const state = { turn: 0 };
        let target = -1;
        let drag;
        let frame;
        const track = journey.parentElement;
        journey.classList.add('journey-animated');

        function draw() {
            cards.forEach((card, index) => {
                const distance = index - state.turn;
                const depth = Math.min(1, Math.abs(distance));
                card.style.transform = `translateY(${distance * 82}%) rotateX(${-distance * 38}deg) scale(${1 - depth * .2})`;
                card.style.opacity = 1 - depth * depth;
            });
        }

        function stops() {
            const start = track.getBoundingClientRect().top + window.scrollY - parseFloat(getComputedStyle(journey).top);
            const travel = track.offsetHeight - journey.offsetHeight;
            return steps.map((_, index) => start + travel * index / (steps.length - 1));
        }

        function select(turn) {
            window.scrollTo({ top: stops()[clamp(turn)], behavior: 'smooth' });
        }

        function syncScroll() {
            frame = 0;
            const positions = stops();
            const y = window.scrollY;
            let turn = 0;
            for (let i = 1; i < positions.length; i++) {
                const progress = (y - positions[i - 1]) / (positions[i] - positions[i - 1]);

                const t = gsap.utils.clamp(0, 1, (progress - .18) / .64);
                turn += t * t * (3 - 2 * t);
            }
            if (turn !== state.turn) {
                state.turn = turn;
                draw();
            }
            if (target === Math.round(turn)) return;
            target = Math.round(turn);
            arrows[0].disabled = target === 0;
            arrows[1].disabled = target === steps.length - 1;
            count.textContent = `0${target + 1} / 0${steps.length}`;
            journey.style.setProperty('--completion', (target + 1) / steps.length);
            status.textContent = steps[target].querySelector('h3').textContent;
            steps.forEach((step, i) => {
                const current = target === i;
                step.classList.toggle('is-current', current);
                const button = step.querySelector('button');
                const detail = step.querySelector('.journey-detail');
                if (!current && detail.contains(document.activeElement)) button.focus({ preventScroll: true });
                detail.inert = !current;
                button.setAttribute('aria-expanded', String(current));
            });
        }

        steps.forEach((step, index) => {
            const heading = step.querySelector('h3');
            const button = document.createElement('button');
            const detail = step.querySelector('.journey-detail');
            detail.id = step.id + '-detail';
            button.setAttribute('aria-controls', detail.id);
            button.textContent = heading.textContent;
            heading.replaceChildren(button);
            button.addEventListener('click', () => select(index), options);
        });
        arrows.forEach(button => button.addEventListener('click', () => select(target + Number(button.dataset.turn)), options));
        wheel.addEventListener('keydown', event => {
            const turns = { ArrowUp: target - 1, ArrowDown: target + 1, Home: 0, End: steps.length - 1 };
            if (!Object.hasOwn(turns, event.key)) return;
            event.preventDefault();
            select(turns[event.key]);
        }, options);
        function queueScroll() {
            if (!frame) frame = requestAnimationFrame(syncScroll);
        }
        window.addEventListener('scroll', queueScroll, { ...options, passive: true });
        window.addEventListener('resize', queueScroll, options);
        window.addEventListener('pageshow', queueScroll, options);
        wheel.addEventListener('pointerdown', event => {
            if (event.pointerType !== 'mouse' || event.button) return;
            drag = { y: event.clientY, scroll: window.scrollY };
            wheel.setPointerCapture(event.pointerId);
        }, options);
        wheel.addEventListener('pointermove', event => {
            if (!drag || !wheel.hasPointerCapture(event.pointerId)) return;
            window.scrollTo({ top: drag.scroll + (drag.y - event.clientY) * 1.6, behavior: 'instant' });
        }, options);
        wheel.addEventListener('lostpointercapture', () => {
            drag = null;
        }, options);
        function followHash() {
            const index = steps.findIndex(step => '#' + step.id === location.hash);
            if (index >= 0) window.scrollTo({ top: stops()[index], behavior: 'instant' });
        }
        window.addEventListener('hashchange', followHash, options);
        if (document.readyState === 'complete') followHash();
        else window.addEventListener('load', followHash, { ...options, once: true });
        const observer = new ResizeObserver(queueScroll);
        observer.observe(wheel);
        observer.observe(journey);
        draw();
        syncScroll();
        return () => {
            controller.abort();
            cancelAnimationFrame(frame);
            observer.disconnect();
            journey.classList.remove('journey-animated');
            steps.forEach((step, index) => {
                cards[index].removeAttribute('style');
                step.prepend(cards[index]);
                step.classList.remove('is-current');
                step.querySelector('.journey-detail').inert = false;
                const heading = step.querySelector('h3');
                heading.textContent = heading.textContent;
            });
        };
    }

    motion.add('(prefers-reduced-motion: no-preference)', () => {
        const updates = home.querySelector('.city-updates');
        const cards = updates.querySelectorAll('.update-card');
        const hover = new AbortController();
        if (cards.length) {
            gsap.from(cards, {
                y: 24, opacity: .45, duration: .68, stagger: .09, ease: 'power3.out',
                scrollTrigger: { trigger: updates, start: 'top 92%', once: true },
                clearProps: 'transform,opacity',
            });
            cards.forEach(card => {
                card.addEventListener('pointermove', event => {
                    if (event.pointerType !== 'mouse') return;
                    const rect = card.getBoundingClientRect();
                    card.style.setProperty('--spot-x', event.clientX - rect.left + 'px');
                    card.style.setProperty('--spot-y', event.clientY - rect.top + 'px');
                }, { signal: hover.signal });
            });
        }
        const clearEntrance = playEntrance();
        const splitHeading = SplitText.create('#city-impact-title', {
            type: 'words',
            mask: 'words',
            aria: 'auto',
            onSplit(split) {
                return gsap.from(split.words, {
                    yPercent: 42,
                    duration: .58,
                    stagger: .045,
                    ease: 'power2.out',
                    scrollTrigger: { trigger: split.elements[0], start: 'top 90%', once: true },
                    clearProps: 'transform',
                });
            },
        });
        const skyline = document.querySelector('[data-skyline]');
        if (skyline) {
            const length = skyline.getTotalLength();
            gsap.fromTo(skyline, { strokeDasharray: length, strokeDashoffset: length }, {
                strokeDashoffset: 0,
                duration: 1.15,
                ease: 'power1.inOut',
                scrollTrigger: { trigger: '.city-footer', start: 'top 100%', once: true },
            });
        }
        return () => {
            hover.abort();
            clearEntrance?.();
            splitHeading.revert();
        };
    });

    motion.add('(min-width: 761px) and (prefers-reduced-motion: no-preference)', () => {
        gsap.to(photo, {
            yPercent: 6,
            ease: 'none',
            scrollTrigger: { trigger: hero, start: 'top top', end: 'bottom top', scrub: true },
        });
        gsap.to(hero.querySelector('.city-hero-text'), {
            y: -35,
            ease: 'none',
            scrollTrigger: { trigger: hero, start: 'top top', end: 'bottom top', scrub: true },
        });
        gsap.to(liveCard, {
            y: 42,
            ease: 'none',
            scrollTrigger: { trigger: hero, start: 'top top', end: 'bottom top', scrub: true },
        });
    });

    motion.add('(min-height: 620px) and (prefers-reduced-motion: no-preference)', animateJourney);

    window.addEventListener('pagehide', event => {
        if (!event.persisted) motion.revert();
    });
})();
