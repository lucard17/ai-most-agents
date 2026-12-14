// Обёртка над uPlot: линия(и) по времени. x — секунды, размер — по контейнеру, при смене данных пересоздаётся.
import { html } from '/ui/kit.js';
import { useEffect, useRef } from 'preact/hooks';
import uPlot from 'uplot';

export const fmtTok = v => v == null ? '' : v >= 1e9 ? (v / 1e9).toFixed(1) + 'G' : v >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : v >= 1e3 ? Math.round(v / 1e3) + 'k' : String(v);
export const fmtT = v => new Date(v * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });

// xs — общий ряд времени, lines: [{label, color, ys, fill?, show?}]
export function Lines({ xs, lines, height = 160, yfmt = fmtTok, ymax = null }) {
  const box = useRef(null);
  useEffect(() => {
    if (!box.current || !xs || !xs.length) return;
    const grid = { stroke: '#2b2f38', width: 1 }, ax = { stroke: '#8a909c', grid, ticks: grid };
    const u = new uPlot({ width: box.current.clientWidth || 600, height, padding: [8, 8, 0, 0],
      series: [{ label: 'время', value: (_, v) => v ? fmtT(v) : '--' }, ...lines.map(l => ({ label: l.label, stroke: l.color, width: l.width || 2, dash: l.dash, fill: l.fill, show: l.show !== false, spanGaps: true, points: { show: false } }))],
      scales: ymax ? { y: { range: (u, lo, hi) => [0, Math.max(ymax, hi) * 1.04] } } : {},   // верхняя граница — заданный максимум, график сам раздвигается
      axes: [{ ...ax, space: 110, values: (_, t) => t.map(fmtT) }, { ...ax, size: 56, values: (_, t) => t.map(yfmt) }],
    }, [xs, ...lines.map(l => l.ys)], box.current);
    const ro = new ResizeObserver(() => u.setSize({ width: box.current.clientWidth, height })); ro.observe(box.current);
    return () => { ro.disconnect(); u.destroy(); };
  }, [JSON.stringify([xs, lines, height, ymax])]);   // по содержимому: новые массивы на каждый опрос не пересоздают график
  return html`<div ref=${box} class="chart">${!xs || !xs.length ? html`<div class="dim">данных за период нет</div>` : null}</div>`;
}

// Столбики с накоплением: xs — середины корзин (секунды), ширина корзины — step, bars: [{label, color, ys}] снизу вверх.
// Легенда uPlot выключена; своя постоянная — Legend под графиком. Ряды рисуются кумулятивно, от верхнего к нижнему.
export function Bars({ xs, bars, step = 3600, height = 160, yfmt = fmtTok }) {
  const box = useRef(null);
  useEffect(() => {
    if (!box.current || !xs || !xs.length) return;
    const acc = []; let run = xs.map(() => 0);
    for (const b of bars) { run = run.map((v, i) => v + (b.ys[i] || 0)); acc.push(run); }
    const order = bars.map((_, i) => i).reverse();           // верхний слой (полная сумма) рисуется первым, нижние — поверх
    const grid = { stroke: '#2b2f38', width: 1 }, ax = { stroke: '#8a909c', grid, ticks: grid };
    const u = new uPlot({ width: box.current.clientWidth || 600, height, padding: [8, 8, 0, 0], legend: { show: false }, cursor: { show: false },
      series: [{ label: 'время' }, ...order.map(i => ({ label: bars[i].label, stroke: bars[i].color, fill: bars[i].color, width: 0, points: { show: false },
        paths: uPlot.paths.bars({ size: [0.9, 60], gap: 0 }) }))],
      scales: { y: { range: (u, lo, hi) => [0, hi * 1.04 || 1] } },
      axes: [{ ...ax, space: 110, values: (_, t) => t.map(fmtT) }, { ...ax, size: 56, values: (_, t) => t.map(yfmt) }],
    }, [xs, ...order.map(i => acc[i])], box.current);
    const ro = new ResizeObserver(() => u.setSize({ width: box.current.clientWidth, height })); ro.observe(box.current);
    return () => { ro.disconnect(); u.destroy(); };
  }, [JSON.stringify([xs, bars, step, height])]);
  return html`<div ref=${box} class="chart">${!xs || !xs.length ? html`<div class="dim">данных за период нет</div>` : null}</div>`;
}

// Постоянная легенда: цветной квадрат и имя.
export function Legend({ items }) {
  return html`<div class="legend">${items.map(i => html`<span class="lg"><i style=${'background:' + i.color}></i>${i.label}</span>`)}</div>`;
}
