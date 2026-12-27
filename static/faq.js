(function () {
    "use strict";

    const form = document.querySelector(".faq-search");
    const query = form.querySelector("input");
    const clear = form.querySelector('button[type="reset"]');
    const status = form.querySelector('[role="status"]');
    const groups = Array.from(document.querySelectorAll(".faq-group"), (group) => ({
        group,
        shortcut: document.querySelector(`.faq-topics a[href="#${group.id}"]`),
        questions: Array.from(group.querySelectorAll("details"), (item) => ({
            item,
            text: item.textContent.toLowerCase(),
        })),
    }));
    const noResults = document.querySelector(".faq-no-results");

    function filterQuestions(value) {
        const words = value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        let count = 0;
        for (const { group, shortcut, questions } of groups) {
            let visible = 0;
            for (const { item, text } of questions) {
                item.hidden = !words.every((word) => text.includes(word));
                if (!item.hidden) visible += 1;
            }
            group.hidden = visible === 0;
            shortcut.hidden = visible === 0;
            count += visible;
        }

        clear.hidden = value.length === 0;
        noResults.hidden = count !== 0;
        status.textContent = words.length === 0 ? "" : `${count} ${count === 1 ? "answer" : "answers"} found.`;
    }

    form.hidden = false;
    filterQuestions(query.value);
    query.addEventListener("input", () => filterQuestions(query.value));
    form.addEventListener("submit", (event) => event.preventDefault());
    form.addEventListener("reset", (event) => {
        event.preventDefault();
        query.value = "";
        filterQuestions("");
        query.focus();
    });
})();
