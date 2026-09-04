(() => {
  document.querySelectorAll("input, textarea, select, button, a.button, table").forEach((element) => {
    const tag = element.tagName.toLowerCase();
    const type = (element.getAttribute("type") || "").toLowerCase();

    if (tag === "input") {
      if (["checkbox", "radio"].includes(type)) {
        element.classList.add("form-check-input");
      } else if (!["hidden", "submit", "button"].includes(type)) {
        element.classList.add("form-control");
      }
    } else if (tag === "textarea") {
      element.classList.add("form-control");
    } else if (tag === "select") {
      element.classList.add("form-select");
    } else if (tag === "button" && !element.classList.contains("navbar-toggler")) {
      element.classList.add("btn");
      if (element.classList.contains("primary")) {
        element.classList.add("btn-primary");
      } else if (element.classList.contains("danger")) {
        element.classList.add("btn-outline-danger");
      } else if (![...element.classList].some((name) => name.startsWith("btn-"))) {
        element.classList.add("btn-outline-secondary");
      }
    } else if (tag === "a" && element.classList.contains("button")) {
      element.classList.add("btn");
      element.classList.add(
        element.classList.contains("primary") ? "btn-primary" : "btn-outline-secondary"
      );
    } else if (tag === "table") {
      element.classList.add("table", "table-hover", "align-middle");
    }
  });
})();
