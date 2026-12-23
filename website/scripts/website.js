"use strict";

// This is a scripted demo. It never opens the microphone or connects to a race.
const choices = [...document.querySelectorAll("[data-scene]")];
const followup = document.getElementById("scene-followup");
const fields = Object.fromEntries(
  ["question", "answer", "route", "label", "value", "unit", "context", "detail", "suffix"]
    .map(key => [key, document.getElementById("scene-" + key)])
);
const scenes = {
  // Reuse the first example that ships in the static HTML.
  fuel: Object.fromEntries(Object.entries(fields).map(([key, node]) => [key, node.textContent])),
  position: {
    question: "车手 · 我在全场排第几？", answer: "目前全场第 4 名。",
    route: "本地名次查询 · 20 秒内用同一种输入方式追问",
    label: "全场名次", value: "P4", context: "全场车辆", detail: "18", suffix: "辆",
    next: {
      prompt: "那组里呢？", answer: "你在组内排第 3 名。",
      route: "本地短追问 · 沿用名次问题，重新读取组内排名",
      label: "组内名次", value: "P3", context: "全场名次", detail: "P4"
    }
  },
  lap: {
    question: "车手 · 前车上一圈多少？", answer: "前车上一圈跑了 1 分 23.200 秒。",
    route: "本地圈速查询 · 20 秒内用同一种输入方式追问",
    label: "前车圈速", value: "83.2", unit: "s", context: "前车差距（估算）", detail: "2.7", suffix: "s",
    next: {
      prompt: "那后车呢？", answer: "后车上一圈跑了 1 分 22.800 秒。",
      route: "本地短追问 · 沿用圈速问题，重新读取后车成绩",
      label: "后车圈速", value: "82.8", unit: "s", context: "后车差距（估算）", detail: "1.8", suffix: "s"
    }
  },
  sector: {
    question: "车手 · 上一圈第二段比前车慢多少？", answer: "上一圈第二段比前车慢 0.31 秒。",
    route: "AI 工程师 · 需接入大模型，使用有效圈和官方分段数据",
    label: "与前车差距", value: "+0.31", unit: "s", context: "官方分段", detail: "S2"
  },
  pit: {
    question: "车手 · 帮我取消换胎。", answer: "收到，已取消四轮换胎。其他进站项目不变。",
    route: "本地进站口令 · 需先开启语音改车 · 此处仅演示",
    label: "换胎勾选", value: "0", unit: "/ 4", context: "加油目标", detail: "24", suffix: "L"
  },
  radio: {
    question: "赛事事件 · 正赛半程", answer: "赛程过半，组别第 3 名，还剩 10 圈。节奏稳住，继续加油！",
    route: "主动赛事无线电 · 本地半程提醒",
    label: "组内名次", value: "P3", context: "剩余赛程", detail: "10", suffix: "圈"
  }
};

let activeScene = "fuel";
let isFollowup = false;
function setScene(id, next = false) {
  const first = scenes[id];
  const scene = next ? first.next : first;
  activeScene = id;
  isFollowup = next;
  for (const button of choices) button.setAttribute("aria-pressed", String(button.dataset.scene === id));
  for (const [key, node] of Object.entries(fields)) {
    node.textContent = key === "question" && next ? "车手追问 · " + scene.prompt : scene[key] ?? "";
  }
  followup.hidden = !first.next;
  if (first.next) followup.textContent = next ? "重看第一句" : "追问「" + first.next.prompt + "」";
}
for (const button of choices) button.addEventListener("click", () => setScene(button.dataset.scene));
followup.addEventListener("click", () => setScene(activeScene, !isFollowup));
document.getElementById("try-followup").addEventListener("click", () => {
  setScene("position");
  followup.focus({ preventScroll: true });
  document.getElementById("scene-demo").scrollIntoView({ block: "nearest" });
});

// A single player keeps the two voices from overlapping, even during rapid switches.
const demo = document.getElementById("radio-demo");
const player = demo.querySelector("audio");
const errorText = demo.querySelector(".sample-error");
const modes = [...demo.querySelectorAll("[data-audio]")];
const voices = [...demo.querySelectorAll("[data-voice]")];
let mode = "dry";
let activeVoice = null;
let frame;

function updateControls() {
  for (const button of voices) {
    const playing = button === activeVoice && !player.paused;
    button.toggleAttribute("data-playing", playing);
    const name = button.querySelector("[lang]").textContent;
    const duration = button.querySelector(".meta").textContent;
    const effect = mode === "dry" ? "原声" : "无线电";
    button.setAttribute("aria-label", (playing ? "暂停 " : "试听 ") + name + " " + duration + " " + effect);
  }
}

function drawProgress() {
  if (!activeVoice) return;
  const bars = activeVoice.querySelectorAll("i");
  const progress = player.currentTime / player.duration || 0;
  bars.forEach((bar, index) => bar.classList.toggle("heard", index < progress * bars.length));
  if (!player.paused) frame = requestAnimationFrame(drawProgress);
}

function resetPreview() {
  player.pause();
  cancelAnimationFrame(frame);
  activeVoice = null;
  for (const bar of demo.querySelectorAll(".heard")) bar.classList.remove("heard");
  updateControls();
}

async function preview(button) {
  errorText.textContent = "";
  if (activeVoice !== button) {
    resetPreview();
    activeVoice = button;
    player.src = "assets/voices/" + button.dataset.voice + (mode === "radio" ? "-radio" : "") + ".wav";
  } else if (!player.paused) {
    player.pause();
    return;
  }
  try {
    await player.play();
  } catch (error) {
    if (error.name === "AbortError" || activeVoice !== button) return;
    resetPreview();
    errorText.textContent = "试听音频无法播放，请重试。";
  }
}

function setMode(next) {
  const restart = player.paused ? null : activeVoice;
  resetPreview();
  mode = next;
  errorText.textContent = "";
  for (const button of modes) button.setAttribute("aria-pressed", String(button.dataset.audio === mode));
  for (const button of voices) {
    const time = button.querySelector(".meta");
    time.textContent = time.dataset[mode] + " s";
    const wave = button.querySelector(".site-wave");
    // Each clip has 48 precomputed levels, so the page need not fetch audio before a click.
    wave.replaceChildren(...wave.dataset[mode].split(" ").map(height => {
      const bar = document.createElement("i");
      bar.style.setProperty("--h", height + "%");
      return bar;
    }));
  }
  updateControls();
  if (restart) preview(restart);
}

player.addEventListener("play", () => {
  updateControls();
  cancelAnimationFrame(frame);
  drawProgress();
});
player.addEventListener("pause", () => {
  cancelAnimationFrame(frame);
  updateControls();
});
player.addEventListener("ended", resetPreview);
for (const button of voices) button.addEventListener("click", () => preview(button));
for (const button of modes) button.addEventListener("click", () => {
  if (button.dataset.audio !== mode) setMode(button.dataset.audio);
});
setMode("dry");

const trace = document.querySelector(".signal-trace");
for (const bar of voices[0].querySelectorAll("i")) trace.append(bar.cloneNode());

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
