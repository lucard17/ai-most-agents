// Раздел «Машина»: память, GPU, диск, процессор — сейчас и за период.
import { html, usePoll } from '/ui/kit.js';
import { useEffect, useRef } from 'preact/hooks';
import uPlot from 'uplot';

const GB = v => v == null ? '—' : (v / 2 ** 30).toFixed(1) + ' ГБ';
const fmtT = v => new Date(v * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });

function Line({ title, rows, cols, unit = '', max }) {
  const box = useRef(null);
  useEffect(() => {
    if (!box.current || !rows.length) return;
    const grid = { stroke: '#2b2f38', width: 1 }, ax = { stroke: '#8a909c', grid, ticks: grid };
    const u = new uPlot({ width: box.current.clientWidth || 500, height: 150, padding: [8, 8, 0, 0],
      scales: max ? { y: { range: [0, max] } } : {},
      series: [{ label: 'время', value: (_, v) => v ? fmtT(v) : '--' }, ...cols.map(c => ({ label: c.label, stroke: c.color, width: 2, spanGaps: true }))],
      axes: [{ ...ax, space: 110, values: (_, t) => t.map(fmtT) }, { ...ax, size: 52, values: (_, t) => t.map(v => v + unit) }],
    }, [rows.map(r => r.ts), ...cols.map(c => rows.map(r => r[c.key] == null ? null : c.f ? c.f(r[c.key]) : r[c.key]))], box.current);
    const ro = new ResizeObserver(() => u.setSize({ width: box.current.clientWidth, height: 150 })); ro.observe(box.current);
    return () => { ro.disconnect(); u.destroy(); };
  }, [rows, cols]);
  return html`<div class="card"><b>${title}</b><div ref=${box} class="chart"></div></div>`;
}
const gb = v => +(v / 2 ** 30).toFixed(1);
const C = {
  mem: [{ key: 'mem_used', label: 'память, ГБ', color: '#e0a030', f: gb }, { key: 'swap_used', label: 'swap, ГБ', color: '#c79bff', f: gb }],
  gpu: [{ key: 'gpu_busy', label: 'GPU, %', color: '#6a8ad0' }, { key: 'vram_used', label: 'VRAM, ГБ', color: '#4a9a5a', f: gb }],
  load: [{ key: 'load1', label: 'load 1 мин', color: '#e05050' }, { key: 'cpu_temp', label: 'CPU, °C', color: '#e0a030' }],
};

export function Machine({ route }) {
  const hours = +route.params.h || 24;
  const d = usePoll(`/api/machine?hours=${hours}`, 15000, null);
  if (!d) return html`<div class="page dim">загрузка…</div>`;
  const n = d.now;
  return html`<div class="page"><h2>Машина <small>Z13</small></h2>
    <div class="cards">
      <div class="card"><b>Память</b><div>${GB(n.mem_used)} из ${GB(n.mem_total)}</div><div class="dim">swap ${GB(n.swap_used)} · давление ${n.psi_mem ?? '—'}%</div></div>
      <div class="card"><b>GPU</b><div>загрузка ${n.gpu_busy ?? '—'}%</div><div class="dim">VRAM ${GB(n.vram_used)} из ${GB(n.vram_total)}</div></div>
      <div class="card"><b>Диск /</b><div>${GB(n.disk_used)} из ${GB(n.disk_total)}</div></div>
      <div class="card"><b>Процессор</b><div>load ${n.load1 ?? '—'} · ${n.cpu_temp != null ? n.cpu_temp.toFixed(0) + ' °C' : '—'}</div><div class="dim">контейнеров docker: ${n.containers ?? '—'}</div></div>
    </div>
    <div class="seg">${[6, 24, 72, 168].map(h => html`<a class=${'chip' + (h === hours ? ' on' : '')} href=${'#/machine?h=' + h}>${h < 48 ? h + ' ч' : h / 24 + ' д'}</a>`)}</div>
    <div class="cards"><${Line} title="Память и swap" rows=${d.history} cols=${C.mem} /><${Line} title="GPU" rows=${d.history} cols=${C.gpu} /><${Line} title="Загрузка и температура" rows=${d.history} cols=${C.load} /></div>
  </div>`;
}
