(() => {
  const form = document.querySelector("[data-clipboard-upload-form]");
  if (!form || typeof DataTransfer === "undefined") return;

  const queues = new Map();
  const previewUrls = new Map();

  function queueFor(input) {
    if (!queues.has(input.id)) queues.set(input.id, Array.from(input.files || []));
    return queues.get(input.id);
  }

  function replaceInputFiles(input, files) {
    const transfer = new DataTransfer();
    files.forEach((file) => transfer.items.add(file));
    input.files = transfer.files;
    queues.set(input.id, files);
    render(input);
  }

  function render(input) {
    const files = queueFor(input);
    const status = form.querySelector(`[data-status-for="${input.id}"]`);
    const preview = form.querySelector(`[data-preview-for="${input.id}"]`);
    const zone = form.querySelector(`[data-paste-target="${input.id}"]`);
    const existing = Number(zone?.dataset.existingCount || 0);
    const maxTotal = Number(zone?.dataset.maxTotal || 0);

    if (status) {
      status.textContent = files.length
        ? `本次待上传 ${files.length} 张${maxTotal ? `；批次上传后共 ${existing + files.length}/${maxTotal} 张` : ""}`
        : "尚未加入新图片";
    }
    if (!preview) return;

    (previewUrls.get(input.id) || []).forEach((url) => URL.revokeObjectURL(url));
    const urls = [];
    preview.replaceChildren();
    files.forEach((file, index) => {
      const column = document.createElement("div");
      const figure = document.createElement("figure");
      const ratio = document.createElement("div");
      const image = document.createElement("img");
      const remove = document.createElement("button");
      const url = URL.createObjectURL(file);
      urls.push(url);
      column.className = "col";
      figure.className = "position-relative mb-0";
      ratio.className = "ratio ratio-1x1";
      image.className = "img-thumbnail w-100 h-100 object-fit-cover";
      image.src = url;
      image.alt = file.name || `待上传图片 ${index + 1}`;
      remove.type = "button";
      remove.textContent = "移除";
      remove.className = "btn btn-danger btn-sm position-absolute end-0 bottom-0 m-1";
      remove.addEventListener("click", () => {
        const next = queueFor(input).filter((_, fileIndex) => fileIndex !== index);
        replaceInputFiles(input, next);
      });
      ratio.append(image);
      figure.append(ratio, remove);
      column.append(figure);
      preview.append(column);
    });
    previewUrls.set(input.id, urls);
  }

  function addImages(input, incoming) {
    const images = incoming.filter((file) => file && file.type.startsWith("image/"));
    if (!images.length) return false;
    const zone = form.querySelector(`[data-paste-target="${input.id}"]`);
    const current = queueFor(input);
    const existing = Number(zone?.dataset.existingCount || 0);
    const maxTotal = Number(zone?.dataset.maxTotal || 0);
    if (maxTotal && existing + current.length + images.length > maxTotal) {
      const remaining = Math.max(maxTotal - existing - current.length, 0);
      alert(`商品实拍图整个批次最多 ${maxTotal} 张，本次还能加入 ${remaining} 张。此次粘贴未加入任何图片。`);
      return false;
    }
    replaceInputFiles(input, [...current, ...images]);
    return true;
  }

  form.querySelectorAll(".clipboard-paste-zone").forEach((zone) => {
    const input = document.getElementById(zone.dataset.pasteTarget);
    if (!input) return;

    zone.addEventListener("click", () => zone.focus());
    zone.addEventListener("paste", (event) => {
      const files = Array.from(event.clipboardData?.items || [])
        .filter((item) => item.kind === "file" && item.type.startsWith("image/"))
        .map((item) => item.getAsFile())
        .filter(Boolean);
      if (files.length) {
        event.preventDefault();
        addImages(input, files);
      }
    });
    zone.addEventListener("dragover", (event) => {
      event.preventDefault();
      zone.classList.add("is-dragging");
    });
    zone.addEventListener("dragleave", () => zone.classList.remove("is-dragging"));
    zone.addEventListener("drop", (event) => {
      event.preventDefault();
      zone.classList.remove("is-dragging");
      addImages(input, Array.from(event.dataTransfer?.files || []));
    });
    input.addEventListener("change", () => {
      const selected = Array.from(input.files || []);
      queues.set(input.id, []);
      if (!addImages(input, selected)) replaceInputFiles(input, []);
    });
    render(input);
  });
})();
