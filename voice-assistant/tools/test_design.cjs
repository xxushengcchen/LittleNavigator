"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const axePath = require.resolve("axe-core/axe.min.js");

const app = process.env.LN_UI_URL || "http://127.0.0.1:8791";
const site = process.env.LN_SITE_URL || "http://127.0.0.1:8792";
const out = path.resolve(process.env.LN_DESIGN_OUT || "tmp/phase3-qa/design");
const widths = {
  app: [[1440,900], [1180,820], [900,650], [760,720]],
  site: [[1440,900], [1024,768], [768,1024], [390,844]]
};
const pages = ["dash","log","stats","asr","tts","ai","pit","debug"];
const themes = ["light","dark"];
const evidence = { matrix: [], flows: [], accessibility: [], contrast: [], failures: [] };
fs.mkdirSync(out, { recursive: true });

async function session(browser, url, size, theme, touch = false) {
  const viewport = { width: size[0], height: size[1] };
  const context = await browser.newContext({
    viewport, colorScheme: theme, reducedMotion: "reduce",
    isMobile: touch, hasTouch: touch, permissions: ["clipboard-read", "clipboard-write"]
  });
  const page = await context.newPage();
  const errors = [];
  page.setDefaultTimeout(5500);
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => { if (message.type() === "error") errors.push(message.text()); });
  page.on("response", response => { if (response.status() >= 400) errors.push(response.status() + " " + response.url()); });
  await page.route("**/*", request => {
    if (request.request().url().startsWith(url + "/")) return request.continue();
    errors.push("外部资源请求 " + request.request().url());
    return request.abort();
  });
  await page.goto(url + "/");
  await page.evaluate(() => document.fonts.ready);
  return { page, context, errors };
}

async function screenshot(page, file, fullPage = false) {
  await page.screenshot({ path: path.join(out, file + ".png"), animations: "disabled", fullPage });
}
async function waitText(page, selector, text) {
  await page.waitForFunction(([sel, needle]) => document.querySelector(sel)?.textContent.includes(needle), [selector, text]);
}
async function checkLayout(page, label) {
  const metrics = await page.evaluate(() => {
    const root = document.documentElement;
    const panel = document.querySelector(".ira-main");
    const top = document.querySelector(".ira-top");
    const bus = document.querySelector(".ira-bus");
    return {
      over: root.scrollWidth - root.clientWidth,
      panelOver: panel ? panel.scrollWidth - panel.clientWidth : 0,
      topHeight: top?.getBoundingClientRect().height,
      busHeight: bus?.getBoundingClientRect().height,
      busButtons: bus?.querySelectorAll(":scope > button").length
    };
  });
  assert.ok(metrics.over <= 1 && metrics.panelOver <= 1, label + " " + JSON.stringify(metrics));
  if (metrics.busHeight !== undefined) {
    assert.equal(metrics.busButtons, 4, label + " · health bus markup");
    assert.ok(metrics.topHeight <= 65 && metrics.busHeight <= 48, label + " · clipped or wrapped desktop chrome");
  }
}
async function scan(page, label) {
  if (!(await page.evaluate(() => Boolean(window.axe)))) {
    await page.addScriptTag({ path: axePath });
  }
  const result = await page.evaluate(() => window.axe.run({
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] }
  }));
  const summarize = items => items.map(item => ({
    id: item.id, nodes: item.nodes.map(node => ({ target: node.target, summary: node.failureSummary }))
  }));
  const violations = summarize(result.violations);
  evidence.accessibility.push({ label, violations, manual: summarize(result.incomplete) });
}

async function go(page, id, narrow) {
  if (narrow) await page.locator("#nav-toggle").click();
  await page.locator("#ira-tab-" + id).click();
  await page.locator("#ira-panel-" + id).waitFor();
  if (["asr","tts","ai","pit"].includes(id)) {
    const controls = { asr: "#ira-asr-model", tts: "#ira-tts-save", ai: "#ira-ai-save", pit: "#ira-cc-save" };
    // The retained ASR DOM identifies the page by its listen action.
    await page.locator(id === "asr" ? "#ira-listen-toggle" : controls[id]).waitFor();
  } else if (id === "stats") {
    await page.locator(".ira-stat").first().waitFor();
  }
  assert.equal(await page.evaluate(() => document.activeElement.id), "heading-" + id);
  assert.equal(await page.locator("h1:visible").count(), 1);
}

