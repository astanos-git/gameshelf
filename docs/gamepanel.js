/* Game Shelf: the game panel shared by Library and Play next.
   GP.panel(game) returns the HTML shown in the sheet (sheet.js): status and rating, playtime, trophies with the
   full list, platinum guide, facts. Games you don't own have their own panel in play.html (discoverPanel).
   Set GP.ratings and GP.queue once the page has loaded ratings.json and queue.json. */
const GP = (() => {
  const TIERS = ["platinum", "gold", "silver", "bronze"];
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtDate = s => s ? new Date(s).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "—";
  const fmtH = h => h >= 10 ? Math.round(h) + " h" : (Math.round(h * 2) / 2) + " h";
  const mcClass = m => m == null ? "none" : m >= 75 ? "good" : m >= 50 ? "mid" : "bad";
  const api = { ratings: {}, queue: [], difficulty: {} };
  const SRC = { psthc: "PSTHC", powerpyx: "PowerPyx", guides100: "100% Guides", truetrophies: "TrueTrophies" };
  // PSTHC can't be read automatically (bot protection): link to its guide, found by DuckDuckGo's "first result" search
  const psthcUrl = name => `https://duckduckgo.com/?q=${encodeURIComponent("\\ site:psthc.fr " + name + " guide trophées")}`;
  // Platinum difficulty from trophy guides (difficulty.json, weekly): "Platinum 3/10 · ~120 h · 10 missable · 2 playthroughs"
  /* Your pace on a game: hours per week over the last ~4 weeks, from the Monday snapshots (plus hours since the
     last one). Finish forecast = time left at that pace, for both goals: beating the game (with extras) and completing it. */
  api.snaps = [];
  api.pace = x => {
    const S = api.snaps; if (!S.length) return null;
    const names = [x.name, ...(x.aliases || [])], hoursIn = s => { const k = names.find(n => s.hours[n] != null); return k ? s.hours[k] : 0; };
    const now = Date.now(), old = [...S].reverse().find(s => now - Date.parse(s.date) >= 21 * 864e5) || S[0];
    const days = (now - Date.parse(old.date)) / 864e5;
    if (days < 6) return null;                                   // not enough history yet
    return Math.max(0, ((x.hours || 0) - hoursIn(old)) / (days / 7));
  };
  api.forecast = x => {
    if (x.base_status === "completed" || ["beaten", "dropped"].includes(x.flag?.flag) || !(x.hours > 0)) return null;
    const beat = x.hltb?.extra || x.hltb?.main; if (!beat) return null;
    const all = api.completeTime(x), rate = api.pace(x);
    if (rate == null) return null;
    const past = beat <= x.hours;
    if (past && !(all > x.hours)) return { text: "", short: "past usual length" };
    if (rate < 0.5) return { text: "Not played in the last few weeks, so no finish date", short: past ? "past usual length" : "" };
    const on = goal => new Date(Date.now() + ((goal - x.hours) / rate) * 7 * 864e5);
    const say = d => d.toLocaleDateString(undefined, { day: "numeric", month: "short", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
    const parts = [past ? "" : `beaten around ${say(on(beat))}`, all > x.hours ? `complete around ${say(on(all))}` : ""].filter(Boolean);
    return { text: `At your recent pace (~${fmtH(rate)}/week): ${parts.join(", ")}`, short: past ? "past usual length" : `beaten ~${say(on(beat))}`, ...(past ? {} : { date: on(beat) }) };
  };
  api.diffOf = x => [x.name, ...(x.aliases || [])].map(n => api.difficulty[n]).find(e => e?.combined && Object.keys(e.combined).length) || null;
  /* No HowLongToBeat time: hours for all the trophies, from the trophy guides. Longer than just finishing the game, so always labelled. */
  api.trophyTime = x => x.hltb?.extra || x.hltb?.main ? null : api.diffOf(x)?.combined?.hours || null;
  /* Time to complete: everything in the game, all trophies included. So the longer of HowLongToBeat's "everything" and the trophy
     guides' time (guides can describe a very quick route). Left out when it isn't longer than beating the game. */
  api.completeTime = x => { const beat = x.hltb?.extra || x.hltb?.main; if (!beat) return null;
    const c = Math.max(x.hltb.complete || 0, api.diffOf(x)?.combined?.hours || 0); return c && Math.round(c) > Math.round(beat) ? c : null; };
  api.trophyTimeText = x => api.trophyTime(x) ? `~${api.trophyTime(x)} h for all trophies` : "";
  function diffLine(x) {
    const e = api.diffOf(x);
    if (!e?.combined?.difficulty && !e?.combined?.hours) {
      // no trophy guide yet: estimate from data we already have, and say so
      if (!x.defined?.platinum) return "";
      const est = [x.hltb?.complete ? `~${Math.round(x.hltb.complete)} h for 100% (${x.hltb.players ? "IGDB" : "HowLongToBeat"})` : "",
        x.plat_rate != null ? `${x.plat_rate}% of players have the platinum` : ""].filter(Boolean);
      return `<div class="pdiff"><span>${est.length ? `No trophy guide yet · estimate: ${est.join(" · ")}` : "No trophy guide yet"}</span>
        <span class="pdiff-src"><a href="${psthcUrl(x.name)}" target="_blank" rel="noopener">PSTHC guide</a></span></div>`;
    }
    const c = e.combined, bits = [];
    if (c.difficulty != null) bits.push(`<b>Platinum ${c.difficulty}/10</b>`);
    if (c.hours) bits.push(c.difficulty != null ? `~${c.hours} h` : `<b>Platinum ~${c.hours} h</b>`);
    if (c.playthroughs) bits.push(`${c.playthroughs} playthrough${c.playthroughs > 1 ? "s" : ""}`);
    // missables stand out in the details while there is still something to miss
    // a TrueTrophies-only count includes DLC and trophies chapter select can fix: say so, and don't sound the alarm
    const tt = c.missable_src === "truetrophies" ? " (TrueTrophies tags: may include DLC or trophies you can get later through chapter select)" : "";
    if (c.missable != null) bits.push(!c.missable ? "no missables" : x.base_status === "completed" || tt ? `${c.missable} missable${tt}` : `<span class="warn-miss">⚠️ ${c.missable} missable: read the guide before you start</span>`);
    if (c.online) bits.push(`${c.online} online`);
    if (c.glitched) bits.push(`${c.glitched} glitched`);
    const srcs = Object.entries(e.sources || {}).filter(([, v]) => v).sort(([a], [b]) => Object.keys(SRC).indexOf(a) - Object.keys(SRC).indexOf(b)).map(([k, v]) => `<a href="${esc(v.url)}" target="_blank" rel="noopener">${SRC[k] || k}${v.difficulty != null ? ` ${v.difficulty}/10` : ""}${v.hours ? ` · ${v.hours_text || v.hours} h` : ""}</a>`);
    if (!e.sources?.psthc) srcs.unshift(`<a href="${psthcUrl(x.name)}" target="_blank" rel="noopener">PSTHC guide</a>`);
    return `<div class="pdiff"><span>${bits.join(" · ")}</span><span class="pdiff-src">${srcs.join(" · ")}</span></div>`;
  }

  function repoUrl() {
    const h = location.hostname; if (!h.endsWith(".github.io")) return null;
    const owner = h.split(".")[0], repo = location.pathname.split("/").filter(Boolean)[0] || `${owner}.github.io`;
    return `https://github.com/${owner}/${repo}`;
  }
  const issue = (title, lines) => `${repoUrl()}/issues/new?title=${encodeURIComponent(title)}&body=${encodeURIComponent(
    `Tap "Create" (or "Submit new issue") to save this. The dashboard updates in about a minute.\n\n${lines.join("\n")}\n`)}`;
  const flagUrl = (flag, name) => issue(flag === "none" ? `Flag ${name}: remove flag` : `Flag ${name} as ${flag}`, [`flag: ${flag}`, `game: ${name}`]);
  const rateUrl = (name, v) => issue(v === "none" ? `Rate ${name}: remove rating` : `Rate ${name}: ${v}/100`, [`rating: ${v}`, `game: ${name}`]);
  const ratingOf = x => api.ratings[x.name] || (x.aliases || []).map(n => api.ratings[n]).find(Boolean);

  function ratingBar(x) {
    const r = ratingOf(x), repo = repoUrl();
    const start = r ? r.score : (x.metacritic ?? 70);   // start from your score, or the critics' as a reference point
    const hint = r ? (x.metacritic != null ? `Metacritic ${x.metacritic}` : "") : x.metacritic != null ? `Starts at the Metacritic score (${x.metacritic})` : "Not rated yet";
    return `<div class="rating" data-name="${esc(x.name)}" data-saved="${r ? r.score : ""}">
      <div class="rater"><span class="val ${mcClass(start)}" aria-live="polite">${start}</span>
        <input type="range" min="0" max="100" step="1" value="${start}" aria-label="Your rating, 0 to 100">
        <button class="step" data-step="-1" aria-label="One point lower">−</button><button class="step" data-step="1" aria-label="One point higher">+</button>
        ${repo ? `<a class="save${r ? " same" : ""}" target="_blank" rel="noopener" href="${rateUrl(x.name, start)}">${r ? "Saved" : "Save"}</a>` : ""}</div>
      <div class="rater-actions"><span>${hint}${repo ? "" : " · saving works on your GitHub Pages dashboard"}</span>
        ${r && repo ? `<a href="${rateUrl(x.name, "none")}" target="_blank" rel="noopener">Remove rating</a>` : ""}</div></div>`;
  }

  function syncRater(box, v) {
    v = Math.max(0, Math.min(100, v));
    box.querySelector("input").value = v;
    const val = box.querySelector(".val"); val.textContent = v; val.className = "val " + mcClass(v);
    const save = box.querySelector("a.save");
    if (save) {
      const same = String(v) === box.dataset.saved;
      save.classList.toggle("same", same); save.classList.remove("added");
      save.textContent = same ? "Saved" : "Save";
      save.href = rateUrl(box.dataset.name, v);
    }
  }

  function actionsBar(x) {
    const repo = repoUrl(), Q = api.queue;
    if (x.base_status === "completed") return `<p class="flagnote">Completed: the platinum or 100% trophies say you finished it.</p>`;
    if (!repo) return `<p class="flagnote">Up next and Beaten / Dropped work on your GitHub Pages dashboard.</p>`;
    const link = (href, label, cls, title) => `<a class="flagbtn ${cls}" target="_blank" rel="noopener" href="${href}"${title ? ` title="${title}"` : ""}>${label}</a>`;
    const names = [x.name, ...(x.aliases || [])], inQ = names.some(n => Q.includes(n));
    const pos = Math.max(...names.map(n => Q.indexOf(n))) + 1;
    const q = inQ ? link(issue(`Up next: remove ${x.name}`, ["queue: remove", `game: ${x.name}`]), `✓ Up next #${pos}`, "queue on", "Tap to remove from Up next")
      : Q.length >= 15 ? `<span class="flagbtn" title="Up next holds 15 games. Remove one on Play next.">Up next is full</span>`
      : link(issue(`Up next: add ${x.name}`, ["queue: add", `game: ${x.name}`]), "+ Up next", "queue");
    const fl = x.flag?.flag;
    const b = fl === "beaten" ? link(flagUrl("none", x.name), "✓ Beaten", "beaten on", "Tap to remove the flag") : link(flagUrl("beaten", x.name), "Beaten", "beaten", "Finished without the platinum");
    const d = fl === "dropped" ? link(flagUrl("none", x.name), "✓ Dropped", "dropped on", "Tap to remove the flag") : link(flagUrl("dropped", x.name), "Dropped", "dropped", "Stopped playing");
    const note = fl === "beaten" ? `Beaten since ${fmtDate(x.flag.at)}. Earning the platinum later switches it to Completed.`
      : fl === "dropped" ? `Dropped since ${fmtDate(x.flag.at)}. Playing it again clears this at the next refresh.` : "";
    return `<div class="flagbar">${q}${b}${d}</div>${note ? `<p class="flagnote">${note}</p>` : ""}`;
  }

  /* ---------- the sheet of a game in your library ---------- */
  const STATUS = { unplayed: "Backlog", started: "In progress", beaten: "Beaten", completed: "Completed", dropped: "Dropped" };
  const T_NAME = { platinum: "Platinum", gold: "Gold", silver: "Silver", bronze: "Bronze" };
  const chev = `<svg class="chev" viewBox="0 0 12 8" aria-hidden="true"><path d="M1 1.5l5 5 5-5"/></svg>`;
  const day = s => new Date(s).toLocaleDateString(undefined, { day: "numeric", month: "short", ...(new Date(s).getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
  const bar = (pct, cls = "") => `<div class="sh-bar ${cls}"><i style="width:${Math.min(100, Math.max(0, pct))}%"></i></div>`;

  function playtime(x) {
    const H = x.hltb || {}, beat = H.extra || H.main, fc = api.forecast(x);
    const na = !x.hours && (x.platforms || []).some(p => p === "PS3" || p === "PSVITA");
    if (!x.hours && !beat && !na && !api.trophyTime(x)) return "";
    const all = api.completeTime(x) || H.complete || api.diffOf(x)?.combined?.hours, byGuides = all && all !== H.complete;
    const times = [["Main story", H.main], ["With extras", H.extra], [beat ? "Complete" : "All trophies", all]].filter(([, v]) => v);
    // your hours against each goal: we can't know whether you want to beat the game or complete it. Beaten: only "complete" is left
    const st = x.eff || x.status, track = k => x.hours > 0 && !["completed", "dropped"].includes(st) && (st !== "beaten" || k === "Complete" || k === "All trophies");
    const goal = (k, v) => !track(k) ? "" : `${bar(100 * x.hours / v)}<span class="sh-left">${x.hours >= v ? "Time passed" : `${fmtH(v - x.hours)} left`}</span>`;
    return `<div class="sh-sec"><div class="sh-h"><h3>Playtime</h3></div>
      <div class="sh-big">${na ? "Not tracked" : `${(x.hours || 0).toLocaleString()} h <small>played</small>`}</div>
      ${times.length ? `<dl class="sh-times">${times.map(([k, v]) => `<div><dt>${k}</dt><dd>${(H.est && k === "Main story") || (H.players && v === H[{ "Main story": "main", "With extras": "extra" }[k] || "complete"]) ? "~" : ""}${fmtH(v)}${goal(k, v)}</dd></div>`).join("")}</dl>` : ""}
      ${fc?.text ? `<p class="note">${esc(fc.text)}</p>` : ""}
      ${H.est ? `<p class="note">${byGuides ? "Complete is the trophy guides' time. " : ""}Main story is an estimate (${esc(H.est)} h${H.note ? `, ${esc(H.note)}` : ""}) from ${H.src.map(u => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(new URL(u).hostname.replace(/^www\./, ""))}</a>`).join(", ")}</p>`
        : H.players ? `<p class="note">Estimates from ${H.players} players on <a href="${esc(H.url)}" target="_blank" rel="noopener">IGDB</a>${byGuides ? ", complete from trophy guides" : ""}</p>`
        : H.url ? `<p class="note">From <a href="${esc(H.url)}" target="_blank" rel="noopener">HowLongToBeat</a>${byGuides ? ", complete from trophy guides" : ""}</p>` : ""}</div>`;
  }
  function trophies(x) {
    if (!x.defined) return x.hours ? `<div class="sh-sec"><h3>Trophies</h3><p class="note">None earned yet.</p></div>` : "";
    const forPlat = x.base && !x.platinum;       // DLC trophies aren't needed for the platinum: show that goal on its own
    return `<div class="sh-sec"><div class="sh-h"><h3>Trophies</h3><span class="note">${x.platinum ? "Platinum earned" : `${x.progress ?? 0}% complete`}</span></div>
      <div class="sh-big">${x.trophies_earned} of ${x.trophies_total}</div>${bar(x.progress ?? 0, x.platinum ? "plat" : "")}
      ${forPlat ? `<div class="sh-h"><span class="note">${x.defined.platinum ? "For the platinum" : "Base game"}</span><span class="note">${x.base.earned} of ${x.base.total} · ${x.base.pct}%</span></div>${bar(x.base.pct, "plat")}` : ""}
      <div class="sh-tiers">${TIERS.map(t => `<div>${trophyIcon(t, 24)}<b class="num">${x.earned[t]}/${x.defined[t]}</b>${T_NAME[t]}</div>`).join("")}</div></div>`;
  }
  const easiest = x => (x.easy || []).length && x.base_status !== "completed" ? `<div class="sh-sec"><div class="sh-h"><h3>Easiest ones left</h3><span class="note">players who have it</span></div>
      <ul class="sh-rows">${x.easy.map(t => `<li><span><span class="dot d-${t.t}"></span> ${t.h ? "Hidden trophy" : esc(t.n)}${t.p ? ` <span class="note">${esc(t.p)}</span>` : ""}</span><span class="num">${t.r != null ? `${Math.round(t.r)}%` : ""}</span></li>`).join("")}</ul></div>` : "";

  /* Metacritic page (metacritic.json, built by mclinks.py): the game's own page when we know it for sure, otherwise their search. */
  api.mcPages = {};
  api.mcUrl = (name, slug) => {
    const id = api.mcPages.games?.[name] || (slug && api.mcPages.slugs?.[slug]);
    return id ? `https://www.metacritic.com/game/${encodeURIComponent(id)}/`
      : `https://www.metacritic.com/search/${encodeURIComponent(name.replace(/[™®©]/g, "").replace(/\//g, " ").replace(/\s+/g, " ").trim())}/`;
  };

  api.panel = x => {
    const st = x.eff || x.status, r = ratingOf(x), diff = diffLine(x), repo = repoUrl();
    const sub = [x.last_played ? `Last played ${day(x.last_played)}` : x.acquired ? `Yours since ${fmtDate(x.acquired)}` : "", x.metacritic != null ? `<a class="mc-link" href="${esc(api.mcUrl(x.name))}" target="_blank" rel="noopener">Metacritic ${x.metacritic}</a>` : ""].filter(Boolean);
    const names = [x.name, ...(x.aliases || [])], queued = names.some(n => api.queue.includes(n));
    // second button: queue a backlog game, rate anything you've played
    const second = st === "unplayed" && repo && !r
      ? queued ? `<button class="sh-btn" type="button" data-unfold="status" aria-expanded="false">✓ In Up next</button>`
        : api.queue.length >= 15 ? `<span class="sh-btn still">Up next is full</span>`
        : `<a class="sh-btn main" target="_blank" rel="noopener" href="${issue(`Up next: add ${x.name}`, ["queue: add", `game: ${x.name}`])}">Add to Up next</a>`
      : `<button class="sh-btn" type="button" data-unfold="rate" aria-expanded="false">${r ? `Your rating: ${r.score}` : "Rate it"}</button>`;
    const facts = [
      ["Genres", (x.genres || []).join(", ")],
      ["Released", x.released ? fmtDate(x.released) : ""],
      ["Platforms", (x.platforms || []).join(", ")],
      ["Owned", x.owned ? (x.via_plus ? "Through PS Plus" + (api.plusLeaves?.(x) ? `, leaves ${fmtDate(api.plusLeaves(x))}` : "") : x.acquired ? "Since " + fmtDate(x.acquired) : "Yes") : "Not in digital library"],
      ["First played", x.first_played ? fmtDate(x.first_played) : ""],
      ["Last trophy", x.last_trophy ? fmtDate(x.last_trophy) : ""],
    ].filter(f => f[1]);
    return `<div class="detail sh"><div class="sh-hero box">${x.image ? `<span class="bg" style="background-image:url('${esc(x.image)}')"></span>` : ""}
        <span class="cover">${x.image ? `<img src="${esc(x.image)}" alt="">` : ""}</span>
        <div class="sh-over"><h2>${esc(x.name)}</h2>${sub.length ? `<p>${sub.join("<br>")}</p>` : ""}</div></div>
      <div class="sh-body">
        <div class="sh-acts"><button class="sh-btn" type="button" data-unfold="status" aria-expanded="false">${STATUS[st] || "Status"} ${chev}</button>${second}</div>
        <div class="sh-box" data-box="status" hidden>${actionsBar(x)}</div><div class="sh-box" data-box="rate" hidden>${ratingBar(x)}</div>
        ${askBox(x)}${playtime(x)}${trophies(x)}${easiest(x)}${trophyList(x)}
        ${diff ? `<div class="sh-sec"><h3>${x.platinum || x.base_status === "completed" ? "Platinum guide" : "Going for the platinum"}</h3>${diff}</div>` : ""}
        <dl class="sh-rows">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>
        ${x.rawg_slug ? `<span class="links"><a href="https://rawg.io/games/${esc(x.rawg_slug)}" target="_blank" rel="noopener">Game page on RAWG</a></span>` : ""}
        ${fixForm(x)}</div></div>`;
  };

  /* ---------- trophy list, loaded when unfolded ---------- */
  /* Trophy lists live in trophies/<list id>.json and load when you open a game. */
  const T = { tfilter: "all", tsort: "order", twhen: "any", topen: false };
  let listOf = null;     // the game whose list is shown
  const TROPHIES = {};
  const loadList = id => TROPHIES[id] ||= fetch(`trophies/${encodeURIComponent(id)}.json`, { cache: "no-store" }).then(r => r.ok ? r.json() : null).catch(() => null);
  const rarity = r => r == null ? "" : r < 5 ? "Ultra rare" : r < 15 ? "Very rare" : r < 50 ? "Rare" : "Common";

  async function renderTrophies() {
    const box = document.querySelector("#sheet .tlist"), x = listOf; if (!box || !box.open || !x) return;
    const lists = await Promise.all(x.trophy_lists.map(l => loadList(l.id).then(d => ({ ...l, d }))));
    const body = box.querySelector(".tl-body"); if (!body.isConnected) return;
    const avail = lists.filter(l => l.d);
    if (!avail.length) { body.innerHTML = `<p class="flagnote">Trophy details appear after your next refresh.</p>`; return; }
    const tpct = t => { if (t.e || !t.p) return -1; const [d, o] = t.p.split("/").map(Number); return o > 0 ? d / o : -1; };
    const sorts = { order: (a, b) => a.id - b.id, rare: (a, b) => (a.r ?? 101) - (b.r ?? 101), common: (a, b) => (b.r ?? -1) - (a.r ?? -1),
      newest: (a, b) => (b.at || "").localeCompare(a.at || "") || a.id - b.id,          // not-earned trophies go last
      progress: (a, b) => a.e - b.e || tpct(b) - tpct(a) || (b.r ?? 0) - (a.r ?? 0) || a.id - b.id,   // missing trophies with a counter, most advanced first
      oldest: (a, b) => (!a.at) - (!b.at) || (a.at || "").localeCompare(b.at || "") || a.id - b.id };
    // "Earned in": only trophies earned in that period
    const since = { "30d": 30, "90d": 91 }[T.twhen];
    const inPeriod = t => T.twhen === "any" || (t.e && t.at && (since ? Date.now() - new Date(t.at) <= since * 864e5 : new Date(t.at).getFullYear() === +T.twhen));
    const row = t => {
      const desc = t.h && !t.e ? `<details><summary>Hidden trophy · tap to reveal</summary><span>${esc(t.d)}</span></details>` : `<span>${esc(t.d)}</span>`;
      const [done, of] = t.p ? t.p.split("/").map(Number) : [], pct = of > 0 ? Math.min(99, Math.round(done / of * 100)) : null;   // the trophy's own counter, when PlayStation tracks one
      const tprog = pct == null || t.e ? "" : `<span class="tprog" role="img" aria-label="${done} of ${of} done, ${pct}%"><span class="bar"><i style="width:${pct}%"></i></span><span class="num">${done} / ${of} · ${pct}%</span></span>`;
      const when = t.e ? (t.at ? fmtDate(t.at) : "Earned") : (pct != null ? (done ? "In progress" : "Not started") : "Not earned");
      const guide = t.e ? "" : `<a class="tguide" href="${guideUrl(x.name, t.n)}" target="_blank" rel="noopener">Guide</a>`;
      return `<div class="trophy${t.e ? " got" : ""}"><span class="ticon">${t.i ? `<img src="${esc(t.i)}" alt="" loading="lazy" onerror="this.remove()">` : ""}</span>
        <span class="tname"><b><span class="dot d-${t.t}" title="${t.t}"></span> ${esc(t.n)}</b>${desc}${tprog}</span>
        <span class="tmeta">${t.r != null ? `<span class="rate${t.r < 5 ? " ultra" : ""}" title="${rarity(t.r)}">${t.r}%</span>` : ""}<span>${when}</span>${guide}</span></div>`;
    };
    body.innerHTML = avail.map(l => {
      const head = avail.length > 1 ? `<div class="tl-sub">${esc(l.platforms.join(" · ") || "Trophy list")} · ${l.progress}%</div>` : "";
      // Split by base game and DLC packs when the list has DLC
      const groups = {};
      for (const t of l.d.trophies) (groups[t.g || "default"] ||= []).push(t);
      const ids = Object.keys(groups).sort((a, b) => (a === "default" ? -1 : b === "default" ? 1 : a.localeCompare(b)));  // base game first
      const parts = ids.map(gid => {
        const all = groups[gid], got = all.filter(t => t.e).length;
        const rows = all.filter(t => (T.tfilter === "all" || (T.tfilter === "earned") === t.e) && inPeriod(t)).sort(sorts[T.tsort]);
        const label = gid === "default" ? "Base game" : (l.groups?.[gid] || `DLC ${gid}`);
        const sub = ids.length > 1 ? `<div class="tl-group"><span>${esc(label)}</span><span class="num">${got}/${all.length}${got === all.length ? " · done" : ""}</span></div>` : "";
        return rows.length ? sub + rows.map(row).join("") : (ids.length > 1 && (T.tfilter !== "all" || T.twhen !== "any") ? "" : sub);
      }).join("");
      const empty = T.twhen !== "any" ? (T.tfilter === "missing" ? "Missing trophies have no earned date: set “Earned any time” to see them." : "No trophies earned in this period.")
        : T.tfilter === "missing" ? "Nothing missing here." : "No trophies earned yet.";
      return head + (parts || `<p class="flagnote">${empty}</p>`);
    }).join("");
  }

  function dlcSummary(x) {
    if (!x.dlc?.length) return "";
    const multi = new Set(x.dlc.map(d => d.list)).size > 1;
    return `<div class="dlc">${x.dlc.map(d => { const done = d.earned === d.total;
      return `<span class="dlc-row${done ? " done" : ""}"><span>${esc(d.name)}${multi ? ` <span class="note">(${esc(d.platforms.join("/"))})</span>` : ""}</span>
        <span class="bar"><i style="width:${Math.round(100 * d.earned / d.total)}%"></i></span><span class="num">${d.earned}/${d.total}</span></span>`; }).join("")}</div>`;
  }

  const guideUrl = (game, trophy) => `https://www.google.com/search?q=${encodeURIComponent(`"${game}" "${trophy}" trophy guide`)}`;
  const listGuideUrl = game => `https://psnprofiles.com/search/guides?q=${encodeURIComponent(game.replace(/[™®]/g, ""))}`;
  function trophyList(x) {
    if (listOf !== x) T.twhen = "any";
    listOf = x;
    const total = x.trophies_total || 0, missing = total - (x.trophies_earned || 0);
    return x.trophy_lists?.length ? `<details class="tlist"${T.topen ? " open" : ""}>
      <summary>Trophy list <span class="note">${total} trophies${missing ? ` · ${missing} missing` : " · all earned"}</span></summary><div class="tl-inner">
      <div class="tl-head"><a class="tguide" href="${listGuideUrl(x.name)}" target="_blank" rel="noopener">Trophy guide</a>
        <span class="seg" role="group" aria-label="Show trophies">${[["all", "All"], ["missing", "Missing"], ["earned", "Earned"]].map(([k, l]) => `<button data-tf="${k}" aria-pressed="${T.tfilter === k}">${l}</button>`).join("")}</span>
        <select data-ts aria-label="Sort trophies">${[["order", "Game order"], ["newest", "Newest earned first"], ["oldest", "Oldest earned first"], ["rare", "Rarest first"], ["common", "Most common first"], ["progress", "Closest to done first"]].map(([k, l]) => `<option value="${k}"${T.tsort === k ? " selected" : ""}>${l}</option>`).join("")}</select>
        <select data-tw aria-label="Earned in">${[["any", "Earned any time"], ["30d", "Last 30 days"], ["90d", "Last 3 months"],
          ...[...new Set(Object.keys(x.months || {}).map(m => m.slice(0, 4)))].sort().reverse().map(y => [y, `Earned in ${y}`])]
          .map(([k, l]) => `<option value="${k}"${T.twhen === k ? " selected" : ""}>${l}</option>`).join("")}</select>
      </div>${dlcSummary(x)}<div class="tl-body"><p class="flagnote">Loading trophies…</p></div></div></details>` : "";
  }
  document.addEventListener("click", e => { const tf = e.target.closest("#sheet button[data-tf]"); if (!tf) return;
    T.tfilter = tf.dataset.tf; document.querySelectorAll("#sheet [data-tf]").forEach(b => b.setAttribute("aria-pressed", b === tf)); renderTrophies(); });
  document.addEventListener("toggle", e => { if (e.target.matches?.("#sheet .tlist")) { T.topen = e.target.open; renderTrophies(); } }, true);
  document.addEventListener("change", e => {
    if (e.target.matches("#sheet [data-ts]")) { T.tsort = e.target.value; renderTrophies(); }
    if (e.target.matches("#sheet [data-tw]")) { T.twhen = e.target.value; renderTrophies(); }
  });

  /* "Wrong info?": correct a match or a name. Saved like everything else (pending changes → one GitHub issue),
     written to overrides.json; the trophy guide is re-read straight away, the rest at the next data refresh. */
  const FIX = {
    guide: ["Trophy guide (difficulty)", "Paste the PowerPyx guide address, or type none if there is no guide.", "https://www.powerpyx.com/…-trophy-guide-roadmap/", "url"],
    hltb: ["Time to beat", "Type none to hide a wrong time.", "none", "text"],
    rawg: ["Game match (genres, Metacritic, release)", "Paste the game's rawg.io address, or type none.", "https://rawg.io/games/…", "url"],
    metacritic: ["Metacritic score", "The score from metacritic.com (0–100).", "e.g. 87", "number"],
    name: ["Name shown", "The name to show on the dashboard.", "Name", "text"],
  };
  function fixForm(x) {
    if (!repoUrl()) return "";
    return `<details class="fixit" data-name="${esc(x.name)}"><summary>Wrong info?</summary>
      <div class="fx"><select class="fx-what" aria-label="What's wrong">${Object.entries(FIX).map(([k, [l]]) => `<option value="${k}">${l}</option>`).join("")}</select>
        <p class="fx-hint note">${FIX.guide[1]}</p>
        <input class="fx-val" type="url" placeholder="${FIX.guide[2]}" aria-label="Correct value">
        <span class="fx-act"><a class="fx-save off" target="_blank" rel="noopener" href="#">Save fix</a><a class="fx-reset" target="_blank" rel="noopener" href="${fixUrl(x.name, "guide", "auto")}">Back to automatic</a></span></div></details>`;
  }
  /* "Which game is it?": the match with RAWG wasn't certain (fetch.py, pick_match), so genres, score and date may be another game's.
     Your answer is saved like any other change; until the next refresh we remember here that you answered. */
  const answered = () => { try { return JSON.parse(localStorage.getItem("shelf-asked") || "{}"); } catch { return {}; } };
  api.needsYou = x => !!(x.ask?.length && repoUrl() && !answered()[x.name]);
  function askBox(x) {
    if (!api.needsYou(x)) return "";
    const opt = (v, t, sub) => `<a class="ask-opt" data-ask="${esc(x.name)}" target="_blank" rel="noopener" href="${fixUrl(x.name, "rawg", v)}"><b>${esc(t)}</b>${sub ? `<span>${esc(sub)}</span>` : ""}</a>`;
    return `<div class="sh-sec ask"><h3>Which game is it?</h3><p class="note">${x.rawg_slug ? "I found more than one possibility, so the score, genres and date may be wrong until you choose." : "I couldn't find this title for certain."}</p>
      <div class="ask-opts">${x.ask.map(a => opt(a.slug, a.name, [a.year, (a.platforms || []).slice(0, 4).join(", ")].filter(Boolean).join(" · ")) ).join("")}${opt("none", "None of these", "")}</div></div>`;
  }
  document.addEventListener("click", e => { const a = e.target.closest("[data-ask]"); if (!a) return;
    try { localStorage.setItem("shelf-asked", JSON.stringify({ ...answered(), [a.dataset.ask]: 1 })); } catch {}
    a.closest(".ask").innerHTML = `<h3>Which game is it?</h3><p class="note">Thanks: ${esc(a.querySelector("b").textContent)}. Send your changes, and it applies at the next refresh.</p>`;
    document.dispatchEvent(new CustomEvent("shelf-answered")); });
  const fixUrl = (name, what, value) => issue(`Fix ${name}: ${FIX[what][0].toLowerCase()}`, [`fix: ${what}`, `game: ${name}`, `value: ${value}`]);
  function syncFix(box) {
    const what = box.querySelector(".fx-what").value, inp = box.querySelector(".fx-val"), [, hint, ph, type] = FIX[what];
    if (inp.dataset.what !== what) { inp.dataset.what = what; inp.type = type; inp.placeholder = ph; box.querySelector(".fx-hint").textContent = hint; }
    const v = inp.value.trim(), ok = what === "metacritic" ? /^(100|[1-9]?\d)$/.test(v) : !!v;
    const save = box.querySelector(".fx-save"); save.classList.toggle("off", !ok); save.href = ok ? fixUrl(box.dataset.name, what, v) : "#";
    box.querySelector(".fx-reset").href = fixUrl(box.dataset.name, what, "auto");
  }
  document.addEventListener("input", e => { const b = e.target.closest(".fixit"); if (b) syncFix(b); });
  document.addEventListener("change", e => { const b = e.target.closest(".fixit"); if (b) syncFix(b); });
  document.addEventListener("click", e => { if (e.target.matches(".fx-save.off")) e.preventDefault(); }, true);

  // Rating slider and ± buttons, and "✓ Added" once a change goes into the pending list
  document.addEventListener("input", e => { if (e.target.matches(".detail .rater input")) syncRater(e.target.closest(".rating"), +e.target.value); });
  document.addEventListener("click", e => { const st = e.target.closest(".detail .rater .step"); if (st) { const box = st.closest(".rating"); syncRater(box, +box.querySelector("input").value + +st.dataset.step); } });
  document.addEventListener("pending-added", e => { const a = e.target.closest(".detail a.save, .detail a.flagbtn, .detail a.sh-btn, .detail a.sh-rm"); if (a) { a.classList.add("added"); a.textContent = "✓ Added"; } });
  return api;
})();
