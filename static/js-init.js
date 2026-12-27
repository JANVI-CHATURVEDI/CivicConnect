(function () {
    "use strict";

    const root = document.documentElement;
    const preferenceKey = "civicconnect-home-theme";
    root.classList.add("js");

    let darkTheme = false;
    try {
        darkTheme = localStorage.getItem(preferenceKey) === "dark";
    } catch (error) {
        console.warn("Could not read the CivicConnect theme preference.", error.name);
    }
    root.dataset.cityTheme = darkTheme ? "dark" : "light";

    document.addEventListener("DOMContentLoaded", () => {
        const themeToggle = document.querySelector("[data-city-theme-toggle]");
        if (!themeToggle) return;
        themeToggle.setAttribute("aria-pressed", String(darkTheme));
        themeToggle.hidden = false;

        themeToggle.addEventListener("click", () => {
            darkTheme = !darkTheme;
            root.dataset.cityTheme = darkTheme ? "dark" : "light";
            themeToggle.setAttribute("aria-pressed", String(darkTheme));
            try {
                localStorage.setItem(preferenceKey, root.dataset.cityTheme);
            } catch (error) {
                console.warn("Could not save the CivicConnect theme preference.", error.name);
            }
        });
    }, { once: true });
})();
