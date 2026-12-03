/* LogSight web UI — без зависимостей. Состояние: текущий файл + фильтры; всё остальное тянется с API. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const LEVEL_COLORS = { TRACE: '#4fc3f7', DEBUG: '#4fc3f7', INFO: '#4fd08c', NOTICE: '#7aa2f7', WARN: '#ffc857',
  ERROR: '#ff5c6c', CRITICAL: '#ff2d4a', FATAL: '#c8102e', UNKNOWN: '#555b66' };
const ERR = new Set(['ERROR', 'CRITICAL', 'FATAL']);

const state = { sid: null, files: [], report: null, page: 0, pageSize: 100, order: 'asc', live: null, tab: 'dash' };

// ------------------------------------------------------------ helpers
const fmtN = n => (n ?? 0).toLocaleString('ru-RU');
const fmtTs = iso => iso ? iso.replace('T', ' ').slice(0, 19) : '';
const fmtDur = s => { if (s == null) return ''; s = Math.round(s); const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return [d && d + 'д', h && h + 'ч', m && m + 'м', (s % 60) + 'с'].filter(Boolean).join(' '); };
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const lvl = l => `<span class="lvl lvl-${l || 'UNKNOWN'}">${l || '–'}</span>`;
function toast(msg, err = false) { const t = $('#toast'); t.textContent = msg; t.className = 'show' + (err ? ' err' : ''); setTimeout(() => t.className = '', 2500); }
async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch { } throw new Error(m); }
  return r.json();
}
function filterParams() {
  const p = new URLSearchParams();
  const g = $('#grep').value.trim(), l = $('#level').value, s = $('#since').value.trim(), u = $('#until').value.trim();
  if (g) p.set('grep', g); if (l) p.set('level', l); if (s) p.set('since', s); if (u) p.set('until', u);
  $('#where').value.trim().split(/\s+/).filter(Boolean).forEach(w => p.append('where', w));
  return p;
}

// ------------------------------------------------------------ files
async function loadFiles() {
  state.files = await api('/api/files');
  const ul = $('#files'); ul.innerHTML = '';
  for (const f of state.files) {
    const li = document.createElement('li'); li.className = f.id === state.sid ? 'active' : '';
    li.innerHTML = `<span class="fname" title="${esc(f.path)}">${esc(f.name)}</span><span class="fcount">${fmtN(f.entries)}</span><span class="fclose" title="закрыть">✕</span>`;
    li.onclick = () => selectFile(f.id);
    $('.fclose', li).onclick = async e => { e.stopPropagation(); await api('/api/files/' + f.id, { method: 'DELETE' }); if (state.sid === f.id) state.sid = null; loadFiles().then(() => state.sid ? null : showEmpty()); };
    ul.appendChild(li);
  }
  if (!state.sid && state.files.length) selectFile(state.files[0].id);
}
function showEmpty() { $('#empty').hidden = false; $('#app').hidden = true; }
async function selectFile(id) {
  state.sid = id; state.page = 0; stopLive();
  $$('#files li').forEach((li, i) => li.classList.toggle('active', state.files[i].id === id));
  $('#empty').hidden = true; $('#app').hidden = false;
  await refresh();
}
async function uploadFiles(files) {
  for (const f of files) {
    const fd = new FormData(); fd.append('file', f);
    toast(`Загружаю ${f.name}…`);
    try { const r = await api('/api/upload', { method: 'POST', body: fd }); toast(`${r.name}: ${fmtN(r.entries)} записей`); state.sid = r.id; }
    catch (e) { toast('Ошибка: ' + e.message, true); }
  }
  await loadFiles(); if (state.sid) selectFile(state.sid);
}

// ------------------------------------------------------------ refresh
async function refresh() {
  if (!state.sid) return;
  try {
    state.report = await api(`/api/report/${state.sid}?${filterParams()}`);
  } catch (e) { toast(e.message, true); return; }
  renderDash(state.report); renderErrors(state.report); renderHttp(state.report);
  const q = filterParams().toString();
  $('#expMd').href = `/api/export/${state.sid}?fmt=markdown&${q}`; $('#expJson').href = `/api/export/${state.sid}?fmt=json&${q}`;
  await loadEntries();
}

// ------------------------------------------------------------ dashboard
function renderDash(r) {
  const warns = (r.levels.WARN || 0) + (r.levels.NOTICE || 0);
  $('#kEntries').textContent = fmtN(r.filtered_entries); $('#kErrors').textContent = fmtN(r.error_count); $('#kWarns').textContent = fmtN(warns);
  $('#kRate').textContent = r.rate_per_min ? r.rate_per_min.toFixed(1) : '–';
  $('#kPeriod').textContent = r.time_start ? `${fmtTs(r.time_start)} → ${fmtTs(r.time_end)}` : 'нет меток времени';
  $('#kDuration').textContent = r.duration_seconds != null ? `период · ${fmtDur(r.duration_seconds)}` : 'период';
  $('#kAnom').textContent = r.anomalies.length; $('#kAnom').className = 'kpi-v ' + (r.anomalies.length ? 'red' : 'green');
  $('#entriesCount').textContent = fmtN(r.filtered_entries); $('#errorsCount').textContent = fmtN(r.error_count);
  drawTimeline(r); 
  $('#levels').innerHTML = Object.entries(r.levels).map(([k, v]) => `<div class="bar-row">${lvl(k)}<span class="n">${fmtN(v)} · ${(100 * v / r.filtered_entries).toFixed(1)}%</span><div class="bar" style="width:${100 * v / r.filtered_entries}%;background:${LEVEL_COLORS[k]}"></div></div>`).join('');
  const icons = { spike: '📈', error_burst: '🔥', new_error: '🆕', gap: '🔇' };
  $('#anomalies').innerHTML = r.anomalies.length ? r.anomalies.map(a => `<li class="${a.kind}" data-at="${a.at || ''}" title="клик — показать записи около этого времени"><span class="t">${icons[a.kind] || ''} ${a.at ? fmtTs(a.at).slice(11) : ''}</span>${esc(a.description)}</li>`).join('') : '<li style="border-color:var(--green);background:none" class="muted">аномалий не обнаружено</li>';
  $$('#anomalies li[data-at]').forEach(li => li.onclick = () => { if (!li.dataset.at) return; zoomAround(li.dataset.at, r.bucket_seconds * 3); });
  $('#topMessages').innerHTML = r.top_messages.map(m => `<tr class="clickable" title="${esc(m.example)}"><td class="n">${fmtN(m.count)}</td><td class="tpl">${esc(m.template)}</td></tr>`).join('');
  $$('#topMessages tr').forEach((tr, i) => tr.onclick = () => grepTemplate(r.top_messages[i].template));
  const srcMax = Math.max(1, ...r.top_sources.map(s => s[1]));
  $('#sources').innerHTML = r.top_sources.map(([s, n]) => `<div class="bar-row"><span title="${esc(s)}" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s)}</span><span class="n">${fmtN(n)}</span><div class="bar" style="width:${100 * n / srcMax}%"></div></div>`).join('') || '<span class="muted">—</span>';
  $('#formats').innerHTML = Object.entries(r.formats).map(([k, v]) => `<span class="chip">${k} <b>${fmtN(v)}</b></span>`).join('') + (r.multiline_entries ? `<span class="chip">многострочных <b>${fmtN(r.multiline_entries)}</b></span>` : '');
  $('#tlInfo').textContent = r.timeline.length ? `шаг ${r.bucket_seconds}с · ${r.timeline.length} корзин` : '';
}
function grepTemplate(tpl) {
  // шаблон -> regex: плейсхолдеры в .+?, остальное экранируем
  const rx = tpl.split(/(<[a-z]+>)/).map(p => p.startsWith('<') && p.endsWith('>') ? '.+?' : p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('');
  $('#grep').value = rx; switchTab('entries'); refresh();
}
function zoomAround(iso, seconds) {
  const t = new Date(iso); const a = new Date(t.getTime() - seconds * 1000), b = new Date(t.getTime() + seconds * 1000);
  const f = d => d.toISOString().slice(0, 19).replace('T', ' ');
  $('#since').value = f(a); $('#until').value = f(b); switchTab('entries'); refresh();
}

// --- timeline (stacked bars, canvas)
let tlBuckets = [];
function drawTimeline(r) {
  const c = $('#timeline'), dpr = window.devicePixelRatio || 1;
  const W = c.clientWidth, H = 180; c.width = W * dpr; c.height = H * dpr;
  const ctx = c.getContext('2d'); ctx.scale(dpr, dpr); ctx.clearRect(0, 0, W, H);
  tlBuckets = r.timeline; if (!tlBuckets.length) { ctx.fillStyle = '#8a94a6'; ctx.fillText('нет меток времени', 10, 20); return; }
  const padL = 40, padB = 24, padT = 8, n = tlBuckets.length, bw = (W - padL) / n, max = Math.max(1, ...tlBuckets.map(b => b.total));
  const order = ['TRACE', 'DEBUG', 'INFO', 'NOTICE', 'WARN', 'ERROR', 'CRITICAL', 'FATAL', 'UNKNOWN'];
  ctx.strokeStyle = '#28303d'; ctx.fillStyle = '#8a94a6'; ctx.font = '11px sans-serif'; ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) { const y = padT + (H - padT - padB) * i / 4; ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W, y); ctx.stroke(); ctx.fillText(Math.round(max * (1 - i / 4)), padL - 6, y + 4); }
  tlBuckets.forEach((b, i) => {
    let y = H - padB;
    for (const k of order) { const v = b.by_level[k]; if (!v) continue; const h = v / max * (H - padT - padB); ctx.fillStyle = LEVEL_COLORS[k]; ctx.fillRect(padL + i * bw + 0.5, y - h, Math.max(1, bw - 1), h); y -= h; }
  });
  ctx.textAlign = 'center'; ctx.fillStyle = '#8a94a6';
  const step = Math.ceil(n / Math.max(1, Math.floor(W / 90)));
  for (let i = 0; i < n; i += step) { const d = tlBuckets[i].start; ctx.fillText(d.slice(11, 16) || d.slice(0, 10), padL + i * bw + bw / 2, H - 8); }
  const present = order.filter(k => tlBuckets.some(b => b.by_level[k]));
  $('#legend').innerHTML = present.map(k => `<span><i style="background:${LEVEL_COLORS[k]}"></i>${k}</span>`).join('');
  c.onclick = e => { const i = Math.floor((e.offsetX - padL) / bw); if (i >= 0 && i < n) { const a = tlBuckets[i].start, b = new Date(new Date(a).getTime() + r.bucket_seconds * 1000); $('#since').value = a.slice(0, 19).replace('T', ' '); $('#until').value = b.toISOString().slice(0, 19).replace('T', ' '); switchTab('entries'); refresh(); } };
  c.onmousemove = e => { const i = Math.floor((e.offsetX - padL) / bw); c.title = (i >= 0 && i < n) ? `${fmtTs(tlBuckets[i].start)} — ${tlBuckets[i].total} записей` + Object.entries(tlBuckets[i].by_level).map(([k, v]) => `\n${k}: ${v}`).join('') : ''; };
}

// ------------------------------------------------------------ errors
function renderErrors(r) {
  $('#topErrors').innerHTML = r.top_errors.length ? r.top_errors.map(m => `<tr class="clickable"><td class="n">${fmtN(m.count)}</td><td class="tpl">${esc(m.template)}<div class="muted small">${esc(m.example.split('\n')[0].slice(0, 160))}</div></td></tr>`).join('') : '<tr><td class="muted">ошибок нет 🎉</td></tr>';
  $$('#topErrors tr.clickable').forEach((tr, i) => tr.onclick = () => { $('#level').value = 'ERROR'; grepTemplate(r.top_errors[i].template); });
  $('#excCard').hidden = !r.exceptions.length;
  $('#exceptions').innerHTML = r.exceptions.map(([n, c]) => `<span class="chip">${esc(n)} <b>${c}</b></span>`).join(' ');
}

// ------------------------------------------------------------ http
function renderHttp(r) {
  const h = r.http; $('#httpTab').hidden = !h; if (!h) { if (state.tab === 'http') switchTab('dash'); return; }
  const k = [];
  if (h.requests != null) k.push(['запросов', fmtN(h.requests)], ['5xx', h.error_rate + '%', h.error_rate > 1 ? 'red' : 'green'], ['трафик', (h.bytes_total / 1e6).toFixed(1) + ' MB']);
  if (h.latency_ms) k.push(['p50', h.latency_ms.p50.toFixed(0) + ' ms'], ['p90', h.latency_ms.p90.toFixed(0) + ' ms'], ['p99', h.latency_ms.p99.toFixed(0) + ' ms', h.latency_ms.p99 > 1000 ? 'yellow' : '']);
  $('#httpKpis').innerHTML = k.map(([l, v, c]) => `<div class="kpi"><div class="kpi-v ${c || ''}">${v}</div><div class="kpi-l">${l}</div></div>`).join('');
  drawStatus(h.status || {});
  $('#latency').innerHTML = h.latency_ms ? `<div class="bar-row"><span>avg</span><span class="n">${h.latency_ms.avg.toFixed(0)} ms</span><div class="bar" style="width:${100 * h.latency_ms.avg / h.latency_ms.max}%"></div></div>` + ['p50', 'p90', 'p99', 'max'].map(p => `<div class="bar-row"><span>${p}</span><span class="n">${h.latency_ms[p].toFixed(0)} ms</span><div class="bar" style="width:${100 * h.latency_ms[p] / h.latency_ms.max}%;background:${p === 'p99' || p === 'max' ? 'var(--red)' : 'var(--accent)'}"></div></div>`).join('') + `<div class="muted small" style="margin-top:6px">по ${fmtN(h.latency_ms.count)} запросам с измеренным временем</div>` : '<span class="muted">время ответа не записано в лог</span>';
  const tbl = (rows, fn) => rows.map(x => `<tr class="clickable"><td class="n">${fmtN(x[1])}</td><td class="tpl">${esc(x[0])}</td></tr>`).join('');
  $('#topPaths').innerHTML = tbl(h.top_paths || []); $$('#topPaths tr').forEach((tr, i) => tr.onclick = () => { $('#where').value = `path=${h.top_paths[i][0]}*`; switchTab('entries'); refresh(); });
  $('#topIps').innerHTML = tbl(h.top_ips || []); $$('#topIps tr').forEach((tr, i) => tr.onclick = () => { $('#where').value = `ip=${h.top_ips[i][0]}`; switchTab('entries'); refresh(); });
  $('#slowest').innerHTML = (h.slowest || []).map(([ms, p]) => `<tr><td class="n">${ms.toFixed(0)} ms</td><td class="tpl">${esc(p)}</td></tr>`).join('') || '<tr><td class="muted">—</td></tr>';
}
function drawStatus(status) {
  const c = $('#statusChart'), dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = 160;
  c.width = W * dpr; c.height = H * dpr; const ctx = c.getContext('2d'); ctx.scale(dpr, dpr);
  const ks = Object.keys(status), max = Math.max(1, ...Object.values(status)), bw = (W - 30) / Math.max(1, ks.length);
  ctx.font = '11px sans-serif'; ctx.textAlign = 'center';
  ks.forEach((k, i) => { const v = status[k], h = v / max * (H - 40), x = 15 + i * bw; ctx.fillStyle = k >= 500 ? '#ff5c6c' : k >= 400 ? '#ffc857' : k >= 300 ? '#7aa2f7' : '#4fd08c'; ctx.fillRect(x + bw * 0.15, H - 24 - h, bw * 0.7, h); ctx.fillStyle = '#e6e9ef'; ctx.fillText(fmtN(v), x + bw / 2, H - 28 - h); ctx.fillStyle = '#8a94a6'; ctx.fillText(k, x + bw / 2, H - 8); });
}

// ------------------------------------------------------------ entries
async function loadEntries() {
  const p = filterParams(); p.set('offset', state.page * state.pageSize); p.set('limit', state.pageSize); p.set('order', state.order);
  let d; try { d = await api(`/api/entries/${state.sid}?${p}`); } catch (e) { toast(e.message, true); return; }
  const tb = $('#entries tbody'); tb.innerHTML = '';
  for (const e of d.items) tb.appendChild(entryRow(e));
  $('#entriesInfo').textContent = `${fmtN(d.total)} записей`;
  const pages = Math.max(1, Math.ceil(d.total / state.pageSize));
  $('#pageInfo').textContent = `${state.page + 1} / ${pages}`; $('#prev').disabled = state.page === 0; $('#next').disabled = state.page >= pages - 1;
}
function entryRow(e) {
  const tr = document.createElement('tr');
  tr.innerHTML = `<td class="n">${e.line_no}</td><td>${fmtTs(e.timestamp).slice(5)}</td><td>${lvl(e.level)}</td><td>${esc((e.source || '').slice(0, 24))}</td><td class="msg">${esc(e.message.slice(0, 300))}${e.fields.multiline ? ` <span class="pill">+${e.fields.multiline - 1} строк</span>` : ''}</td>`;
  tr.onclick = () => { $$('#entries tr.selected').forEach(x => x.classList.remove('selected')); tr.classList.add('selected'); openDrawer(e); };
  return tr;
}
async function openDrawer(e) {
  $('#drawer').hidden = false; $('#dLine').textContent = '#' + e.line_no;
  $('#dMeta').innerHTML = [['формат', e.format], ['время', fmtTs(e.timestamp)], ['уровень', e.level], ['источник', e.source], ...Object.entries(e.fields)].filter(x => x[1] != null).map(([k, v]) => `<span class="chip"><b>${esc(k)}</b> ${esc(v)}</span>`).join('');
  $('#dRaw').textContent = e.raw;
  $('#dContext').innerHTML = '<span class="muted">…</span>';
  try {
    const ctx = await api(`/api/context/${state.sid}/${e.line_no}`);
    $('#dContext').innerHTML = ctx.map(x => `<div class="${x.line_no === e.line_no ? 'cur' : ''}"><span class="ln">${x.line_no}</span>${lvl(x.level)} ${esc(x.raw.split('\n')[0].slice(0, 300))}</div>`).join('');
  } catch { $('#dContext').innerHTML = ''; }
}

// ------------------------------------------------------------ live (SSE)
function startLive() {
  if (!state.sid) return; stopLive();
  state.live = new EventSource(`/api/tail/${state.sid}`);
  let pending = 0;
  state.live.onmessage = ev => {
    const e = JSON.parse(ev.data);
    if (state.tab === 'entries' && state.order === 'desc' && state.page === 0) { const tb = $('#entries tbody'); tb.prepend(entryRow(e)); if (tb.children.length > state.pageSize) tb.lastChild.remove(); }
    if (ERR.has(e.level)) toast('⚠ ' + e.message.slice(0, 80), true);
    if (!pending) pending = setTimeout(() => { pending = 0; refreshReportOnly(); }, 1500);
  };
  state.live.onerror = () => { toast('live-соединение потеряно', true); stopLive(); };
  $('#live').checked = true; toast('live: слежу за файлом');
}
function stopLive() { if (state.live) { state.live.close(); state.live = null; } $('#live').checked = false; }
async function refreshReportOnly() { try { state.report = await api(`/api/report/${state.sid}?${filterParams()}`); renderDash(state.report); renderErrors(state.report); renderHttp(state.report); if (state.tab !== 'entries' || state.order !== 'desc') loadEntries(); } catch { } }

// ------------------------------------------------------------ wiring
function switchTab(name) {
  state.tab = name; $$('.tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === name)); $$('.tab').forEach(t => t.classList.toggle('active', t.id === 'tab-' + name));
  // canvas, нарисованный в скрытой вкладке, имеет нулевую ширину — перерисовываем после показа
  if (state.report) { if (name === 'dash') drawTimeline(state.report); if (name === 'http' && state.report.http) drawStatus(state.report.http.status || {}); }
}
$$('.tabs button').forEach(b => b.onclick = () => switchTab(b.dataset.tab));
$('#apply').onclick = () => { state.page = 0; refresh(); };
['#grep', '#where', '#since', '#until'].forEach(s => $(s).addEventListener('keydown', e => { if (e.key === 'Enter') { state.page = 0; refresh(); } }));
$('#level').onchange = () => { state.page = 0; refresh(); };
$('#reset').onclick = () => { ['#grep', '#where', '#since', '#until', '#level'].forEach(s => $(s).value = ''); state.page = 0; refresh(); };
$('#order').onchange = e => { state.order = e.target.value; state.page = 0; loadEntries(); };
$('#prev').onclick = () => { state.page--; loadEntries(); }; $('#next').onclick = () => { state.page++; loadEntries(); };
$('#dClose').onclick = () => $('#drawer').hidden = true;
document.addEventListener('keydown', e => { if (e.key === 'Escape') $('#drawer').hidden = true; if (e.key === '/' && document.activeElement.tagName !== 'INPUT') { e.preventDefault(); $('#grep').focus(); } });
$('#live').onchange = e => e.target.checked ? startLive() : stopLive();
$('#upload').onchange = e => uploadFiles(e.target.files);
$('#demoBtn').onclick = async () => { toast('Генерирую демо-логи…'); const r = await api('/api/demo', { method: 'POST' }); state.sid = r[0].id; await loadFiles(); selectFile(state.sid); };
$('#openBtn').onclick = async () => { try { const r = await api('/api/open', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: $('#openPath').value }) }); state.sid = r.id; await loadFiles(); selectFile(r.id); } catch (e) { toast(e.message, true); } };
$('#openPath').addEventListener('keydown', e => { if (e.key === 'Enter') $('#openBtn').click(); });
['dragenter', 'dragover'].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); $('#empty').classList.add('drag'); }));
['dragleave', 'drop'].forEach(ev => document.addEventListener(ev, e => { e.preventDefault(); $('#empty').classList.remove('drag'); }));
document.addEventListener('drop', e => { if (e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files); });
window.addEventListener('resize', () => { if (state.report) { drawTimeline(state.report); if (state.report.http) drawStatus(state.report.http.status || {}); } });
loadFiles();
