(() => {
  const key = "little-navigator-theme";
  const themes = ["system", "light", "dark"];
  const media = matchMedia("(prefers-color-scheme: dark)");
  const desktopTheme = document.querySelector('meta[name="desktop-theme"]')?.content;
  let preference = "system";
  try {
    const saved = desktopTheme || localStorage.getItem(key);
    if (themes.includes(saved)) preference = saved;
  } catch {
    // Theme selection remains available for this page.
  }

  function apply() {
    const theme = preference === "system" ? (media.matches ? "dark" : "light") : preference;
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.themePreference = preference;
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#000000" : "#ffffff");
    document.querySelectorAll("[data-theme-picker]").forEach(picker => { picker.value = preference; });
    document.querySelectorAll("[data-logo-dark]").forEach(img => {
      img.src = theme === "dark" ? img.dataset.logoDark : img.dataset.logoLight;
    });
  }

  function setTheme(value) {
    if (!themes.includes(value)) return;
    preference = value;
    try { localStorage.setItem(key, value); } catch { /* In-memory preference. */ }
    apply();
  }

  apply();
  document.addEventListener("ln-restore-theme", event => setTheme(event.detail));
  document.addEventListener("DOMContentLoaded", apply);
  document.addEventListener("change", event => {
    if (event.target.matches("[data-theme-picker]")) setTheme(event.target.value);
  });
  media.addEventListener("change", apply);
  window.addEventListener("storage", event => {
    if (event.key === key) {
      preference = themes.includes(event.newValue) ? event.newValue : "system";
      apply();
    }
  });
})();
