'use strict';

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

document.querySelectorAll('img[data-home-photo]').forEach(image => {
    function updatePhotoAvailability() {
        image.toggleAttribute('data-photo-ready', image.naturalWidth > 0);
    }

    image.addEventListener('load', updatePhotoAvailability);
    image.addEventListener('error', updatePhotoAvailability);
    if (image.complete) updatePhotoAvailability();
});

document.querySelectorAll('[data-feedback]').forEach(enableFeedback);
