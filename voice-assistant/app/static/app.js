/* iRacing 小小领航员 · 前端应用
 *
 * 精简 8 页架构：
 *   比赛：dash（比赛控制台）/ log（问答记录）/ stats（诊断统计）
 *   领航员：asr（语音输入）/ tts（语音播报）/ ai（AI 工程师）/ pit（进站控制）
 *   工具：debug（文字试问）
 */
(function () {
  "use strict";

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  var serviceLost = false;
  async function api(path, body) {
    if (serviceLost && body !== undefined && path !== "/api/quit") throw new Error("本地服务已断开，请重连后再试。");
    var opt = { method: body === undefined ? "GET" : "POST" };
    if (body !== undefined) {
      opt.headers = {
        "Content-Type": "application/json",
        "X-Assistant-Token": ($('meta[name="assistant-token"]') || {}).content || ""
      };
      opt.body = JSON.stringify(body);
    }
    // A stalled state request must not stop polling or disable the exit controls.
    var limit = path === "/api/quit" ? 2200 : path === "/api/state" ? 5500 :
      path === "/api/devices" || path === "/api/wheels" || body === undefined ? 8000 :
      path.startsWith("/api/feedback/") ? 21000 : 0;
    var controller = limit && new AbortController();
    if (controller) opt.signal = controller.signal;
    var timer = limit && setTimeout(function () { controller.abort(); }, limit);
    try {
      var res = await fetch(path, opt);
      var result = await res.json();
    } finally {
      if (timer) clearTimeout(timer);
    }
    // A settings write can commit successfully but fail to restart the microphone.
    var committed = path === "/api/config" && result.ok === true && result.saved;
    if (!res.ok || (result.error && !committed)) { throw new Error(result.error || "请求失败"); }
    return result;
  }

  function reportError(error) {
    setText('[data-error-message]', error && error.message || String(error));
    var el = $('#ira-error');
    if (el) el.hidden = false;
  }
  window.addEventListener("unhandledrejection", function (event) {
    event.preventDefault();
    reportError(event.reason);
  });

  function applyListenRunning(running) {
    if (typeof running !== "boolean") return;
    if (window.__state && window.__state.ptt) window.__state.ptt.running = running;
    var dash = $("#dashboard-listen");
    if (dash && !dash.disabled) dash.textContent = running ? "暂停监听" : "开启监听";
    var settings = $("#ira-listen-toggle");
    if (settings) settings.textContent = running ? "停止监听" : "启动监听";
  }

  /* ---------- 内联 SVG 图标 ---------- */
  var LUCIDE = {
    "activity": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" /></svg>',
    "gauge": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 14 4-4" /><path d="M3.34 19a10 10 0 1 1 17.32 0" /></svg>',
    "history": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" /><path d="M3 3v5h5" /><path d="M12 7v5l4 2" /></svg>',
    "mic": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19v3" /><path d="M19 10v2a7 7 0 0 1-14 0v-2" /><rect x="9" y="2" width="6" height="13" rx="3" /></svg>',
    "sparkles": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z" /><path d="M20 2v4" /><path d="M22 4h-4" /><circle cx="4" cy="20" r="2" /></svg>',
    "terminal": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="4 17 10 11 4 5" /><line x1="12" x2="20" y1="19" y2="19" /></svg>',
    "volume-2": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 4.702a.705.705 0 0 0-1.203-.498L6.413 7.587A1.4 1.4 0 0 1 5.416 8H3a1 1 0 0 0-1 1v6a1 1 0 0 0 1 1h2.416a1.4 1.4 0 0 1 .997.413l3.383 3.384A.705.705 0 0 0 11 19.298z" /><path d="M16 9a5 5 0 0 1 0 6" /><path d="M19.364 18.364a9 9 0 0 0 0-12.728" /></svg>',
    "wrench": '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1-8.259 7.057l-7.91 7.91a1 1 0 0 1-2.999-3l7.91-7.91a6 6 0 0 1 7.057-8.259c.438.12.54.662.219.984z" /></svg>'
  };
  function paintIcons(root) {
    (root || document).querySelectorAll("i[data-lucide]").forEach(function (el) {
      var name = el.getAttribute("data-lucide");
      var svg = LUCIDE[name];
      if (!svg) return;
      el.innerHTML = svg;
      el.removeAttribute("data-lucide");
      el.classList.add("ira-icon");
    });
  }

  /* ---------- 分页导航 ---------- */
  var tabs = $$("[data-nav]");
  var panels = $$("[data-view-panel]");
  function showView(id, focusHeading) {
    if (!tabs.some(function (b) { return b.getAttribute("data-nav") === id; })) {
      id = "dash";
    }
    tabs.forEach(function (b) {
      var on = b.getAttribute("data-nav") === id;
      b.classList.toggle("is-active", on);
      if (on) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    panels.forEach(function (p) {
      p.hidden = p.getAttribute("data-view-panel") !== id;
    });
    var wasOpen = document.body.classList.contains("nav-open");
    closeNav();
    if (wasOpen || focusHeading) {
      var heading = $("#heading-" + id);
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
    if (location.hash !== "#" + id) history.replaceState(null, "", "#" + id);
    $("#ira-main").scrollTop = 0;
    if (id === "log") loadLog();
    if (id === "stats") loadStats();
    if (id === "asr" || id === "tts" || id === "ai" || id === "pit") loadSettings();
  }
  tabs.forEach(function (b) {
    b.addEventListener("click", function () { showView(b.getAttribute("data-nav"), true); });
  });

  /* ---------- 工具函数 ---------- */
  function setText(sel, text, root) {
    var e = $(sel, root);
    if (e && e.textContent !== String(text)) e.textContent = text;
  }
  function fmt(v, unit, nd) {
    if (v === null || v === undefined) return "—";
    return Number(v).toFixed(nd === undefined ? 1 : nd) + (unit || "");
  }
  function badge(cls, text) { return '<span class="ira-badge ' + cls + '">' + text + "</span>"; }
  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  var PTT_TEXT = { idle: "待机", recording: "收音中", thinking: "思考中", speaking: "播报中", off: "未启动" };
  var TTS_LABELS = { local: "本地离线 ZipVoice", doubao: "豆包云端", openai: "OpenAI 兼容", off: "仅文字" };
  // 配置、试听接口和模型目录继续使用原有 ID。
  var LOCAL_VOICES = {
    naidou: "Estara",
    naiwa: "Vesperis"
  };
  function localVoiceName(id) { return LOCAL_VOICES[id] || id; }

  /* ---------- 状态总线与比赛控制台 ---------- */
  function busSet(key, state, label) {
    var el = document.querySelector('[data-bus="' + key + '"]');
    if (!el) return;
    el.setAttribute("data-state", state);
    var v = el.querySelector("[data-bus-val]");
    if (v && v.textContent !== label) { v.textContent = label; v.title = label; }
  }

  function renderBus(st) {
    var tele = st.telemetry || {};
    var ptt = st.ptt || {};
    var ai = st.ai || {};
    var tts = st.tts || {};

    if (st.sim) busSet("link", "warn", "模拟数据");
    else if (tele.connected) busSet("link", "ok", "已连接");
    else busSet("link", "bad", "未连接");

    if (ptt.error) busSet("mic", "bad", "出错");
    else if (ptt.running) {
      if (ptt.state === "recording") busSet("mic", "tx", "录音中");
      else if (ptt.state === "thinking") busSet("mic", "warn", "思考中");
      else busSet("mic", "ok", "待命");
    } else busSet("mic", "off", "未监听");

    if (!ai.enabled) busSet("ai", "off", "未启用");
    else if (!ai.configured) busSet("ai", "warn", "待配置");
    else if (ai.breaker === "open") busSet("ai", "bad", "已熔断");
    else if (ai.breaker === "probing") busSet("ai", "warn", "重试中");
    else busSet("ai", "ok", ai.llm_first ? "全部优先 LLM" : (st.config?.ai?.model || "已就绪"));

    var adapter = tts.adapter || "off";
    var shortTts = { local: "ZipVoice", doubao: "豆包", openai: "OpenAI" };
    if (adapter === "off") busSet("tts", "off", "仅文字");
    else if (tts.ready) busSet("tts", "ok", (shortTts[adapter] || adapter) + " 就绪");
    else busSet("tts", "warn", (shortTts[adapter] || adapter) + " 待配置");
    var ttsLabel = $('[data-bus="tts"] [data-bus-val]');
    if (ttsLabel && tts.error) ttsLabel.title = tts.error;
  }

  function trackWetness(t) {
    if (t.declared_wet === true) return "湿地";
    return t.track_wetness_label || ({ 1: "干地", 2: "干地", 3: "微湿", 4: "湿地", 5: "湿地", 6: "湿地", 7: "湿地" })[t.track_wetness] || "干湿未知";
  }

  function updateReadiness(st, hasAnswer) {
    var ai = st.ai || {}, ptt = st.ptt || {}, tts = st.tts || {};
    var connected = !!(st.telemetry && st.telemetry.connected);
    var aiReady = ai.enabled && ai.configured && ai.breaker !== "open" && ai.breaker !== "probing";
    var step = ptt.error ? "请先检查麦克风"
      : !ai.enabled && !connected ? "连接 iRacing 后可直接问排名、油量、圈速和车况"
      : !ai.enabled ? (ptt.running ? "按住说话键问「还剩多少油」" : "开启监听或用文字试问「还剩多少油」")
      : !ai.configured ? "请补全 AI 接口、模型和密钥"
      : ai.breaker === "open" ? "AI 暂停服务，请测试连接或 30 秒后重试"
      : ai.breaker === "probing" ? "AI 正在重试连接，请稍候"
      : !connected ? "等待 iRacing 连接"
      : !ptt.running ? "开启监听后按住说话键提问"
      : "按住说话键，松开后发送";
    setText("[data-dashboard-subtitle]", hasAnswer ? step :
      st.sim ? "当前使用模拟数据，进站操作已禁用。" :
      !aiReady ? "无需开启 AI，可直接问排名、车况、油量和前后车差距。" :
      connected ? "已连接 iRacing，可查看比赛快照和进站服务。" : "可先检查语音输入、播报与 AI 设置。");
    setText("[data-ptt-guide]", ptt.error ? "语音输入出错" : !ptt.running ? "监听已暂停" :
      !connected ? "等待比赛数据" :
      !tts.ready || !st.config.playback?.enabled ? "松开后在界面查看回答" : "松开后播报回答");

    $("[data-answer-status]").hidden = !hasAnswer;
    $("[data-answer-meta]").hidden = !hasAnswer;
    var actions = $("[data-setup-actions]");
    actions.hidden = hasAnswer;
    if (hasAnswer) return;
    setText(".ira-q", "还没有问答记录");
    setText(".ira-a", step);
    $('[data-go="asr"]', actions).hidden = !ptt.error;
    $('[data-go="ai"]', actions).hidden = !!ptt.error || !!aiReady;
    var tryVoice = $('[data-go="tts"]', actions);
    tryVoice.hidden = !!ptt.error || !!(aiReady && tts.ready);
    tryVoice.textContent = tts.adapter === "local" && tts.ready ? "试听离线语音 ↗" : "配置语音播报 ↗";
  }

  var themeRestored = false;
  function restoreDesktopTheme(value) {
    document.dispatchEvent(new CustomEvent("ln-restore-theme", { detail: value }));
  }
  document.addEventListener("change", async function (event) {
    if (event.target.id !== "ira-theme" || !window.__state?.desktop) return;
    var picker = event.target, value = picker.value;
    picker.disabled = true;
    try {
      await api("/api/config", { patch: { ui: { theme: value } } });
      window.__state.config.ui.theme = value;
    } catch (e) {
      restoreDesktopTheme(window.__state.config.ui?.theme || "system");
      reportError({ message: "无法保存界面主题：" + e.message });
    } finally { picker.disabled = false; }
  });

  function formatTime(seconds, decimals) {
    if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds)) || seconds < 0) return "—";
    var digits = decimals || 0;
    var factor = Math.pow(10, digits);
    var ticks = Math.round(Number(seconds) * factor);
    var minutes = Math.floor(ticks / (60 * factor));
    var rest = ((ticks - minutes * 60 * factor) / factor).toFixed(digits);
    return minutes + ":" + rest.padStart(digits ? digits + 3 : 2, "0");
  }

  function renderPitServices(st) {
    var t = st.telemetry || {};
    var flags = t.connected && Number.isInteger(t.pit_sv_flags) ? t.pit_sv_flags : null;
    var key = JSON.stringify([t.connected, flags, t.pit_sv_fuel, t.fast_repairs_available]);
    $$("[data-pit-service]").forEach(function (host) {
      if (host.dataset.key === key) return;
      host.dataset.key = key;
      var wheels = [["左前", 1], ["右前", 2], ["左后", 4], ["右后", 8]];
      host.innerHTML =
        '<div class="pit-diagram" role="group" aria-label="轮胎更换勾选状态">' +
        wheels.map(function (w, i) {
          return '<div class="pit-wheel" data-on="' + (flags === null ? "unknown" : !!(flags & w[1])) + '">' +
            '<b>' + w[0] + ' <span lang="en">' + ["FL", "FR", "RL", "RR"][i] + '</span></b><span>' +
            (flags === null ? "未读到" : (flags & w[1] ? "已勾选" : "不更换")) + "</span></div>" +
            (i === 1 ? '<img class="pit-car" src="/static/gt3-outline.png" alt="" draggable="false">' : "");
        }).join("") +
        "</div>" +
        '<div class="pit-service-row"><span>加油目标</span><strong class="ira-num">' + (flags === null ? "—" : (flags & 16 ? fmt(t.pit_sv_fuel, " L", 1) : "不加油")) + "</strong></div>" +
        '<div class="pit-service-row"><span>快速维修</span><strong>' + (flags === null ? "—" : (flags & 64 ? "已勾选" : "未勾选")) + "</strong></div>" +
        '<div class="pit-service-row"><span>挡风清洁</span><strong>' + (flags === null ? "—" : (flags & 32 ? "已勾选" : "未勾选")) + "</strong></div>" +
        '<div class="pit-service-row"><span>剩余快修</span><strong class="ira-num">' + (t.connected && t.fast_repairs_available != null ? (t.fast_repairs_available === 255 ? "不限次数" : t.fast_repairs_available + " 次") : "—") + "</strong></div>";
    });
  }

  function bindingName(label) {
    return ({ "键盘 0xA3": "右 Ctrl", "键盘 0xA2": "左 Ctrl", "键盘 0xA1": "右 Shift", "键盘 0xA0": "左 Shift" })[label] || label || "未绑定";
  }
  function renderState(st) {
    if (serviceLost) setServiceLost(false);
    if (st.desktop && !themeRestored) {
      themeRestored = true;
      if (st.config.ui?.theme) restoreDesktopTheme(st.config.ui.theme);
    }
    renderBus(st);
    setText(".radio-guide", st.config.proactive_radio?.enabled === false
      ? "主动赛事提醒已关闭" : "主动提醒 · 就位、邻车趋势、半程和方格旗");
    var tele = st.telemetry || {}, ptt = st.ptt || {}, online = !!tele.connected;
    if (pendingPitPreview && !executionInFlight &&
        (!online || st.sim || st.car_control?.enabled === false || st.car_control?.available === false)) {
      invalidatePreview("进站控制不可用，请检查权限与游戏连接后重新预检。");
      $("#debug-pit-settings").hidden = false;
    }
    document.body.classList.toggle("desktop-shell", !!st.desktop);
    $("#ira-app").setAttribute("data-sim", online ? "online" : "offline");
    $("#connection-lost").hidden = true;
    setText(".ira-session", st.sim ? "模拟遥测 · 仅供测试" : online ? "iRacing 已连接 · 第 " + (tele.lap ?? "—") + " 圈" : "等待 iRacing 连接");
    var radio = $("[data-radio-state]");
    var activeRadio = ptt.running && !ptt.error;
    radio.dataset.radioState = activeRadio && ptt.state === "recording" ? "recording" : activeRadio ? "listening" : "off";
    setText("[data-ptt-label]", ptt.error ? "输入异常" : activeRadio ? (PTT_TEXT[ptt.state] || "监听中") : "未监听");

    var notice = $("#connection-notice");
    notice.hidden = online && !st.sim && !ptt.error;
    notice.dataset.tone = ptt.error || st.sim ? "warn" : "neutral";
    var message = ptt.error ? "语音输入未就绪：" + ptt.error
      : st.sim ? "模拟模式 · 遥测读数仅用于软件测试"
      : "等待 iRacing 连接 · 可继续配置语音与 AI";
    if (notice.textContent !== message) notice.textContent = message;

    setText("[data-binding]", bindingName(ptt.binding_label));
    applyListenRunning(ptt.running);
    var aiBadge = $("#ira-ai-status");
    if (aiBadge) renderAiStatus(aiBadge, st.ai || {});

    var rec = st.last, ans = $(".ira-answer");
    updateReadiness(st, !!(rec && (rec.q || rec.trace)));
    if (rec && (rec.q || rec.trace)) {
      var tr = rec.trace || {};
      var a = rec.ai_text || rec.text || rec.reason || (tr.precheck && tr.precheck.detail) || "本次没有可用回答。";
      setText(".ira-q", "“" + (rec.q || tr.text || "") + "”", ans);
      setText(".ira-a", a, ans);
      var stateEl = $("[data-answer-status]");
      var status = rec.local_status || rec.fuel_status;
      var localHint = status === "clarify" ? "请确认问法" : status === "unavailable" ? "数据不足" : "";
      stateEl.textContent = rec.trace && rec.ok == null ? "仅预检" : localHint || (rec.ok ? (rec.kind === "operation" ? "操作已完成" : "已回应") : "未能完成");
      stateEl.dataset.tone = (rec.trace && rec.ok == null) || localHint ? "neutral" : rec.ok ? "good" : "bad";
      var path = rec.trace && rec.ok == null ? layerLabel(tr.route)
        : rec.ai_fallback ? "模型不可用，已回退本地"
        : rec.kind === "operation" ? "进站控制"
        : rec.ai_source === "model" ? "AI 工程师"
        : rec.ai_source === "learn" ? "学习库"
        : rec.layer === "safety" ? "安全边界"
        : rec.layer === "segment_full_split" ? "全量分段"
        : layerLabel(rec.layer);
      var latency = rec.ai_latency_ms != null ? "响应 " + fmt(rec.ai_latency_ms / 1000, " s", 2) : "";
      $("[data-answer-meta]").innerHTML = '<span class="ira-badge">' + esc(path) + '</span>' +
        (latency ? '<span class="ira-meta ira-num">' + esc(latency) + "</span>" : "") +
        '<span class="ira-meta">' + esc(rec.ts || "") + "</span>";
    }

    var tiles = $$(".ira-strip .ira-tile");
    fillTile(tiles[0], "油量", online ? fmt(tele.fuel_level, "", 1) : "—", "L", online && tele.laps_of_fuel != null ? "预计可跑 " + fmt(tele.laps_of_fuel, " 圈", 1) : "等待完整圈油耗");
    fillTile(tiles[1], "名次", online && tele.position != null ? "P" + tele.position : "—", online && tele.field_size != null ? "/ " + tele.field_size : "", "当前全场名次");
    fillTile(tiles[2], "后车差距", online ? fmt(tele.gap_behind_s, "", 1) : "—", "s", online && tele.gap_behind_s != null ? (tele.gap_estimated ? "按位置估计" : "时间间隔") : "尚无有效读数");
    fillTile(tiles[3], "上一圈", online ? formatTime(tele.lap_last, 2) : "—", "", "最近完成的一圈");
    setText("[data-lap]", online && tele.lap != null ? tele.lap : "—");
    setText("[data-remaining]", online ? formatTime(tele.time_remain_s) : "—");
    setText("[data-track-state]", online ? flagCn(tele.flags) + " · " + trackWetness(tele) : "赛道状态未知");
    setText("[data-snapshot-status]", online ? (st.now || "已更新") : "尚无数据");
    renderPitServices(st);

    var version = st.app && st.app.version ? "v" + st.app.version : "—";
    $$("[data-version]").forEach(function (element) {
      if (element.textContent !== version) element.textContent = version;
    });
    var overlayPreview = $("[data-overlay-live]");
    if (overlayPreview) {
      var caption = st.overlay && st.overlay.live && st.overlay.live.answer;
      overlayPreview.textContent = caption || "等待提问";
    }
    window.__state = st;
  }

  function fillTile(tile, label, value, unit, meta) {
    setText(".ira-label", label, tile);
    var num = $(".ira-tile-num", tile);
    if (num) num.textContent = value;
    var u = $(".ira-unit", tile);
    if (u) u.textContent = unit || "";
    var metas = $$(".ira-meta", tile);
    if (metas.length) metas[metas.length - 1].textContent = meta || "";
  }

  var FLAG_CN = {
    yellow: "黄旗", caution: "全场黄旗", green: "绿旗", blue: "蓝旗",
    white: "白旗", black: "黑旗", checkered: "格子旗", red: "红旗",
    debris: "碎片", repair: "维修旗", disqualify: "取消资格",
    yellow_waving: "挥动黄旗", caution_waving: "全场黄旗", furled: "卷起黑旗"
  };
  function flagCn(list) {
    if (!list || !list.length) return "无旗";
    var priority = ["disqualify", "repair", "red", "black", "checkered", "white", "yellow_waving", "caution_waving", "yellow", "caution", "blue", "green"];
    var chosen = priority.find(function (name) { return list.indexOf(name) >= 0; }) || list[0];
    return FLAG_CN[chosen] || chosen;
  }

  /* ---------- 问答记录 ---------- */
  var LAYER_LABELS = {
    local_fuel: "本地燃油问答",
    local_lap: "本地圈速问答",
    local_neighbor: "本地前后车问答",
    local_info: "本地比赛问答",
    ai: "AI 工程师",
    ai_model: "AI 工程师",
    ai_learn: "学习库",
    ai_refused: "AI 拒答",
    ai_unconfigured: "AI 未配置",
    ai_cancelled: "已取消",
    ai_error: "AI 异常",
    car_control: "进站控制",
    safety: "安全边界",
    segment_full_split: "全量分段",
    refuse: "未识别",
    miss: "未能回答",
    "?": "历史记录"
  };
  function layerLabel(code) {
    if (!code) return "AI 工程师";
    return LAYER_LABELS[code] || "其他";
  }
  function isLocalAnswer(route) {
    return route === "local_fuel" || route === "local_lap" || route === "local_neighbor" || route === "local_info";
  }

  var logFilter = "all";
  var logCache = null;
  var logError = null;

  async function loadLog() {
    var refresh = $("#ira-log-refresh");
    if (refresh.disabled) return;
    refresh.disabled = true;
    refresh.textContent = "刷新中…";
    try {
      logCache = await api("/api/log?limit=100");
      logError = null;
      renderLog();
    } catch (e) {
      logError = e && e.message || String(e);
      logCache = null;
      renderLog();
    } finally {
      refresh.disabled = false;
      refresh.textContent = "刷新记录";
    }
  }

  function renderLog() {
    var panel = $('[data-view-panel="log"]');
    if (!panel) return;
    var host = $(".ira-logrows", panel);
    var vmeta = $(".ira-vmeta", panel);
    if (logError) {
      if (host) {
        host.innerHTML = '<div class="ira-empty"><strong>日志读取失败</strong>' +
          '<span class="ira-meta">' + esc(logError) + "</span>" +
          '<button class="ira-btn" type="button" data-logretry>重试读取</button></div>';
      }
      if (vmeta) vmeta.innerHTML = '<span class="ira-chip">日志读取失败</span>';
      var retry = host && $("[data-logretry]", host);
      if (retry) retry.onclick = function () { loadLog(); };
      return;
    }
    if (!logCache) return;
    var rows = [];
    if (logFilter === "all") {
      rows = logCache.qa.map(function (r) {
        var path = r.layer || (r.ai_text ? "ai_model" : "miss");
        var msRaw = r.ai_latency_ms != null ? r.ai_latency_ms : (r.asr_ms != null ? r.asr_ms : null);
        return {
          time: (r.ts || "").slice(11) || r.ts || "",
          q: r.q || "",
          a: r.ai_text || r.text || (r.reason ? "（" + r.reason + "）" : ""),
          path: path, fallback: r.ai_fallback,
          ms: msRaw === null ? "" : (msRaw < 1000 ? msRaw + " ms" : (msRaw / 1000).toFixed(2) + " s")
        };
      });
    } else if (logFilter === "miss") {
      rows = logCache.miss.map(function (r) {
        return {
          time: (r.ts || "").slice(11),
          q: r.q || "",
          a: r.reason || r.text || "",
          path: r.layer || "miss",
          ms: ""
        };
      });
    } else {
      rows = logCache.miss.filter(function (r) {
        return r.layer === "safety" || r.layer === "refuse";
      }).map(function (r) {
        return {
          time: (r.ts || "").slice(11),
          q: r.q || "",
          a: r.reason || r.text || "已拦截",
          path: r.layer || "safety",
          ms: ""
        };
      });
    }
    var search = $("#ira-log-search").value.trim().toLocaleLowerCase();
    if (search) rows = rows.filter(function (row) {
      return (row.q + " " + row.a).toLocaleLowerCase().includes(search);
    });
    if (!rows.length && search) {
      host.innerHTML = '<div class="ira-empty">当前筛选下没有匹配的记录。<button type="button" class="text-button" data-reset-search>清除搜索</button></div>';
      $("[data-reset-search]", host).onclick = function () {
        $("#ira-log-search").value = "";
        renderLog();
        $("#ira-log-search").focus();
      };
    } else if (!rows.length) {
      host.innerHTML = '<div class="ira-empty"><strong>还没有记录</strong>' +
        '<span class="ira-meta">按住说话键问一句，或前往「文字试问」测试整条链路。</span></div>';
    } else {
      host.innerHTML = rows.map(function (r) {
        var cls = (r.path === "ai_model" || r.path === "ai_learn" || isLocalAnswer(r.path)) ? "l1"
          : (r.path === "car_control" ? "l2" : "l3");
        return '<details class="ira-log-entry" data-logrow data-path="' + esc(r.path) + '"><summary class="ira-logrow">' +
          '<span class="ira-logtime ira-num">' + esc(r.time) + "</span>" +
          '<span class="ira-logq">「' + esc(r.q) + '」</span>' +
          '<span class="ira-logside">' + badge(cls, esc(layerLabel(r.path))) +
          '<span class="ira-num">' + esc(r.ms) + "</span></span></summary>" +
          '<p class="ira-loga">' + (r.fallback ? "模型不可用，已回退本地。 " : "") + esc(r.a) + "</p></details>";
      }).join("");
    }
    if (vmeta) {
      var blocked = logCache.miss.filter(function (r) { return r.layer === "safety" || r.layer === "refuse"; }).length;
      vmeta.innerHTML = '<span class="ira-chip">最近 ' + logCache.qa.length + " 条</span>" +
        '<span class="ira-chip">拦截/未识别 ' + blocked + " 条</span>";
    }
    $$("[data-logfilter]", panel).forEach(function (b) {
      var on = b.getAttribute("data-logfilter") === logFilter;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.onclick = function () { logFilter = b.getAttribute("data-logfilter"); renderLog(); };
    });
  }

  /* ---------- 文字试问 ---------- */
  function renderTrace(tr) {
    var panel = $('[data-view-panel="debug"]');
    var rows = $$(".ira-frow", panel);
    var pre = tr.precheck || {};
    var aiC = tr.ai_check || {};
    var ttsC = tr.tts_check || {};

    var s1 = $("[data-dbg-l1-state]", rows[0]), d1 = $("[data-dbg-l1-detail]", rows[0]);
    s1.textContent = pre.label || "—";
    s1.setAttribute("data-state", pre.state || "skip");
    var score = Number.isFinite(tr.local_confidence) && Number.isFinite(tr.local_threshold)
      ? "本地匹配 " + tr.local_confidence + " 分，门槛 " + tr.local_threshold + " 分。" : "";
    d1.textContent = score + (pre.detail || "");

    var s2 = $("[data-dbg-l2-state]", rows[1]), d2 = $("[data-dbg-l2-detail]", rows[1]);
    s2.textContent = aiC.label || "—";
    s2.setAttribute("data-state", aiC.state || "skip");
    d2.textContent = aiC.detail || "";

    var s3 = $("[data-dbg-l3-state]", rows[2]), d3 = $("[data-dbg-l3-detail]", rows[2]);
    s3.textContent = ttsC.label || "—";
    s3.setAttribute("data-state", ttsC.state || "skip");
    d3.textContent = ttsC.detail || "";

    var badgeEl = $("[data-dbg-intent]", panel);
    if (tr.route === "car_control") {
      badgeEl.textContent = "进站控制 · " + ((tr.cc_action || {}).kind || "");
      badgeEl.className = "ira-badge l2";
    } else if (tr.route === "ai" || isLocalAnswer(tr.route)) {
      badgeEl.textContent = tr.route === "ai" ? "AI 工程师问答" : layerLabel(tr.route);
      badgeEl.className = "ira-badge l1";
    } else {
      badgeEl.textContent = pre.label || "安全边界拦截";
      badgeEl.className = "ira-badge l3";
    }
    setText("[data-dbg-totaltime]", "预检耗时 " + (tr.intent_ms ?? "—") + " ms", panel);

    var teleHost = $("[data-dbg-tele]", panel);
    var S = tr.snapshot || {};
    var picks = [
      ["连接", S.connected ? "已连接（" + S.source + "）" : "未连接"],
      ["油量", S.fuel_level == null ? "—" : fmt(S.fuel_level, " L", 1) +
        (S.laps_of_fuel == null ? "" : " · 预计可跑 " + fmt(S.laps_of_fuel, " 圈", 1))],
      ["每圈油耗", fmt(S.fuel_per_lap, " L", 2)],
      ["名次", S.position == null ? "—" : "P" + S.position],
      ["圈数", "第 " + (S.lap ?? "—") + " 圈 · 剩 " + (S.laps_remain ?? "—") + " 圈"],
      ["上圈 / 最佳", fmt(S.lap_last, " s", 3) + " / " + fmt(S.lap_best, " s", 3)],
      [S.gap_estimated ? "前车差距（估算）" : "前车差距", fmt(S.gap_ahead_s, " s", 2)],
      [S.gap_estimated ? "后车差距（估算）" : "后车差距", fmt(S.gap_behind_s, " s", 2)],
      ["赛道", trackWetness(S) + " · " + flagCn(S.flags)],
      ["事故点", S.incident_count ?? "—"]
    ];
    teleHost.innerHTML = '<div class="ira-kvgrid">' + picks.map(function (p) {
      return '<div class="ira-kv"><span>' + esc(p[0]) + '</span><span class="ira-num">' + esc(p[1]) + "</span></div>";
    }).join("") + "</div>";

    var ansBox = $("[data-dbg-answer]", panel);
    if (tr.playback) {
      var pb = tr.playback;
      var answerText = pb.ai_text || pb.text || pb.reason || "无返回文本";
      ansBox.hidden = false;
      ansBox.textContent = answerText;
      var status = pb.local_status || pb.fuel_status;
      if (status === "clarify" || status === "unavailable") {
        setText("[data-dbg-note]", status === "clarify" ? "请补充问题再试。" : "没有足够数据给出结论。", panel);
      } else if (pb.ok === false) {
        setText("[data-dbg-note]", "未完成：" + (pb.reason || "后端未说明原因"), panel);
      } else {
        var extra = pb.ai_latency_ms != null ? "（耗时 " + pb.ai_latency_ms + " ms）" : "";
        setText("[data-dbg-note]", (pb.ai_fallback ? "模型不可用，已回退本地回答" : "已执行并完成回应") + extra, panel);
      }
    } else {
      ansBox.hidden = true;
      setText("[data-dbg-note]", tr.note || "预检本身不会调用大模型、改车或播报。", panel);
    }

    var audition = $("[data-audition]", panel);
    var previewText = tr.text;
    var previewAt = previewGeneration;
    var pit = tr.route === "car_control";
    var blocked = pit && (tr.can_execute !== true || pre.state !== "hit");
    pendingPitPreview = pit && !blocked && !tr.playback;
    $("#debug-pit-settings").hidden = !blocked;
    if (blocked || (pit && tr.playback)) {
      audition.disabled = true;
      audition.onclick = null;
      audition.textContent = blocked ? "当前无法执行" : "再次执行前请重新预检";
      if (!tr.playback) setText("[data-dbg-note]", pre.detail || tr.note || "请检查进站设置。", panel);
      return;
    }
    audition.disabled = false;
    var actionLabel = tr.route === "ai_unconfigured"
      ? (ttsC.state === "hit" ? "试听本地拒答" : "查看本地拒答")
      : isLocalAnswer(tr.route)
      ? (ttsC.state === "hit" && window.__state?.config?.playback?.enabled ? "本地回答并播报" : "获取本地回答")
      : tr.route === "ai" ? (window.__state?.config?.playback?.enabled ? "发送给模型并播报" : "发送给模型")
      : "发送并播报";
    audition.textContent = pit ? "执行并播报（更改进站设置）" : actionLabel;
    audition.onclick = async function () {
      var input = $("#ira-q");
      var request = previewRequest;
      if (executionInFlight || serviceLost) return;
      if (previewAt !== previewGeneration || !input || input.value.trim() !== previewText) {
        audition.disabled = true;
        setText("[data-dbg-note]", "问句已修改，请重新进行本地预检。", panel);
        return;
      }
      executionInFlight = true;
      audition.disabled = true;
      audition.textContent = "处理中…";
      try {
        var result = await api("/api/ask", { text: previewText, play: true });
        if (previewAt === previewGeneration && request === previewRequest) renderTrace(result);
      } catch (e) {
        reportError(e);
        if (pit) invalidatePreview("未收到进站确认，请在游戏中核实，重新预检后再操作。");
      } finally {
        executionInFlight = false;
        if (!pit && previewAt === previewGeneration && request === previewRequest) {
          audition.disabled = false;
          audition.textContent = actionLabel;
        }
      }
    };
  }

  var previewRequest = 0;
  var previewGeneration = 0;
  var executionInFlight = false;
  var pendingPitPreview = false;
  function invalidatePreview(reason) {
    pendingPitPreview = false;
    previewRequest++;
    previewGeneration++;
    var send = $("#ira-send"), audition = $("[data-audition]");
    send.disabled = serviceLost;
    send.textContent = "本地预检";
    $("[data-dbg-answer]").hidden = true;
    $(".ira-funnel").hidden = true;
    setText("[data-dbg-tele]", "预检后显示本次比赛数据。");
    setText("[data-dbg-intent]", "等待预检");
    setText("[data-dbg-totaltime]", "");
    audition.disabled = true;
    audition.onclick = null;
    audition.textContent = "发送并播报";
    $("#debug-pit-settings").hidden = true;
    setText("[data-dbg-note]", reason);
  }
  async function runQuery(text) {
    if (serviceLost) return;
    var clean = (text || "").trim();
    if (!clean) { $("#ira-q").focus(); return; }
    if (executionInFlight) {
      setText("[data-dbg-note]", "当前提问正在处理，完成后可再次预检。");
      return;
    }
    invalidatePreview("正在本机预检…");
    var request = ++previewRequest, button = $("#ira-send");
    pendingPitPreview = false;
    $("#ira-q").value = clean;
    $("[data-audition]").disabled = true;
    button.disabled = true;
    button.textContent = "预检中…";
    try {
      var tr = await api("/api/ask", { text: clean, play: false });
      if (request !== previewRequest || $("#ira-q").value.trim() !== clean) return;
      $(".ira-funnel").hidden = false;
      renderTrace(tr);
    } catch (e) {
      if (request !== previewRequest) return;
      invalidatePreview("预检失败，未执行任何操作。");
      reportError(e);
    } finally {
      if (request === previewRequest) { button.disabled = serviceLost; button.textContent = "本地预检"; }
    }
  }

  function bindDebug() {
    var form = $("#ira-qform");
    var send = $("#ira-send");
    var input = $("#ira-q");
    input.addEventListener("input", function () {
      invalidatePreview("文字已更改，请重新预检后再执行。");
    });
    if (form) form.addEventListener("submit", function (e) { e.preventDefault(); runQuery(input.value); });
    input.addEventListener("keydown", function (e) {
      if (!e.shiftKey && !e.isComposing && e.key === "Enter") {
        e.preventDefault();
        runQuery(input.value);
      }
    });
    if (send) send.addEventListener("click", function () { runQuery(input.value); });
    $$("[data-q]").forEach(function (b) {
      b.addEventListener("click", function () { runQuery(b.getAttribute("data-q")); });
    });
  }

  /* ---------- 诊断统计 ---------- */
  function statCard(label, value, meta) {
    return '<div class="ira-stat"><span class="ira-label">' + esc(label) + '</span>' +
      '<div class="ira-num">' + esc(String(value)) + '</div>' +
      '<span class="ira-meta">' + esc(meta) + "</span></div>";
  }

  function renderStatsError(e) {
    var panel = $('[data-view-panel="stats"]');
    if (!panel) return;
    var grid = $(".ira-statgrid", panel);
    if (grid) {
      grid.innerHTML = statCard("统计读取失败", "—", (e && e.message) || String(e));
    }
    var bars = $(".ira-bars", panel);
    if (bars) bars.innerHTML = '<p class="ira-empty">读取失败，请点击「刷新统计」重试。</p>';
  }

  async function loadStats() {
    var panel = $('[data-view-panel="stats"]');
    if (!panel) return;
    var s;
    try { s = await api("/api/stats"); }
    catch (e) { renderStatsError(e); return; }

    var buckets = s.buckets || [0, 0, 0, 0];
    var maxB = Math.max(1, Math.max.apply(null, buckets));
    var totalLayers = Object.keys(s.layers || {}).reduce(function (a, k) { return a + s.layers[k]; }, 0) || 1;
    var cls = {
      local_fuel: "var(--status-ok)",
      local_lap: "color-mix(in srgb, var(--status-ok) 65%, var(--ground))",
      local_neighbor: "color-mix(in srgb, var(--status-ok) 35%, var(--ground))",
      local_info: "color-mix(in srgb, var(--status-ok) 55%, var(--ink))",
      ai_model: "var(--stack-ai)",
      ai_learn: "var(--stack-radio)",
      car_control: "var(--stack-pit)",
      safety: "var(--stack-stop)",
      segment_full_split: "var(--muted)",
      ai_unconfigured: "var(--stack-stop)",
      refuse: "var(--faint)",
      "?": "var(--control)"
    };

    var grid = $(".ira-statgrid", panel);
    if (grid) {
      var avg = s.avg_latency_ms != null ? s.avg_latency_ms : s.avg_first_audio_ms;
      var okCount = Math.max(0, (s.total || 0) - (s.miss || 0));
      var okRate = s.total ? Math.round((okCount / s.total) * 100) + "%" : "—";
      grid.innerHTML =
        statCard("提问总数", s.total || 0, "最近 1000 条记录") +
        statCard("平均响应", avg == null ? "—" : (avg < 1000 ? avg + " ms" : (avg / 1000).toFixed(2) + " s"),
                 avg == null ? "暂无耗时数据" : "仅统计有耗时记录的成功回应") +
        statCard("完成率", okRate, "有效回答与进站执行占比") +
        statCard("未成功", s.miss || 0, "拦截、未配置或超时");
    }

    var bars = $(".ira-bars", panel);
    $(".analytics-grid", panel).hidden = !s.total;
    if (bars && s.total) {
      var names = ["≤ 1.0 s", "1.0–2.0 s", "2.0–3.0 s", "> 3.0 s"];
      var step = Math.max(1, Math.ceil(maxB / 4));
      Charts.bars(bars, { labels: names, values: buckets, yTicks: [0, step, step * 2, step * 3, step * 4], height: 190, format: Charts.fmt.int });
    }

    var share = $(".ira-share", panel);
    if (share) {
      share.innerHTML = Object.keys(s.layers || {}).map(function (k) {
        return '<span style="width:' + (s.layers[k] / totalLayers * 100) + "%;background:" + (cls[k] || "var(--accent)") + '"></span>';
      }).join("") || '<span class="ira-meta">暂无记录</span>';
    }

    var legend = $(".ira-legend", panel);
    if (legend) {
      legend.innerHTML = Object.keys(s.layers || {}).map(function (k) {
        return "<span><span class='ira-swatch' style='background:" + (cls[k] || "var(--accent)") + "'></span>" +
          esc(layerLabel(k)) + " " + Math.round(s.layers[k] / totalLayers * 100) + "%</span>";
      }).join("") || "<span>还没有数据</span>";
    }

    var missCard = $("[data-misscard]", panel);
    if (missCard) {
      if (!s.total) {
        missCard.innerHTML = '<h2>还没有实际问答</h2><p class="ira-meta">完成一次问答后，这里会显示耗时和处理方式。仅做预检不会计入统计。</p><button class="text-button" type="button">去文字试问 ↗</button>';
        $("button", missCard).onclick = function () { showView("debug", true); };
      } else if (s.top_miss && s.top_miss.length) {
        missCard.innerHTML = '<span class="ira-label">未能回答或被拦截的高频提问</span>' +
          s.top_miss.map(function (m) {
            return '<div class="ira-missrow"><span>「' + esc(m[0]) + '」</span>' +
              '<span class="ira-meta ira-num" style="margin-left:auto">' + m[1] + " 次</span></div>";
          }).join("");
      } else {
        missCard.innerHTML = '<span class="ira-label">未能回答或被拦截的高频提问</span>' +
          '<div class="ira-missrow"><span class="ira-meta">暂无未成功记录</span></div>';
      }
    }
  }

  /* ---------- 设置页调度 ---------- */
  var settingsGeneration = 0;
  var openOverlayOnLoad = false;
  var pendingDrafts = {};
  var draftRevision = 0;
  var settingsWrites = Promise.resolve();
  var hintTimers = new WeakMap();

  function draftKey(id) {
    return id === "ira-tts-speaker" || id === "ira-tts-key" ? id + "/" + selectedTtsAdapter : id;
  }

  function clearSecret(id) {
    var el = document.getElementById(id);
    if (el) {
      el.value = "";
      el.placeholder = "服务已更改，请重新输入密钥";
    }
    delete pendingDrafts[draftKey(id)];
  }

  function hasPendingChanges(panel) {
    if (panel.dataset.viewPanel === "tts" && selectedTtsAdapter !== (window.__state?.config?.ai?.tts?.adapter || "local")) return true;
    return $$("input[id],select[id],textarea[id]", panel).some(function (el) {
      return Object.hasOwn(pendingDrafts, draftKey(el.id));
    });
  }

  function restoreDrafts(panel) {
    $$("input[id],select[id],textarea[id]", panel).forEach(function (el) {
      var key = draftKey(el.id);
      if (Object.hasOwn(pendingDrafts, key)) el.value = pendingDrafts[key];
    });
    var hint = $("[data-savehint]", panel);
    if (hasPendingChanges(panel)) hint.textContent = "有未保存的更改";
    else if (hint.textContent === "有未保存的更改") hint.textContent = "";
    if (panel.dataset.viewPanel === "ai") {
      refreshOverlayPreview(panel);
      applyAiModelOptions(panel, $("#ira-ai-model", panel).value);
      refreshAiTest(panel);
    }
    if (panel.dataset.viewPanel === "tts") refreshTtsTest(panel);
  }

  async function loadSettings() {
    var generation = ++settingsGeneration;
    var activeTab = $("[data-nav][aria-current=page]");
    var id = activeTab ? activeTab.dataset.nav : "dash";
    if (serviceLost) { syncServiceControls(); return; }
    var dev = window.__devices || {};
    if (id === "asr" || id === "tts") {
      try { dev = await api("/api/devices"); }
      catch (e) { dev = { inputs: [], outputs: [], audio_error: e.message }; }
    }
    await settingsWrites;
    var st = window.__state || await api("/api/state");
    if (generation !== settingsGeneration || serviceLost) return;
    if (!window.__state) renderState(st);
    window.__devices = dev;
    activeTab = $("[data-nav][aria-current=page]");
    if (!activeTab || activeTab.dataset.nav !== id) return;

    var priorPanel = $('[data-view-panel="' + id + '"]');
    var openSections = $$("details", priorPanel).map(function (d) { return d.open; });
    var renders = { asr: renderAsrPanel, tts: renderTtsPanel, ai: renderAiPanel, pit: renderCarPanel };
    if (renders[id]) renders[id](st, dev);

    var current = $('[data-view-panel="' + id + '"]');
    $$("details", current).forEach(function (d, i) { if (i < openSections.length) d.open = openSections[i]; });
    restoreDrafts(current);
    if (id === "ai" && openOverlayOnLoad) {
      $("#ira-overlay-settings", current).open = true;
      $("#ira-overlay-settings summary", current).focus();
      openOverlayOnLoad = false;
    }
    paintIcons(current);
  }

  async function save(patch, hintEl, note) {
    var revision = draftRevision;
    var ids = patch.car_control ? ["ira-cc-on", "ira-cc-verify"]
      : patch.ai && patch.ai.tts && Object.keys(patch.ai.tts).length === 1 && "radio_fx" in patch.ai.tts ? ["ira-tts-radiofx"]
      : patch.ai && patch.ai.tts ? ["ira-tts-local-voice", "ira-tts-threads", "ira-tts-speed", "ira-tts-modeldir", "ira-tts-steps", "ira-tts-promptwav", "ira-tts-prompttext", "ira-tts-speaker", "ira-tts-url", "ira-tts-key"]
      : patch.ai?.api_key === "" ? ["ira-ai-key"]
      : patch.ai ? ["ira-ai-on", "ira-ai-first", "ira-ai-preset", "ira-ai-url", "ira-ai-model", "ira-ai-key", "ira-ai-thinking"]
      : patch.overlay ? Object.keys(patch.overlay).map(function (key) { return "ira-ov-" + (key === "enabled" ? "on" : key); })
      : [];
    var submitted = {};
    ids.forEach(function (id) { var el = document.getElementById(id); if (el) submitted[draftKey(id)] = el.value; });
    // Rapid edits must reach the service in the same order as the controls changed.
    var write = settingsWrites.then(async function () {
      var result = await api("/api/config", { patch: patch });
      if (result.ok === false) throw new Error("设置未保存");
      if (patch.ai || patch.car_control) invalidatePreview("设置已更新，请重新预检后再执行。");
      var state = await api("/api/state");
      pollGeneration++;
      renderState(state);
      return result;
    });
    settingsWrites = write.catch(function () {});
    var r = await write;
    if (r.error) reportError({ message: "设置已保存，监听未恢复：" + r.error });
    Object.keys(submitted).forEach(function (key) {
      if (draftRevision !== revision && pendingDrafts[key] !== undefined && pendingDrafts[key] !== submitted[key]) return;
      delete pendingDrafts[key];
    });
    if (hintEl) {
      clearTimeout(hintTimers.get(hintEl));
      var panel = hintEl.closest("[data-view-panel]");
      hintEl.textContent = hasPendingChanges(panel) ? "有未保存的更改" : r.error ? "已保存，监听未恢复" : "已保存" + (r.restart_hint && r.restart_hint.length
        ? "（" + r.restart_hint.join("、") + " 重启后生效）" : "（已生效）");
      hintTimers.set(hintEl, setTimeout(function () {
        if (!hasPendingChanges(panel)) hintEl.textContent = note || "";
      }, 2600));
    }
  }

  var fieldSequence = 0;
  function field(label, inner, hint) {
    var match = inner.match(/\bid=["']([^"']+)/), id = match && match[1];
    if (!id && /<(input|select)/.test(inner)) {
      id = "ira-field-" + (++fieldSequence);
      inner = inner.replace(/<(input|select)/, '<$1 id="' + id + '"');
    }
    var hintId = id ? id + "-hint" : "";
    if (hint && id) inner = inner.replace(/<(input|select)/, '<$1 aria-describedby="' + hintId + '"');
    return '<div class="ira-field"><label' + (id ? ' for="' + id + '"' : "") + ">" + label + "</label>" +
      inner + (hint ? '<span class="ira-hint"' + (hintId ? ' id="' + hintId + '"' : "") + ">" + hint + "</span>" : "") + "</div>";
  }

  function deviceOptions(list, current, autoLabel) {
    var out = '<option value="">' + autoLabel + "</option>";
    var named = typeof current === "string" && current !== "";
    var matched = false;
    (list || []).forEach(function (d) {
      var on = String(current) === String(d.index) || (named && d.name === current);
      if (on) matched = true;
      out += '<option value="' + d.index + '"' + (on ? " selected" : "") + ">" + d.index + " · " + esc(d.name) + "</option>";
    });
    if ((named || typeof current === "number") && !matched) {
      out += '<option value="' + esc(current) + '" selected disabled>设备不可用 · ' + esc(current) + "（请选择其他设备）</option>";
    }
    return out;
  }

  function deviceValue(raw) {
    var text = String(raw == null ? "" : raw).trim();
    if (!text) return null;
    if (/^\d+$/.test(text)) return parseInt(text, 10);
    return text;
  }

  function deviceHint(dev, list, fallback) {
    if (dev.audio_error) return esc("音频设备读取失败：" + dev.audio_error);
    if (!list || !list.length) return "未找到可用设备，请检查连接与系统权限。";
    return fallback;
  }

  function fieldError(el, text) {
    var field = el.closest(".ira-field");
    if (!field) return;
    var output = $("[data-field-error]", field);
    if (!output && text) {
      output = document.createElement("span");
      output.className = "ira-hint";
      output.dataset.fieldError = "";
      output.setAttribute("role", "alert");
      field.appendChild(output);
    }
    if (output) { output.hidden = !text; output.textContent = text; }
  }

  function bindAutoSave(el, hint, makePatch, current) {
    var revision = 0;
    el.onchange = async function () {
      fieldError(el, "");
      var patch = makePatch(el.value);
      if (!patch) return;
      var change = ++revision;
      try { await save(patch, hint); }
      catch (e) {
        if (change !== revision) return;
        var live = document.getElementById(el.id) || el;
        if (current) live.value = current(window.__state.config) ?? "";
        fieldError(live, e.message);
        reportError(e);
        return;
      }
      if (change === revision && current && el !== document.activeElement) {
        el.value = current(window.__state.config) ?? "";
      }
    };
  }

  function intFieldValue(el, spec) {
    var label = spec.label || "数值";
    var current = spec.current;
    var raw = String(el && el.value != null ? el.value : "").trim();
    var parsed = /^-?\d+$/.test(raw) ? Number(raw) : NaN;
    if (!Number.isInteger(parsed) || parsed < spec.min || parsed > spec.max) {
      if (el) el.value = String(current);
      var reason = label + "必须是 " + spec.min + "–" + spec.max + " 的整数，已恢复为 " + current;
      if (el) fieldError(el, reason);
      reportError({ message: reason });
      return null;
    }
    return parsed;
  }

  /* ---------- 语音输入 (ASR) ---------- */
  function wheelDeviceText(dev) {
    return (dev.wheels || []).filter(function (d) { return d.buttons > 0; })
      .map(function (d) { return esc(d.name) + " · " + d.buttons + " 个按钮"; }).join("<br>") ||
      esc(dev.wheel_error || "未发现带按钮的方向盘控制器");
  }

  function renderAsrPanel(st, dev) {
    var panel = $('[data-view-panel="asr"]');
    var a = st.config.asr, p = st.config.ptt;
    var hint = $("[data-savehint]", panel);
    var card = $(".ira-card", panel);
    var models = [
      ["sense-voice", "SenseVoice（内置推荐）"],
      ["zipformer-ctc", "Zipformer-CTC（需自行放置模型）"],
      ["streaming-zip", "流式 Zipformer（需自行放置模型）"]
    ];
    card.innerHTML = '<div class="asr-columns"><section class="ira-card ira-form"><h2>识别与输入设备</h2>' +
      field("麦克风", '<select class="ira-select" id="ira-micdev2">' + deviceOptions(dev.inputs, p.input_device, "系统默认") + "</select>", deviceHint(dev, dev.inputs, "设备拔出后可改选「系统默认」。")) +
      '<div class="ira-row"><button class="ira-btn" type="button" id="ira-level-test">测电平 2 秒</button>' +
      '<button class="ira-btn" type="button" id="ira-simulate">试录转写 2 秒</button></div>' +
      '<p class="ira-hint">测试音频只在本地处理，不发送给 AI，不执行进站操作。</p>' +
      '<div class="ira-row"><meter id="ira-level" min="0" max="100" value="0" aria-label="试录峰值电平"></meter>' +
      '<span class="ira-hint" role="status" id="ira-trial-output">点击测试后，请对着麦克风说话。</span>' +
      '<button class="text-button" type="button" id="ira-trial-preview" hidden>用这段文字预检 ↗</button></div>' +
      '<h2 class="asr-tuning">识别参数</h2>' +
      field("本地 ASR 模型", '<select class="ira-select" id="ira-asrmodel2">' +
        models.map(function (m) {
          return '<option value="' + m[0] + '"' + (a.model === m[0] ? " selected" : "") + ">" + m[1] + "</option>";
        }).join("") + "</select>", "全程本地离线识别，不上传录音到任何云端") +
      field("识别线程数", '<input class="ira-input ira-num" id="ira-asrthreads2" value="' + (a.num_threads || 4) + '" inputmode="numeric">', "留 CPU 给游戏，4 线程即可") +
      field("误触阈值（ms）", '<input class="ira-input ira-num" id="ira-hold" value="' + (p.min_hold_ms || 250) + '" inputmode="numeric">', "按住短于这个毫秒数视为误触丢弃") +
      '</section><section class="ira-card ira-form"><h2>按住说话（PTT）</h2>' +
      '<p class="ira-hint">按下后稍等再开口，整句说完再松开。听错时先试录，检查开头和结尾是否完整。</p>' +
      field("PTT 说话键", '<div class="ira-inline"><input class="ira-input ira-num" id="ira-vk" value="' + esc(bindingName(st.ptt.binding_label)) + '" readonly><button class="ira-btn" type="button" id="ira-capture">采集键盘键</button></div>', "支持键盘、鼠标侧键和方向盘按钮。") +
      field("方向盘按钮", '<div class="ira-row"><button class="ira-btn" type="button" id="ira-wheel-capture">采集方向盘按钮</button></div>', '<span id="ira-wheel-devices">' + wheelDeviceText(dev) + "</span>") +
      field("下次启动时", '<select class="ira-select" id="ira-startup-listen"><option value="auto">自动开启监听</option>' +
        '<option value="manual"' + (st.config.ui?.auto_listen === false ? " selected" : "") + '>手动开启监听</option></select>',
        "选择手动后，下次启动不会试录或开启监听。当前监听状态保持不变。") +
      '<div class="ira-metarow"><button class="ira-btn ira-btn-primary" type="button" id="ira-listen-toggle">' +
      (st.ptt.running ? "停止监听" : "启动监听") + "</button>" +
      '</div><p class="ira-hint">开启监听时会在本地试录约 0.3 秒检查设备。</p></section></div>';

    bindAutoSave($("#ira-startup-listen", panel), hint,
      value => ({ ui: { auto_listen: value === "auto" } }),
      cfg => cfg.ui?.auto_listen === false ? "manual" : "auto");
    bindAutoSave($("#ira-asrmodel2", panel), hint,
      value => ({ asr: { model: value } }), cfg => cfg.asr.model);
    bindAutoSave($("#ira-asrthreads2", panel), hint, function () {
      var v = intFieldValue($("#ira-asrthreads2", panel), { label: "识别线程数", min: 1, max: 16, current: window.__state.config.asr.num_threads || 4 });
      return v === null ? null : { asr: { num_threads: v } };
    }, cfg => cfg.asr.num_threads);
    bindAutoSave($("#ira-micdev2", panel), hint,
      value => ({ ptt: { input_device: deviceValue(value) } }), cfg => cfg.ptt.input_device);
    bindAutoSave($("#ira-hold", panel), hint, function () {
      var v = intFieldValue($("#ira-hold", panel), { label: "误触阈值", min: 50, max: 8000, current: window.__state.config.ptt.min_hold_ms || 250 });
      return v === null ? null : { ptt: { min_hold_ms: v } };
    }, cfg => cfg.ptt.min_hold_ms);
    $("#ira-capture", panel).onclick = async function () {
      var btn = this;
      btn.disabled = true; btn.textContent = "按键中…（6 秒内按一下）";
      try {
        var got = await api("/api/ptt/capture", { timeout_s: 6, kind: "keyboard" });
        if (got && got.vk) {
          await save({ ptt: { vk: got.vk, binding: null } }, hint);
          $("#ira-vk", panel).value = bindingName(window.__state.ptt.binding_label);
        }
      } finally { btn.disabled = false; btn.textContent = "采集键盘键"; }
    };
    $("#ira-wheel-capture", panel).onclick = async function () {
      var btn = this;
      btn.disabled = true; btn.textContent = "8 秒内按一下方向盘按钮";
      try {
        var got = await api("/api/ptt/capture", { kind: "wheel", timeout_s: 8 });
        await save({ ptt: { binding: got.binding } }, hint);
        $("#ira-vk", panel).value = bindingName(window.__state.ptt.binding_label);
      } finally { btn.disabled = false; btn.textContent = "采集方向盘按钮"; }
    };
    $("#ira-listen-toggle", panel).onclick = async function () {
      var btn = this, on = window.__state.ptt.running;
      btn.disabled = true;
      try {
        var r = await api("/api/listen", { running: !on });
        applyListenRunning(typeof r.running === "boolean" ? r.running : !on);
      } catch (e) { reportError({ message: e.message || "切换监听失败" }); }
      finally { btn.disabled = false; }
      loadSettings();
    };
    var trial = $("#ira-simulate", panel), levelTest = $("#ira-level-test", panel);
    var preview = $("#ira-trial-preview", panel);
    trial.onclick = levelTest.onclick = async function () {
      var levelOnly = this === levelTest, meter = $("#ira-level", panel), output = $("#ira-trial-output", panel);
      trial.disabled = levelTest.disabled = true;
      preview.hidden = true;
      preview.onclick = null;
      meter.value = 0;
      output.textContent = "正在试录，请对着麦克风说话…";
      try {
        await settingsWrites;
        var r = await api("/api/ptt/simulate", { seconds: 2, level_only: levelOnly });
        applyListenRunning(r.running);
        meter.value = r.level || 0;
        output.textContent = "峰值 " + meter.value + "%" +
          (levelOnly ? (meter.value ? "" : " · 未检测到声音") : " · " + (r.text || "未识别到语音"));
        if (!levelOnly && r.text?.trim()) {
          preview.hidden = false;
          preview.onclick = function () {
            showView("debug", true);
            runQuery(r.text);
          };
        }
      } catch (e) { output.textContent = "试录失败：" + e.message; }
      finally { trial.disabled = levelTest.disabled = false; if (serviceLost) syncServiceControls(); }
    };
  }

  /* ---------- 语音播报（统一 TTS 引擎 + 音量 + 输出设备） ---------- */
  var selectedTtsAdapter = null;

  function refreshTtsTest(panel) {
    var button = $("#ira-tts-test", panel);
    var state = window.__state;
    if (!button || !state) return;
    var cloud = ["openai", "doubao"].includes(selectedTtsAdapter);
    var reason = selectedTtsAdapter === "off" ? "请选择语音引擎后试听。"
      : cloud && hasPendingChanges(panel) ? "请先保存云端播报设置，再试听当前服务。"
      : cloud && !state.tts?.ready ? state.tts?.error || "云端播报尚未配置完整。"
      : state.config.playback?.enabled === false ? "播放已关闭，请先开启音频播放。" : "";
    button.disabled = serviceLost || !!reason || !!button.dataset.playing;
    if (reason || !button.dataset.playing) setText("#ira-tts-out", reason, panel);
  }

  function renderTtsPanel(st, dev) {
    var panel = $('[data-view-panel="tts"]');
    var stack = $(".tts-stack", panel);
    var hint = $("[data-savehint]", panel);
    var ttsCfg = ((st.config && st.config.ai && st.config.ai.tts) || {});
    var ttsSt = st.tts || {};
    var pb = (st.config && st.config.playback) || {};
    var adapter = selectedTtsAdapter || ttsCfg.adapter || "local";
    var savedLocalVoice = ttsCfg.local_voice || "naidou";
    var activeAdapter = ttsCfg.adapter || "local";
    var adapterReady = adapter === activeAdapter && !!ttsSt.ready;
    selectedTtsAdapter = adapter;

    var changedAdapter = adapter !== activeAdapter;
    var statusTone = changedAdapter ? "warn" : adapter === "off" ? "neutral" : (adapterReady ? "ok" : "warn");
    var statusBanner = changedAdapter
      ? "当前比赛播报仍使用 " + esc(TTS_LABELS[activeAdapter] || activeAdapter) + "。保存后切换为" + esc(TTS_LABELS[adapter]) + "。"
      : adapter === "off"
        ? "当前为仅文字模式，回答显示在主界面与游戏内 Overlay，不播放语音。"
        : adapter === "local"
        ? (adapterReady
            ? "本地离线 ZipVoice 已就绪 · " + esc(localVoiceName(savedLocalVoice))
            : "本地离线模型尚未就绪：" + esc(ttsSt.error || "请将模型放入 models/tts/"))
        : (adapterReady
            ? esc(TTS_LABELS[adapter] || adapter) + "已就绪，可直接点击下方试听。"
            : esc(ttsSt.error || "配置未完整，请补充密钥与音色后保存。"));

    var adapters = [
      { key: "local", title: "本地离线 ZipVoice", tag: "推荐", desc: "纯 CPU 离线合成，免 API Key，零云端延迟波动" },
      { key: "doubao", title: "豆包语音", tag: "", desc: "火山引擎 Seed-TTS，需填写音色 ID 与密钥" },
      { key: "openai", title: "OpenAI 兼容", tag: "", desc: "支持任意 /audio/speech 协议的云端或自建服务" },
      { key: "off", title: "关闭播报", tag: "", desc: "仅在主界面与游戏内 Overlay 显示文字" }
    ];

    var engineFields = "";
    var voicePicker = "";
    var curSteps = Number(ttsCfg.num_steps || 4);
    var stepOptions = Array.from({ length: 16 }, function (_, i) {
      var n = i + 1;
      return '<option value="' + n + '"' + (n === curSteps ? " selected" : "") + '>' +
        n + (n === 4 ? ' 步 · 推荐' : ' 步') + '</option>';
    }).join("");
    if (adapter === "local") {
      voicePicker = '<section class="tts-local-voice" aria-labelledby="tts-local-voice-title">' +
        '<h3 id="tts-local-voice-title">本地语音模型</h3>' +
        field("选择播报模型", '<select class="ira-select" id="ira-tts-local-voice">' +
          Object.entries(LOCAL_VOICES).map(function ([id, voice]) {
            return '<option value="' + id + '"' + (savedLocalVoice === id ? " selected" : "") + '>' +
              voice + '</option>';
          }).join("") +
          '</select>', "选择后可直接试听，保存语音合成设置后应用到比赛播报。") +
        '</section>';
      engineFields = '<div class="ai-form-grid">' +
        field("CPU 线程数", '<input class="ira-input ira-num" id="ira-tts-threads" inputmode="numeric" value="' + esc(String(ttsCfg.num_threads || 4)) + '">', "推荐 4 线程，兼顾合成速度与游戏帧率（1–16）") +
        field("播报语速", '<input class="ira-input ira-num" id="ira-tts-speed" inputmode="decimal" value="' + esc(String(ttsCfg.speed == null ? 1.0 : ttsCfg.speed)) + '">', "默认 1.0 自然语速（范围 0.5–2.0）") +
        field("推理步数", '<select class="ira-select" id="ira-tts-steps">' +
          stepOptions +
        '</select>', "步数越低合成越快；配合下方车队无线电音效可兼顾极速与真实感") +
        field("自定义模型目录（可选）", '<input class="ira-input" id="ira-tts-modeldir" value="' + esc(ttsCfg.model_dir || "") + '" placeholder="留空自动使用 models/tts">', "目录内需含 encoder.int8.onnx、decoder.int8.onnx、vocos_24khz.onnx 与 prompt.wav") +
        field("参考音频路径", '<input class="ira-input" id="ira-tts-promptwav" value="' + esc(ttsCfg.prompt_wav || "") + '">', "仅用于 " + LOCAL_VOICES.naidou + "。相对路径以模型目录为准，留空使用 prompt.wav。") +
        field("参考音频逐字稿", '<input class="ira-input" id="ira-tts-prompttext" value="' + esc(ttsCfg.prompt_text || "") + '">', "仅用于 " + LOCAL_VOICES.naidou + "。留空读取模型目录下的 prompt.txt。") +
        "</div>";
    } else if (adapter === "doubao") {
      engineFields = '<div class="ai-form-grid">' +
        field("音色 ID（speaker）", '<input class="ira-input" id="ira-tts-speaker" value="' + esc(ttsCfg.speaker || "") + '" placeholder="例如 multi_female_xiaohe_taiwan_v3_uranus_bigtts">', "填写火山引擎豆包语音合成音色 ID") +
        field("语音 API Key", '<input class="ira-input" id="ira-tts-key" type="password" autocomplete="off" placeholder="' + (!changedAdapter && ttsCfg.api_key_set ? "已配置，留空不修改" : "粘贴豆包语音 API Key") + '">', "仅在当前运行期间有效，退出后需重新输入") +
        "</div>";
    } else if (adapter === "openai") {
      engineFields = '<div class="ai-form-grid">' +
        field("服务地址", '<input class="ira-input" id="ira-tts-url" value="' + esc(ttsCfg.base_url || "") + '" placeholder="https://api.openai.com/v1">', "按 POST {base_url}/audio/speech 协议调用") +
        field("音色名称（voice）", '<input class="ira-input" id="ira-tts-speaker" value="' + esc(ttsCfg.voice || ttsCfg.speaker || "") + '" placeholder="例如 alloy / nova">', "填写接口支持的音色名") +
        field("语音 API Key", '<input class="ira-input" id="ira-tts-key" type="password" autocomplete="off" placeholder="' + (!changedAdapter && ttsCfg.api_key_set && !pendingDrafts["ira-tts-url"] ? "已配置，留空不修改" : "粘贴服务 API Key") + '">', "与大模型密钥独立，修改服务地址会清空密钥草稿") +
        "</div>";
    } else {
      engineFields = '<p class="ira-hint">关闭语音播报后，回答与进站反馈仍会实时显示在控制台和游戏内 Overlay 中。</p>';
    }

    var volPct = Math.round((pb.volume == null ? 1 : pb.volume) * 100);
    var radioFxOn = !!ttsCfg.radio_fx;

    stack.innerHTML =
      '<section class="ira-card tts-engines">' +
      '  <div class="section-header"><h2>语音合成引擎</h2><span class="ira-badge" data-tone="' + (adapterReady ? "good" : statusTone) + '">' + (changedAdapter ? "待保存" : adapter === "off" ? "仅文字" : adapterReady ? "通道就绪" : "待配置") + '</span></div>' +
      '  <div class="ira-notice" data-tone="' + statusTone + '">' + statusBanner + '</div>' +
      '  <div class="tts-adapter-grid" role="radiogroup" aria-label="语音合成引擎">' +
      adapters.map(function (item) {
        var on = adapter === item.key;
        return '<button type="button" class="tts-adapter-card' + (on ? " is-selected" : "") + '" role="radio" aria-checked="' + on + '" tabindex="' + (on ? 0 : -1) + '" data-tts-choice="' + item.key + '">' +
          '<strong>' + esc(item.title) + (item.tag ? '<span class="tts-tag">' + esc(item.tag) + '</span>' : "") + '</strong>' +
          '<span>' + esc(item.desc) + '</span></button>';
      }).join("") +
      '  </div>' + voicePicker + '</section>' +
      '<section class="ira-card tts-parameters"><h2>合成参数</h2>' +
      engineFields +
      '  <div class="ira-row settings-actions">' +
      '    <button class="ira-btn ira-btn-primary" type="button" id="ira-tts-save">保存语音合成设置</button>' +
      '    <span class="ira-savehint" id="ira-tts-saveout" role="status"></span>' +
      '  </div></section>' +
      '<section class="ira-card tts-output">' +
      '  <div class="section-header"><h2>输出设备与音量</h2><span class="ira-meta">更改后自动保存</span></div>' +
      '  <div class="ira-form">' +
      field("主音量", '<div class="range-wrap"><input class="ira-range" type="range" id="ira-vol" min="0" max="100" value="' + volPct + '"><span class="ira-rangeval ira-num"><span id="ira-volval">' + volPct + '</span> %</span></div>', "对齐游戏内发动机与环境音量用") +
      field("播报输出设备", '<select class="ira-select" id="ira-outdev2">' + deviceOptions(dev.outputs, pb.device, "系统默认") + "</select>", deviceHint(dev, dev.outputs, "选择比赛使用的耳机或声卡，设备拔出后可改选「系统默认」。")) +
      field("车队无线电音效（Team Radio）", '<select class="ira-select" id="ira-tts-radiofx">' +
        '<option value="off"' + (!radioFxOn ? " selected" : "") + '>关闭 · 高清原声干声</option>' +
        '<option value="on"' + (radioFxOn ? " selected" : "") + '>开启 · 模拟车队无线电频段与电台按键音</option>' +
      '</select>', "只改变声音风格，不影响主动提醒。") +
      field("主动赛事提醒", '<select class="ira-select" id="ira-radio-enabled">' +
        '<option value="on">开启</option><option value="off"' + (st.config.proactive_radio?.enabled === false ? " selected" : "") + '>关闭</option></select>',
        "使用本地语音时播报就位、邻车趋势、半程与完赛。关闭后仍可按键提问。") +
      '  </div>' +
      '  <hr class="ira-hr">' +
      '  <div class="ira-switchrow">' +
      '    <div><div style="font-size:13.5px;color:var(--ink)">播报时自动静麦（防音频回环）</div>' +
      '    <span class="ira-hint">开启监听时在本地试录约 0.3 秒检查设备。按住说话键或点击试录才采集语音，播报期间忽略按键。</span></div>' +
      '    <span class="ira-badge" data-tone="good">已保护</span>' +
      '  </div>' +
      '</section>' +
      '<section class="ira-card audition-box">' +
      '    <h2>快速试听</h2>' +
      '    <div class="audition-row">' +
      '      <label class="sr-only" for="ira-tts-sample">试听文本</label>' +
      '      <input class="ira-input" id="ira-tts-sample" value="注意，前方二号弯黄旗，左侧已清空。" maxlength="120" placeholder="输入一句赛道短语直接试听">' +
      '      <button class="ira-btn" type="button" id="ira-tts-test"' + (adapter === "off" ? " disabled" : "") + '>合成并试听</button>' +
      '    </div>' +
      '    <div class="audition-chips">' +
      '      <button class="ira-chipbtn" type="button" data-sample="注意，前方二号弯黄旗，左侧已清空。">黄旗警告</button>' +
      '      <button class="ira-chipbtn" type="button" data-sample="油量还够跑五圈，节奏很稳。">油量汇报</button>' +
      '      <button class="ira-chipbtn" type="button" data-sample="已取消换胎，准备进站。">进站确认</button>' +
      '    </div>' +
      '    <p class="ira-savehint" id="ira-tts-out" role="status" style="margin-top:10px"></p>' +
      '</section>';

    $(".tts-engines", stack).after($(".audition-box", stack));
    $$("[data-tts-choice]", panel).forEach(function (btn) {
      btn.onclick = function () {
        if (selectedTtsAdapter !== btn.dataset.ttsChoice) clearSecret("ira-tts-key");
        selectedTtsAdapter = btn.getAttribute("data-tts-choice");
        var sample = $("#ira-tts-sample", panel).value;
        renderTtsPanel(window.__state || st, dev);
        $("#ira-tts-sample", panel).value = sample;
        restoreDrafts(panel);
        $('[data-tts-choice="' + selectedTtsAdapter + '"]', panel).focus({ preventScroll: true });
      };
      btn.onkeydown = function (event) {
        if (!["ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"].includes(event.key)) return;
        event.preventDefault();
        var options = $$("[data-tts-choice]", panel);
        var index = options.indexOf(btn);
        var direction = event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 1;
        options[(index + direction + options.length) % options.length].click();
      };
    });

    $("#ira-tts-save", panel).onclick = async function () {
      var saveBtn = this;
      var t = { adapter: selectedTtsAdapter };
      if (selectedTtsAdapter === "local") {
        t.local_voice = $("#ira-tts-local-voice", panel).value;
        var threads = intFieldValue($("#ira-tts-threads", panel), { label: "CPU 线程数", min: 1, max: 16, current: ttsCfg.num_threads || 4 });
        if (threads === null) return;
        var spdRaw = parseFloat(($("#ira-tts-speed", panel) || {}).value);
        if (!Number.isFinite(spdRaw) || spdRaw < 0.5 || spdRaw > 2.0) {
          reportError({ message: "播报语速必须是 0.5–2.0 之间的数字" });
          return;
        }
        t.num_threads = threads;
        t.speed = Math.round(spdRaw * 100) / 100;
        var stepsVal = parseInt((($("#ira-tts-steps", panel) || {}).value || "4"), 10);
        if (Number.isFinite(stepsVal) && stepsVal >= 1 && stepsVal <= 16) t.num_steps = stepsVal;
        t.model_dir = $("#ira-tts-modeldir", panel).value.trim();
        t.prompt_wav = $("#ira-tts-promptwav", panel).value.trim();
        t.prompt_text = $("#ira-tts-prompttext", panel).value.trim();
      } else if (selectedTtsAdapter === "doubao") {
        var sp = ($("#ira-tts-speaker", panel) || {}).value.trim();
        t.speaker = sp;
        t.voice = sp;
        var dkey = ($("#ira-tts-key", panel) || {}).value.trim();
        if (dkey) t.api_key = dkey;
      } else if (selectedTtsAdapter === "openai") {
        var voice = ($("#ira-tts-speaker", panel) || {}).value.trim();
        t.base_url = ($("#ira-tts-url", panel) || {}).value.trim();
        t.voice = voice;
        t.speaker = voice;
        var okey = ($("#ira-tts-key", panel) || {}).value.trim();
        if (okey) t.api_key = okey;
      }
      saveBtn.disabled = true;
      try {
        await save({ ai: { tts: t } }, hint, "语音合成设置");
        if (selectedTtsAdapter === t.adapter) selectedTtsAdapter = null;
        await loadSettings();
      } catch (e) {
        reportError(e);
      } finally {
        saveBtn.disabled = false;
      }
    };

    $$("[data-sample]", panel).forEach(function (chip) {
      chip.onclick = function () {
        var inp = $("#ira-tts-sample", panel);
        if (inp) inp.value = chip.getAttribute("data-sample");
      };
    });

    $("#ira-tts-test", panel).onclick = async function () {
      var btn = this;
      var out = $("#ira-tts-out", panel);
      var text = (($("#ira-tts-sample", panel) || {}).value || "").trim();
      var localVoice = $("#ira-tts-local-voice", panel);
      var sample = text ? { text: text } : {};
      if (localVoice) sample.local_voice = localVoice.value;
      btn.disabled = true;
      btn.dataset.playing = "1";
      if (out) out.textContent = "正在合成并播报…";
      try {
        var r = await api("/api/ai/tts/test", sample);
        if (r.ok) {
          out.textContent = (sample.local_voice ? localVoiceName(sample.local_voice) + " · " : "") + "已播放 · " + (r.latency_ms != null ? r.latency_ms + " ms" : "") + (r.bytes ? " · " + Math.round(r.bytes / 1024) + " KB" : "");
        } else {
          out.textContent = "失败：" + (r.error || "未知错误");
        }
      } catch (e) {
        if (out) out.textContent = "失败：" + e.message;
      } finally {
        delete btn.dataset.playing;
        if (serviceLost || (!localVoice && hasPendingChanges(panel))) refreshTtsTest(panel);
        else btn.disabled = false;
      }
    };

    var vol = $("#ira-vol", panel);
    vol.oninput = function () { setText("#ira-volval", this.value, panel); };
    bindAutoSave(vol, hint, value => ({ playback: { volume: Number(value) / 100 } }), cfg => {
      var pct = Math.round(cfg.playback.volume * 100);
      setText("#ira-volval", pct, panel);
      return pct;
    });
    bindAutoSave($("#ira-outdev2", panel), hint,
      value => ({ playback: { device: deviceValue(value) } }), cfg => cfg.playback.device);
    bindAutoSave($("#ira-radio-enabled", panel), hint,
      value => ({ proactive_radio: { enabled: value === "on" } }),
      cfg => cfg.proactive_radio?.enabled === false ? "off" : "on");
    bindAutoSave($("#ira-tts-radiofx", panel), hint,
      value => ({ ai: { tts: { radio_fx: value === "on" } } }),
      cfg => cfg.ai.tts.radio_fx ? "on" : "off");
  }

  /* ---------- AI 工程师 ---------- */
  var AI_PRESETS = [
    { key: "deepseek", label: "DeepSeek", url: "https://api.deepseek.com", model: "deepseek-chat" },
    { key: "ark", label: "火山方舟", url: "https://ark.cn-beijing.volces.com/api/v3", model: "" },
    { key: "moonshot", label: "月之暗面", url: "https://api.moonshot.cn/v1", model: "moonshot-v1-8k" },
    { key: "ollama", label: "本地 Ollama", url: "http://127.0.0.1:11434/v1", model: "qwen2.5:7b" },
    { key: "custom", label: "自定义", url: "", model: "" }
  ];

  function aiPresetOptions(current) {
    return AI_PRESETS.map(function (p) {
      return '<option value="' + p.key + '"' + (p.key === (current || "custom") ? " selected" : "") + ">" + p.label + "</option>";
    }).join("");
  }

  var aiModelCache = null;
  var aiModelsGeneration = 0;
  function bumpAiModelsGeneration() { aiModelsGeneration += 1; aiModelCache = null; }

  function aiModelsError(error) {
    var msg = String((error && error.message) || error || "").trim();
    var tail = "；可以直接手动填写模型名。";
    if (/401|403|unauthor|auth|invalid[ _-]?key/i.test(msg)) return "拉取失败：密钥无效或没有权限" + tail;
    if (/404|not[ _-]?found|no[ _-]?such/i.test(msg)) return "拉取失败：这个接口地址不提供模型列表" + tail;
    if (/超时|timeout|timed out|连接失败|network/i.test(msg)) return "拉取失败：连接超时或网络不可达" + tail;
    return "拉取失败：" + (msg || "未知错误") + tail;
  }

  function applyAiModelOptions(panel, current) {
    var select = $("#ira-ai-model-select", panel);
    var input = $("#ira-ai-model", panel);
    if (!select || !input) return;
    if (!aiModelCache || !aiModelCache.length) {
      select.hidden = true;
      select.innerHTML = "";
      input.hidden = false;
      return;
    }
    var wanted = String(current || "").trim();
    var selected = aiModelCache.indexOf(wanted) >= 0 ? wanted : "__custom__";
    select.innerHTML = '<option value="__custom__">手动填写 / 自定义模型</option>' +
      aiModelCache.map(function (id) { return '<option value="' + esc(id) + '">' + esc(id) + "</option>"; }).join("");
    select.value = selected;
    select.hidden = false;
    input.hidden = selected !== "__custom__";
    if (selected !== "__custom__") input.value = selected;
    select.onchange = function () {
      if (select.value === "__custom__") { input.hidden = false; input.focus(); return; }
      input.hidden = true;
      input.value = select.value;
      pendingDrafts["ira-ai-model"] = select.value;
      refreshAiTest(panel);
      setText("[data-savehint]", "已选择模型，点「保存模型设置」生效", panel);
    };
  }

  function renderAiStatus(badge, status) {
    badge.dataset.tone = !status.enabled ? "neutral" : !status.configured ? "warn" : status.available ? "good" : "bad";
    badge.textContent = !status.enabled ? "未启用" : !status.configured ? "待配置接口、模型或密钥" :
      status.breaker === "probing" ? "正在重试连接" : status.available ? "已就绪" :
      status.breaker === "open" ? "已熔断，可测试连接或 30 秒后重试" : "暂不可用";
  }

  function aiKeyHint(a) {
    if (a.api_key_unavailable) return "无法解密已保存的密钥。请使用原 Windows 账户，或重新输入密钥并保存。";
    if (!a.api_key_persistent) return "输入的密钥仅在本次运行期间有效。也可设置环境变量 LITTLE_NAVIGATOR_AI_KEY。";
    if (a.api_key_saved) return "已为本机当前 Windows 用户加密保存。留空不修改。";
    return "保存时为本机当前 Windows 用户加密，重启后自动读取。也可设置环境变量 LITTLE_NAVIGATOR_AI_KEY。";
  }

  function renderAiPanel(st) {
    var panel = $('[data-view-panel="ai"]');
    if (!panel) return;
    var a = (st.config && st.config.ai) || {};
    var s = st.ai || {};
    var ov = st.overlay || {};
    var hint = $("[data-savehint]", panel);
    var card = $(".ira-card", panel);
    if (!card) return;

    var thinkingOff = a.thinking_mode !== "low";
    var ovOpacity = Math.round((ov.opacity == null ? 0.85 : ov.opacity) * 100);
    var ovCorner = ov.corner || "top-right";
    var ovHotkey = ov.toggle_key || "Ctrl+Alt+O";
    var ovCorners = [["top-right", "右上角"], ["top-left", "左上角"], ["bottom-right", "右下角"], ["bottom-left", "左下角"]];
    var ovCfg = (st.config && st.config.overlay) || {};
    function ovValue(key, fallback) {
      var v = ov[key] != null ? ov[key] : ovCfg[key];
      return v == null ? fallback : v;
    }
    var ovLayout = !!ov.layout_mode;
    var ovWidth = ovValue("width", 720);
    var ovHeight = ovValue("height", 200);
    var ovX = ovValue("x", "");
    var ovY = ovValue("y", "");
    var posText = function (v) { return v === "" ? "" : esc(String(v)); };

    card.innerHTML =
      '<div class="ai-status-bar">' +
      '  <div class="ai-status-bar-left">' +
      '    <span class="ira-badge" id="ira-ai-status"></span>' +
      '    <span class="ira-meta">不启用 AI 也能查油量、圈速、名次、车况和前后车。</span>' +
      '  </div>' +
      '  <button type="button" class="text-button" id="ira-go-tts">语音播报设置 ↗</button>' +
      '</div>' +
      '<div class="ira-form ai-form-grid model-settings">' +
      field("启用 AI 工程师", '<select class="ira-select" id="ira-ai-on"><option value="0"' + (!a.enabled ? " selected" : "") + '>关闭</option><option value="1"' + (a.enabled ? " selected" : "") + '>开启</option></select>', "启用后，模型可结合比赛数据回答提问。") +
      field("问答方式", '<select class="ira-select" id="ira-ai-first"><option value="0"' + (!a.llm_first ? " selected" : "") + '>本地优先（默认）</option><option value="1"' + (a.llm_first ? " selected" : "") + '>全部问答优先走 LLM</option></select>', "开启 AI 工程师后生效。") +
      '<p id="ira-ai-cost" class="ira-hint" hidden>每次有效提问都会将文字和相关比赛数据交给所选模型，可能产生费用和延迟。模型失败时优先使用可用的本地读数。识别、进站操作和主动提醒留在本机。</p>' +
      field("服务预设", '<select class="ira-select" id="ira-ai-preset">' + aiPresetOptions(a.provider) + "</select>", "选择常用服务商自动填入地址，也可继续自定义。") +
      field("接口地址", '<input class="ira-input" id="ira-ai-url" value="' + esc(a.base_url || "") + '" placeholder="https://api.deepseek.com">', "兼容 OpenAI Chat Completions 协议。") +
      field("API Key", '<input class="ira-input" id="ira-ai-key" type="password" autocomplete="off">', aiKeyHint(a)) +
      field("模型名", '<div class="ira-model-pick"><select class="ira-select" id="ira-ai-model-select" aria-label="已拉取的模型" hidden></select><input class="ira-input" id="ira-ai-model" aria-label="模型名（可手动填写）" value="' + esc(a.model || "") + '" placeholder="例如 deepseek-chat"><button class="ira-btn" type="button" id="ira-ai-models">拉取模型</button></div><span class="ira-model-out" id="ira-ai-models-out" role="status"></span>', "使用已保存的地址和密钥拉取，或直接手填模型名。") +
      field("思考模式", '<select class="ira-select" id="ira-ai-thinking"><option value="off"' + (thinkingOff ? " selected" : "") + '>关闭 · 响应最快（推荐）</option><option value="low"' + (thinkingOff ? "" : " selected") + '>低思考强度</option></select>', "比赛中建议关闭思考，将延迟压到最低。") +
      '</div>' +
      '<div class="ira-row settings-actions">' +
      '  <button class="ira-btn ira-btn-primary" id="ira-ai-save" type="button">保存模型设置</button>' +
      '  <button class="ira-btn" id="ira-ai-test" type="button">测试连接</button>' +
      (a.api_key_saved ? '<button class="ira-btn danger-button" id="ira-ai-key-clear" type="button">清除已保存的密钥</button>' : '') +
      '  <span class="ira-savehint" id="ira-ai-testout" role="status"></span>' +
      '</div>' +
      '<details class="settings-disclosure" id="ira-overlay-settings"><summary>游戏内 Overlay<span>在游戏画面上悬浮显示实时识别与回答</span></summary>' +
      '<div class="overlay-controls"><div class="ira-form ai-form-grid">' +
      field("启用 Overlay", '<select class="ira-select" id="ira-ov-on"><option value="0"' + (ov.enabled ? "" : " selected") + '>关闭</option><option value="1"' + (ov.enabled ? " selected" : "") + '>开启</option></select>', "无边框、置顶、点击穿透，不干扰驾驶操作。") +
      field("透明度", '<div class="range-wrap"><input class="ira-range" type="range" id="ira-ov-opacity" min="20" max="100" step="5" value="' + ovOpacity + '"><span class="ira-rangeval ira-num"><span id="ira-ov-opacityval">' + ovOpacity + '</span> %</span></div>', "最低 20%，越低越不遮挡赛道视野。") +
      field("显示位置", '<select class="ira-select" id="ira-ov-corner">' + ovCorners.map(function (c) { return '<option value="' + c[0] + '"' + (ovCorner === c[0] ? " selected" : "") + ">" + c[1] + "</option>"; }).join("") + "</select>", "多屏时以主屏为准。") +
      field("布局模式", '<select class="ira-select" id="ira-ov-layout"><option value="0"' + (ovLayout ? "" : " selected") + '>关闭 · 点击穿透</option><option value="1"' + (ovLayout ? " selected" : "") + '>开启 · 可拖动缩放</option></select>', "开启后可拖动位置与缩放尺寸；游戏中按 Ctrl+Alt+L 也可切换。") +
      field("窗口尺寸", '<div class="ira-inline"><input class="ira-input ira-num" id="ira-ov-width" inputmode="numeric" min="480" max="1200" value="' + esc(String(ovWidth)) + '"><span class="ira-meta">×</span><input class="ira-input ira-num" id="ira-ov-height" inputmode="numeric" min="140" max="400" aria-label="Overlay 窗口高度（像素）" value="' + esc(String(ovHeight)) + '"></div>', "宽度 480–1200，高度 140–400；默认 720×200。") +
      field("位置 X / Y", '<div class="ira-inline"><input class="ira-input ira-num" id="ira-ov-x" inputmode="numeric" value="' + posText(ovX) + '" placeholder="留空按角落"><span class="ira-meta">/</span><input class="ira-input ira-num" id="ira-ov-y" inputmode="numeric" aria-label="Overlay 位置 Y（留空按角落）" value="' + posText(ovY) + '" placeholder="留空按角落"></div>', "留空按「显示位置」排布；填写后固定到该坐标。") +
      field("切换热键", '<input class="ira-input ira-num" value="' + esc(ovHotkey) + '" readonly>', "游戏中按 " + esc(ovHotkey) + " 临时显示或隐藏。") +
      '</div><figure class="overlay-preview"><figcaption class="ira-meta">Overlay 布局预览</figcaption>' +
      '<div class="overlay-viewport"><div class="overlay-preview-card" data-overlay-preview><span class="ira-num">TEAM RADIO</span><strong data-overlay-live></strong></div></div></figure></div>' +
      '<div class="ira-row settings-actions">' +
      '  <button class="ira-btn ira-btn-primary" type="button" id="ira-ov-save">保存 Overlay 设置</button>' +
      '  <button class="ira-btn" type="button" id="ira-ov-toggle">立即显示/隐藏</button>' +
      '  <button class="ira-btn" type="button" id="ira-ov-reset">恢复默认位置与尺寸</button>' +
      '  <span class="ira-savehint" id="ira-ov-out" role="status"></span>' +
      '</div></details>' +
      '<details class="settings-disclosure"><summary>学习库维护<span>清理赛后复盘沉淀的本地问答缓存</span></summary>' +
      '<p class="ira-hint">清空后将移除所有已确认的复用回答与条件模板，不影响大模型配置。</p>' +
      '<div class="ira-row settings-actions"><button class="ira-btn danger-button" id="ira-learn-clear" type="button">清空学习库</button><span class="ira-savehint" id="ira-learn-out" role="status"></span></div></details>';

    renderAiStatus($("#ira-ai-status", panel), s);
    var goTts = $("#ira-go-tts", panel);
    if (goTts) goTts.onclick = function () { showView("tts"); };
    bindAiPanel(panel, hint);
    bindOverlaySettings(panel, ov);
    renderAiReview();
  }

  function aiPatchFromPanel(panel) {
    var p = {
      enabled: $("#ira-ai-on", panel).value === "1",
      llm_first: $("#ira-ai-first", panel).value === "1",
      provider: $("#ira-ai-preset", panel).value,
      base_url: $("#ira-ai-url", panel).value.trim(),
      model: $("#ira-ai-model", panel).value.trim(),
      thinking_mode: ($("#ira-ai-thinking", panel) || {}).value === "low" ? "low" : "off"
    };
    var key = $("#ira-ai-key", panel).value.trim();
    if (key) p.api_key = key;
    return { ai: p };
  }

  var aiTestGeneration = 0;
  function refreshAiTest(panel) {
    var button = $("#ira-ai-test", panel);
    if (!button) return;
    aiTestGeneration++;
    var saved = window.__state?.config?.ai || {};
    var draft = aiPatchFromPanel(panel).ai;
    $("#ira-ai-first", panel).disabled = !draft.enabled || serviceLost;
    $("#ira-ai-cost", panel).hidden = !draft.enabled || !draft.llm_first;
    setText("#ira-ai-first-hint", !draft.enabled ? "开启 AI 工程师后生效。" :
      draft.llm_first ? "语音和文字问答均优先请求模型。" : "常规读数直接在本机回答。", panel);
    var changed = draft.provider !== (saved.provider || "custom") ||
      draft.base_url !== (saved.base_url || "").trim() || draft.model !== (saved.model || "") ||
      draft.enabled !== !!saved.enabled || draft.llm_first !== !!saved.llm_first ||
      draft.thinking_mode !== (saved.thinking_mode || "off") || !!draft.api_key;
    button.disabled = changed || serviceLost;
    setText("#ira-ai-testout", changed ? "请先保存模型设置，再测试连接。" : "", panel);
    var serviceChanged = draft.provider !== (saved.provider || "custom") ||
      draft.base_url.replace(/\/+$/, "") !== (saved.base_url || "").trim().replace(/\/+$/, "");
    $("#ira-ai-key", panel).placeholder = serviceChanged ? "服务已更改，请重新输入密钥" :
      saved.api_key_set ? "已配置，留空不修改" : "粘贴你的 API Key";
    setText("#ira-ai-key-hint", serviceChanged && saved.api_key_saved
      ? "保存新服务会清除原密钥。请核对服务商和接口地址，再填写新密钥。" : aiKeyHint(saved), panel);
    var clear = $("#ira-ai-key-clear", panel);
    if (clear) clear.hidden = serviceChanged || !!draft.api_key;
  }

  function bindAiPanel(panel, hint) {
    var preset = $("#ira-ai-preset", panel);
    if (preset) {
      preset.addEventListener("change", function () {
        var p = AI_PRESETS.filter(function (x) { return x.key === preset.value; })[0];
        if (!p) return;
        clearSecret("ira-ai-key");
        if (p.url) { $("#ira-ai-url", panel).value = p.url; pendingDrafts["ira-ai-url"] = p.url; }
        if (p.key !== "custom") { $("#ira-ai-model", panel).value = p.model; pendingDrafts["ira-ai-model"] = p.model; }
        draftRevision += 1;
        setText("[data-savehint]", "已选择服务商，点「保存模型设置」生效", panel);
        bumpAiModelsGeneration();
        applyAiModelOptions(panel, $("#ira-ai-model", panel).value);
        refreshAiTest(panel);
      });
    }
    var urlInput = $("#ira-ai-url", panel);
    if (urlInput) {
      urlInput.addEventListener("input", function () {
        clearSecret("ira-ai-key");
        bumpAiModelsGeneration();
        applyAiModelOptions(panel, $("#ira-ai-model", panel).value);
      });
    }
    var modelsBtn = $("#ira-ai-models", panel);
    if (modelsBtn) {
      modelsBtn.addEventListener("click", async function () {
        var out = $("#ira-ai-models-out", panel);
        var input = $("#ira-ai-model", panel);
        var gen = aiModelsGeneration;
        var savedUrl = ($("#ira-ai-url", panel) || {}).value || "";
        var committedUrl = ((((window.__state || {}).config || {}).ai || {}).base_url) || "";
        var savedProvider = window.__state?.config?.ai?.provider || "custom";
        if (savedUrl.trim() !== committedUrl.trim() || preset.value !== savedProvider || $("#ira-ai-key", panel).value.trim()) {
          if (out) out.textContent = "服务商、密钥或地址还没保存，请先保存模型设置再拉取模型列表。";
          return;
        }
        modelsBtn.disabled = true;
        if (out) out.textContent = "正在拉取模型列表…";
        try {
          var r = await api("/api/ai/models", {});
          if (gen !== aiModelsGeneration || savedUrl !== (($("#ira-ai-url", panel) || {}).value || "")) {
            if (out) out.textContent = "服务商已更改，旧结果已丢弃，请重新拉取。";
            return;
          }
          var list = ((r && r.models) || []).map(function (m) {
            if (!m) return "";
            return typeof m === "string" ? m : (m.id || m.name || m.model || "");
          }).filter(Boolean);
          if (!r || r.ok === false) throw new Error((r && r.error) || "服务商没有返回模型列表");
          if (!list.length) throw new Error("服务商返回的模型列表为空");
          aiModelCache = list;
          applyAiModelOptions(panel, input ? input.value : "");
          if (out) out.textContent = (list.length >= 512 ? "已列出前 512 个模型，其他型号可手填。" : "已拉取 " + list.length + " 个模型。") + "选择后保存生效。";
        } catch (e) {
          if (out) out.textContent = aiModelsError(e);
        } finally {
          modelsBtn.disabled = false;
        }
      });
    }
    var saveButton = $("#ira-ai-save", panel);
    var clearButton = $("#ira-ai-key-clear", panel);
    async function saveModel(patch) {
      saveButton.disabled = true;
      if (clearButton) clearButton.disabled = true;
      try {
        await save(patch, hint, "AI 设置");
        if ("api_key" in patch.ai) bumpAiModelsGeneration();
        await loadSettings();
        if (patch.ai.api_key === "" && !hasPendingChanges(panel)) hint.textContent = "已清除本地密钥";
      } catch (e) { reportError(e); }
      finally {
        saveButton.disabled = false;
        if (clearButton) clearButton.disabled = false;
        if (serviceLost) syncServiceControls();
      }
    }
    saveButton.onclick = function () { return saveModel(aiPatchFromPanel(panel)); };
    if (clearButton) clearButton.onclick = function () {
      if (!confirm("清除本机保存的问答模型密钥？此操作不会撤销服务商的密钥。若已设置匹配的环境变量 LITTLE_NAVIGATOR_AI_KEY，重启后仍可生效。")) return;
      return saveModel({ ai: { api_key: "" } });
    };
    $("#ira-ai-test", panel).onclick = async function () {
      refreshAiTest(panel);
      if (this.disabled) return;
      var generation = aiTestGeneration;
      var saved = window.__state.config.ai;
      var target = (saved.base_url || "未配置接口") + " · " + (saved.model || "未指定模型");
      this.disabled = true;
      var out = $("#ira-ai-testout", panel);
      out.textContent = "测试中 · " + target;
      try {
        var r = await api("/api/ai/test", {});
        if (generation !== aiTestGeneration) return;
        out.textContent = target + (r.ok ? " · 连通，往返 " + r.latency_ms + " ms" : " · 失败：" + (r.error || "未知错误"));
        poll();
      } catch (e) {
        if (generation === aiTestGeneration) out.textContent = target + " · 失败：" + e.message;
      } finally {
        if (generation === aiTestGeneration) this.disabled = serviceLost;
      }
    };
    $("#ira-learn-clear", panel).onclick = async function () {
      if (!confirm("确定清空学习库？已沉淀的问答会被删除。")) return;
      var out = $("#ira-learn-out", panel);
      try {
        await api("/api/ai/learn/clear", {});
        out.textContent = "已清空";
        renderAiReview();
      } catch (e) { out.textContent = "失败：" + e.message; }
    };
  }

  function overlayIntInput(el, fallback, min, max) {
    var raw = el ? parseInt(el.value, 10) : NaN;
    if (!isFinite(raw)) return fallback;
    return Math.max(min, Math.min(max, raw));
  }
  function overlayPositionInput(el) {
    if (!el) return null;
    var text = String(el.value == null ? "" : el.value).trim();
    if (!text) return null;
    var raw = parseInt(text, 10);
    if (!isFinite(raw)) return null;
    return Math.max(-10000, Math.min(10000, raw));
  }

  function refreshOverlayPreview(panel) {
    var card = $("[data-overlay-preview]", panel);
    if (!card) return;
    var width = overlayIntInput($("#ira-ov-width", panel), 720, 480, 1200);
    var height = overlayIntInput($("#ira-ov-height", panel), 200, 140, 400);
    var opacity = $("#ira-ov-opacity", panel).value;
    var corner = $("#ira-ov-corner", panel).value;
    var x = overlayPositionInput($("#ira-ov-x", panel));
    var y = overlayPositionInput($("#ira-ov-y", panel));
    if (x == null) x = corner.endsWith("right") ? 1440 - width - 24 : 24;
    if (y == null) y = corner.startsWith("bottom") ? 900 - height - 24 : 24;
    card.style.left = Math.max(0, Math.min(x, 1440 - width)) / 14.4 + "%";
    card.style.top = Math.max(0, Math.min(y, 900 - height)) / 9 + "%";
    card.style.width = width / 14.4 + "%";
    card.style.height = height / 9 + "%";
    card.style.opacity = opacity / 100;
    setText("#ira-ov-opacityval", opacity, panel);
    var live = window.__state && window.__state.overlay && window.__state.overlay.live;
    setText("[data-overlay-live]", live && live.answer || "等待提问", panel);
  }

  function bindOverlaySettings(panel) {
    var hint = $("[data-savehint]", panel);
    var range = $("#ira-ov-opacity", panel);
    $("#ira-overlay-settings", panel).addEventListener("input", function () { refreshOverlayPreview(panel); });
    refreshOverlayPreview(panel);

    var layoutSel = $("#ira-ov-layout", panel);
    if (layoutSel) {
      layoutSel.addEventListener("change", async function () {
        var out = $("#ira-ov-out", panel), want = layoutSel.value === "1";
        layoutSel.disabled = true;
        try {
          var r = await api("/api/overlay/layout_mode", { enabled: want });
          var actual = r && typeof r.layout_mode === "boolean" ? r.layout_mode : want;
          layoutSel.value = actual ? "1" : "0";
          if (out) out.textContent = actual ? "布局模式已开启：可拖动卡片与缩放" : "布局模式已关闭：恢复点击穿透";
        } catch (e) {
          layoutSel.value = want ? "0" : "1";
          if (out) out.textContent = "切换失败：" + e.message;
        } finally { layoutSel.disabled = false; }
      });
    }
    $("#ira-ov-save", panel).onclick = async function () {
      var btn = this, out = $("#ira-ov-out", panel);
      var raw = parseInt(range && range.value, 10) || 85;
      var opacity = Math.round(Math.max(0.2, Math.min(1, raw / 100)) * 100) / 100;
      var patch = {
        overlay: {
          enabled: ($("#ira-ov-on", panel) || {}).value === "1",
          opacity: opacity,
          corner: ($("#ira-ov-corner", panel) || {}).value || "top-right",
          width: overlayIntInput($("#ira-ov-width", panel), 720, 480, 1200),
          height: overlayIntInput($("#ira-ov-height", panel), 200, 140, 400),
          x: overlayPositionInput($("#ira-ov-x", panel)),
          y: overlayPositionInput($("#ira-ov-y", panel))
        }
      };
      btn.disabled = true;
      try {
        await save(patch, hint, "游戏内 Overlay 设置");
        await loadSettings();
      } catch (e) {
        reportError(e);
        if (out) out.textContent = "保存失败：" + e.message;
      } finally { btn.disabled = false; }
    };
    $("#ira-ov-toggle", panel).onclick = async function () {
      var btn = this, out = $("#ira-ov-out", panel);
      btn.disabled = true;
      try {
        var r = await api("/api/overlay/toggle", {});
        if (out) out.textContent = r.ok ? (r.visible ? "已显示（运行时切换）" : "已隐藏（运行时切换）") : (r.error || "切换失败");
      } catch (e) { if (out) out.textContent = "切换失败：" + e.message; }
      finally { btn.disabled = false; }
    };
    $("#ira-ov-reset", panel).onclick = async function () {
      var btn = this, out = $("#ira-ov-out", panel);
      btn.disabled = true;
      try {
        await save({ overlay: { x: null, y: null, width: 720, height: 200 } }, hint, "Overlay 已恢复默认");
        if (out) out.textContent = "已恢复默认位置与尺寸";
        await loadSettings();
      } catch (e) {
        if (out) out.textContent = "重置失败：" + e.message;
        reportError(e);
      } finally { btn.disabled = false; }
    };
  }

  async function renderAiReview() {
    var card = $(".ira-review");
    if (!card) return;
    var data;
    try { data = await api("/api/ai/review"); }
    catch (e) { card.innerHTML = "<span class='ira-meta'>读不到复盘数据</span>"; return; }
    var rows = data.rows || [];
    if (!rows.length) {
      card.innerHTML = "<span class='ira-meta'>本场还没有 AI 问答记录。开启 AI 并提问后，这里会列出每次回答供你赛后确认入库。</span>";
      return;
    }
    card.innerHTML = rows.slice().reverse().map(function (r) {
      return "<div class='ira-reviewrow' data-id='" + esc(r.id || "") + "'>" +
        "<div class='ira-reviewq'>" + esc(r.q || "") + "</div>" +
        "<div class='ira-reviewa'>" + esc(r.answer || "") + "</div>" +
        "<div class='ira-reviewmeta'>" + esc(r.source || "") + " · " + (r.latency_ms || 0) + " ms</div>" +
        "<div class='ira-row'>" +
        "<button class='ira-btn small' data-mark='ok'>正确，入库</button>" +
        "<button class='ira-btn small ghost' data-mark='bad'>错误</button>" +
        "<button class='ira-btn small ghost' data-mark='meh'>没帮助</button>" +
        "</div></div>";
    }).join("");
    $$("[data-mark]", card).forEach(function (btn) {
      btn.addEventListener("click", async function () {
        var row = btn.closest(".ira-reviewrow");
        var id = row.getAttribute("data-id");
        var verdict = btn.getAttribute("data-mark");
        try {
          var r = await api("/api/ai/review/mark", { id: id, verdict: verdict });
          if (verdict === "ok") {
            row.querySelector(".ira-reviewmeta").textContent =
              r.stored_as === "template" ? "已存为条件模板"
                : (r.stored_as === "knowledge" ? "已存为知识" : "未通过校验，未入库");
          } else {
            row.querySelector(".ira-reviewmeta").textContent = "已记录";
          }
        } catch (e) { reportError(e); }
      });
    });
  }

  /* ---------- 进站控制 ---------- */
  function renderCarPanel(st) {
    var panel = $('[data-view-panel="pit"]'), c = st.config.car_control || {};
    $(".ira-card", panel).innerHTML =
      '<h2>语音进站操作</h2><div class="ira-form" style="margin-top:20px">' +
      field("允许语音改车", '<select class="ira-select" id="ira-cc-on"><option value="0"' + (!c.enabled ? " selected" : "") + '>关闭</option><option value="1"' + (c.enabled ? " selected" : "") + '>开启</option></select>', "开启后，明确的换胎、加油、快修指令会直接修改游戏中的进站服务。") +
      field("执行后回读确认", '<select class="ira-select" id="ira-cc-verify"><option value="1"' + (c.verify ? " selected" : "") + '>读取游戏状态确认（推荐）</option><option value="0"' + (!c.verify ? " selected" : "") + '>只检查发送结果</option></select>', "读取游戏里的实际勾选，核对指令是否生效。") +
      (st.sim ? '<p class="ira-hint">模拟模式只能预检。保存的设置会在下次连接真实游戏时使用。</p>' : '') +
      '</div><div class="ira-row" style="margin-top:20px"><button class="ira-btn ira-btn-primary" type="button" id="ira-cc-save">保存进站设置</button></div>' +
      '<hr class="ira-hr"><div class="pit-details-grid">' +
      '<section><h2>游戏中的服务勾选</h2><div class="pit-settings-preview" data-pit-service></div></section>' +
      '<section><h2>常用进站指令</h2><p class="support-copy">' +
      '<strong>可以说</strong>　帮我取消换胎 · 只换左侧轮胎 · 加 10 升油 · 取消快修 · 勾上快修 · 清空进站<br>' +
      '所有进站指令均走本地确定性词表，绝不经过大模型。加油只接受整数升数；轮胎配方、刹车平衡、TC/ABS 和雨刷请在游戏内操作。</p></section></div>';
    $("#ira-cc-save", panel).onclick = async function () {
      var b = this; b.disabled = true;
      try {
        await save({ car_control: { enabled: $("#ira-cc-on").value === "1", verify: $("#ira-cc-verify").value === "1" } }, $("[data-savehint]", panel));
        await loadSettings();
      } finally { b.disabled = false; }
    };
    renderPitServices(st);
  }

  /* ---------- 关闭询问对话框 ---------- */
  var closeDialogEl = null;
  var closeDialogFocus = null;
  function ensureCloseDialog() {
    if (closeDialogEl) return closeDialogEl;
    var layer = document.createElement("div");
    layer.id = "ln-close-layer";
    layer.className = "ln-close-layer";
    layer.hidden = true;
    layer.innerHTML =
      '<div class="ln-close-dialog" role="dialog" aria-modal="true" aria-labelledby="ln-close-title" aria-describedby="ln-close-desc">' +
      '<h2 id="ln-close-title">要关闭小小领航员吗？</h2>' +
      '<p id="ln-close-desc" class="ira-hint">隐藏到系统托盘后继续在后台待命，双击托盘图标可恢复窗口；直接退出会停止监听与 Overlay。</p>' +
      '<p class="ira-hint ln-close-note" id="ln-close-note" role="status" hidden></p>' +
      '<div class="ln-close-actions">' +
      '<button class="ira-btn ira-btn-primary" type="button" id="ln-close-tray">隐藏到系统托盘</button>' +
      '<button class="ira-btn" type="button" id="ln-close-quit">直接退出</button>' +
      '<button class="ira-btn" type="button" id="ln-close-cancel">取消</button>' +
      "</div></div>";
    document.body.appendChild(layer);
    closeDialogEl = layer;
    layer.addEventListener("mousedown", function (e) { if (e.target === layer) closeCloseDialog(); });
    $("#ln-close-cancel", layer).onclick = closeCloseDialog;
    $("#ln-close-quit", layer).onclick = async function () {
      var note = $("#ln-close-note", layer), btn = this;
      btn.disabled = true;
      if (note) { note.hidden = false; note.textContent = "正在退出…"; }
      try {
        if (window.pywebview?.api?.quit_app) {
          try {
            var reply = await Promise.race([window.pywebview.api.quit_app(),
              new Promise(function (resolve) { setTimeout(resolve, 900); })]);
            if (reply?.ok) return;
          } catch (_) { /* Native bridge unavailable. Try the loopback service. */ }
        }
        await api("/api/quit", {});
      }
      catch (e) { btn.disabled = false; if (note) note.textContent = "退出失败：" + e.message; }
    };
    $("#ln-close-tray", layer).onclick = async function () {
      var note = $("#ln-close-note", layer), btn = this;
      btn.disabled = true;
      try {
        if (!(window.pywebview && window.pywebview.api && window.pywebview.api.hide_to_tray)) {
          throw new Error("当前是浏览器预览模式，系统托盘只在桌面版可用；可改选「直接退出」。");
        }
        var r = await window.pywebview.api.hide_to_tray();
        if (!r || r.ok === false) throw new Error((r && r.error) || "系统托盘不可用");
        closeCloseDialog();
      } catch (e) {
        if (note) { note.hidden = false; note.textContent = "无法隐藏到托盘：" + e.message; }
      } finally { btn.disabled = false; }
    };
    layer.addEventListener("keydown", function (e) {
      if (e.key === "Escape") { e.preventDefault(); closeCloseDialog(); }
      if (e.key === "Tab") {
        var buttons = $$("button:not(:disabled)", layer);
        var edge = e.shiftKey ? buttons[0] : buttons[buttons.length - 1];
        if (e.target === edge) {
          e.preventDefault();
          (e.shiftKey ? buttons[buttons.length - 1] : buttons[0]).focus();
        }
      }
    });
    return layer;
  }
  function openCloseDialog() {
    $$("dialog[open]").forEach(function (dialog) { dialog.close(); });
    var layer = ensureCloseDialog();
    layer.hidden = false;
    closeDialogFocus = document.activeElement;
    $("#ira-app").inert = true;
    document.body.classList.add("ln-close-open");
    var primary = $("#ln-close-tray", layer);
    if (primary) primary.focus();
  }
  function closeCloseDialog() {
    if (!closeDialogEl) return;
    closeDialogEl.hidden = true;
    $("#ira-app").inert = false;
    document.body.classList.remove("ln-close-open");
    if (closeDialogFocus && closeDialogFocus !== document.body) closeDialogFocus.focus();
    else $("#window-close").focus();
  }
  window.__lnClosePrompt = function () { openCloseDialog(); return true; };

  /* ---------- 命令面板与关于 ---------- */
  var command = $("#ira-command");
  var commandInput = $("#ira-command-input");
  var commandResults = $("#ira-command-results");
  var commandTrigger = $("#ira-command-open");
  var about = $("#ira-about");
  var commandIndex = 0;
  var commandOpener = null;
  var aboutOpener = null;

  function chooseCommand(index) {
    var options = $$("button", commandResults);
    if (!options.length) { commandInput.removeAttribute("aria-activedescendant"); return; }
    commandIndex = (index + options.length) % options.length;
    options.forEach(function (button, i) {
      button.dataset.selected = String(i === commandIndex);
      button.setAttribute("aria-selected", String(i === commandIndex));
    });
    commandInput.setAttribute("aria-activedescendant", options[commandIndex].id);
    if (command.open) options[commandIndex].scrollIntoView({ block: "nearest" });
  }

  function runCommand(id) {
    var text = commandInput.value.trim();
    commandOpener = null;
    command.close();
    if (id === "feedback") { openFeedback(commandTrigger); return; }
    showView(id === "ask" ? "debug" : id, true);
    if (id === "ask") {
      var input = $("#ira-q");
      input.value = text;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    }
  }

  function renderCommands() {
    var text = commandInput.value.trim();
    var query = text.toLocaleLowerCase();
    var matches = tabs.filter(function (tab) {
      return tab.textContent.trim().toLocaleLowerCase().includes(query);
    }).map(function (tab) { return [tab.dataset.nav, tab.textContent.trim()]; });
    if (query && ["反馈", "反馈问题", "bug", "报错", "提交问题"].some(function (term) { return term.includes(query); })) {
      matches.push(["feedback", "反馈问题"]);
    }
    if (text) matches.push(["ask", "在文字试问中打开「" + text + "」"]);
    commandResults.replaceChildren(...matches.map(function (item, index) {
      var button = document.createElement("button");
      button.type = "button";
      button.id = "ira-command-option-" + index;
      button.setAttribute("role", "option");
      button.tabIndex = -1;
      button.className = "ira-btn quiet";
      button.textContent = item[1];
      button.onclick = function () { runCommand(item[0]); };
      return button;
    }));
    chooseCommand(0);
  }

  function openCommand(opener) {
    if (about.open || $("#ira-feedback").open || (closeDialogEl && !closeDialogEl.hidden)) return;
    if (command.open) { command.close(); return; }
    if (document.body.classList.contains("nav-open")) closeNav();
    commandOpener = opener && !opener.inert && opener.checkVisibility() ? opener : commandTrigger;
    commandInput.value = "";
    renderCommands();
    command.showModal();
    commandTrigger.setAttribute("aria-expanded", "true");
    commandInput.setAttribute("aria-expanded", "true");
    commandInput.focus();
  }
  commandTrigger.onclick = function () { openCommand(commandTrigger); };
  commandInput.addEventListener("input", renderCommands);
  commandInput.addEventListener("keydown", function (event) {
    if (event.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      chooseCommand(commandIndex + (event.key === "ArrowDown" ? 1 : -1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      $$("button", commandResults)[commandIndex]?.click();
    }
  });
  command.addEventListener("close", function () {
    commandTrigger.setAttribute("aria-expanded", "false");
    commandInput.setAttribute("aria-expanded", "false");
    commandInput.removeAttribute("aria-activedescendant");
    if (commandOpener) commandOpener.focus({ preventScroll: true });
    commandOpener = null;
  });
  var updateButton = $("#ira-check-update");
  var updateLink = $("#ira-update-link");
  var releases = "https://github.com/xxushengcchen/LittleNavigator/releases/";
  async function checkForUpdate() {
    if (updateButton.disabled) return;
    updateButton.disabled = true;
    updateButton.textContent = "检查中…";
    updateLink.hidden = true;
    updateLink.removeAttribute("href");
    setText("#ira-update-status", "正在连接 GitHub，查询最新正式版…");
    try {
      var result = await api("/api/updates/check", {});
      if (!result.ok || !/^\d+\.\d+\.\d+$/.test(result.latest)) {
        throw new Error("未能读取正式版信息，请稍后重试。");
      }
      if (result.available) {
        setText("#ira-update-status", "发现新版本 v" + result.latest + "。请在 GitHub 下载新版安装包，退出软件后再安装。");
        updateLink.href = releases + "tag/v" + result.latest;
        updateLink.textContent = "前往下载 v" + result.latest + " ↗";
        updateLink.hidden = false;
      } else {
        setText("#ira-update-status", result.current === result.latest
          ? "已是最新正式版 v" + result.latest + "。"
          : "当前版本高于 GitHub 正式版 v" + result.latest + "，无需更新。");
      }
      updateButton.textContent = "重新检查";
    } catch (e) {
      setText("#ira-update-status", e instanceof TypeError ? "无法连接本地服务，请稍后重试。" : e.message);
      updateLink.href = releases + "latest";
      updateLink.textContent = "查看 GitHub 发布页 ↗";
      updateLink.hidden = false;
      updateButton.textContent = "重试";
    } finally {
      updateButton.disabled = false;
    }
  }
  updateButton.addEventListener("click", checkForUpdate);
  ["#ira-about-open", "#ira-nav-about", "#ira-nav-update"].forEach(function (selector) {
    $(selector).addEventListener("click", function () {
      var onDrawer = document.body.classList.contains("nav-open");
      aboutOpener = onDrawer ? $("#nav-toggle") : this;
      if (onDrawer) closeNav();
      about.showModal();
      if (selector === "#ira-nav-update") checkForUpdate();
    });
  });
  about.addEventListener("close", function () { aboutOpener?.focus(); });

  // The service freezes a fixed-vocabulary summary on preview. No file attachments.
  var feedback = $("#ira-feedback");
  var description = $("#feedback-text");
  var preview = $("#feedback-preview");
  var sendFeedback = $("#feedback-send");
  var allowFeedback = $("#feedback-confirm");
  var summary = $("#feedback-summary");
  var feedbackOpener, reviewed = "", reviewId = 0, previewId = "", reviewedSummary = "";
  var sending = false;
  function feedbackNote(message) { setText("#feedback-status", message); }
  function editFeedback() {
    reviewId++;
    reviewed = "";
    previewId = reviewedSummary = summary.textContent = "";
    summary.hidden = true;
    description.readOnly = false;
    allowFeedback.checked = false;
    sendFeedback.disabled = true;
    preview.hidden = false;
    $("#feedback-opt").hidden = sendFeedback.hidden = true;
    $("#feedback-copy").hidden = $("#feedback-edit").hidden = true;
    setText('label[for="feedback-text"]', "问题描述");
    setText("#feedback-count", description.value.length + " / 450");
    preview.disabled = description.value.trim().length < 4;
    feedbackNote("");
  }
  function openFeedback(opener) {
    var drawer = document.body.classList.contains("nav-open");
    feedbackOpener = drawer ? $("#nav-toggle") : opener;
    if (drawer) closeNav();
    setText("#feedback-policy", window.__state?.app?.feedback_available
      ? "提交时自动附上版本和近期日志摘要，可先预览。不会附带原始日志、问答内容、录音、设置或比赛数据。"
      : "本版未开通收件服务。可以在本机检查并复制描述，不会上传任何内容。");
    feedback.showModal();
    description.focus();
    if (sending) feedbackNote("上一条反馈正在发送，请稍候。");
  }
  $("#ira-feedback-open").onclick = function () { openFeedback(this); };
  feedback.addEventListener("close", function () {
    description.value = "";
    editFeedback();
    if (!document.body.classList.contains("ln-close-open")) feedbackOpener?.focus();
  });
  description.oninput = editFeedback;
  $("#feedback-edit").onclick = function () { editFeedback(); description.focus(); };
  preview.onclick = async function () {
    if (preview.disabled || sending) return;
    var id = ++reviewId;
    preview.disabled = true;
    feedbackNote("正在本机检查…");
    try {
      var checked = await api("/api/feedback/preview", { description: description.value });
      if (id !== reviewId || !feedback.open) return;
      reviewed = checked.description;
      previewId = checked.preview_id;
      reviewedSummary = checked.diagnostics;
      if (!previewId || !reviewedSummary) throw new Error("预览不完整，请重新检查。");
      description.value = reviewed;
      description.readOnly = true;
      summary.textContent = reviewedSummary;
      summary.hidden = false;
      setText('label[for="feedback-text"]', "描述预览");
      setText("#feedback-count", reviewed.length + " / 450");
      preview.hidden = true;
      $("#feedback-copy").hidden = $("#feedback-edit").hidden = false;
      $("#feedback-opt").hidden = sendFeedback.hidden = !checked.available;
      feedbackNote(checked.available ? "尚未发送。发送时 Google 可见网络请求的 IP 地址。" :
        "收件服务尚未开通，未发送。可以复制描述留存。");
      (checked.available ? allowFeedback : $("#feedback-copy")).focus();
    } catch (e) {
      if (id === reviewId) {
        feedbackNote(e.message || "本机检查失败，未发送。");
        preview.disabled = false;
      }
    }
  };
  allowFeedback.onchange = function () {
    sendFeedback.disabled = sending || !this.checked || !previewId || !reviewed ||
      reviewed !== description.value || reviewedSummary !== summary.textContent;
  };
  $("#feedback-copy").onclick = async function () {
    var id = reviewId;
    try {
      await navigator.clipboard.writeText(reviewed);
      if (id === reviewId) feedbackNote("已复制到剪贴板。");
    } catch (_) {
      if (id !== reviewId) return;
      description.select();
      feedbackNote("已选中描述，请按 Ctrl+C 复制。");
    }
  };
  sendFeedback.onclick = async function () {
    if (sending || this.disabled || this.hidden || !allowFeedback.checked ||
        !description.readOnly || !previewId || !reviewed || reviewed !== description.value ||
        reviewedSummary !== summary.textContent || summary.hidden) return;
    var id = ++reviewId;
    sending = true;
    this.disabled = true;
    allowFeedback.checked = false;
    $("#feedback-opt").hidden = $("#feedback-edit").hidden = $("#feedback-copy").hidden = true;
    feedbackNote("正在提交，请勿重复发送。关闭窗口不会撤回。");
    var status;
    try {
      var result = await api("/api/feedback/send", { description: reviewed, confirmed: true, preview_id: previewId });
      status = result.status;
    } catch (_) { status = "unknown"; }
    sending = false;
    if (id !== reviewId || !feedback.open) {
      if (feedback.open) feedbackNote(status === "sent" ? "上一条反馈已发送。" : "上一条反馈未确认送达。");
      return;
    }
    if (status === "sent") {
      description.value = "";
      editFeedback();
      feedbackNote("反馈已发送，感谢帮助排查。");
      description.focus();
    } else {
      this.hidden = true;
      $("#feedback-copy").hidden = $("#feedback-edit").hidden = false;
      feedbackNote(status === "busy" ? "提交过于频繁，未发送。请稍后重新预览。" :
        status === "expired" ? "预览已失效，未发送。请点「修改」重新检查。" :
        status === "offline" ? "收件服务未开通，未发送。可复制描述留存。" :
        status === "invalid" ? "描述未通过检查，请修改后重新预览。" :
        "未能确认送达。不会自动重试，请先复制留存。");
      $("#feedback-edit").focus();
    }
  };
  $$("[data-close-dialog]").forEach(function (button) {
    button.onclick = function () { button.closest("dialog").close(); };
  });
  document.addEventListener("keydown", function (event) {
    if (event.isComposing || event.repeat || !event.ctrlKey || event.altKey || event.key.toLowerCase() !== "k") return;
    event.preventDefault();
    openCommand(document.activeElement === document.body ? commandTrigger : document.activeElement);
  });

  /* ---------- 启动与事件绑定 ---------- */
  $("#ira-main").addEventListener("input", function (event) {
    draftRevision += 1;
    var el = event.target, panel = el.closest("[data-view-panel]");
    if (el.id && panel && ["ai", "pit", "tts"].indexOf(panel.dataset.viewPanel) >= 0 && !el.readOnly &&
        !["ira-tts-sample", "ira-vol", "ira-outdev2", "ira-tts-radiofx", "ira-radio-enabled", "ira-ov-layout", "ira-ai-model-select"].includes(el.id)) {
      if (el.id === "ira-tts-url") clearSecret("ira-tts-key");
      pendingDrafts[draftKey(el.id)] = el.value;
      setText("[data-savehint]", "有未保存的更改", panel);
      if (el.id.startsWith("ira-ai-")) refreshAiTest(panel);
      if (el.id.startsWith("ira-tts-")) refreshTtsTest(panel);
    }
  });

  function closeNav() {
    document.body.classList.remove("nav-open");
    $("#nav-toggle").setAttribute("aria-expanded", "false");
    $("#nav-toggle").setAttribute("aria-label", "打开导航");
    $("#ira-navigation").inert = matchMedia("(max-width:800px)").matches;
    $("#ira-main").inert = false;
    $("#nav-scrim").hidden = true;
  }
  $("#nav-toggle").onclick = function () {
    var open = !document.body.classList.contains("nav-open");
    document.body.classList.toggle("nav-open", open);
    this.setAttribute("aria-expanded", String(open));
    this.setAttribute("aria-label", open ? "关闭导航" : "打开导航");
    $("#nav-scrim").hidden = !open;
    $("#ira-navigation").inert = !open;
    $("#ira-main").inert = open;
    if (open) ($("[data-nav][aria-current]") || tabs[0]).focus();
  };
  matchMedia("(max-width:800px)").addEventListener("change", function (e) {
    if (!e.matches && document.body.classList.contains("nav-open")) {
      closeNav();
      $("[data-nav][aria-current]").focus();
    }
    $("#ira-navigation").inert = e.matches && !document.body.classList.contains("nav-open");
  });
  $("#nav-scrim").onclick = function () { closeNav(); $("#nav-toggle").focus(); };
  document.addEventListener("keydown", function (e) {
    if (!document.body.classList.contains("nav-open")) return;
    if (e.key === "Escape") {
      closeNav();
      $("#nav-toggle").focus();
    }
    if (e.key === "Tab") {
      var navTargets = [$("#nav-toggle")].concat($$("button", $("#ira-navigation")));
      var index = navTargets.indexOf(document.activeElement);
      var last = navTargets.length - 1;
      if (index < 0 || (e.shiftKey ? index === 0 : index === last)) {
        e.preventDefault();
        navTargets[e.shiftKey ? last : 0].focus();
      }
    }
  });
  $$("[data-go]").forEach(function (b) {
    b.onclick = function () {
      openOverlayOnLoad = b.hasAttribute("data-open-overlay");
      showView(b.dataset.go, true);
    };
  });
  $("#dismiss-error").onclick = function () { $("#ira-error").hidden = true; };
  $("#retry-connection").onclick = function () { poll(); };
  $("#stats-refresh").onclick = function () { loadStats(); };
  $("#ira-log-refresh").onclick = loadLog;
  $("#ira-log-search").oninput = renderLog;
  $("#ira-export-logs").onclick = async function () {
    var b = this; b.disabled = true; b.textContent = "导出中…";
    try {
      var r = await api("/api/export-logs", {});
      if (!r.ok) throw new Error(r.error || "导出失败");
      setText("#ira-export-status", "日志已保存到本机 " + r.path + "。分享前请先检查内容。");
    } catch (e) { reportError({ message: e.message || "导出失败" }); }
    finally { b.disabled = false; b.textContent = "导出日志"; }
  };
  $("#dashboard-listen").onclick = async function () {
    var b = this; b.disabled = true;
    var old = b.textContent;
    b.textContent = "处理中…";
    try {
      var want = !(window.__state && window.__state.ptt.running);
      var r = await api("/api/listen", { running: want });
      if (r && r.error) throw new Error(r.error);
      applyListenRunning(typeof r.running === "boolean" ? r.running : want);
    } catch (e) { reportError({ message: e.message || "切换监听失败" }); }
    finally {
      b.disabled = false;
      b.textContent = window.__state ? (window.__state.ptt.running ? "暂停监听" : "开启监听") : old;
      await poll();
    }
  };
  $("#window-close").onclick = openCloseDialog;
  $("#window-minimize").onclick = function () { if (window.pywebview) window.pywebview.api.minimize(); };

  bindDebug();
  paintIcons(document);
  showView(tabs.some(function (b) { return b.dataset.nav === location.hash.slice(1); }) ? location.hash.slice(1) : "dash");

  function syncServiceControls() {
    if (!serviceLost) {
      $$("[data-network-failed]").forEach(function (el) { el.disabled = false; delete el.dataset.networkFailed; });
      return;
    }
    var controls = "#dashboard-listen,#ira-listen-toggle,#ira-send,[data-q],#ira-export-logs,#stats-refresh," +
      "#ira-panel-asr :is(input,select,button),#ira-panel-tts :is(input,select,button)," +
      "#ira-panel-ai :is(input,select,button):not(#ira-go-tts),#ira-panel-pit :is(input,select,button)";
    $$(controls).forEach(function (el) {
      if (el.disabled) return;
      el.dataset.networkFailed = "1";
      el.disabled = true;
    });
  }
  function setServiceLost(failed) {
    if (failed === serviceLost) { syncServiceControls(); return; }
    if (failed && window.__state) {
      renderState(Object.assign({}, window.__state, { telemetry: { connected: false } }));
    }
    serviceLost = failed;
    $("#connection-lost").hidden = !failed;
    if (failed) {
      $("#ira-app").setAttribute("data-sim", "offline");
      $("#connection-notice").hidden = true;
      setText(".ira-session", "服务连接已断开");
      setText("[data-dashboard-subtitle]", "本地服务连接中断，恢复前暂不可操作。");
      setText("[data-ptt-label]", "状态未知");
      setText("[data-ptt-guide]", "等待重新连接");
      ["link", "mic", "ai", "tts"].forEach(function (k) { busSet(k, "off", "状态未知"); });
      invalidatePreview("服务已断开，重新连接后请再次预检。");
    } else {
      $("#ira-send").disabled = false;
      var tab = $("[data-nav][aria-current=page]");
      if (tab && ["asr", "tts", "ai", "pit"].includes(tab.dataset.nav)) loadSettings();
    }
    syncServiceControls();
  }

  var wheelRefreshAt = 0;
  async function refreshWheels() {
    var wheels;
    try { wheels = await api("/api/wheels"); }
    catch (e) { wheels = { wheel_error: "方向盘设备读取失败：" + e.message }; }
    var hint = $("#ira-wheel-devices");
    if (hint) hint.innerHTML = wheelDeviceText(wheels);
  }
  var pollGeneration = 0;
  async function poll() {
    var generation = ++pollGeneration, state;
    try { state = await api("/api/state"); }
    catch (e) { if (generation === pollGeneration) setServiceLost(true); return; }
    if (generation !== pollGeneration) return;
    renderState(state);
    paintIcons(document);
    if ($("#ira-tab-asr").getAttribute("aria-current") === "page" && Date.now() - wheelRefreshAt > 3000) {
      wheelRefreshAt = Date.now();
      refreshWheels();
    }
  }

  async function pollLoop() {
    try { await poll(); }
    catch (_) { setServiceLost(true); }
    finally { setTimeout(pollLoop, 900); }
  }
  pollLoop();
})();
