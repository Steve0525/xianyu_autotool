(() => {
  const buttons = document.querySelectorAll("[data-copy-chatgpt-prompt]");
  const status = document.querySelector("[data-chatgpt-copy-status]");
  if (!buttons.length) return;

  buttons.forEach((button) => button.addEventListener("click", async () => {
    const prompt = document.getElementById(button.dataset.copyTarget);
    if (!prompt) return;
    try {
      await navigator.clipboard.writeText(prompt.value);
      if (status) status.textContent = `${button.textContent.trim()}成功，可以粘贴到 ChatGPT。`;
    } catch (_error) {
      prompt.focus();
      prompt.select();
      const copied = document.execCommand("copy");
      if (status) {
        status.textContent = copied
          ? "提示词已复制，可以粘贴到 ChatGPT。"
          : "自动复制失败，请在提示词框中按 Ctrl+A、Ctrl+C。";
      }
    }
  }));
})();
