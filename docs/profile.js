/* Game Shelf: PSN profile strip at the top of every page (avatar, name, level, trophies by grade).
   Drawn at once from the copy saved on the phone, then updated by Me.set(DATA.profile) when the page has its data. */
const Me = (() => {
  const box = document.getElementById("me"), KEY = "shelf-me", GRADES = ["platinum", "gold", "silver", "bronze"];
  const safe = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
  // PSN's level bands: bronze below 300, silver below 600, gold below 999, platinum at 999
  const band = l => l >= 999 ? "platinum" : l >= 600 ? "gold" : l >= 300 ? "silver" : "bronze";
  let shown = "";
  function draw(p) {
    if (!box || !p?.online_id || !p.earned) return;
    const src = String(p.avatar || "").replace(/^http:/, "https:");
    const html = `<span class="me-av">${src ? `<img src="${safe(src)}" alt="" onerror="this.remove()">` : ""}<span aria-hidden="true">${safe(p.online_id[0].toUpperCase())}</span></span>
      <span class="me-top"><b class="me-name">${safe(p.online_id)}</b><span class="me-lvl" title="PSN level">${levelIcon(band(p.trophy_level), 24)}<span class="vh">Level </span><b>${p.trophy_level}</b></span></span>
      <span class="me-tr">${GRADES.map(g => `<span>${trophyIcon(g, 18, g[0].toUpperCase() + g.slice(1))}<b>${(p.earned[g] || 0).toLocaleString()}</b></span>`).join("")}</span>`;
    const id = JSON.stringify([p.online_id, src, p.trophy_level, p.earned]);
    if (id === shown) return;                 // unchanged: don't redraw, the avatar would flicker
    shown = id; box.innerHTML = html;
  }
  try { draw(JSON.parse(localStorage.getItem(KEY))); } catch {}
  return { set(p, keep = true) { draw(p); if (keep && p) try { localStorage.setItem(KEY, JSON.stringify({ online_id: p.online_id, avatar: p.avatar, trophy_level: p.trophy_level, earned: p.earned })); } catch {} } };
})();
