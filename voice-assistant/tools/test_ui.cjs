/* Real-browser UI regression for streamlined 8-page UI. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const baseUrl = process.env.LN_UI_URL || "http://127.0.0.1:8791";
const out = path.resolve(process.env.LN_UI_OUT || "tmp/ui-qa-slim");
fs.mkdirSync(out, { recursive: true });

const cases = [], errors = [], writes = [];
async function check(name, fn) { await fn(); cases.push({ name, passed: true }); console.log("PASS", name); }
function merge(a, b) {
  for (const [k, v] of Object.entries(b)) {
    if (v && typeof v === "object" && !Array.isArray(v)) { a[k] ??= {}; merge(a[k], v); }
    else a[k] = v;
  }
}

(async () => {
  const browser = await chromium.launch({
    channel: process.env.PLAYWRIGHT_BROWSER_CHANNEL || (process.platform === "win32" ? "msedge" : undefined),
    headless: true
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, reducedMotion: "reduce" });
  const page = await context.newPage();
  page.on("pageerror", e => errors.push(e.message));

  const request = context.request;
  const html = await (await request.get(baseUrl)).text();
  const token = html.match(/name="assistant-token" content="([^"]+)"/)[1];
  const original = await (await request.get(baseUrl + "/api/state")).json();

  const fixture = structuredClone(original);
  fixture.sim = true;
  fixture.desktop = false;
  Object.assign(fixture.telemetry, {
    connected: true, source: "sim", fuel_level: 36.8, laps_of_fuel: 11.4,
    lap: 12, laps_remain: 8, position: 4, field_size: 24,
    gap_behind_s: 1.4, lap_last: 101.84, lap_best: 101.32,
    time_remain_s: 842, track_wetness: 1, flags: ["green"],
    pit_sv_flags: 117, pit_sv_fuel: 15.0, fast_repairs_available: 1
  });
  fixture.ptt.running = true;
  fixture.ptt.error = null;
  fixture.ptt.binding_label = "右 Ctrl";
  fixture.ptt.state = "idle";
  fixture.ai = { enabled: true, available: true, configured: true, breaker: "closed", tts: "local", tts_ready: true };
  fixture.tts = { adapter: "local", ready: true, model_dir: "models/tts", error: null };
  fixture.config.ai.enabled = true;
  fixture.config.ai.provider = "deepseek";
  fixture.config.ai.base_url = "https://api.deepseek.com";
  fixture.config.ai.model = "deepseek-chat";
  fixture.config.ai.api_key_set = true;
  fixture.config.ai.tts.adapter = "local";
  fixture.config.ai.tts.num_threads = 4;
  fixture.config.ai.tts.speed = 1.0;
  fixture.config.ptt.input_device = "测试麦克风";
  fixture.last = {
    q: "油还够跑完吗",
    ai_text: "当前油量 36.8 升，预计够跑 11.4 圈，剩 8 圈完全够用，不用再进站加油。",
    ai_source: "model",
    ai_latency_ms: 820,
    ok: true,
    layer: "ai_model",
    ts: "23:15:42"
  };

  let state = fixture;
  const previews = {};
  const localRoutes = {
    local_fuel: ["还剩多少油", "每圈油耗多少", "这箱油还能跑几圈", "油够完赛吗", "需要省油吗", "油还够跑完吗"],
    local_lap: ["我上一圈多少", "上一圈比最佳慢多少"],
    local_neighbor: ["前车离我多远", "后车在追近吗", "前车比我快多少", "我比前车快多少"],
    local_info: ["我现在排第几", "比赛还有多久", "前后车各差几秒", "气温和地温多少", "水温和油温多少", "进站限速多少", "还剩几次快修", "最近五圈稳定吗"]
  };
  for (const text of [...Object.values(localRoutes).flat(), "分析我最近的比赛节奏", "帮我取消换胎", "为什么给我黑旗"]) {
    const r = await request.post(baseUrl + "/api/ask", { headers: { "X-Assistant-Token": token }, data: { text, play: false } });
    assert.equal(r.status(), 200);
    previews[text] = await r.json();
    // 叠加模拟就绪态便于截图展示真实运行面貌
    if (previews[text].route === "ai") {
      previews[text].ai_check = { state: "hit", label: "就绪 · deepseek-chat", detail: "将携带实时遥测上下文请求模型，并校验数值来源与字数上限" };
    }
    previews[text].tts_check = { state: "hit", label: "本地离线 ZipVoice · 就绪", detail: "模型目录：models/tts（纯 CPU · 免 API Key）" };
  }
  await check("Fuel, lap and neighbor examples use local previews without AI or pit commands", async () => {
    for (const [expected, questions] of Object.entries(localRoutes)) {
      for (const text of questions) {
        const tr = previews[text];
        assert.equal(tr.route, expected, text);
        assert.equal(tr.ai_check.state, "skip", text);
        assert.ok(tr.local_confidence >= tr.local_threshold && tr.local_threshold > 0, text);
        assert.ok(tr.precheck.detail && !tr.cc_action && !tr.playback, text);
      }
    }
    const low = previews["分析我最近的比赛节奏"];
    assert.equal(low.route, "ai_unconfigured");
    assert.equal(low.ai_check.state, "miss");
    assert.ok(low.local_confidence < low.local_threshold);
    assert.equal(previews["帮我取消换胎"].route, "car_control");
    assert.equal(previews["为什么给我黑旗"].route, "safety");
  });

  await page.route("**/api/**", async route => {
    const r = route.request(), u = new URL(r.url());
    const reply = (body, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (u.pathname === "/api/state") return reply(state);
    if (u.pathname === "/api/devices") return reply({ inputs: [{ index: 0, name: "测试麦克风" }], outputs: [{ index: 1, name: "Moondrop 耳机 (USB Audio)" }], wheels: [{ name: "MOZA R9 Base", buttons: 24 }] });
    if (u.pathname === "/api/wheels") return reply({ wheels: [{ name: "MOZA R9 Base", buttons: 24 }] });
    if (u.pathname === "/api/log") return reply({
      qa: [
        { q: "油还够跑完吗", ai_text: "当前油量 36.8 升，预计够跑 11.4 圈，剩 8 圈够用。", ai_source: "model", ai_latency_ms: 820, ok: true, layer: "ai_model", ts: "2026-12-08 23:15:42" },
        { q: "帮我取消换胎", text: "已取消换胎。", ok: true, kind: "operation", layer: "car_control", ts: "2026-12-08 23:14:18" },
        { q: "上一圈哪一段丢时间最多", ai_text: "第 3 段比前车慢 0.34 秒，其余赛段节奏接近。", ai_source: "learn", ai_latency_ms: 35, ok: true, layer: "ai_learn", ts: "2026-12-08 23:12:05" },
        { q: "为什么给我黑旗", text: "这类问题不回答，请专心比赛。", ok: false, layer: "safety", reason: "这类问题不回答，请专心比赛。", ts: "2026-12-08 23:10:11" }
      ],
      miss: [
        { q: "为什么给我黑旗", layer: "safety", reason: "这类问题不回答，请专心比赛。", ts: "2026-12-08 23:10:11" }
      ],
      console: []
    });
    if (u.pathname === "/api/stats") return reply({
      total: 18, miss: 2, avg_latency_ms: 840, avg_first_audio_ms: 840,
      buckets: [10, 5, 1, 0],
      layers: { ai_model: 11, ai_learn: 3, car_control: 2, safety: 2 },
      top_miss: [["为什么给我黑旗", 2]]
    });
    if (u.pathname === "/api/ai/review") return reply({
      rows: [
        { id: "r1", q: "油还够跑完吗", answer: "当前油量 36.8 升，预计够跑 11.4 圈，剩 8 圈够用。", source: "model", latency_ms: 820 }
      ]
    });
    if (u.pathname === "/api/config") {
      const data = r.postDataJSON();
      writes.push({ path: u.pathname, keys: Object.keys(data.patch) });
      merge(state.config, data.patch);
      return reply({ ok: true, restart_hint: [] });
    }
    if (u.pathname === "/api/ask") {
      const data = r.postDataJSON();
      const tr = structuredClone(previews[data.text] || previews["油还够跑完吗"]);
      tr.text = data.text;
      if (data.play) tr.playback = { ok: true, ai_text: "当前油量 36.8 升，预计够跑 11.4 圈，剩 8 圈完全够用。", ai_latency_ms: 780 };
      return reply(tr);
    }
    if (u.pathname === "/api/ai/tts/test") return reply({ ok: true, played: true, bytes: 98304, latency_ms: 920 });
    return reply({ ok: true });
  });

  async function nav(id) {
    await page.locator("#ira-tab-" + id).click();
    await page.locator("#ira-panel-" + id).waitFor({ state: "visible" });
    await page.waitForTimeout(120);
  }

  await page.goto(baseUrl);
  await page.waitForFunction(v => window.__state && window.__state.app.version === v, original.app.version);
  await page.evaluate(() => document.fonts.ready);

  const ALL_PAGES = ["dash", "tts", "ai", "debug", "pit", "asr", "stats", "log"];
  await check("GT3 top view and four read-only wheel positions match PitSvFlags", async () => {
    for (const id of ["dash", "pit"]) {
      await nav(id);
      const diagram = page.locator("#ira-panel-" + id + " .pit-diagram");
      await diagram.locator(".pit-car").evaluate(img => img.decode());
      assert.deepEqual(await diagram.locator(".pit-wheel").evaluateAll(wheels =>
        wheels.map(w => [w.querySelector("b span").textContent, w.dataset.on])),
        [["FL","true"],["FR","false"],["RL","true"],["RR","false"]]);
    }
  });
  await check("All 8 destinations render cleanly with labeled controls and no overflow", async () => {
    for (const id of ALL_PAGES) {
      await nav(id);
      assert.equal(await page.locator("h1:visible").count(), 1, id);
      const unlabeled = await page.locator("#ira-panel-" + id + " input:not([type=hidden]),#ira-panel-" + id + " select")
        .evaluateAll(es => es.filter(e => !e.labels?.length && !e.getAttribute("aria-label")).map(e => e.id));
      assert.deepEqual(unlabeled, [], id);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
      assert.equal(overflow, false, "overflow on " + id);
    }
  });

  // 逐页截取 1440×900 高清图（@2x）
  const shotMap = [
    ["dash", "01_dash.png"],
    ["tts", "02_tts.png"],
    ["ai", "03_ai.png"],
    ["debug", "04_debug.png"],
    ["pit", "05_pit.png"],
    ["asr", "06_asr.png"],
    ["stats", "07_stats.png"],
    ["log", "08_log.png"],
  ];
  for (const [id, file] of shotMap) {
    await nav(id);
    if (id === "debug") {
      await page.locator("#ira-send").click();
      await page.locator("[data-audition]:not([disabled])").waitFor();
      await page.waitForTimeout(100);
    }
    await page.screenshot({ path: path.join(out, file), fullPage: false });
    if (id === "debug") {
      await check("An unconfigured low-confidence question previews a local refusal", async () => {
        await page.locator("#ira-q").fill("分析我最近的比赛节奏");
        await page.locator("#ira-send").click();
        await page.locator("[data-dbg-l1-state]").filter({hasText:"本地拒答"}).waitFor({timeout:5000});
        assert.match(await page.locator("[data-dbg-l1-detail]").innerText(), /本地匹配 0 分，门槛 \d+ 分/);
        assert.match(await page.locator("[data-audition]").innerText(), /本地拒答/);
      });
    }
    if (id === "dash") {
      await page.locator("#ira-panel-dash .pit-summary").screenshot({ path: path.join(out, "pit-detail.png") });
    }
  }

  await check("Desktop title bar drags across all gaps and leaves controls clickable", async () => {
    state = { ...fixture, desktop: true };
    await page.reload();
    await page.locator(".desktop-shell #window-close").waitFor();
    await page.evaluate(() => document.fonts.ready);
    for (const [width, height] of [[1180, 820], [900, 650], [1440, 900]]) {
      await page.setViewportSize({ width, height });
      const failure = await page.locator(".ira-top").evaluate(bar => {
        const drag = ".pywebview-drag-region";
        for (const id of ["ira-command-open", "ira-theme", "ira-about-open", "window-minimize", "window-close"]) {
          const control = bar.querySelector("#" + id);
          if (!control || control.closest(drag)) return id + " is missing or inside a drag region";
          const r = control.getBoundingClientRect();
          const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
          if (!control.contains(hit)) return id + " is obscured";
        }
        // Check the entire title bar interior, including padding and gaps between controls.
        const { left, top } = bar.getBoundingClientRect();
        const right = left + bar.clientWidth, bottom = top + bar.clientHeight;
        for (let y = top; y < bottom; y++) {
          for (let x = left; x < right; x++) {
            const hit = document.elementFromPoint(x, y);
            const draggable = hit?.closest(drag);
            if (hit?.closest("button, select")) {
              if (draggable) return `Control starts a drag at (${x}, ${y})`;
            } else if (!draggable) {
              return `Missing drag region at (${x}, ${y}): ${hit?.id || hit?.className || hit?.tagName}`;
            }
          }
        }
        return null;
      });
      assert.equal(failure, null, `${width}×${height}: ${failure}`);
    }
  });

  assert.deepEqual(errors, []);
  await browser.close();
  console.log(JSON.stringify({ passed: true, tests: cases.length, screenshots: shotMap.map(x => x[1]) }));
})().catch(e => { console.error(e.stack); process.exit(1); });
