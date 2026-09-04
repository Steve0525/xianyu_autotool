(() => {
  document.querySelectorAll("[data-activity-bulk-form]").forEach((form) => {
    const selectAll = form.querySelector("[data-activity-select-all]");
    if (!selectAll) return;
    const rowChecks = () => [...form.querySelectorAll('input[name="approved_item_ids"]')];
    const syncCardState = (check) => {
      const card = check.closest(".activity-review-card");
      if (card) card.classList.toggle("is-approved", check.checked);
    };
    const syncSelectAll = () => {
      const checks = rowChecks();
      const checked = checks.filter((check) => check.checked).length;
      checks.forEach(syncCardState);
      selectAll.checked = checks.length > 0 && checked === checks.length;
      selectAll.indeterminate = checked > 0 && checked < checks.length;
    };
    selectAll.addEventListener("input", () => {
      rowChecks().forEach((check) => {
        check.checked = selectAll.checked;
        syncCardState(check);
      });
      syncSelectAll();
    });
    selectAll.addEventListener("change", () => {
      rowChecks().forEach((check) => {
        check.checked = selectAll.checked;
        syncCardState(check);
      });
      syncSelectAll();
    });
    rowChecks().forEach((check) => {
      check.addEventListener("input", syncSelectAll);
      check.addEventListener("change", syncSelectAll);
    });
    syncSelectAll();
  });

  document.querySelectorAll("[data-activity-item-form]").forEach((form) => {
    const button = form.querySelector("[data-item-save-button]");
    const status = form.querySelector("[data-item-save-status]");
    const headingName = form.querySelector("[data-item-heading-name]");
    if (!button || !status) return;

    const defaultLabel = button.textContent;
    form.addEventListener("input", () => {
      if (status.dataset.state === "saved") {
        status.textContent = "有未保存修改";
        status.className = "small text-warning";
        status.dataset.state = "dirty";
      }
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;

      button.disabled = true;
      button.textContent = "保存中…";
      status.textContent = "";
      status.className = "small";
      status.dataset.state = "saving";

      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: {
            Accept: "application/json",
            "X-Requested-With": "XMLHttpRequest",
          },
        });
        const payload = await response.json();
        if (!response.ok || !payload.ok) {
          throw new Error(payload.message || "保存失败");
        }
        if (headingName && payload.item_name) headingName.textContent = payload.item_name;
        form.classList.remove("needs-review");
        status.textContent = "已保存";
        status.className = "small text-success";
        status.dataset.state = "saved";
        button.textContent = "已保存";
      } catch (error) {
        status.textContent = error instanceof Error ? error.message : "保存失败，请重试";
        status.className = "small text-danger";
        status.dataset.state = "error";
        button.textContent = "重试保存";
      } finally {
        button.disabled = false;
        if (status.dataset.state === "saved") {
          window.setTimeout(() => {
            button.textContent = defaultLabel;
          }, 1200);
        }
      }
    });
  });
})();
