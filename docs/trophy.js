/* Game Shelf: trophy icons in the four PSN grades, and a level badge. Our own drawings, returned as inline SVG.
   trophyIcon(grade, size, label), platIcon(size, label), levelIcon(grade, size) */
const scoreTone = s => s == null ? "none" : s >= 75 ? "good" : s >= 50 ? "mid" : "bad";   // colour class of a score out of 100
let platIconN = 0;
const METAL = {   // light, base, shine, shade, outline
  platinum: ["#f4f9ff", "#a9c6ee", "#dbe9fc", "#6488c2", "#4f71a8"],
  gold: ["#fff3c4", "#f0c244", "#fbdc7d", "#b9820f", "#94680c"],
  silver: ["#ffffff", "#c9cdd3", "#eceef1", "#8f959e", "#757b85"],
  bronze: ["#ffe0c8", "#d08a55", "#eab088", "#94552a", "#7d4722"],
};
const metalFill = (id, m) => `<defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${m[0]}"/><stop offset=".45" stop-color="${m[1]}"/><stop offset=".7" stop-color="${m[2]}"/><stop offset="1" stop-color="${m[3]}"/></linearGradient></defs>`;
const platIcon = (size = "1em", label = "Platinum") => trophyIcon("platinum", size, label);
function levelIcon(grade, size = 24) {
  const id = "pt" + (++platIconN), m = METAL[grade];
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true" style="flex:none">${metalFill(id, m)}
  <path d="M12 1.8l8.8 5.1v10.2L12 22.2l-8.8-5.1V6.9z" fill="url(#${id})" stroke="${m[4]}" stroke-width="1.1" stroke-linejoin="round"/>
  <path d="M7 11.6l5-3.5 5 3.5M7 16l5-3.5 5 3.5" fill="none" stroke="${m[4]}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}
function trophyIcon(grade, size = "1em", label = "") {
  const id = "pt" + (++platIconN), m = METAL[grade];
  return `<svg class="plat-ico" width="${size}" height="${size}" viewBox="0 0 24 24" ${label ? `role="img" aria-label="${label}"` : `aria-hidden="true"`} style="vertical-align:-0.14em;flex:none">
  ${metalFill(id, m)}
  <path d="M6.2 4.5H3.6v1.9c0 2.3 1.6 4 3.9 4.3M17.8 4.5h2.6v1.9c0 2.3-1.6 4-3.9 4.3" fill="none" stroke="${m[4]}" stroke-width="1.5" stroke-linecap="round"/>
  <path d="M6 2.8h12v4.6c0 3.6-2.5 6.4-6 6.4s-6-2.8-6-6.4z" fill="url(#${id})" stroke="${m[4]}" stroke-width=".9"/>
  <path d="M10.4 13.6h3.2l.5 3.6h-4.2z" fill="url(#${id})" stroke="${m[4]}" stroke-width=".8"/>
  <rect x="7.2" y="17.1" width="9.6" height="3.6" rx="1" fill="url(#${id})" stroke="${m[4]}" stroke-width=".9"/>
  <path d="M12 4.7l.85 1.75 1.9.27-1.38 1.33.33 1.9L12 9.05l-1.7.9.33-1.9-1.38-1.33 1.9-.27z" fill="#fff" opacity=".9"/>
  <path d="M8 4.2v3.3c0 .9.2 1.7.6 2.4" fill="none" stroke="#fff" stroke-width=".9" stroke-linecap="round" opacity=".8"/>
</svg>`;
}
