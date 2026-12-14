// Раздел «Службы»: systemd --user (упавшие — сверху) и сайты личного nginx.
import { html, usePoll } from '/ui/kit.js';

export function Services() {
  const d = usePoll('/api/services', 5000, null);
  if (!d) return html`<div class="page dim">загрузка…</div>`;
  const bad = d.units.filter(u => u.active === 'failed').length;
  return html`<div class="page"><h2>Службы <small>${d.units.length} служб${bad ? ' · упавших: ' + bad : ''}</small></h2>
    <h3>Сайты nginx</h3>
    <table class="tbl"><thead><tr><th>адрес</th><th>upstream</th><th>файл</th></tr></thead><tbody>${d.sites.map(s => html`<tr><td>${s.names.map(n => html`<a href=${'http://' + n + '/'} target="_blank" rel="noopener">${n}</a> `)}</td><td>${s.upstreams.join(', ')}</td><td class="dim">${s.file}</td></tr>`)}</tbody></table>
    <h3>systemd --user</h3>
    <table class="tbl"><thead><tr><th>служба</th><th>состояние</th><th>описание</th></tr></thead><tbody>${d.units.map(u => html`<tr><td>${u.unit}</td><td class=${'st-' + u.active}>${u.active} · ${u.sub}</td><td class="dim" style="text-align:left">${u.desc}</td></tr>`)}</tbody></table></div>`;
}
