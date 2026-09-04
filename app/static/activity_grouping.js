(() => {
  const form = document.querySelector("[data-activity-grouping-form]");
  if (!form) return;

  const mode = form.querySelector("[data-activity-group-mode]");
  const sourceMode = form.querySelector("[data-activity-listing-source-mode]");
  const mergedNameField = form.querySelector("[data-merged-product-name-field]");
  const submit = form.querySelector("[data-activity-group-submit]");
  const hint = form.querySelector("[data-activity-group-hint]");

  const syncGroupingMode = () => {
    const merged = mode.value === "merged";
    const byReference = sourceMode && sourceMode.value === "sku_reference";
    mergedNameField.hidden = !merged;
    submit.textContent = merged ? "合并生成 1 个商品" : "按系列生成商品";
    const sourceText = byReference
      ? "按完整 SKU 商品图生成时，会使用已确认的完整清单；如果某条没有对应实物图，会使用本活动已上传实拍图作为商品图兜底。"
      : "按实物照片匹配时，只生成实拍图中确认出现的普通商品；满赠、盲抽和端盒仍会按规则生成。";
    const groupText = merged
      ? "所有系列会放进同一条闲鱼商品；规格原样使用已确认的款式名称，重复或超过 12 个字符时会标记为待复核。"
      : "每个系列生成一个独立商品；规格原样使用已确认的款式名称，重复或超过 12 个字符时会标记为待复核。";
    hint.textContent = `${sourceText} ${groupText}`;
  };

  mode.addEventListener("change", syncGroupingMode);
  if (sourceMode) sourceMode.addEventListener("change", syncGroupingMode);
  syncGroupingMode();
})();
