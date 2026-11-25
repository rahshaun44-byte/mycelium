// Athena Pocket v2 client. Relative URLs only: served under /pocket/ on the tailnet and at / on loopback.
(function () {
  "use strict";
  if (!location.pathname.endsWith("/")) { location.replace(location.pathname + "/" + location.search); return; }

  // ---- basics ------------------------------------------------------------------------
  const $ = (id) => document.getElementById(id);
  const store = {
    get(k, d) { try { const v = localStorage.getItem("pocket." + k); return v === null ? d : v; } catch (_) { return d; } },
    set(k, v) { try { localStorage.setItem("pocket." + k, v); } catch (_) { /* private mode */ } },
  };
  const state = {
    owner: false, mode: store.get("mode", "athena") === "quick" ? "quick" : "athena",
    threadId: null, threadTitle: null, busy: false, abort: null, view: "chat", item: null, skipped: new Set(),
  };

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function buzz() { try { navigator.vibrate && navigator.vibrate(10); } catch (_) { /* optional */ } }
  let toastTimer;
  function toast(msg) {
    const t = $("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 2200);
  }
  async function api(path, body, method) {
    const opts = { method: method || (body === undefined ? "GET" : "POST"), headers: {} };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const res = await fetch(path, opts);
    let data = {};
    try { data = await res.json(); } catch (_) { data = {}; }
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    return data;
  }
  async function streamNdjson(path, body, onEvent, signal) {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), signal });
    if (!res.ok) {
      let d = {}; try { d = await res.json(); } catch (_) { d = {}; }
      throw new Error(d.detail || ("HTTP " + res.status));
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
        if (line) onEvent(JSON.parse(line));
      }
    }
    if (buf.trim()) onEvent(JSON.parse(buf));
  }
  function ago(iso) {
    const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " d ago";
  }

  // ---- markdown (safe subset, built from DOM nodes, never innerHTML) -------------------
  const LIST_RE = /^\s*([-*•]|\d+[.)])\s+/;
  function appendText(parent, text) {
    text.split("\n").forEach((p, i) => { if (i) parent.appendChild(el("br")); if (p) parent.appendChild(document.createTextNode(p)); });
  }
  function inline(parent, text) {
    const re = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) appendText(parent, text.slice(last, m.index));
      if (m[1]) parent.appendChild(el("code", "", m[1].slice(1, -1)));
      else if (m[2]) parent.appendChild(el("strong", "", m[2].slice(2, -2)));
      else { const a = el("a", "", m[3]); a.href = m[4]; a.target = "_blank"; a.rel = "noopener noreferrer"; parent.appendChild(a); }
      last = re.lastIndex;
    }
    if (last < text.length) appendText(parent, text.slice(last));
  }
  function codeBlock(code) {
    const pre = el("pre"); pre.appendChild(el("code", "", code));
    const b = el("button", "copy", "Copy"); b.type = "button";
    b.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(code); b.textContent = "Copied"; setTimeout(() => (b.textContent = "Copy"), 1200); }
      catch (_) { toast("Copy not allowed here"); }
    });
    pre.appendChild(b);
    return pre;
  }
  function markdown(text) {
    const frag = document.createDocumentFragment();
    const lines = text.replace(/\r/g, "").split("\n");
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (/^```/.test(line.trim())) {
        const buf = []; i++;
        while (i < lines.length && !/^```\s*$/.test(lines[i].trim())) { buf.push(lines[i]); i++; }
        i++; frag.appendChild(codeBlock(buf.join("\n"))); continue;
      }
      if (!line.trim()) { i++; continue; }
      const h = line.match(/^#{1,6}\s+(.*)$/);
      if (h) { const e = el("h3"); inline(e, h[1]); frag.appendChild(e); i++; continue; }
      if (LIST_RE.test(line)) {
        const list = el(/^\s*\d/.test(line) ? "ol" : "ul");
        while (i < lines.length && LIST_RE.test(lines[i])) { const li = el("li"); inline(li, lines[i].replace(LIST_RE, "")); list.appendChild(li); i++; }
        frag.appendChild(list); continue;
      }
      const buf = [line]; i++;
      while (i < lines.length && lines[i].trim() && !/^```/.test(lines[i].trim()) && !/^#{1,6}\s/.test(lines[i]) && !LIST_RE.test(lines[i])) { buf.push(lines[i]); i++; }
      const p = el("p"); inline(p, buf.join("\n")); frag.appendChild(p);
    }
    return frag;
  }

  // ---- layout: views, drawer, modes ---------------------------------------------------
  const main = $("main"), log = $("log");
  function setTitle() {
    $("title").textContent = state.view === "chat" ? (state.threadTitle || "New conversation")
      : state.view === "do" ? "Do" : "Train Athena";
  }
  function show(view) {
    state.view = view;
    for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-selected", String(b.dataset.view === view));
    for (const v of ["chat", "do", "train"]) $("v-" + v).hidden = v !== view;
    $("composerwrap").hidden = view !== "chat";
    $("modes").style.visibility = view === "chat" ? "visible" : "hidden";
    setTitle();
    store.set("view", view);
    if (view === "do") loadDo();
    if (view === "train") loadNext();
    main.scrollTop = view === "chat" ? main.scrollHeight : 0;
  }
  for (const b of document.querySelectorAll("nav button")) b.addEventListener("click", () => { buzz(); show(b.dataset.view); });
  function drawer(open) { $("app").classList.toggle("drawer", open); if (open) loadThreads(); }
  $("menu").addEventListener("click", () => { buzz(); drawer(true); });
  $("scrim").addEventListener("click", () => drawer(false));

  const STARTERS = {
    athena: [
      ["How does the seal protect the engine?", "Provenance and QF-PRODUCTION-01"],
      ["What happens when a Kafka pulse fails to store?", "Telemetry pipeline"],
      ["Why can't Ghost mint an allow?", "Admission and policy"],
      ["What does the training cycle do each night?", "AI lab"],
    ],
    quick: [
      ["Help me plan my day around QuantumFlex work", "Planning"],
      ["Explain the difference between a seal and a provenance gate", "Concepts"],
      ["Draft a short status update for today", "Writing"],
      ["What should I check if Athena feels slow?", "Troubleshooting"],
    ],
  };
  function setMode(mode) {
    state.mode = mode; store.set("mode", mode);
    for (const b of $("modes").querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
    $("q").placeholder = mode === "athena" ? "Ask Athena about QuantumFlex" : "Message Quick";
    $("hello-sub").textContent = mode === "athena"
      ? "Athena answers from your QuantumFlex documents and shows her sources."
      : "Quick is a fast assistant that remembers this conversation. It cannot change anything.";
    const s = $("starters"); s.replaceChildren();
    for (const [text, hint] of STARTERS[mode]) {
      const b = el("button"); b.type = "button"; b.append(text, el("small", "", hint));
      b.addEventListener("click", () => send(text)); s.appendChild(b);
    }
  }
  for (const b of $("modes").querySelectorAll("button")) b.addEventListener("click", () => { buzz(); setMode(b.dataset.mode); });

  // ---- threads ------------------------------------------------------------------------
  async function loadThreads() {
    const box = $("threads");
    if (!state.owner) { box.replaceChildren(el("div", "side-empty", "Conversations are saved when you open Pocket through your tailnet link.")); return; }
    try {
      const { threads } = await api("api/threads");
      box.replaceChildren();
      if (!threads.length) { box.appendChild(el("div", "side-empty", "No conversations yet.")); return; }
      for (const t of threads) {
        const row = el("div", "thread" + (t.id === state.threadId ? " on" : ""));
        row.setAttribute("role", "button"); row.tabIndex = 0;
        const txt = el("div", "t");
        txt.append(el("b", "", t.title || "Untitled"), el("small", "", (t.mode === "quick" ? "Quick" : "Athena") + " · " + ago(t.updated)));
        const del = el("button", "del", "✕"); del.type = "button"; del.setAttribute("aria-label", "Delete conversation");
        del.addEventListener("click", (e) => {
          e.stopPropagation();
          confirmSheet("Delete this conversation?", t.title || "Untitled", "Delete", async () => {
            await api("api/threads/" + t.id, undefined, "DELETE");
            if (t.id === state.threadId) newThread();
            loadThreads();
          });
        });
        row.append(txt, del);
        const open = () => { openThread(t.id); drawer(false); };
        row.addEventListener("click", open);
        row.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
        box.appendChild(row);
      }
    } catch (err) { box.replaceChildren(el("div", "side-empty", "Couldn't load: " + err.message)); }
  }
  function newThread() {
    if (state.abort) state.abort.abort();
    state.threadId = null; state.threadTitle = null;
    log.replaceChildren(); $("hello").hidden = false;
    history.replaceState(null, "", location.pathname);
    show("chat"); drawer(false); q.focus();
    if (window.matchMedia("(min-width: 900px)").matches) loadThreads();
  }
  $("newchat").addEventListener("click", () => { buzz(); newThread(); });
  $("newtop").addEventListener("click", () => { buzz(); newThread(); });

  async function openThread(id) {
    try {
      const { thread, messages } = await api("api/threads/" + encodeURIComponent(id));
      state.threadId = thread.id; state.threadTitle = thread.title;
      if (thread.mode) setMode(thread.mode);
      log.replaceChildren(); $("hello").hidden = messages.length > 0;
      for (const m of messages) {
        if (m.role === "user") log.appendChild(userTurn(m.text));
        else log.appendChild(aiTurn({ text: m.text, sources: m.sources, mode: m.mode, exchangeId: m.exchange_id, error: m.error }).root);
      }
      history.replaceState(null, "", "?t=" + thread.id);
      show("chat");
      if (window.matchMedia("(min-width: 900px)").matches) loadThreads();
    } catch (err) { toast("Couldn't open: " + err.message); }
  }

  // ---- chat ---------------------------------------------------------------------------
  const q = $("q"), sendBtn = $("send");
  function grow() { q.style.height = "auto"; q.style.height = Math.min(q.scrollHeight, window.innerHeight * 0.34) + "px"; }
  function syncSend() {
    sendBtn.disabled = !state.busy && !q.value.trim();
    sendBtn.classList.toggle("stop", state.busy);
    sendBtn.textContent = state.busy ? "■" : "↑";
    sendBtn.setAttribute("aria-label", state.busy ? "Stop" : "Send");
  }
  q.addEventListener("input", () => { grow(); syncSend(); });
  q.addEventListener("keydown", (e) => {
    // Desktop: Enter sends, Shift+Enter new line. Phone: Enter is a new line; tap ↑ to send.
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && window.matchMedia("(min-width: 900px)").matches) {
      e.preventDefault(); $("composer").requestSubmit();
    }
  });
  $("composer").addEventListener("submit", (e) => {
    e.preventDefault();
    if (state.busy) { if (state.abort) state.abort.abort(); return; }
    send(q.value);
  });
  function nearBottom() { return main.scrollHeight - main.scrollTop - main.clientHeight < 160; }
  function scrollDown(force) { if (force || nearBottom()) main.scrollTop = main.scrollHeight; }

  function userTurn(text) { const t = el("div", "turn"); t.appendChild(el("div", "bubble-me", text)); return t; }
  function aiTurn(opts) {
    const root = el("div", "turn ai");
    root.appendChild(el("div", "who", opts.mode === "quick" ? "Quick" : "Athena"));
    const body = el("div", "md");
    root.appendChild(body);
    const turn = {
      root, body,
      setText(text, streaming) {
        body.replaceChildren(markdown(text));
        if (streaming) {
          const last = body.lastElementChild;
          (last && last.tagName !== "PRE" ? last : body).appendChild(el("span", "caret"));
        }
      },
      finish(o) {
        if (o.sources && o.sources.length) {
          const s = el("div", "sources");
          for (const src of o.sources) s.appendChild(el("span", "", src.split("/").pop()));
          root.appendChild(s);
        }
        if (o.error) root.appendChild(el("div", "err", "Stopped: " + o.error));
        root.appendChild(toolsRow(o));
      },
    };
    if (opts.text !== undefined) { turn.setText(opts.text || "", false); turn.finish(opts); }
    return turn;
  }
  function toolsRow(o) {
    const row = el("div", "tools");
    const mk = (label, title) => { const b = el("button", "", label); b.type = "button"; b.title = title; b.setAttribute("aria-label", title); row.appendChild(b); return b; };
    const copy = mk("⧉", "Copy answer");
    copy.addEventListener("click", async () => {
      const t = row.parentElement.querySelector(".md").innerText;
      try { await navigator.clipboard.writeText(t); toast("Copied"); } catch (_) { toast("Copy not allowed here"); }
    });
    if (o.exchangeId) {
      const up = mk("👍", "Good answer"), down = mk("👎", "Wrong or unhelpful"), fix = mk("✏️", "Correct this answer");
      const rate = async (rating, correction) => {
        try {
          await api("api/feedback", { exchange_id: o.exchangeId, rating, correction });
          up.classList.toggle("on", rating === "up"); down.classList.toggle("on", rating === "down");
          toast(correction ? "Fix saved for training" : rating === "up" ? "Marked good — it becomes a test" : "Marked off");
        } catch (err) { toast("Not saved: " + err.message); }
      };
      const openFix = () => {
        if (row.parentElement.querySelector(".fix")) return;
        const wrap = el("div", "fix");
        const ta = el("textarea"); ta.rows = 3; ta.placeholder = "What should the answer have said?";
        const save = el("button", "bigbtn", "Save fix"); save.type = "button"; save.style.minHeight = "46px";
        save.addEventListener("click", async () => {
          if (!ta.value.trim()) return;
          await rate("down", ta.value.trim());
          wrap.replaceWith(el("div", "notice", "✓ Saved as a proposed correction. You approve it before Athena trusts it."));
        });
        wrap.append(ta, save); row.after(wrap); ta.focus();
      };
      up.addEventListener("click", () => { buzz(); rate("up"); });
      down.addEventListener("click", () => { buzz(); rate("down"); openFix(); });
      fix.addEventListener("click", () => { buzz(); openFix(); });
    }
    if (o.ms) row.appendChild(el("span", "time", (o.ms / 1000).toFixed(1) + " s"));
    return row;
  }

  async function send(text) {
    text = (text || "").trim();
    if (!text || state.busy) return;
    if (!state.owner) { toast("Open Pocket through your tailnet link to chat"); return; }
    buzz();
    state.busy = true; syncSend();
    $("hello").hidden = true;
    q.value = ""; grow();
    log.appendChild(userTurn(text));
    const turn = aiTurn({ mode: state.mode });
    const thinking = el("div", "thinking");
    const label = el("span", "", state.mode === "athena" ? "Searching your documents…" : "Thinking…");
    thinking.append(el("span", "spinner"), label);
    turn.body.appendChild(thinking);
    log.appendChild(turn.root); scrollDown(true);

    const started = performance.now();
    let answer = "", meta = {}, done = null, err = null, raf = 0;
    const paint = () => { raf = 0; turn.setText(answer, true); scrollDown(); };
    state.abort = new AbortController();
    try {
      await streamNdjson("api/chat/stream", { text, mode: state.mode, thread_id: state.threadId }, (ev) => {
        if (ev.type === "thread") {
          if (!state.threadId) {
            state.threadId = ev.id; state.threadTitle = text.slice(0, 60); setTitle();
            history.replaceState(null, "", "?t=" + ev.id);
          }
        } else if (ev.type === "meta") { meta = ev; label.textContent = "Writing…"; }
        else if (ev.type === "token") { answer += ev.text; if (!raf) raf = requestAnimationFrame(paint); }
        else if (ev.type === "done") done = ev;
        else if (ev.type === "error") err = ev.error;
      }, state.abort.signal);
    } catch (e) {
      err = e.name === "AbortError" ? "you stopped it" : e.message;
    } finally {
      if (raf) cancelAnimationFrame(raf);
      turn.setText(answer || (err ? "" : "(no answer)"), false);
      turn.finish({ sources: meta.sources, error: err, exchangeId: done && done.exchange_id, ms: performance.now() - started });
      state.busy = false; state.abort = null; syncSend(); scrollDown();
      if (err && !answer) { q.value = text; grow(); syncSend(); }
      if (window.matchMedia("(min-width: 900px)").matches) loadThreads();
    }
  }

  // ---- confirm sheet ------------------------------------------------------------------
  let sheetAction = null;
  function confirmSheet(title, body, yesLabel, action) {
    $("sheet-title").textContent = title; $("sheet-body").textContent = body; $("sheet-yes").textContent = yesLabel;
    sheetAction = action; $("sheet").classList.add("show"); $("sheet-yes").focus();
  }
  function closeSheet() { $("sheet").classList.remove("show"); sheetAction = null; }
  $("sheet-no").addEventListener("click", closeSheet);
  $("sheet").addEventListener("click", (e) => { if (e.target === $("sheet")) closeSheet(); });
  $("sheet-yes").addEventListener("click", async () => {
    const a = sheetAction; closeSheet(); buzz();
    if (a) { try { await a(); } catch (err) { toast(err.message); } }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeSheet(); drawer(false); } });

  // ---- do -----------------------------------------------------------------------------
  async function loadDo() {
    const box = $("services");
    if (!state.owner) { box.replaceChildren(el("div", "notice", "Open Pocket through your tailnet link to use Do.")); return; }
    try {
      const cat = await api("api/actions");
      box.replaceChildren();
      for (const s of cat.services) {
        const row = el("div", "svc");
        const name = el("span"); name.append(el("span", "dot " + (s.state === "active" ? "ok" : "bad")), s.label, " ", el("small", "", s.state));
        const b = el("button", "", "Restart"); b.type = "button";
        b.addEventListener("click", () => confirmSheet("Restart " + s.label + "?",
          "It will be unavailable for a few seconds" + (s.unit === "qf-bot" ? " (the cockpit can take up to 90 s)." : "."), "Restart", async () => {
            const r = await api("api/actions/restart", { target: s.unit });
            toast(r.ok ? s.label + ": restart requested" : "Failed: " + r.detail);
            setTimeout(loadDo, 4000);
          }));
        row.append(name, b); box.appendChild(row);
      }
    } catch (err) { box.replaceChildren(el("div", "notice", "Couldn't load services: " + err.message)); }
  }
  $("health").addEventListener("click", async () => {
    buzz();
    const b = $("health"), box = $("checks");
    if (!state.owner) { toast("Open Pocket through your tailnet link to use Do"); return; }
    b.disabled = true; b.textContent = "Checking…";
    try {
      const r = await api("api/actions/health", {});
      box.replaceChildren();
      for (const c of r.checks) {
        const row = el("div", "check");
        const txt = el("div"); txt.append(el("b", "", c.name), el("small", "", c.detail));
        row.append(el("span", "s", c.ok ? "✅" : "⚠️"), txt);
        box.appendChild(row);
      }
      b.textContent = r.ok ? "All clear · run again" : "Needs attention · run again";
    } catch (err) { box.replaceChildren(el("div", "notice", err.message)); b.textContent = "Run health check"; }
    finally { b.disabled = false; }
  });
  $("trainnow").addEventListener("click", () => confirmSheet("Run the training cycle now?",
    "Applies your verdicts, turns your 👍 into tests and scores Athena. Takes about a minute.", "Run", async () => {
      const r = await api("api/actions/training", {}); toast(r.ok ? "Training started" : "Failed: " + r.detail);
    }));

  // ---- train --------------------------------------------------------------------------
  async function loadImpact() {
    const box = $("impact");
    try {
      const s = await api("api/training/status");
      const r = s.ratings, c = s.last_cycle;
      box.replaceChildren();
      const line = el("div");
      line.append("Your training so far: ", el("b", "", String(s.verdicts)), " verdicts, ", el("b", "", String(r.up)), " 👍, ",
        el("b", "", String(r.fixes)), " fixes, ", el("b", "", String(r.down)), " 👎");
      box.appendChild(line);
      box.classList.toggle("bad", !!(c && c.ok === false));
      if (!c) box.appendChild(el("div", "", "The daily check at 04:00 turns these into tests Athena is scored on."));
      else if (c.ok === false) box.appendChild(el("div", "", "Last daily check failed " + ago(c.ran_at) + ": " + (c.error || "unknown error")));
      else {
        const v = (c.scores || {}).eval_v4, p = (c.scores || {}).phone;
        let t = "Last check " + ago(c.ran_at) + ": right document first " + Math.round(100 * v["hit@1"]) + "% of " + v.n + " questions";
        if (p) t += "; your 👍 questions " + Math.round(100 * p["hit@1"]) + "% of " + p.n;
        box.appendChild(el("div", "", t + "."));
      }
      box.hidden = false;
    } catch (_) { box.hidden = true; }
  }
  // Your ✏️ fixes: approve or reject here; you add approved ones to Athena on the Yoga
  // (scripts/athena_apply_fixes.py), because only you, as rocky, may write the registry.
  const FIX_STATE = {
    pending: "Waiting for your decision",
    approved: "Approved · add it on the Yoga: scripts/athena_apply_fixes.py",
    rejected: "Rejected · Athena won't use it",
    applied: "In Athena and the correction registry",
  };
  async function loadFixes() {
    const wrap = $("fixwrap"), box = $("fixes");
    if (!state.owner) { wrap.hidden = true; return; }
    try {
      const r = await api("api/fixes");
      box.replaceChildren(...r.fixes.map(fixCard));
      wrap.hidden = r.fixes.length === 0;
    } catch (_) { wrap.hidden = true; }
  }
  function fixCard(f) {
    const c = el("div", "card fixcard");
    c.appendChild(el("span", "tag", f.state === "pending" ? "needs you" : f.state));
    c.appendChild(el("div", "q", f.question));
    const was = el("div", "expect"); was.appendChild(el("b", "", "Athena said")); was.appendChild(document.createTextNode(f.answer_was || "")); c.appendChild(was);
    const fix = el("div", "expect"); fix.appendChild(el("b", "", "Your fix")); fix.appendChild(document.createTextNode(f.correction)); c.appendChild(fix);
    c.appendChild(el("div", "agent", FIX_STATE[f.state] || f.state));
    if (f.state === "applied") return c;
    const acts = el("div", "actions");
    const yes = el("button", "yes", f.state === "approved" ? "✓ Approved" : "✓ Approve");
    const no = el("button", "", f.state === "rejected" ? "✗ Rejected" : "✗ Reject");
    for (const b of [yes, no]) b.type = "button";
    yes.disabled = f.state === "approved"; no.disabled = f.state === "rejected";
    acts.append(yes, no); c.appendChild(acts);
    async function decide(decision) {
      buzz(); yes.disabled = no.disabled = true;
      try {
        await api("api/fixes/" + encodeURIComponent(f.exchange_id), { decision, content_sha256: f.content_sha256 });
        toast(decision === "approve" ? "Approved · add it on the Yoga" : "Rejected"); loadFixes();
      } catch (err) { toast(err.message); loadFixes(); }
    }
    yes.addEventListener("click", () => decide("approve"));
    no.addEventListener("click", () => decide("reject"));
    return c;
  }
  async function loadNext() {
    loadImpact();
    loadFixes();
    const wrap = $("cardwrap");
    try {
      const r = await api("api/review/next?skip=" + encodeURIComponent([...state.skipped].join(",")));
      const p = r.progress;
      $("bar").style.width = (p.total ? (100 * p.owner_reviewed / p.total) : 0) + "%";
      $("count").textContent = p.owner_reviewed + " of " + p.total + " judged by you";
      state.item = r.item;
      wrap.replaceChildren(r.item ? card(r.item) : doneCard());
    } catch (err) { wrap.replaceChildren(el("div", "notice", "Couldn't load questions: " + err.message)); }
  }
  function doneCard() {
    const d = el("div", "done"); d.appendChild(el("h2", "", "All questions judged 🎉"));
    d.appendChild(el("p", "", "The nightly cycle rebuilds the eval set from your verdicts.")); return d;
  }
  function card(it) {
    const c = el("div", "card");
    c.appendChild(el("span", "tag", it.id)); if (it.kind) c.appendChild(el("span", "tag", it.kind));
    c.appendChild(el("div", "q", it.question));
    const exp = el("div", "expect"); exp.appendChild(el("b", "", "Athena should"));
    exp.appendChild(document.createTextNode(it.expected_behavior === "refuse"
      ? "Say she doesn't know (the answer isn't in her documents)."
      : "Answer from: " + (it.expected_sources || []).map((s) => s.split("/").pop()).join(", ")));
    c.appendChild(exp);
    for (const [src, text] of Object.entries(it.previews || {})) {
      const d = el("details"); d.appendChild(el("summary", "", "Peek at " + src.split("/").pop())); d.appendChild(el("pre", "", text)); c.appendChild(d);
    }
    if (it.agent_verdict) {
      const a = it.agent_verdict;
      c.appendChild(el("div", "agent" + (a.verdict === "flag" ? " flag" : ""),
        "An agent " + (a.verdict === "flag" ? "flagged" : "approved") + " this" + (a.note ? ": " + a.note : "") + ". Your call counts, not theirs."));
    }
    const note = el("input", "note"); note.type = "text"; note.placeholder = "Optional note"; note.setAttribute("aria-label", "Optional note");
    c.appendChild(note);
    const acts = el("div", "actions");
    const yes = el("button", "yes", "✓ Looks right"), flag = el("button", "", "⚑ Wrong source");
    const beh = el("button", "", it.expected_behavior === "refuse" ? "↺ Should answer" : "↺ Should refuse");
    const skip = el("button", "skip", "Skip for now");
    for (const b of [yes, flag, beh, skip]) b.type = "button";
    acts.append(yes, flag, beh, skip); c.appendChild(acts);
    async function verdict(v) {
      buzz(); for (const b of [yes, flag, beh]) b.disabled = true;
      try {
        await api("api/review/" + encodeURIComponent(it.id), { verdict: v, note: note.value });
        state.skipped.delete(it.id);
        toast({ approve: "Approved", flag: "Flagged", wrong_behavior: "Behaviour corrected" }[v]); loadNext();
      } catch (err) { for (const b of [yes, flag, beh]) b.disabled = false; toast(err.message); }
    }
    if (!state.owner) { c.appendChild(el("div", "notice", "Open Pocket through your tailnet link to record verdicts.")); for (const b of [yes, flag, beh]) b.disabled = true; }
    yes.addEventListener("click", () => verdict("approve"));
    flag.addEventListener("click", () => verdict("flag"));
    beh.addEventListener("click", () => verdict("wrong_behavior"));
    skip.addEventListener("click", () => { buzz(); state.skipped.add(it.id); toast("Skipped"); loadNext(); });
    return c;
  }

  // ---- boot ---------------------------------------------------------------------------
  (async function boot() {
    setMode(state.mode); syncSend();
    try { const me = await api("api/me"); state.owner = !!me.owner; $("dot").className = "dot ok"; }
    catch (_) { $("dot").className = "dot bad"; }
    const params = new URLSearchParams(location.search);
    if (params.get("t") && state.owner) { await openThread(params.get("t")); return; }
    const tab = params.get("tab");
    show(tab === "do" || tab === "train" ? tab : "chat");
    if (window.matchMedia("(min-width: 900px)").matches) loadThreads();
  })();
})();
