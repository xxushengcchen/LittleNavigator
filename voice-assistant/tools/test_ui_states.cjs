/* Regression checks with isolated responses. No microphone, simulator, token, or server required. */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const root = path.resolve(__dirname, "../app/static");
const site = "http://127.0.0.1:19871";
const state = {
  app: { version: "1.9.5" },
  desktop: true, telemetry: { connected: true, track_wetness: 0 }, ptt: { running: false },
  ai: { enabled: false, configured: false }, tts: { adapter: "local", ready: true },
  config: {
    ui: { theme: "dark" }, ptt: { input_device: 18, min_hold_ms: 250 },
    asr: { model: "sense-voice", num_threads: 4 }, playback: { device: 17, enabled: true },
    proactive_radio: { enabled: false }, ai: {
      enabled: false, provider: "custom", base_url: "https://a.invalid", model: "demo", api_key_set: true,
      api_key_persistent: true, api_key_saved: true, api_key_unavailable: false,
      tts: { adapter: "local", local_voice: "naidou" }
    }
  }
};

async function run(browser) {
  const page = await browser.newPage({ viewport: { width: 900, height: 650 }, serviceWorkers: "block" });
  page.setDefaultTimeout(5500);
  const errors = [], writes = [], samples = [], tests = [], executions = [], previews = [];
  const fuel = { q: "还剩多少油", text: "还剩 18.4 升油。", layer: "local_fuel", kind: "known", ok: true };
  const lap = { q: "我上一圈多少", text: "上一圈 1 分 23 秒 512。", layer: "local_lap", kind: "known", ok: true, local_status: "answered" };
  const neighbor = { q: "前车离我多远", text: "前车估计领先 1.23 秒。", layer: "local_neighbor", kind: "known", ok: true, local_status: "answered" };
  const waiting = { ...neighbor, q: "后车在追近吗", text: "后车样本不足，稍后再问。", ok: false, local_status: "unavailable" };
  const info = { q: "我现在排第几", text: "你现在排在全场第4名。", layer: "local_info", kind: "known", ok: true, local_status: "answered" };
  const answers = [fuel, lap, neighbor, info, waiting];
  const localRequests = [];
  const feedbackPosts = [];
  let disconnected = false, allowPit = false;
  const updateChecks = [];
  let updateResult = { ok: true, current: "1.9.5", latest: "1.10.0", available: true };
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", async route => {
    const request = route.request(), { origin, pathname } = new URL(request.url());
    const send = (json, status = 200) => route.fulfill({ status, json });
    if (origin !== site) { errors.push(origin); return route.abort(); }
    if (pathname === "/") {
      const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
      return route.fulfill({ contentType: "text/html", body: html });
    }
    if (pathname.startsWith("/static/")) return route.fulfill({ path: path.join(root, pathname.slice(8)) });
    const body = request.method() === "POST" ? request.postDataJSON() : null;
    switch (pathname) {
      case "/api/feedback/preview":
        assert.deepEqual(Object.keys(body), ["description"]);
        if (body.description.includes("@")) return send({ error: "请删除个人信息" }, 400);
        return send({ description: body.description.trim(), diagnostics: "日志摘要 v2.1.1\n窗口重建一次,模型回退少量",
          preview_id: "preview-only", available: !!state.app.feedback_available });
      case "/api/feedback/send":
        feedbackPosts.push(body);
        return send({ status: "sent" });
      case "/api/updates/check":
        updateChecks.push([request.method(), body]);
        await new Promise(resolve => setTimeout(resolve, 140));
        return send(updateResult);
      case "/api/state": return disconnected ? send({ error: "断连" }, 503) : send(state);
      case "/api/devices": return send({ inputs: [], outputs: [], audio_error: "PortAudio 暂不可用" });
      case "/api/wheels": return send({ error: "方向盘连接失败" }, 500);
      case "/api/ai/review": return send({ rows: [] });
      case "/api/log": return send({ qa: answers, miss: [waiting], console: [] });
      case "/api/stats": return send({ total: 5, miss: 1, layers: { local_fuel: 1, local_lap: 1, local_neighbor: 2, local_info: 1 } });
      case "/api/ptt/simulate":
        samples.push(body);
        return send({ running: false, level: 42, text: body.level_only ? "" : "清空进站" });
      case "/api/ai/test":
        tests.push(state.config.ai.base_url);
        return send({ ok: true, latency_ms: 40 });
      case "/api/ai/tts/test":
        previews.push(body);
        return send({ ok: true, played: true, latency_ms: 128, bytes: 32768 });
      case "/api/config": {
        const patch = body.patch;
        writes.push(patch);
        if (patch.asr?.model) return send({ error: "未安装此识别模型" }, 400);
        if (patch.ai?.tts) {
          Object.assign(state.config.ai.tts, patch.ai.tts);
          const adapter = patch.ai.tts.adapter;
          state.tts = { adapter, ready: adapter === "local", error: adapter === "openai" ? "缺少语音密钥" : "" };
        } else if (patch.ai) {
          const { api_key, ...settings } = patch.ai;
          const ai = state.config.ai;
          if (api_key !== undefined || (settings.provider && settings.provider !== ai.provider) ||
              (settings.base_url && settings.base_url !== ai.base_url)) {
            ai.api_key_set = !!api_key;
            ai.api_key_saved = !!api_key && ai.api_key_persistent;
            ai.api_key_unavailable = false;
          }
          Object.assign(ai, settings);
        } else {
          for (const [k, v] of Object.entries(patch)) Object.assign(state.config[k], v);
        }
        if (patch.asr?.num_threads === 7) return send({ ok: true, saved: true, error: "设备占用" });
        return send({ ok: true });
      }
      case "/api/ask": {
        const local = answers.find(item => body.text === item.q);
        if (local) {
          localRequests.push(body);
          return send({ text: body.text, route: local.layer, kind: local.kind,
            precheck: { state: "hit", detail: local.text }, ai_check: { state: "skip", label: "无需 AI" },
            tts_check: { state: "hit" }, snapshot: { ...state.telemetry, gap_estimated: true, gap_ahead_s: 1.23, gap_behind_s: 0.92 },
            playback: body.play ? local : null });
        }
        if (body.play) executions.push(body);
        return send({ text: body.text, route: "car_control", can_execute: allowPit,
          precheck: { state: allowPit ? "hit" : "miss", detail: allowPit ? "已核对" : "进站控制已关闭" },
          snapshot: state.telemetry, playback: body.play ? { ok: true, text: "已确认" } : null });
      }
      default: errors.push(pathname); return route.abort();
    }
  });
  const at = sel => page.locator(sel);
  const go = id => page.click("#ira-tab-" + id);
  const text = (sel, expected) => page.waitForFunction(([s, v]) =>
    document.querySelector(s)?.textContent.includes(v), [sel, expected]);
  const refresh = async () => {
    state.tick = (state.tick || 0) + 1;
    await page.evaluate(() => document.getElementById("retry-connection").click());
    await page.waitForFunction(t => window.__state?.tick === t, state.tick);
  };

  await page.goto(site);
  await text(".ira-a", fuel.q);
  await text("[data-dashboard-subtitle]", "无需开启 AI，可直接问排名、车况、油量和前后车差距");
  await page.click("#ira-about-open");
  assert.equal(updateChecks.length, 0);
  assert.equal(await at("#ira-update-link").isVisible(), false);
  await page.keyboard.press("Escape");
  await page.click("#ira-nav-update");
  await at("#ira-check-update:disabled").waitFor();
  await text("#ira-update-status", "发现新版本 v1.10.0");
  assert.deepEqual(updateChecks, [["POST", {}]]);
  const repo = "https://github.com/xxushengcchen/LittleNavigator/releases/";
  assert.equal(await at("#ira-update-link").getAttribute("href"), repo + "tag/v1.10.0");
  assert.equal(await at("#ira-update-link").getAttribute("target"), "_blank");
  updateResult = { ok: false, error: "连接 GitHub 超时，请稍后重试。" };
  await page.click("#ira-check-update");
  await text("#ira-update-status", "超时");
  assert.equal(await at("#ira-update-link").getAttribute("href"), repo + "latest");
  updateResult = { ok: true, current: "1.9.5", latest: "1.9.5", available: false };
  await page.click("#ira-check-update");
  await text("#ira-update-status", "已是最新正式版");
  assert.equal(await at("#ira-update-link").isVisible(), false);
  updateResult.latest = "1.9.0";
  await page.click("#ira-check-update");
  await text("#ira-update-status", "无需更新");
  assert.equal(await at("#ira-update-link").isVisible(), false);
  await page.keyboard.press("Escape");
  assert.equal(await page.evaluate(() => document.activeElement.id), "ira-nav-update");
  console.log("PASS manual update only, download, retry, current and no downgrade");
  assert.equal(await at("#ira-theme").inputValue(), "dark");
  await page.selectOption("#ira-theme", "light");
  await at("#ira-theme:enabled").waitFor();
  assert.deepEqual(writes.at(-1), { ui: { theme: "light" } });
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.waitForFunction(() => window.__state?.desktop);
  assert.equal(await at("#ira-theme").inputValue(), "light");
  assert.equal(await at("[data-setup-actions] [data-go=ai]").isVisible(), true);
  assert.equal(await at("[data-setup-actions] [data-go=tts]").isVisible(), true);
  await go("debug");
  const localLabels = { local_fuel: "本地燃油问答", local_lap: "本地圈速问答", local_neighbor: "本地前后车问答", local_info: "本地比赛问答" };
  for (const row of answers) {
    const start = localRequests.length;
    await page.click('[data-q="' + row.q + '"]');
    await text("[data-dbg-l1-detail]", row.text);
    await text("[data-dbg-intent]", localLabels[row.layer]);
    assert.equal(await at("[data-dbg-l2-state]").getAttribute("data-state"), "skip");
    assert.deepEqual(localRequests.slice(start), [{ text: row.q, play: false }]);
    await text("[data-audition]", "本地回答并播报");
    await page.click("[data-audition]");
    await text("[data-dbg-answer]", row.text);
    assert.deepEqual(localRequests[start + 1], { text: row.q, play: true });
    await text("[data-audition]", "本地回答并播报");
  }
  await text("[data-dbg-note]", "没有足够数据");
  await text("[data-dbg-tele]", "前车差距（估算）1.23 s");
  await text("[data-dbg-tele]", "后车差距（估算）0.92 s");
  await page.click("#ira-panel-debug summary");
  for (const q of ["每圈油耗多少", "油够完赛吗", "需要省油吗", "帮我取消换胎"]) {
    assert.equal(await at('[data-q="' + q + '"]').isVisible(), true);
  }
  await page.click("#ira-panel-debug summary");
  await go("log");
  for (const [route, label] of Object.entries(localLabels)) await text("[data-path=" + route + "]", label);
  await go("stats");
  await text(".ira-legend", "本地燃油问答 20%");
  await text(".ira-legend", "本地圈速问答 20%");
  await text(".ira-legend", "本地前后车问答 40%");
  await text(".ira-legend", "本地比赛问答 20%");
  await go("dash");
  state.last = waiting;
  await refresh();
  await text("[data-answer-status]", "数据不足");
  state.last = { ...lap, ok: false, local_status: "clarify", text: "请确认要问的圈次。" };
  await refresh();
  await text("[data-answer-status]", "请确认问法");
  state.last = null;
  console.log("PASS local fuel, lap and neighbor previews, answers, history and statistics with AI disabled");
  state.ai.enabled = true;
  await refresh();
  await text(".ira-a", "密钥");
  state.ai.configured = true;
  state.ai.breaker = "open";
  await refresh();
  await text(".ira-a", "30 秒");
  state.ai.breaker = "probing";
  await refresh();
  await text(".ira-a", "重试连接");
  await text("[data-bus=ai]", "重试中");
  state.ai.breaker = "half_open";
  state.telemetry.connected = false;
  await refresh();
  await text(".ira-a", "等待 iRacing");
  state.telemetry.connected = true;
  await refresh();
  await text(".ira-a", "开启监听");
  state.ptt.running = true;
  await refresh();
  await text(".ira-a", "松开后发送");
  state.ptt.running = false;
  for (const [value, label] of [[null, "未知"], [0, "未知"], [1, "干地"], [2, "干地"], [3, "微湿"], [4, "湿地"]]) {
    state.telemetry.track_wetness = value;
    await refresh();
    await text("[data-track-state]", label);
  }
  state.telemetry.track_wetness = 1;
  state.telemetry.declared_wet = true;
  await refresh();
  await text("[data-track-state]", "湿地");
  for (const [route, label] of [["safety", "安全边界"], ["car_control", "进站控制"], ["ai", "AI 工程师"], ...Object.entries(localLabels)]) {
    state.last = { q: "测试预检", trace: { route } };
    await refresh();
    await text("[data-answer-status]", "仅预检");
    await text("[data-answer-meta]", label);
  }
  state.last = null;
  console.log("PASS desktop theme, first run, readiness and track conditions");

  await page.keyboard.press("Control+k");
  const command = at("#ira-command-input");
  await page.keyboard.press("ArrowDown");
  const active = await command.getAttribute("aria-activedescendant");
  assert.equal(await at("#" + active).getAttribute("aria-selected"), "true");
  assert.equal(await at('[role=option][aria-selected=true]').count(), 1);
  await command.dispatchEvent("keydown", { key: "Enter", isComposing: true });
  assert.equal(await command.getAttribute("aria-expanded"), "true");
  await page.keyboard.press("Escape");
  await at("#ira-command").waitFor({ state: "hidden" });
  await page.waitForFunction(() => document.querySelector("#ira-command-input").getAttribute("aria-expanded") === "false");
  console.log("PASS command selection, composition and Escape");

  await go("asr");
  await text("#ira-micdev2-hint", "PortAudio");
  assert.equal(await at("#ira-startup-listen").inputValue(), "auto");
  await page.selectOption("#ira-startup-listen", "manual");
  await page.waitForFunction(() => window.__state.config.ui.auto_listen === false);
  assert.deepEqual(writes.at(-1), { ui: { auto_listen: false } });
  assert.equal(await at("#ira-startup-listen").inputValue(), "manual");
  assert.equal(state.ptt.running, false);
  assert.match(await at("#ira-micdev2 option:checked").innerText(), /设备不可用.*18/);
  await page.selectOption("#ira-micdev2", "");
  await page.waitForFunction(() => window.__state.config.ptt.input_device === null);
  await page.fill("#ira-asrthreads2", "6");
  await page.press("#ira-asrthreads2", "Tab");
  await page.waitForFunction(() => window.__state.config.asr.num_threads === 6);
  await page.fill("#ira-asrthreads2", "20");
  await page.press("#ira-asrthreads2", "Tab");
  assert.equal(await at("#ira-asrthreads2").inputValue(), "6");
  await page.fill("#ira-asrthreads2", "7");
  await page.press("#ira-asrthreads2", "Tab");
  await text("[data-error-message]", "已保存，监听未恢复");
  assert.equal(await at("#ira-asrthreads2").inputValue(), "7");
  await page.evaluate(() => {
    const field = document.querySelector("#ira-asrthreads2");
    for (const value of [8, 9]) {
      field.value = value;
      field.dispatchEvent(new Event("change", { bubbles: true }));
    }
    document.querySelector("#ira-tab-dash").click();
    document.querySelector("#ira-tab-asr").click();
  });
  await page.waitForFunction(() => window.__state.config.asr.num_threads === 9);
  assert.equal(await at("#ira-asrthreads2").inputValue(), "9");
  assert.deepEqual(writes.slice(-2).map(p => p.asr?.num_threads), [8, 9]);
  await page.selectOption("#ira-asrmodel2", "zipformer-ctc");
  await text("[data-error-message]", "未安装");
  assert.equal(await at("#ira-asrmodel2").inputValue(), "sense-voice");
  await page.click("#dismiss-error");
  await page.click("#ira-level-test");
  await text("#ira-trial-output", "42%");
  assert.equal(await at("#ira-trial-preview").isVisible(), false);
  await page.click("#ira-simulate");
  await text("#ira-trial-output", "清空进站");
  assert.deepEqual(samples.map(s => s.level_only), [true, false]);
  assert.equal(executions.length + tests.length, 0);
  await text("#ira-wheel-devices", "方向盘连接失败");
  assert.equal(await at("#connection-lost").isVisible(), false);
  state.ptt.running = true;
  await refresh();
  await text("#ira-listen-toggle", "停止监听");
  await text("#dashboard-listen", "暂停监听");
  await page.click("#ira-trial-preview");
  await text("[data-dbg-note]", "进站控制已关闭");
  assert.equal(await at("#ira-q").inputValue(), "清空进站");
  assert.equal(await at("[data-audition]").isDisabled(), true);
  assert.equal(executions.length + tests.length, 0);
  console.log("PASS device errors, automatic saves, isolated microphone checks and wheel failures");

  await go("tts");
  assert.equal(await at("#ira-radio-enabled").inputValue(), "off");
  assert.match(await at("#ira-outdev2 option:checked").innerText(), /设备不可用.*17/);
  await page.selectOption("#ira-outdev2", "");
  await page.waitForFunction(() => window.__state.config.playback.device === null);
  const voicePicker = at("#ira-tts-local-voice");
  assert.deepEqual(await voicePicker.locator("option").allTextContents(), ["Estara", "Vesperis"]);
  assert.equal(await voicePicker.inputValue(), "naidou");
  await text(".tts-engines .ira-notice", "已就绪 · Estara");
  await text("#ira-panel-tts", "仅用于 Estara");
  await page.click("#ira-tts-test");
  await text("#ira-tts-out", "Estara · 已播放");
  await page.selectOption("#ira-tts-local-voice", "naiwa");
  await page.click("#ira-tts-test");
  await text("#ira-tts-out", "Vesperis · 已播放");
  assert.deepEqual(previews.map(item => item.local_voice), ["naidou", "naiwa"]);
  assert.equal(state.config.ai.tts.local_voice, "naidou");
  await text(".tts-engines .ira-notice", "已就绪 · Estara");
  await page.click("#ira-tts-save");
  await text(".tts-engines .ira-notice", "已就绪 · Vesperis");
  assert.equal(writes.at(-1).ai.tts.local_voice, "naiwa");
  assert.equal(await voicePicker.inputValue(), "naiwa");
  assert.doesNotMatch(await at("#ira-panel-tts [data-savehint]").innerText(), /未保存/);
  await page.click("[data-tts-choice=off]");
  await text(".tts-engines .ira-notice", "仍使用");
  await page.click("[data-tts-choice=doubao]");
  await page.fill("#ira-tts-key", "fixture-a");
  await page.click("[data-tts-choice=openai]");
  assert.equal(await at("#ira-tts-key").inputValue(), "");
  await page.fill("#ira-tts-key", "fixture-b");
  await page.fill("#ira-tts-url", "https://voice.invalid");
  assert.equal(await at("#ira-tts-key").inputValue(), "");
  assert.equal(await at("#ira-tts-test").isDisabled(), true);
  await page.click("#ira-tts-save");
  await text(".tts-engines .ira-notice", "缺少语音密钥");
  assert.equal(await at("#ira-tts-test").isDisabled(), true);
  assert.ok(!("api_key" in writes.at(-1).ai.tts));
  console.log("PASS TTS adapter identities, missing keys, voice drafts and unavailable outputs");

  await go("ai");
  const keyBox = at("#ira-ai-key"), clearKey = at("#ira-ai-key-clear");
  await text("#ira-ai-key-hint", "已为本机当前 Windows 用户加密保存");
  assert.equal(await keyBox.inputValue(), "");
  assert.match(await keyBox.getAttribute("placeholder"), /已配置/);
  assert.ok(await clearKey.isVisible());
  await page.click("#ira-ai-test");
  await text("#ira-ai-testout", "连通");
  await text("#ira-ai-testout", "a.invalid");
  await page.fill("#ira-ai-key", "fixture-a");
  await page.selectOption("#ira-ai-preset", "moonshot");
  await text("#ira-ai-key-hint", "保存新服务会清除原密钥");
  assert.ok(await clearKey.isHidden());
  assert.equal(await at("#ira-ai-test").isDisabled(), true);
  assert.equal(await at("#ira-ai-key").inputValue(), "");
  await text("#ira-ai-testout", "请先保存");
  await page.fill("#ira-ai-key", "fixture-b");
  await page.fill("#ira-ai-url", "https://b.invalid");
  assert.equal(await at("#ira-ai-key").inputValue(), "");
  await page.click("#ira-ai-save");
  await at("#ira-ai-test:enabled").waitFor();
  assert.ok(!("api_key" in writes.at(-1).ai));
  await page.click("#ira-ai-test");
  await text("#ira-ai-testout", "b.invalid");
  assert.deepEqual(tests, ["https://a.invalid", "https://b.invalid"]);
  console.log("PASS provider and URL changes discard credentials and stale test results");

  assert.equal(await clearKey.count(), 0);
  await keyBox.fill("fixture-saved");
  await page.click("#ira-ai-save");
  await clearKey.waitFor();
  assert.equal(writes.at(-1).ai.api_key, "fixture-saved");
  assert.equal(await keyBox.inputValue(), "");
  assert.equal(await keyBox.getAttribute("type"), "password");
  assert.doesNotMatch(await page.content(), /fixture-saved/);
  await page.reload();
  await text("#ira-ai-key-hint", "加密保存");
  assert.equal(await keyBox.inputValue(), "");
  assert.match(await keyBox.getAttribute("placeholder"), /已配置/);
  await page.fill("#ira-ai-model", "another-model");
  await page.click("#ira-ai-save");
  await at("#ira-ai-test:enabled").waitFor();
  assert.ok(!("api_key" in writes.at(-1).ai));
  assert.ok(await clearKey.isVisible());

  await go("dash");
  Object.assign(state.config.ai, { api_key_set: false, api_key_unavailable: true });
  await refresh();
  await go("ai");
  await text("#ira-ai-key-hint", "无法解密");
  assert.doesNotMatch(await keyBox.getAttribute("placeholder"), /已配置/);
  await page.fill("#ira-ai-model", "unsaved-model");
  const beforeClear = writes.length;
  page.once("dialog", dialog => dialog.dismiss());
  await clearKey.click();
  assert.equal(writes.length, beforeClear);
  let confirmation;
  page.once("dialog", dialog => { confirmation = dialog.message(); return dialog.accept(); });
  await clearKey.click();
  await clearKey.waitFor({ state: "detached" });
  assert.match(confirmation, /LITTLE_NAVIGATOR_AI_KEY/);
  assert.deepEqual(writes.slice(beforeClear), [{ ai: { api_key: "" } }]);
  assert.equal(state.config.ai.model, "another-model");
  assert.equal(await at("#ira-ai-model").inputValue(), "unsaved-model");
  await text("#ira-panel-ai [data-savehint]", "未保存");
  assert.equal(await keyBox.inputValue(), "");
  state.config.ai.api_key_persistent = false;
  await page.reload();
  await text("#ira-ai-key-hint", "仅在本次运行期间有效");
  assert.equal(await clearKey.count(), 0);
  console.log("PASS saved AI key status, blank preservation, unreadable record and targeted removal");

  await page.selectOption("#ira-ai-on", "0");
  assert.equal(await at("#ira-ai-first").isDisabled(), true);
  await page.selectOption("#ira-ai-on", "1");
  assert.equal(await at("#ira-ai-first").inputValue(), "0");
  await page.selectOption("#ira-ai-first", "1");
  await at("#ira-ai-cost").waitFor();
  assert.equal(await at("#ira-ai-test").isDisabled(), true);
  await page.click("#ira-ai-save");
  await at("#ira-ai-test:enabled").waitFor();
  assert.equal(writes.at(-1).ai.llm_first, true);
  await page.reload();
  await at("#ira-ai-cost").waitFor();
  assert.equal(await at("#ira-ai-first").inputValue(), "1");
  await go("tts");
  await page.selectOption("#ira-radio-enabled", "on");
  await page.waitForFunction(() => window.__state.config.proactive_radio.enabled);
  assert.deepEqual(writes.at(-1), { proactive_radio: { enabled: true } });
  console.log("PASS explicit LLM-first mode, cost warning and separate radio toggle");

  await go("log");
  await page.fill("#ira-log-search", "18.4");
  await page.waitForFunction(() => document.querySelectorAll("[data-logrow]").length === 1);
  await page.fill("#ira-log-search", "没有这条记录");
  await page.click("[data-reset-search]");
  assert.equal(await at("[data-logrow]").count(), answers.length);
  assert.equal(await page.evaluate(() => getComputedStyle(document.querySelector("#ira-app"), "::after").borderTopWidth), "1px");
  await page.click("#ira-feedback-open");
  const note = "按下说话键后窗口变白";
  await page.fill("#feedback-text", "邮箱 someone@example.invalid");
  await page.click("#feedback-preview");
  await text("#feedback-status", "请删除个人信息");
  await page.fill("#feedback-text", note);
  await page.click("#feedback-preview");
  await text("#feedback-status", "未发送");
  await text("#feedback-summary", "窗口重建一次");
  assert.ok(await at("#feedback-send").isHidden());
  assert.deepEqual(feedbackPosts, []);
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => !document.querySelector("#feedback-text").value);
  state.app.feedback_available = true;
  await refresh();
  await page.keyboard.press("Control+k");
  await page.fill("#ira-command-input", "反馈");
  await page.keyboard.press("Enter");
  await page.fill("#feedback-text", note);
  await page.click("#feedback-preview");
  await at("#feedback-confirm").waitFor();
  assert.ok(await at("#feedback-send").isDisabled());
  await page.check("#feedback-confirm");
  await page.click("#feedback-edit");
  assert.ok(await at("#feedback-summary").isHidden());
  assert.equal(await at("#feedback-summary").textContent(), "");
  await page.click("#feedback-preview");
  await at("#feedback-confirm").waitFor();
  assert.ok(await at("#feedback-send").isDisabled());
  await page.check("#feedback-confirm");
  await page.click("#feedback-send");
  await text("#feedback-status", "已发送");
  assert.deepEqual(feedbackPosts, [{ description: note, confirmed: true, preview_id: "preview-only" }]);
  assert.equal(await at("#feedback-summary").textContent(), "");
  assert.equal(await at("#feedback-text").inputValue(), "");
  await page.evaluate(() => window.__lnClosePrompt());
  await at("#ln-close-layer").waitFor();
  assert.ok(await at("#ira-feedback").isHidden());
  await page.keyboard.press("Escape");
  console.log("PASS local history search, window edge, offline feedback and single opt-in submission");

  // Recreate the lazy settings controls checked below after the page reload.
  await go("asr");
  await at("#ira-listen-toggle").waitFor();
  await go("debug");
  await page.fill("#ira-q", "只换左侧轮胎");
  await page.click("#ira-send");
  await text("[data-dbg-note]", "进站控制已关闭");
  assert.equal(await at("[data-audition]").isDisabled(), true);
  allowPit = true;
  await page.click("#ira-send");
  await at("[data-audition]:enabled").waitFor();
  state.telemetry.connected = false;
  await refresh();
  await text("[data-dbg-note]", "重新预检");
  state.telemetry.connected = true;
  await refresh();
  assert.equal(await at("[data-audition]").isDisabled(), true);
  await page.click("#ira-send");
  await at("[data-audition]:enabled").waitFor();
  disconnected = true;
  await at("#connection-lost").waitFor();
  for (const sel of ["#dashboard-listen", "#ira-listen-toggle", "#ira-simulate", "#ira-send", "[data-audition]"]) {
    assert.equal(await at(sel).isDisabled(), true, sel);
  }
  disconnected = false;
  await page.click("#retry-connection");
  await at("#connection-lost").waitFor({ state: "hidden" });
  assert.equal(await at("[data-audition]").isDisabled(), true);
  await page.click("#ira-send");
  await page.click("[data-audition]");
  await text("[data-dbg-answer]", "已确认");
  assert.equal(executions.length, 1);
  assert.equal(await at("[data-audition]").isDisabled(), true);
  assert.deepEqual(errors, []);
  console.log("PASS blocked and one-shot pit previews, service loss and reconnect");
}

(async () => {
  const browser = await chromium.launch({ headless: true,
    channel: process.env.PLAYWRIGHT_BROWSER_CHANNEL || (process.platform === "win32" ? "msedge" : undefined) });
  try { await run(browser); } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
