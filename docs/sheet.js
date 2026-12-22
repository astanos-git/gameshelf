/* Game Shelf: the game sheet. One panel that slides up over the page, used by Library and Play next.
   Sheet.open(key, html, label) shows it. The key ("g:<name>" or "d:<slug>") goes in the address (?game=…), so the
   back gesture closes the sheet and a link can open a game directly. The page behind keeps its place. */
const Sheet = (() => {
  const url = new URL(location.href), PARAM = "game";
  let key = null, pushed = false, lastFocus = null, resolver = null, timer;
  const root = document.createElement("div");
  root.id = "sheet"; root.hidden = true;
  root.innerHTML = `<div class="sh-scrim"></div><div class="sh-card" role="dialog" aria-modal="true" tabindex="-1">
    <button class="sh-x" type="button" aria-label="Close"><svg viewBox="0 0 18 18" aria-hidden="true"><path d="M3 3l12 12M15 3L3 15"/></svg></button><div class="sh-scroll"></div></div>`;
  document.body.appendChild(root);
  const card = root.querySelector(".sh-card"), scroller = root.querySelector(".sh-scroll"), scrim = root.querySelector(".sh-scrim");
  const main = document.getElementById("main");
  const addr = k => { const u = new URL(location.href); k ? u.searchParams.set(PARAM, k) : u.searchParams.delete(PARAM); return u.pathname + u.search + u.hash; };

  function show(k, html, label) {
    clearTimeout(timer);
    if (!key) lastFocus = document.activeElement;
    key = k; scroller.innerHTML = html;
    card.setAttribute("aria-label", label || "Game"); card.style.transform = ""; scrim.style.opacity = "";
    root.hidden = false; scroller.scrollTop = 0; root.offsetHeight;                      // lay it out below the screen first, then slide it up
    document.documentElement.classList.add("sheet-open"); main.inert = true;
    card.focus({ preventScroll: true });
    root.dispatchEvent(new CustomEvent("sheet-shown", { detail: k }));
  }
  function hide() {
    if (!key) return;
    key = null; pushed = false; card.style.transform = ""; scrim.style.opacity = "";
    document.documentElement.classList.remove("sheet-open"); main.inert = false;
    scroller.querySelectorAll("iframe, video").forEach(v => v.remove());   // a trailer stops with the sheet
    lastFocus?.isConnected && lastFocus.focus({ preventScroll: true });
    timer = setTimeout(() => { root.hidden = true; scroller.innerHTML = ""; }, 340);
  }
  function open(k, html, label) {
    if (key) history.replaceState(history.state, "", addr(k));
    else { history.pushState({ sheet: 1 }, "", addr(k)); pushed = true; }
    show(k, html, label);
  }
  function close() {
    if (!key) return;
    if (pushed) history.back();                                  // popstate hides it
    else { history.replaceState(null, "", addr(null)); hide(); }
  }
  addEventListener("popstate", () => {
    const k = new URL(location.href).searchParams.get(PARAM);
    if (!k) return hide();
    if (k !== key) { const r = resolver?.(k); if (r) { show(k, r.html, r.label); pushed = true; } }
  });
  root.addEventListener("click", e => { if (e.target === scrim || e.target.closest(".sh-x")) close(); });
  addEventListener("keydown", e => { const lb = document.getElementById("lightbox"); if (e.key === "Escape" && key && (!lb || lb.hidden)) close(); });

  // pull down from the top of the sheet to close it
  let drag = null;
  card.addEventListener("touchstart", e => {
    drag = e.touches.length === 1 && scroller.scrollTop <= 0 && !e.target.closest("input, select, .sc-shots, iframe") ? { x: e.touches[0].clientX, y: e.touches[0].clientY, t: Date.now(), dy: 0, on: false } : null;
  }, { passive: true });
  card.addEventListener("touchmove", e => {
    if (!drag) return;
    const dx = e.touches[0].clientX - drag.x, dy = e.touches[0].clientY - drag.y;
    if (!drag.on) { if (dy > 6 && dy > Math.abs(dx) * 1.3) { drag.on = true; root.classList.add("dragging"); } else if (dy < -4 || Math.abs(dx) > 10) { drag = null; return; } else return; }
    e.preventDefault();
    drag.dy = Math.max(0, dy); card.style.transform = `translateY(${drag.dy}px)`; scrim.style.opacity = String(Math.max(0, .5 * (1 - drag.dy / card.offsetHeight)));
  }, { passive: false });
  const drop = () => {
    if (!drag) return;
    const d = drag; drag = null; root.classList.remove("dragging");
    if (d.on && (d.dy > 120 || d.dy / Math.max(1, Date.now() - d.t) > .6 && d.dy > 40)) close();
    else { card.style.transform = ""; scrim.style.opacity = ""; }
  };
  card.addEventListener("touchend", drop); card.addEventListener("touchcancel", drop);

  // buttons that unfold a box inside the sheet (status, rating)
  root.addEventListener("click", e => {
    const b = e.target.closest("[data-unfold]"); if (!b) return;
    const box = scroller.querySelector(`[data-box="${b.dataset.unfold}"]`), was = box.hidden;
    scroller.querySelectorAll("[data-box]").forEach(x => x.hidden = true);
    scroller.querySelectorAll("[data-unfold]").forEach(x => x.setAttribute("aria-expanded", "false"));
    box.hidden = !was; b.setAttribute("aria-expanded", String(was));
  });

  return {
    el: root, open, close, get key() { return key; },
    // resolve(key) -> { html, label }: used for links (?game=…) and the forward button
    start(resolve) { resolver = resolve; const k = url.searchParams.get(PARAM); if (!k) return; const r = resolve(k); r ? show(k, r.html, r.label) : history.replaceState(null, "", addr(null)); },
  };
})();
