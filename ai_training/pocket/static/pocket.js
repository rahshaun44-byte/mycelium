// Athena Pocket client. Relative URLs only: the page is served under /pocket/ on the tailnet
// and at / on loopback.
(function () {
  "use strict";
  if (!location.pathname.endsWith("/")) { location.replace(location.pathname + "/" + location.search); return; }

  const $ = (id) => document.getElementById(id);
  const state = { owner: false, busy: false, item: null, skipped: new Set() };

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function buzz() { try { navigator.vibrate && navigator.vibrate(12); } catch (_) { /* optional */ } }
  let toastTimer;
  function toast(msg) {
    const t = $("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 1800);
  }
  async function api(path, body) {
    const opts = body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    };
    const res = await fetch(path, opts);
    let data = {};
    try { data = await res.json(); } catch (_) { data = {}; }
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    return data;
  }

  // ---- tabs ------------------------------------------------------------------------
  function show(view) {
    for (const b of document.querySelectorAll("nav button")) b.setAttribute("aria-selected", String(b.dataset.view === view));
    $("ask").hidden = view !== "ask";
    $("train").hidden = view !== "train";
    $("composer").hidden = view !== "ask";
    $("title").textContent = view === "ask" ? "Ask Athena" : "Train Athena";
    try { localStorage.setItem("pocket.view", view); } catch (_) { /* private mode */ }
    if (view === "train" && !state.item) loadNext();
  }
  for (const b of document.querySelectorAll("nav button")) b.addEventListener("click", () => { buzz(); show(b.dataset.view); });

  // ---- ask -------------------------------------------------------------------------
  const q = $("q"), send = $("send"), log = $("log"), main = document.querySelector("main");
  function grow() { q.style.height = "auto"; q.style.height = Math.min(q.scrollHeight, window.innerHeight * 0.3) + "px"; }
  q.addEventListener("input", () => { send.disabled = !q.value.trim() || state.busy; grow(); });
  q.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("composer").requestSubmit(); }
  });
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); ask(q.value); });
  for (const b of $("suggest").querySelectorAll("button")) b.addEventListener("click", () => ask(b.textContent));

  function scrollDown() { main.scrollTop = main.scrollHeight; }

  async function ask(text) {
    text = (text || "").trim();
    if (!text || state.busy) return;
    state.busy = true; send.disabled = true; buzz();
    $("empty").hidden = true;
    log.appendChild(el("div", "msg me", text));
    q.value = ""; grow();
    const pending = el("div", "msg ai thinking", "Athena is thinking…");
    log.appendChild(pending); scrollDown();
    const started = Date.now();
    const tick = setInterval(() => {
      pending.textContent = "Athena is thinking… " + Math.round((Date.now() - started) / 1000) + " s";
    }, 1000);
    try {
      const r = await api("api/ask", { question: text });
      pending.replaceWith(answerBubble(r));
    } catch (err) {
      pending.replaceWith(el("div", "msg err", "Couldn't reach Athena: " + err.message + ". Tap send to try again."));
      q.value = text; grow();
    } finally {
      clearInterval(tick); state.busy = false; send.disabled = !q.value.trim(); scrollDown();
    }
  }

  function answerBubble(r) {
    const box = el("div", "msg ai");
    box.appendChild(el("div", "", r.answer || "(no answer)"));
    if (r.sources && r.sources.length) {
      const s = el("div", "sources");
      for (const src of r.sources) s.appendChild(el("span", "", src.split("/").pop()));
      box.appendChild(s);
    }
    const rate = el("div", "rate");
    const up = el("button", "", "👍 Good"), down = el("button", "", "👎 Off"), fix = el("button", "", "✏️ Fix");
    for (const b of [up, down, fix]) b.type = "button";
    rate.append(up, down, fix);
    box.appendChild(rate);

    async function send(rating, correction) {
      try {
        await api("api/feedback", { exchange_id: r.exchange_id, rating, correction });
        up.classList.toggle("on", rating === "up");
        down.classList.toggle("on", rating === "down");
        toast(correction ? "Fix saved for training" : rating === "up" ? "Marked good" : "Marked off — thanks");
      } catch (err) { toast("Not saved: " + err.message); }
    }
    up.addEventListener("click", () => { buzz(); send("up"); });
    down.addEventListener("click", () => { buzz(); send("down"); openFix(); });
    fix.addEventListener("click", () => { buzz(); openFix(); });
    function openFix() {
      if (box.querySelector(".fix")) return;
      const wrap = el("div", "fix");
      const ta = el("textarea"); ta.placeholder = "What should Athena have said?"; ta.setAttribute("aria-label", "Correct answer");
      const save = el("button", "send", "Save fix"); save.type = "button"; save.style.marginTop = "8px"; save.style.minHeight = "44px"; save.style.width = "100%";
      save.addEventListener("click", async () => {
        if (!ta.value.trim()) return;
        await send("down", ta.value.trim());
        wrap.replaceWith(el("div", "sources", "✓ Fix saved as a proposal for the AI lab"));
      });
      wrap.append(ta, save); box.appendChild(wrap); ta.focus();
    }
    return box;
  }

  // ---- train -----------------------------------------------------------------------
  const WHY = {
    approve: "Approved", flag: "Flagged", wrong_behavior: "Behaviour corrected",
  };

  function ago(iso) {
    const h = Math.round((Date.now() - Date.parse(iso)) / 3600000);
    return h < 1 ? "under an hour ago" : h < 48 ? h + " h ago" : Math.round(h / 24) + " days ago";
  }
  async function loadImpact() {
    const box = $("impact");
    try {
      const s = await api("api/training/status");
      const r = s.ratings, c = s.last_cycle;
      box.replaceChildren();
      const line = el("div");
      line.append("Your training so far: ", el("b", "", String(s.verdicts)), " verdicts, ",
        el("b", "", String(r.up)), " 👍, ", el("b", "", String(r.fixes)), " fixes, ", el("b", "", String(r.down)), " 👎");
      box.appendChild(line);
      box.classList.toggle("bad", !!(c && c.ok === false));
      if (!c) {
        box.appendChild(el("div", "", "Daily check runs at 04:00 and turns these into tests Athena is scored on."));
      } else if (c.ok === false) {
        box.appendChild(el("div", "", "Last daily check failed " + ago(c.ran_at) + ": " + (c.error || "unknown error")));
      } else {
        const v = (c.scores || {}).eval_v4, p = (c.scores || {}).phone;
        let t = "Last daily check " + ago(c.ran_at) + ": right document first " + Math.round(100 * v["hit@1"]) + "% of " + v.n + " questions";
        if (p) t += "; your 👍 questions " + Math.round(100 * p["hit@1"]) + "% of " + p.n;
        box.appendChild(el("div", "", t + "."));
      }
      box.hidden = false;
    } catch (_) { box.hidden = true; }
  }

  async function loadNext() {
    const wrap = $("cardwrap");
    loadImpact();
    try {
      const r = await api("api/review/next?skip=" + encodeURIComponent([...state.skipped].join(",")));
      const p = r.progress;
      $("bar").style.width = (p.total ? (100 * p.owner_reviewed / p.total) : 0) + "%";
      $("count").textContent = p.owner_reviewed + " of " + p.total + " judged by you";
      state.item = r.item;
      wrap.replaceChildren(r.item ? card(r.item) : doneCard());
    } catch (err) {
      wrap.replaceChildren(el("div", "notice", "Couldn't load questions: " + err.message));
    }
  }

  function doneCard() {
    const d = el("div", "done");
    d.appendChild(el("strong", "", "All questions judged 🎉"));
    d.appendChild(document.createTextNode("Your verdicts are in. The AI lab can rebuild the eval set from them."));
    return d;
  }

  function card(it) {
    const c = el("div", "card");
    c.appendChild(el("span", "tag", it.id));
    if (it.kind) c.appendChild(el("span", "tag", it.kind));
    c.appendChild(el("div", "q", it.question));

    const exp = el("div", "expect");
    exp.appendChild(el("b", "", "Athena should"));
    if (it.expected_behavior === "refuse") {
      exp.appendChild(document.createTextNode("Say she doesn't know (the answer isn't in her documents)."));
    } else {
      exp.appendChild(document.createTextNode("Answer from: " + (it.expected_sources || []).map((s) => s.split("/").pop()).join(", ")));
    }
    c.appendChild(exp);

    for (const [src, text] of Object.entries(it.previews || {})) {
      const d = el("details");
      d.appendChild(el("summary", "", "Peek at " + src.split("/").pop()));
      d.appendChild(el("pre", "", text));
      c.appendChild(d);
    }
    if (it.agent_verdict) {
      const a = it.agent_verdict;
      c.appendChild(el("div", "agent" + (a.verdict === "flag" ? " flag" : ""),
        "An agent " + (a.verdict === "flag" ? "flagged" : "approved") + " this" + (a.note ? ": " + a.note : "") + ". Your call counts, not theirs."));
    }

    const note = el("input", "note"); note.placeholder = "Optional note"; note.setAttribute("aria-label", "Optional note");
    c.appendChild(note);

    const acts = el("div", "actions");
    const yes = el("button", "yes", "✓ Looks right");
    const flag = el("button", "", "⚑ Wrong source");
    const beh = el("button", "", it.expected_behavior === "refuse" ? "↺ Should answer" : "↺ Should refuse");
    const skip = el("button", "skip", "Skip for now");
    for (const b of [yes, flag, beh, skip]) b.type = "button";
    acts.append(yes, flag, beh, skip);
    c.appendChild(acts);

    async function verdict(v) {
      buzz();
      for (const b of [yes, flag, beh]) b.disabled = true;
      try {
        await api("api/review/" + encodeURIComponent(it.id), { verdict: v, note: note.value });
        state.skipped.delete(it.id);
        toast(WHY[v]);
        loadNext();
      } catch (err) {
        for (const b of [yes, flag, beh]) b.disabled = false;
        toast(err.message);
      }
    }
    if (!state.owner) {
      c.appendChild(el("div", "notice", "Open this through your Pixel's tailnet link to record verdicts. Here you can only look."));
      for (const b of [yes, flag, beh]) b.disabled = true;
    }
    yes.addEventListener("click", () => verdict("approve"));
    flag.addEventListener("click", () => verdict("flag"));
    beh.addEventListener("click", () => verdict("wrong_behavior"));
    skip.addEventListener("click", () => {
      buzz();
      state.skipped.add(it.id);  // back of the queue for this session
      toast("Skipped");
      loadNext();
    });
    return c;
  }

  // ---- boot ------------------------------------------------------------------------
  (async function boot() {
    try {
      const me = await api("api/me");
      state.owner = !!me.owner;
      $("dot").className = "dot ok";
    } catch (_) { $("dot").className = "dot bad"; }
    let v = new URLSearchParams(location.search).get("tab");
    if (!v) { try { v = localStorage.getItem("pocket.view") || "ask"; } catch (_) { v = "ask"; } }
    show(v === "train" ? "train" : "ask");
  })();
})();
