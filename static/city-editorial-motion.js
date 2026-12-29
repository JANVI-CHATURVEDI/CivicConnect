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

    function animateJourney() {
        const journey = home.querySelector('[data-journey]');
        const steps = [...journey.querySelectorAll('[data-journey-step]')];
        const scenes = [...journey.querySelectorAll('[data-journey-scene]')];
        const route = journey.querySelector('[data-journey-line]');
        const dot = journey.querySelector('[data-journey-dot]');
        const routeLength = route.getTotalLength();
        journey.classList.add('journey-animated');
        gsap.set(route, { strokeDasharray: routeLength, strokeDashoffset: routeLength });
        gsap.timeline({
            scrollTrigger: { trigger: journey, start: 'top 70%', end: 'bottom 65%', scrub: true },
        })
            .to(route, { strokeDashoffset: 0, ease: 'none' }, 0)
            .to(dot, { motionPath: { path: route }, ease: 'none' }, 0);

        function selectStep(activeIndex) {
            steps.forEach((step, index) => step.classList.toggle('is-current', index === activeIndex));
            scenes.forEach((scene, index) => {
                gsap.to(scene, { opacity: index === activeIndex ? 1 : 0, duration: .34, overwrite: true });
            });
        }

        steps.forEach((step, index) => {
            ScrollTrigger.create({
                trigger: step,
                start: 'top 57%',
                end: 'bottom 57%',
                onEnter: () => selectStep(index),
                onEnterBack: () => selectStep(index),
            });
        });
        steps[0].classList.add('is-current');
        return () => {
            journey.classList.remove('journey-animated');
            gsap.killTweensOf(scenes);
            gsap.set(scenes, { clearProps: 'opacity' });
            steps.forEach(step => step.classList.remove('is-current'));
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
        return animateJourney();
    });

    window.addEventListener('pagehide', event => {
        if (!event.persisted) motion.revert();
    });
})();
