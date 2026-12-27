document.documentElement.classList.add("js");
try {
    document.documentElement.dataset.cityTheme =
        localStorage.getItem("civicconnect-home-theme") === "dark" ? "dark" : "light";
} catch {
    document.documentElement.dataset.cityTheme = "light";
}
