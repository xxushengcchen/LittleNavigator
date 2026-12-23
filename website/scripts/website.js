"use strict";

const scenes = {
  sector: {
    q: "车手 · 第二分段慢了多少？", answer: "上一圈第二段比前车慢 0.31 秒。比较口径是官方分段。",
    route: "AI 工程师 · 官方分段", label: "S2 时间差", value: "+0.31 s", context: "比较对象", detail: "赛道前车"
  },
  fuel: {
    q: "车手 · 油还够跑完吗？", answer: "还能跑约 13 圈，缺少可靠的比赛剩余圈数，暂时无法判断。",
    route: "本地燃油问答 · 参考当前油耗", label: "当前油量", value: "18.4 L", context: "平均油耗", detail: "1.42 L / 圈"
  },
  pit: {
    q: "车手 · 帮我取消换胎。", answer: "收到，已取消四轮换胎。其他进站项目保持原样。",
    route: "本地确定性进站 · PitSvFlags 读回", label: "换胎勾选", value: "0 / 4", context: "加油目标", detail: "0 L"
  },
  radio: {
    q: "赛事事件 · 正赛半程", answer: "赛程过半，当前全场第四。后车差距 1.8 秒。",
    route: "主动赛事无线电 · 本地话术示例", label: "当前名次", value: "P4 / 18", context: "后车差距", detail: "+1.80 s"
  }
};
const fields = {
  q: "scene-question", answer: "scene-answer", route: "scene-route", label: "scene-label",
  value: "scene-value", context: "scene-context", detail: "scene-detail"
};
const choices = [...document.querySelectorAll("[data-scene]")];
function setScene(id) {
  const scene = scenes[id];
  for (const [key, field] of Object.entries(fields)) document.getElementById(field).textContent = scene[key];
  for (const button of choices) button.setAttribute("aria-pressed", String(button.dataset.scene === id));
}
for (const button of choices) button.addEventListener("click", () => setScene(button.dataset.scene));

const modes = [...document.querySelectorAll("[data-audio]")];
function setMode(mode) {
  document.getElementById("radio-demo").dataset.mode = mode;
  document.getElementById("radio-filter").textContent = mode === "radio" ? "无线电频段 · 波形模拟" : "原声频段 · 波形模拟";
  for (const button of modes) button.setAttribute("aria-pressed", String(button.dataset.audio === mode));
}
for (const button of modes) button.addEventListener("click", () => setMode(button.dataset.audio));
setMode("radio");

document.getElementById("copy-sha").addEventListener("click", async () => {
  const code = document.getElementById("hash-command");
  const status = document.getElementById("copy-status");
  try {
    await navigator.clipboard.writeText(code.textContent);
    status.textContent = "已复制 PowerShell 命令。";
  } catch {
    const selection = getSelection();
    selection.selectAllChildren(code);
    status.textContent = "命令已选中，请按 Ctrl+C 复制。";
  }
});

const menu = document.getElementById("site-nav-dialog");
const trigger = document.getElementById("site-menu");
let closeAtAnchor = false;
function closeMenuAt(destination) {
  closeAtAnchor = true;
  menu.close();
  destination.tabIndex = -1;
  destination.focus({ preventScroll: true });
  destination.scrollIntoView({ block: "start" });
}
trigger.addEventListener("click", () => {
  menu.showModal();
  trigger.setAttribute("aria-expanded", "true");
});
document.getElementById("site-menu-close").addEventListener("click", () => menu.close());
menu.addEventListener("click", event => {
  const href = event.target.closest("a")?.getAttribute("href");
  if (!href?.startsWith("#")) return;
  event.preventDefault();
  history.pushState(null, "", href);
  closeMenuAt(document.querySelector(href));
});
menu.addEventListener("close", () => {
  trigger.setAttribute("aria-expanded", "false");
  if (!closeAtAnchor && trigger.checkVisibility()) trigger.focus();
  closeAtAnchor = false;
});
matchMedia("(min-width: 901px)").addEventListener("change", event => {
  if (event.matches && menu.open) {
    closeMenuAt(document.querySelector("#top"));
  }
});
