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
        const videoNotice = video?.parentElement.querySelector("[data-video-notice]");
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
    if (videoDialog) {
        const videos = videoDialog.querySelectorAll("video");
        videos.forEach((video) => {
            const notice = video.parentElement.querySelector("[data-video-notice]");
            if (notice) {
                video.addEventListener("error", () => { notice.hidden = false; });
                video.addEventListener("playing", () => { notice.hidden = true; });
            }
            video.addEventListener("play", () => {
                videos.forEach((other) => {
                    if (other !== video) other.pause();
                });
            });
            const details = video.closest("details");
            details?.addEventListener("toggle", () => {
                if (!details.open) video.pause();
            });
        });
        videoDialog.addEventListener("close", () => { videos.forEach((video) => video.pause()); });
    }

    const controls = document.querySelector(".city-controls");
    if (controls) {
        const reports = document.querySelectorAll(".city-live-record");
        let current = 0;
        controls.hidden = false;
        controls.querySelectorAll("button").forEach((button) => {
            button.addEventListener("click", () => {
                const panel = reports[current].closest(".city-live-panel");
                const canAnimate = panel && window.Flip && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
                const state = canAnimate ? window.Flip.getState(panel) : null;
                reports[current].hidden = true;
                current = (current + Number(button.dataset.step) + reports.length) % reports.length;
                reports[current].hidden = false;
                if (state) window.Flip.from(state, { duration: 0.28, ease: "power2.out", scale: false });
            });
        });
    }
})();
