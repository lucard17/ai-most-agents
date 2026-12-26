// Pure helper of the drag reorder: no imports, so a test can run it under node.
// `names` — the order on screen (with the moved card already in place); `oldRank` — the saved order. A name saved before but not on screen now
// (a remote node that has not answered yet or is down) keeps its old relative place: it goes right after its nearest saved predecessor that is in the result.
export function keepHidden(names, oldRank) {
  const out = names.slice(), seen = new Set(out);
  (oldRank || []).forEach((n, k) => {
    if (seen.has(n)) return;
    let at = 0;
    for (let j = k - 1; j >= 0; j--) { const p = out.indexOf(oldRank[j]); if (p >= 0) { at = p + 1; break; } }
    out.splice(at, 0, n); seen.add(n);
  });
  return out;
}
