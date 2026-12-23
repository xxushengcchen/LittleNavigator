(() => {
  const root = document.documentElement;
  const button = document.querySelector(".site-theme");

  function updateLabel() {
    const label = root.dataset.theme === "dark" ? "切换到日间模式" : "切换到夜间模式";
    button.setAttribute("aria-label", label);
    button.title = label;
  }

  button.addEventListener("click", () => {
    const next = root.dataset.theme === "dark" ? "light" : "dark";
    document.dispatchEvent(new CustomEvent("ln-restore-theme", { detail: next }));
  });

  // The shared theme script also responds to system and other-tab changes.
  new MutationObserver(updateLabel).observe(root, { attributeFilter: ["data-theme"] });
  updateLabel();
})();
