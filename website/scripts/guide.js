(() => {
  const contents = document.querySelector(".contents");
  const compact = matchMedia("(max-width: 900px)");
  const items = [...contents.querySelectorAll("nav a")].map(link => ({
    link, target: document.getElementById(decodeURIComponent(link.hash.slice(1)))
  }));
  const updateLayout = () => { contents.open = !compact.matches; };
  updateLayout();
  compact.addEventListener("change", updateLayout);
  contents.addEventListener("click", event => {
    if (compact.matches && event.target.closest("a")) contents.open = false;
  });
  contents.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      contents.open = false;
      contents.querySelector("summary").focus();
    }
  });

  let active;
  function highlight() {
    const top = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) + 16;
    const current = items.findLast(item => item.target.getBoundingClientRect().top <= top) || items[0];
    if (current === active) return;
    active?.link.removeAttribute("aria-current");
    active = current;
    active.link.setAttribute("aria-current", "location");
  }
  window.addEventListener("scroll", highlight, { passive: true });
  highlight();

  const printButton = document.getElementById("print-guide");
  printButton.hidden = false;
  printButton.addEventListener("click", () => window.print());

  for (const pre of document.querySelectorAll("article pre")) {
    const code = pre.querySelector("code");
    const copy = document.createElement("button");
    copy.type = "button";
    copy.textContent = "复制";
    copy.setAttribute("aria-live", "polite");
    let timer;
    copy.addEventListener("click", async () => {
      clearTimeout(timer);
      try {
        await navigator.clipboard.writeText(code.textContent.trimEnd());
        copy.textContent = "已复制";
      } catch {
        window.getSelection().selectAllChildren(code);
        copy.textContent = "已选中，请手动复制";
      }
      timer = setTimeout(() => { copy.textContent = "复制"; }, 3000);
    });
    pre.before(copy);
    copy.className = "copy-code";
  }

  const dialog = document.getElementById("image-view");
  const full = dialog.querySelector("img");
  for (const link of document.querySelectorAll(".screenshot")) {
    link.addEventListener("click", event => {
      event.preventDefault();
      const image = link.querySelector("img");
      full.src = image.src;
      full.alt = image.alt;
      dialog.showModal();
      full.parentElement.scrollTo(0, 0);
    });
  }
  dialog.addEventListener("click", event => {
    if (event.target === dialog) dialog.close();
  });
})();
