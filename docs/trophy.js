/* Game Shelf: the platinum trophy icon (the 🏆 emoji is always gold). platIcon(size) returns inline SVG. */
let platIconN = 0;
function platIcon(size = "1em", label = "Platinum") {
  const id = "pt" + (++platIconN);
  return `<svg class="plat-ico" width="${size}" height="${size}" viewBox="0 0 24 24" role="img" aria-label="${label}" style="vertical-align:-0.14em;flex:none">
  <defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#f7faff"/><stop offset=".45" stop-color="#c3cfdf"/><stop offset=".7" stop-color="#e9eef6"/><stop offset="1" stop-color="#8396b3"/></linearGradient></defs>
  <path d="M6.2 4.5H3.6v1.9c0 2.3 1.6 4 3.9 4.3M17.8 4.5h2.6v1.9c0 2.3-1.6 4-3.9 4.3" fill="none" stroke="#7d8fab" stroke-width="1.5" stroke-linecap="round"/>
  <path d="M6 2.8h12v4.6c0 3.6-2.5 6.4-6 6.4s-6-2.8-6-6.4z" fill="url(#${id})" stroke="#6f819e" stroke-width=".9"/>
  <path d="M10.4 13.6h3.2l.5 3.6h-4.2z" fill="url(#${id})" stroke="#6f819e" stroke-width=".8"/>
  <rect x="7.2" y="17.1" width="9.6" height="3.6" rx="1" fill="url(#${id})" stroke="#6f819e" stroke-width=".9"/>
  <path d="M12 4.7l.85 1.75 1.9.27-1.38 1.33.33 1.9L12 9.05l-1.7.9.33-1.9-1.38-1.33 1.9-.27z" fill="#fff" opacity=".9"/>
  <path d="M8 4.2v3.3c0 .9.2 1.7.6 2.4" fill="none" stroke="#fff" stroke-width=".9" stroke-linecap="round" opacity=".8"/>
</svg>`;
}