async function inspectSoftware(browser, theme, size) {
  const { page, context, errors } = await session(browser, app, size, theme);
  const key = "software-" + size.join("x") + "-" + theme;
  const narrow = size[0] < 801;
  try {
    await waitText(page, "[data-bus=link] [data-bus-val]", "模拟");
    if (narrow) {
      await page.locator("#nav-toggle").click();
      await screenshot(page, key + "-drawer");
      assert.equal(await page.locator("#nav-toggle").getAttribute("aria-expanded"), "true");
      await page.keyboard.press("Escape");
      await page.locator("#nav-toggle").evaluate(element => { if (document.activeElement !== element) throw Error("Drawer focus was lost"); });
    }
    for (const id of pages) {
      await go(page, id, narrow);
      await checkLayout(page, key + "-" + id);
      await scan(page, key + "-" + id);
      await screenshot(page, key + "-" + id);
      if (id === "dash" && size[0] === 900) {
        const snapshot = await page.locator(".telemetry-section").boundingBox();
        assert.ok(snapshot.y + snapshot.height <= size[1], "The minimum dashboard must show the timing strip.");
      }
      evidence.matrix.push(key + "-" + id);
    }
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

async function inspectWebsite(browser, theme, size) {
  const touch = size[0] <= 768;
  const { page, context, errors } = await session(browser, site, size, theme, touch);
  const key = "website-" + size.join("x") + "-" + theme;
  try {
    await checkLayout(page, key);
    await scan(page, key);
    await page.locator("#partners").scrollIntoViewIfNeeded();
    await page.waitForFunction(() => [...document.querySelectorAll("#partners img")].every(img => img.complete && img.naturalWidth > 0));
    await page.evaluate(() => scrollTo(0, 0));
    await screenshot(page, key);
    if ([1440,390].includes(size[0])) await screenshot(page, key + "-full", true);
    assert.deepEqual(errors, []);
    evidence.matrix.push(key);
  } finally { await context.close(); }
}

async function softwareFlow(browser, theme) {
  const { page, context, errors } = await session(browser, app, [1180,820], theme);
  try {
    await waitText(page, "[data-bus=link] [data-bus-val]", "模拟");
    await page.keyboard.press("Tab");
    assert.equal(await page.evaluate(() => document.activeElement.className), "skip-link");
    await page.keyboard.press("Enter");
    assert.equal(await page.evaluate(() => document.activeElement.id), "ira-main");

    await page.locator("#ira-command-open").focus();
    await page.keyboard.press("Control+k");
    const input = page.locator("#ira-command-input");
    assert.ok(await input.evaluate(element => element === document.activeElement));
    assert.equal(await page.locator("#ira-command").evaluate(element => getComputedStyle(element).animationName), "none");
    await input.fill("诊断");
    await page.keyboard.press("Enter");
    await page.locator("#heading-stats").waitFor();
    await page.keyboard.press("Control+k");
    await page.keyboard.press("Escape");
    assert.equal(await page.evaluate(() => document.activeElement.id), "heading-stats");
    await page.keyboard.press("Control+k");
    await input.fill("油还够跑完吗");
    await page.keyboard.press("Enter");
    const question = page.locator("#ira-q");
    assert.equal(await question.inputValue(), "油还够跑完吗");
    assert.equal(await page.evaluate(() => document.activeElement.id), "ira-q");
    await page.locator("#ira-send").click();
    await page.locator("[data-audition]:not([disabled])").waitFor();
    await question.fill("分析我最近的比赛节奏");
    assert.ok(await page.locator("[data-audition]").isDisabled());
    await page.locator("#ira-send").click();
    await page.locator("[data-audition]:not([disabled])").waitFor();

    await page.locator("[data-bus=tts]").click();
    await page.locator("[data-tts-choice=local]").waitFor();
    await page.locator("[data-tts-choice=local]").click();
    await page.locator("#ira-tts-speed").fill("1.17");
    await page.locator("[data-tts-choice=doubao]").click();
    await page.locator("#ira-tts-speaker").fill("test-doubao-draft");
    await page.locator("[data-tts-choice=openai]").click();
    await page.locator("#ira-tts-speaker").fill("test-openai-draft");
    await page.locator("[data-tts-choice=doubao]").click();
    assert.equal(await page.locator("#ira-tts-speaker").inputValue(), "test-doubao-draft");
    await page.locator("[data-tts-choice=local]").click();
    assert.equal(await page.locator("#ira-tts-speed").inputValue(), "1.17");
    assert.equal(await page.locator("[data-tts-choice=local]").getAttribute("aria-checked"), "true");
    await page.keyboard.press("ArrowRight");
    assert.equal(await page.locator("[data-tts-choice=doubao]").getAttribute("aria-checked"), "true");

    await page.locator("[data-bus=ai]").click();
    await page.locator("#ira-overlay-settings summary").waitFor();
    await page.locator("#ira-overlay-settings summary").click();
    const card = page.locator("[data-overlay-preview]");
    const valueBefore = await card.evaluate(element => element.style.width);
    await page.locator("#ira-ov-width").fill("930");
    assert.notEqual(await card.evaluate(element => element.style.width), valueBefore);
    await page.locator("#ira-ov-opacity").fill("85");
    await screenshot(page, "software-overlay-settings-" + theme);
    await go(page, "dash", false);
    await page.locator("[data-open-overlay]").click();
    await page.waitForFunction(() => document.getElementById("ira-overlay-settings")?.open);
    assert.equal(await page.locator("#ira-ov-width").inputValue(), "930");
    await page.locator("#ira-about-open").click();
    await page.locator("#ira-about[open] img").waitFor();
    await page.locator("#ira-check-update").waitFor();
    await screenshot(page, "software-about-" + theme);
    await page.keyboard.press("Escape");
    await page.locator("#ira-feedback-open").click();
    await page.locator("#feedback-text").fill("切换主题后窗口变白");
    await page.locator("#feedback-preview").click();
    await page.locator("#feedback-copy").waitFor();
    assert.ok((await page.locator("#feedback-summary").textContent()).startsWith("日志摘要"));
    assert.ok(await page.locator("#feedback-send").isDisabled());
    assert.equal(await page.locator("#feedback-send").isVisible(), !!(await page.evaluate(() => window.__state.app.feedback_available)));
    await screenshot(page, "software-feedback-" + theme);
    await scan(page, "feedback-" + theme);
    await page.keyboard.press("Escape");
    await page.evaluate(() => window.__lnClosePrompt());
    await page.locator("#ln-close-tray").waitFor();
    await page.keyboard.press("Shift+Tab");
    assert.equal(await page.evaluate(() => document.activeElement.id), "ln-close-cancel");
    await page.keyboard.press("Escape");
    await page.locator("#ln-close-layer").waitFor({ state: "hidden" });
    await page.locator("#ira-theme").selectOption(theme === "light" ? "dark" : "light");
    await page.reload();
    assert.equal(await page.locator("#ira-theme").inputValue(), theme === "light" ? "dark" : "light");
    await page.locator("#ira-theme").selectOption("system");
    await page.emulateMedia({ colorScheme: theme === "light" ? "dark" : "light" });
    await page.waitForFunction(want => document.documentElement.dataset.theme === want, theme === "light" ? "dark" : "light");
    const logo = page.locator(".app-partners [data-logo-dark]").first();
    assert.equal((await logo.getAttribute("src")).endsWith("-dark.png"), theme === "light");
    assert.deepEqual(errors, []);
    evidence.flows.push("software-" + theme);
  } finally { await context.close(); }
}

async function websiteFlow(browser, theme) {
  const { page, context, errors } = await session(browser, site, [390,844], theme, true);
  try {
    await waitText(page, ".hero-copy > p", "完整体验需要接入大模型");
    assert.equal(await page.locator(".hero-copy > p a").getAttribute("href"), "guide.html#06-接入-ai-工程师");
    for (const [key, answer] of [["sector","0.31"],["fuel","13 圈"],["pit","取消四轮换胎"],["radio","赛程过半"]]) {
      await page.locator("[data-scene=" + key + "]").click();
      await waitText(page, "#scene-answer", answer);
      if (key === "sector") await waitText(page, "#scene-route", "需接入大模型");
    }
    await page.locator("#try-followup").click();
    assert.equal(await page.evaluate(() => document.activeElement.id), "scene-followup");
    assert.equal(await page.locator("[data-scene=position]").getAttribute("aria-pressed"), "true");
    await waitText(page, "#scene-question", "我在全场排第几");
    const followup = page.locator("#scene-followup");
    await followup.click();
    await waitText(page, "#scene-question", "那组里呢");
    await waitText(page, "#scene-answer", "组内");
    await waitText(page, "#scene-value", "P3");
    await followup.press("Enter");
    await waitText(page, "#scene-value", "P4");
    await page.locator("[data-scene=lap]").click();
    await waitText(page, "#scene-question", "前车上一圈多少");
    await followup.click();
    await waitText(page, "#scene-question", "那后车呢");
    await waitText(page, "#scene-answer", "后车上一圈");
    await scan(page, "website-followup-" + theme);
    await page.locator("[data-scene=fuel]").click();
    await waitText(page, "#scene-question", "还剩多少油，够跑几圈");
    assert.ok(await followup.isHidden());
    assert.equal(await page.locator('[data-scene][aria-pressed="true"]').getAttribute("data-scene"), "fuel");

    await page.locator("#site-menu").click();
    await scan(page, "website-menu-" + theme);
    await page.locator("#site-nav-dialog [href='#download']").click();
    assert.equal(await page.evaluate(() => document.activeElement.id), "download");
    const { version } = require("../../package.json");
    const release = `https://github.com/xxushengcchen/LittleNavigator/releases/download/v${version}`;
    const installer = `LittleNavigator-${version}-Setup-x64.exe`;
    async function checkDownloadLinks(section) {
      for (const file of [installer, "SHA256SUMS.txt"]) {
        await page.locator(`${section} a[href="${release}/${file}"]`).first().waitFor();
      }
      assert.equal(await page.locator('a[href*="kdocs.cn"]').count(), 0);
    }
    const current = "v" + version;
    const notes = "#" + current.replaceAll(".", "-");
    assert.ok((await page.title()).includes(current));
    for (const selector of [".desktop-download", "#site-nav-dialog a[href='#download']", ".hero-version a", "#download h3"]) {
      assert.ok((await page.locator(selector).textContent()).includes(current), selector);
    }
    assert.equal(await page.locator(".hero-version a").getAttribute("href"), "guide.html" + notes);
    assert.equal(await page.locator(".release-notes article a").first().getAttribute("href"), "guide.html" + notes);
    for (const voice of ["Estara", "Vesperis"]) await waitText(page, "#radio", voice);
    await checkDownloadLinks("#download");
    const command = await page.locator("#hash-command").textContent();
    assert.ok(command.includes(installer));
    await page.locator("#copy-sha").click();
    await waitText(page, "#copy-status", "已复制");
    assert.equal(await page.evaluate(() => navigator.clipboard.readText()), await page.locator("#hash-command").textContent());
    const player = page.locator("#radio-demo audio");
    assert.equal(await player.getAttribute("src"), null);
    async function checkSample(voice, effect = "") {
      await page.waitForFunction(file => {
        const audio = document.querySelector("#radio-demo audio");
        return audio.currentSrc.endsWith("/" + file) && !audio.paused && audio.currentTime > 0;
      }, voice + effect + ".wav");
      await page.locator("[data-voice=" + voice + "][data-playing] .heard").first().waitFor();
      assert.equal(await page.locator("[data-voice][data-playing]").count(), 1);
      const seconds = await page.locator("[data-voice=" + voice + "] .meta").textContent();
      assert.equal(seconds, await player.evaluate(el => el.duration.toFixed(1) + " s"));
    }
    const estara = page.locator("[data-voice=estara]");
    const vesperis = page.locator("[data-voice=vesperis]");
    await estara.press("Enter");
    await checkSample("estara");
    await estara.press("Space");
    assert.equal(await player.evaluate(el => el.paused), true);
    await vesperis.click();
    await checkSample("vesperis");
    await page.locator("[data-audio=radio]").click();
    await checkSample("vesperis", "-radio");
    await estara.click();
    await checkSample("estara", "-radio");
    await page.waitForFunction(() => document.querySelector("#radio-demo audio").ended);
    assert.equal(await page.locator("[data-playing], .site-wave .heard").count(), 0);
    await page.locator("[data-audio=dry]").click();
    assert.equal(await player.evaluate(el => el.paused), true);
    await page.locator(".faq summary").first().click();
    await page.locator(".faq details[open] p").waitFor();
    await page.locator(".faq summary").nth(1).click();
    assert.equal(await page.locator(".faq details[open]").count(), 1);
    const opposite = theme === "light" ? "dark" : "light";
    async function checkTheme(button, expected) {
      assert.equal(await page.locator("html").getAttribute("data-theme"), expected);
      assert.equal(await button.getAttribute("aria-label"), expected === "light" ? "切换到夜间模式" : "切换到日间模式");
    }
    const siteTheme = page.locator("button#site-theme");
    await checkTheme(siteTheme, theme);
    await siteTheme.click();
    await checkTheme(siteTheme, opposite);
    for (const logo of await page.locator("[data-logo-dark]").all()) {
      assert.equal((await logo.getAttribute("src")).endsWith("-dark.png"), theme === "light");
    }
    const preview = page.locator(".preflight img");
    await preview.scrollIntoViewIfNeeded();
    await page.waitForFunction(() => document.querySelector(".preflight img").naturalWidth > 0);
    await page.locator(".release-notes a[href='guide.html']").click();
    await page.locator("#versions").waitFor();
    await waitText(page, notes, current);
    await page.locator("#移动主窗口").waitFor();
    await page.locator('[id="06-接入-ai-工程师"]').waitFor();
    await page.locator('article a[href="index.html#radio"]').waitFor();
    await checkDownloadLinks("article");
    assert.equal((await page.locator("article pre code").first().textContent()).split("\n")[0].trim(), command);
    await scan(page, "website-guide-" + theme);
    const guideTheme = page.locator("button#theme");
    await checkTheme(guideTheme, opposite);
    await guideTheme.press("Enter");
    await checkTheme(guideTheme, theme);
    const contents = page.locator(".contents");
    assert.equal(await contents.evaluate(el => el.open), false);
    await contents.locator("summary").click();
    await contents.locator('a[href^="#01-"]').click();
    assert.equal(await contents.evaluate(el => el.open), false);
    const firstCode = page.locator("article pre code").first();
    await page.locator(".copy-code").first().click();
    await waitText(page, ".copy-code", "已复制");
    // Windows converts multiline clipboard text to CRLF.
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    assert.equal(copied.replaceAll("\r\n", "\n"), (await firstCode.textContent()).trimEnd());
    const picture = page.locator(".screenshot").first();
    await picture.click();
    await page.locator("#image-view[open] img").waitFor();
    const source = await picture.locator("img").evaluate(image => image.src);
    assert.equal(await page.locator("#image-view img").evaluate(image => image.src), source);
    await page.keyboard.press("Escape");
    await page.locator("#image-view").waitFor({ state: "hidden" });
    const task = page.locator(".task input").first();
    await task.check();
    assert.ok(await task.isChecked());
    await page.emulateMedia({ media: "print" });
    assert.ok(await contents.isHidden());
    assert.ok(await picture.isVisible());
    assert.deepEqual(errors, []);
    evidence.flows.push("website-" + theme);
  } finally { await context.close(); }
}

function luminance(value) {
  const hex = value.slice(1);
  const components = hex.length === 3 ? [...hex].map(char => char + char) : hex.match(/../g);
  const channels = components.map(pair => parseInt(pair, 16) / 255).map(value => value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4);
  return .2126 * channels[0] + .7152 * channels[1] + .0722 * channels[2];
}
function verifyStaticAssets() {
  const root = path.resolve(__dirname, "../..");
  const appStatic = path.join(root, "voice-assistant/app/static");
  const website = path.join(root, "website");
  for (const file of fs.readdirSync(website, { recursive: true })) {
    assert.doesNotMatch(file, /奶娃|奶豆|naiwa|naidou/i);
    if (/\.(html|js|css|md)$/i.test(file)) {
      assert.doesNotMatch(fs.readFileSync(path.join(website, file), "utf8"), /奶娃|奶豆|naiwa|naidou/i, file);
    }
  }
  const compare = (a, b) => assert.deepEqual(fs.readFileSync(a), fs.readFileSync(b), b);
  for (const [from, to] of [["tokens.css","styles/tokens.css"],["theme.js","scripts/theme.js"],["fonts.css","fonts.css"]]) {
    compare(path.join(appStatic, from), path.join(website, to));
  }
  compare(path.join(appStatic, "gt3-outline.png"), path.join(website, "assets/gt3-outline.png"));
  for (const name of ["avatar.png","icon-source.png","icon.ico"]) {
    compare(path.join(appStatic, name), path.join(website, "assets/logos", name));
  }
  for (const name of fs.readdirSync(path.join(root, "assets/readme")).filter(name => name.endsWith(".png"))) {
    const source = path.join(root, "assets/readme", name);
    compare(source, path.join(appStatic, "sponsors", name));
    compare(source, path.join(website, "assets/sponsors", name));
  }
  for (const name of fs.readdirSync(path.join(website, "fonts"))) {
    compare(path.join(appStatic, "fonts", name), path.join(website, "fonts", name));
  }
}
async function contrast(browser, theme) {
  const { page, context, errors } = await session(browser, app, [1180,820], theme);
  try {
    const comparisons = [
      ["--ink-primary","--bg-surface",4.5], ["--ink-secondary","--bg-elevated",4.5],
      ["--ink-muted","--bg-elevated",4.5], ["--action-primary-fg","--action-primary-bg",4.5],
      ["--status-ok","--bg-surface",4.5], ["--status-warn","--bg-surface",4.5], ["--status-bad","--bg-surface",4.5],
      ["--focus","--bg-elevated",3], ["--border-control","--bg-elevated",3]
    ];
    for (const [fg,bg,min] of comparisons) {
      const pair = await page.evaluate(tokens => tokens.map(token => getComputedStyle(document.documentElement).getPropertyValue(token).trim()), [fg,bg]);
      const [high,low] = pair.map(luminance).sort((a,b) => b-a);
      const ratio = (high + .05) / (low + .05);
      assert.ok(ratio >= min, [theme,fg,bg,ratio].join(" "));
      evidence.contrast.push({ theme, fg, bg, ratio: +ratio.toFixed(2), min });
    }
    assert.deepEqual(errors, []);
  } finally { await context.close(); }
}

async function record(label, run) {
  try { await run(); console.log("PASS", label); }
  catch (error) {
    evidence.failures.push({ label, message: error.message });
    console.error("FAIL", label, error.message);
  }
}

(async () => {
  verifyStaticAssets();
  const browser = await chromium.launch({
    channel: process.env.PLAYWRIGHT_BROWSER_CHANNEL || (process.platform === "win32" ? "msedge" : undefined),
    headless: true, args: ["--disable-lcd-text"]
  });
  evidence.browser = browser.version();
  try {
    const only = process.argv.slice(2);
    const enabled = name => !only.length || only.includes(name);
    for (const theme of themes) {
      if (enabled("app")) for (const size of widths.app) await record("app " + size.join("x") + " " + theme, () => inspectSoftware(browser, theme, size));
      if (enabled("site")) for (const size of widths.site) await record("site " + size.join("x") + " " + theme, () => inspectWebsite(browser, theme, size));
    }
    for (const theme of themes) {
      if (enabled("flows")) {
        await record("software flow " + theme, () => softwareFlow(browser, theme));
        await record("website flow " + theme, () => websiteFlow(browser, theme));
      }
      if (enabled("contrast")) await record("contrast " + theme, () => contrast(browser, theme));
    }
  } finally {
    fs.writeFileSync(path.join(out, "evidence.json"), JSON.stringify(evidence, null, 2) + "\n");
    await browser.close();
  }
  const violations = evidence.accessibility.filter(item => item.violations.length);
  for (const item of violations) console.error("AXE", item.label, JSON.stringify(item.violations));
  assert.equal(evidence.failures.length + violations.length, 0);
})().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
