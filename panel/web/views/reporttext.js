// Строка «Отчёт» раздела «Агент» — чистые функции без импортов (их гоняет и тест в node): из блока `report` ответа /api/agent/view
// (ядро: `aia agent show --json`) получают текст состояния и ссылку на документ. Только чтение: правит report.md ядро (`aia agent report --write`).

// «обновлён 2026-12-20 (6 дн.)» / «устарел: …» / «нет файла report.md»
export function reportText(r) {
  if (!r || !r.present) return 'Отчёт: нет файла report.md';
  if (!r.updated) return 'Отчёт: устарел — в файле нет строки «Updated: ГГГГ-ММ-ДД»';
  const d = `обновлён ${r.updated} (${r.days} дн.)`;
  return r.stale ? `Отчёт: устарел — ${d}, порог ${r.stale_days} дн.` : `Отчёт: ${d}`;
}

// ссылка на документ во вкладке панели: адрес = состояние (#/sessions?doc=<путь>)
export function docHref(path) { return path ? '#/sessions?doc=' + encodeURIComponent(path) : ''; }

// последний сохранённый отчёт (report-last.md в доме): первые строки; null — его нет
export function lastHead(last) { return last && last.path ? { href: docHref(last.path), head: (last.head || []).slice(0, 6).join('\n') } : null; }
