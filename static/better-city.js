(function () {
    "use strict";

    const themeToggle = document.querySelector("[data-city-theme-toggle]");
    const themeKey = "civicconnect-home-theme";
    const root = document.documentElement;

    function setTheme(dark) {
        root.dataset.cityTheme = dark ? "dark" : "light";
        themeToggle.setAttribute("aria-pressed", String(dark));
    }

    if (themeToggle) {
        setTheme(root.dataset.cityTheme === "dark");
        themeToggle.hidden = false;
        themeToggle.addEventListener("click", () => {
            setTheme(root.dataset.cityTheme !== "dark");
            try {
                localStorage.setItem(themeKey, root.dataset.cityTheme);
            } catch {
                return;
            }
        });
    }

    document.addEventListener("click", (event) => {
        if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        const trigger = event.target.closest("[data-city-dialog]");
        if (!trigger) return;
        const dialog = document.getElementById(trigger.dataset.cityDialog);
        if (!dialog || typeof dialog.showModal !== "function" || dialog.open) return;

        event.preventDefault();
        const video = dialog.querySelector("video");
        dialog.addEventListener("close", () => {
            video?.pause();
            const focusTarget = trigger.getClientRects().length ? trigger : document.getElementById("menuToggle");
            focusTarget?.focus({ preventScroll: true });
        }, { once: true });
        dialog.showModal();
        video?.play().catch(() => {});
    });

    document.querySelectorAll(".city-info-dialog").forEach((dialog) => {
        dialog.querySelector("[data-city-close]").addEventListener("click", () => dialog.close());
        dialog.addEventListener("click", (event) => {
            if (event.target === dialog) dialog.close();
        });
    });

    const carousel = document.querySelector("[data-city-carousel]");
    const controls = document.querySelector(".city-feedback-arrows");
    if (!carousel || !controls) return;

    const previous = controls.querySelector('[data-city-slide="-1"]');
    const next = controls.querySelector('[data-city-slide="1"]');
    const syncControls = () => {
        const end = carousel.scrollWidth - carousel.clientWidth;
        controls.hidden = end < 2;
        previous.disabled = carousel.scrollLeft <= 1;
        next.disabled = carousel.scrollLeft >= end - 1;
    };

    controls.addEventListener("click", (event) => {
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
    new ResizeObserver(syncControls).observe(carousel);
    syncControls();
})();
