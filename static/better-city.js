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

    if ("IntersectionObserver" in window && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        const revealSections = document.querySelectorAll(
            ".city-home .city-how, .city-home .city-categories, .city-home .city-impact, .city-home .city-feedback, .city-home .city-bottom"
        );
        const revealObserver = new IntersectionObserver((entries, observer) => {
            entries.forEach((entry) => {
                if (!entry.isIntersecting) return;
                entry.target.classList.add("is-visible");
                observer.unobserve(entry.target);
            });
        }, { rootMargin: "0px 0px -6% 0px", threshold: 0.08 });

        revealSections.forEach((section) => {
            if (section.getBoundingClientRect().top < window.innerHeight) return;
            section.classList.add("civic-enter");
            revealObserver.observe(section);
        });
    }
})();
