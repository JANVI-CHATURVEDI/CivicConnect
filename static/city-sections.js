'use strict';

const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

function enableWalkthrough(section) {
    const poster = section.querySelector('.city-impact-image');
    const steps = [...section.querySelectorAll('[data-scene]')];
    const original = poster.querySelector('img');
    const scenes = steps.map(step => {
        if (original.getAttribute('src') === step.dataset.scene) return original;
        const image = new Image();
        image.alt = '';
        image.loading = 'lazy';
        image.src = step.dataset.scene;
        poster.append(image);
        return image;
    });

    function selectStep(index) {
        scenes.forEach((scene, position) => {
            scene.classList.toggle('is-current', index === position);
            buttons[position].setAttribute('aria-pressed', String(index === position));
        });
    }

    const buttons = steps.map((step, index) => {
        const title = step.querySelector('h3');
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = title.textContent;
        button.addEventListener('click', () => selectStep(index));
        title.replaceChildren(button);
        return button;
    });
    selectStep(0);
}

function enableFeedback(section) {
    const viewport = section.querySelector('.feedback-viewport');
    const controls = section.querySelector('.feedback-controls');
    const [previous, next] = controls.querySelectorAll('button');
    const position = controls.querySelector('[role="status"]');
    const slides = [...viewport.querySelectorAll('article')];
    if (slides.length < 2 || !window.EmblaCarousel) return;

    section.classList.add('is-carousel');
    const carousel = window.EmblaCarousel(viewport, {
        align: 'start',
        breakpoints: { '(prefers-reduced-motion: reduce)': { duration: 0 } }
    });

    function updateControls() {
        const index = carousel.selectedScrollSnap();
        position.textContent = (index + 1) + ' / ' + slides.length;
        previous.disabled = !carousel.canScrollPrev();
        next.disabled = !carousel.canScrollNext();
        slides.forEach((slide, number) => slide.setAttribute('aria-hidden', String(number !== index)));
    }

    previous.addEventListener('click', () => carousel.scrollPrev());
    next.addEventListener('click', () => carousel.scrollNext());
    viewport.addEventListener('keydown', event => {
        if (event.key === 'ArrowRight') carousel.scrollNext();
        if (event.key === 'ArrowLeft') carousel.scrollPrev();
    });
    viewport.tabIndex = 0;
    viewport.setAttribute('aria-label', 'Resident feedback');
    viewport.setAttribute('role', 'group');
    controls.hidden = false;
    carousel.on('select', updateControls);
    updateControls();
}

document.querySelectorAll('[data-walkthrough]').forEach(enableWalkthrough);
document.querySelectorAll('[data-feedback]').forEach(enableFeedback);

if (!reducedMotion.matches && 'IntersectionObserver' in window) {
    const reveal = new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            reveal.unobserve(entry.target);
            if (reducedMotion.matches) continue;
            entry.target.animate(
                [{ opacity: .35, transform: 'translateY(16px)' }, { opacity: 1, transform: 'none' }],
                { duration: 460, easing: 'cubic-bezier(.2,.75,.3,1)' }
            );
        }
    });
    document.querySelectorAll('.city-category, .city-walkthrough, .city-impact-stats, .city-feedback, .city-callout')
        .forEach(section => reveal.observe(section));
}
