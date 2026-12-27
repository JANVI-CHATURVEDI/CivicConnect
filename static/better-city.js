(function () {
    "use strict";

    document.addEventListener("click", (event) => {
        if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        if (!(event.target instanceof Element)) return;
        const trigger = event.target.closest("[data-city-dialog]");
        if (!trigger) return;
        const dialog = document.getElementById(trigger.dataset.cityDialog);
        if (!dialog || typeof dialog.showModal !== "function" || dialog.open) return;

        event.preventDefault();
        dialog.addEventListener("close", () => {
            const focusTarget = trigger.getClientRects().length ? trigger : document.getElementById("menuToggle");
            focusTarget?.focus({ preventScroll: true });
        }, { once: true });
        dialog.showModal();

        const video = dialog.querySelector("video");
        const videoNotice = dialog.querySelector("[data-video-notice]");
        if (video && videoNotice) {
            video.play().catch((error) => {
                if (dialog.open && error.name !== "AbortError") videoNotice.hidden = false;
            });
        }
    });

    document.querySelectorAll(".city-info-dialog").forEach((dialog) => {
        dialog.querySelector("[data-city-close]")?.addEventListener("click", () => dialog.close());
        dialog.addEventListener("click", (event) => {
            if (event.target === dialog) dialog.close();
        });
    });

    const videoDialog = document.getElementById("city-video");
    const video = videoDialog?.querySelector("video");
    const videoNotice = videoDialog?.querySelector("[data-video-notice]");
    if (video && videoNotice) {
        video.addEventListener("error", () => { videoNotice.hidden = false; });
        video.addEventListener("playing", () => { videoNotice.hidden = true; });
        videoDialog.addEventListener("close", () => { video.pause(); });
    }

    const carousel = document.querySelector("[data-city-carousel]");
    const controls = document.querySelector(".city-feedback-arrows");
    if (!carousel || !controls) return;

    const previous = controls.querySelector('[data-city-slide="-1"]');
    const next = controls.querySelector('[data-city-slide="1"]');
    if (!previous || !next || !carousel.firstElementChild) return;
    const syncControls = () => {
        const end = carousel.scrollWidth - carousel.clientWidth;
        controls.hidden = end < 2;
        previous.disabled = carousel.scrollLeft <= 1;
        next.disabled = carousel.scrollLeft >= end - 1;
    };

    controls.addEventListener("click", (event) => {
        if (!(event.target instanceof Element)) return;
        const button = event.target.closest("[data-city-slide]");
        if (!button) return;
        const card = carousel.firstElementChild;
        const gap = Number.parseFloat(getComputedStyle(carousel).columnGap) || 0;
        carousel.scrollBy({
            left: (card.getBoundingClientRect().width + gap) * Number(button.dataset.citySlide),
            behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
        });
    });
    carousel.addEventListener("scroll", syncControls, { passive: true });
    if ("ResizeObserver" in window) {
        new ResizeObserver(syncControls).observe(carousel);
    } else {
        window.addEventListener("resize", syncControls);
    }
    syncControls();
})();
