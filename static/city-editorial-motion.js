'use strict';

(function () {
    const home = document.querySelector('[data-editorial-home]');
    const { gsap, ScrollTrigger, SplitText, MotionPathPlugin, Flip } = window;
    if (!home || !gsap || !ScrollTrigger || !SplitText || !MotionPathPlugin) return;

    gsap.registerPlugin(ScrollTrigger, SplitText, MotionPathPlugin);
    if (Flip) gsap.registerPlugin(Flip);
    const motion = gsap.matchMedia();
    const hero = home.querySelector('.city-hero');
    const nav = document.querySelector('.site-header .header-inner');
    const photo = hero.querySelector('.city-scene picture');
    const headlines = hero.querySelectorAll('h1 > span');
    const liveCard = hero.querySelector('.city-live');
    const navigation = performance.getEntriesByType('navigation')[0];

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

    let initialStageLinkHandled = false;

    function animateJourney() {
        const journey = home.querySelector('[data-journey]');
        const steps = [...journey.querySelectorAll('[data-journey-step]')];
        const scenes = [...journey.querySelectorAll('[data-journey-scene]')];
        const stageLinks = [...journey.querySelectorAll('.city-journey-links a')];
        const route = journey.querySelector('[data-journey-line]');
        const dot = journey.querySelector('[data-journey-dot]');
        const routeLength = route.getTotalLength();
        const lastStep = steps.at(-1);
        let activeIndex = -1;
        let frame = 0;
        let activationLine;
        let imageTransition;
        journey.classList.add('journey-animated');

        const readingLine = () => {
            const margin = parseFloat(getComputedStyle(lastStep).scrollMarginTop) || 0;
            const padding = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
            return margin + padding + 15;
        };

        function selectStep(nextIndex, immediate = false) {
            if (nextIndex === activeIndex) return;
            imageTransition?.kill();

            const previousScene = scenes[activeIndex];
            const nextScene = scenes[nextIndex];
            gsap.set(scenes, { opacity: 0, zIndex: 0 });
            if (immediate || !previousScene) {
                gsap.set(nextScene, { opacity: 1 });
            } else {
                gsap.set(previousScene, { opacity: 1, zIndex: 1 });
                gsap.set(nextScene, { zIndex: 2 });
                imageTransition = gsap.to(nextScene, {
                    opacity: 1,
                    duration: .33,
                    ease: 'power2.out',
                    onComplete: () => gsap.set(previousScene, { opacity: 0 }),
                });
            }

            activeIndex = nextIndex;
            steps.forEach((step, index) => step.classList.toggle('is-current', index === activeIndex));
            stageLinks.forEach((link, index) => {
                if (index === activeIndex) link.setAttribute('aria-current', 'step');
                else link.removeAttribute('aria-current');
            });
        }

        gsap.set(route, { strokeDasharray: routeLength, strokeDashoffset: routeLength });
        const routeProgress = gsap.timeline({ paused: true })
            .to(route, { strokeDashoffset: 0, ease: 'none' }, 0)
            .to(dot, { motionPath: { path: route }, ease: 'none' }, 0);

        function syncStage(immediate = false) {
            const stepTops = steps.map(step => step.getBoundingClientRect().top);
            const nextIndex = stepTops.findLastIndex(top => top <= activationLine + 1);
            const distance = stepTops.at(-1) - stepTops[0];
            if (distance > 0) {
                routeProgress.progress(gsap.utils.clamp(0, 1, (activationLine - stepTops[0]) / distance));
            }
            selectStep(Math.max(0, nextIndex), immediate);
        }

        function queueSync() {
            if (frame) return;
            frame = requestAnimationFrame(() => {
                frame = 0;
                syncStage();
            });
        }

        function resizeJourney() {
            activationLine = readingLine();
            queueSync();
        }

        activationLine = readingLine();
        syncStage(true);
        window.addEventListener('scroll', queueSync, { passive: true });
        window.addEventListener('resize', resizeJourney);
        const storyObserver = new ResizeObserver(queueSync);
        storyObserver.observe(journey);

        let anchorFrame;
        const initialHash = location.hash;
        const linkedStep = steps.find(step => '#' + step.id === initialHash);

        function restoreLinkedStep() {
            anchorFrame = requestAnimationFrame(() => {
                if (location.hash !== initialHash) return;
                const top = linkedStep.getBoundingClientRect().top;
                window.scrollBy({ top: top - activationLine + 15, behavior: 'instant' });
            });
        }

        if (linkedStep && !initialStageLinkHandled) {
            if (document.readyState === 'complete') restoreLinkedStep();
            else window.addEventListener('pageshow', restoreLinkedStep, { once: true });
        }
        initialStageLinkHandled = true;

        return () => {
            window.removeEventListener('scroll', queueSync);
            window.removeEventListener('resize', resizeJourney);
            window.removeEventListener('pageshow', restoreLinkedStep);
            storyObserver.disconnect();
            cancelAnimationFrame(frame);
            if (anchorFrame) cancelAnimationFrame(anchorFrame);
            imageTransition?.kill();
            routeProgress.kill();
            journey.classList.remove('journey-animated');
            gsap.set(scenes, { clearProps: 'opacity,zIndex' });
            steps.forEach(step => step.classList.remove('is-current'));
            stageLinks.forEach(link => link.removeAttribute('aria-current'));
        };
    }

    motion.add('(prefers-reduced-motion: no-preference)', () => {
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

    motion.add('(min-width: 860px) and (min-height: 560px) and (prefers-reduced-motion: no-preference)', animateJourney);

    window.addEventListener('pagehide', event => {
        if (!event.persisted) motion.revert();
    });
})();
