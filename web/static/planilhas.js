/* Página de manipulação em massa de planilhas.
   O formulário é montado a partir da declaração da operação vinda do
   backend (OPERATIONS), então uma operação nova aparece aqui sozinha. */

const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"]/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

const state = { op: null, ds: {}, page: {}, jobId: null };

const PAGE_SIZES = [25, 50, 100, 200];
const TYPE_BADGE = { 'número':'text-bg-primary', 'data':'text-bg-warning',
                     'texto':'text-bg-secondary', 'booleano':'text-bg-info' };

/* ---------------- operação ---------------- */
function onOperationChange() {
  state.op = OPERATIONS.find(o => o.name === $('operation').value);
  state.ds = {}; state.page = {};
  $('op-desc').textContent = state.op ? state.op.description : '';
  renderInputs();
  renderFields();
  resetResult();
}

/* ---------------- upload ---------------- */
function renderInputs() {
  const op = state.op;
  if (!op) return;
  $('inputs').innerHTML = op.inputs.map(i => `
    <div class="col-lg-6">
      <div class="fw-semibold small mb-1">${esc(i.label)}</div>
      <div class="dropzone" id="dz-${i.role}" data-role="${i.role}">
        <div class="text-secondary small">
          Arraste o arquivo aqui ou clique para escolher<br>
          <span class="opacity-75">.xlsx, .xlsm, .xls, .csv, .txt, .ods</span>
        </div>
      </div>
      <input type="file" id="file-${i.role}" class="d-none"
             accept=".xlsx,.xlsm,.xls,.csv,.txt,.tsv,.ods">
      ${i.help ? `<div class="form-text">${esc(i.help)}</div>` : ''}
      <div id="meta-${i.role}" class="mt-2"></div>
    </div>`).join('');

  op.inputs.forEach(i => {
    const dz = $('dz-' + i.role), inp = $('file-' + i.role);
    dz.onclick = () => inp.click();
    inp.onchange = () => { if (inp.files[0]) upload(i.role, inp.files[0]); };
    dz.addEventListener('dragover', e => {
      e.preventDefault(); dz.classList.add('over');
    });
    dz.addEventListener('dragleave', () => dz.classList.remove('over'));
    dz.addEventListener('drop', e => {
      e.preventDefault(); dz.classList.remove('over');
      if (e.dataTransfer.files[0]) upload(i.role, e.dataTransfer.files[0]);
    });
  });
}

async function upload(role, file) {
  const dz = $('dz-' + role);
  dz.innerHTML = `<div class="small text-secondary">Lendo ${esc(file.name)}…</div>`;
  const fd = new FormData();
  fd.append('file', file);
  let r;
  try {
    r = await (await fetch('/planilhas/api/upload', {method:'POST', body:fd})).json();
  } catch (e) { r = {ok:false, message:'Falha de rede: ' + e}; }
  if (!r.ok) {
    dz.classList.remove('loaded');
    dz.innerHTML = `<div class="small text-danger">${esc(r.message)}</div>
                    <div class="small text-secondary">Clique para tentar outro arquivo.</div>`;
    return;
  }
  state.ds[role] = r.dataset;
  state.page[role] = {offset: 0, limit: 50};
  renderDataset(role);
  renderFields();
}

/* ---------------- ficha do arquivo ---------------- */
function renderDataset(role) {
  const d = state.ds[role], dz = $('dz-' + role);
  dz.classList.add('loaded');
  dz.innerHTML = `<div class="d-flex justify-content-between align-items-center">
      <div><span class="fw-semibold">${esc(d.filename)}</span>
        <span class="small text-secondary">— ${d.total_rows.toLocaleString('pt-BR')} linha(s), ${d.total_columns} coluna(s)</span></div>
      <span class="small text-primary">trocar arquivo</span>
    </div>`;

  const opts = [];
  if (d.sheets && d.sheets.length) {
    opts.push(`<div class="col-auto"><label class="form-label mb-0 small">Aba</label>
      <select class="form-select form-select-sm" onchange="reload('${role}')" id="sheet-${role}">
        ${d.sheets.map(s => `<option ${s===d.sheet?'selected':''}>${esc(s)}</option>`).join('')}
      </select></div>`);
  }
  if (d.kind === 'csv') {
    const seps = [[';','ponto-e-vírgula ;'], [',','vírgula ,'], ['\t','tabulação'], ['|','pipe |']];
    const encs = ['utf-8-sig','utf-8','cp1252','latin1'];
    opts.push(`<div class="col-auto"><label class="form-label mb-0 small">Separador</label>
      <select class="form-select form-select-sm" onchange="reload('${role}')" id="sep-${role}">
        ${seps.map(([v,l]) => `<option value="${v==='\t'?'\\t':v}" ${v===d.sep?'selected':''}>${esc(l)}</option>`).join('')}
      </select></div>
      <div class="col-auto"><label class="form-label mb-0 small">Encoding</label>
      <select class="form-select form-select-sm" onchange="reload('${role}')" id="enc-${role}">
        ${encs.map(e => `<option ${e===d.encoding?'selected':''}>${e}</option>`).join('')}
      </select></div>`);
  }

  $('meta-' + role).innerHTML = `
    <div class="row g-2 align-items-end mb-2">${opts.join('')}</div>
    <div class="accordion" id="acc-${role}">
      <div class="accordion-item">
        <h2 class="accordion-header"><button class="accordion-button collapsed py-2 small" type="button"
          data-bs-toggle="collapse" data-bs-target="#cols-${role}">Colunas e tipos (${d.total_columns})</button></h2>
        <div id="cols-${role}" class="accordion-collapse collapse" data-bs-parent="#acc-${role}">
          <div class="accordion-body p-0 profile-wrap">${profileTable(d)}</div>
        </div>
      </div>
      <div class="accordion-item">
        <h2 class="accordion-header"><button class="accordion-button collapsed py-2 small" type="button"
          data-bs-toggle="collapse" data-bs-target="#rows-${role}"
          onclick="loadRows('${role}')">Amostra das linhas</button></h2>
        <div id="rows-${role}" class="accordion-collapse collapse" data-bs-parent="#acc-${role}">
          <div class="accordion-body p-2" id="rowsbody-${role}"></div>
        </div>
      </div>
    </div>`;
}

function profileTable(d) {
  return `<table class="table table-sm table-striped mb-0 table-preview">
    <thead><tr><th>coluna</th><th>tipo</th><th class="text-end">vazios</th>
      <th class="text-end">distintos</th></tr></thead><tbody>
    ${d.profile.map(c => `<tr>
      <td>${esc(c.name)}</td>
      <td><span class="badge col-type ${TYPE_BADGE[c.type] || 'text-bg-secondary'}">${esc(c.type)}</span></td>
      <td class="text-end ${c.nulls ? 'text-danger' : ''}">${c.nulls} <span class="text-secondary">(${c.null_pct}%)</span></td>
      <td class="text-end">${c.distinct}</td></tr>`).join('')}
    </tbody></table>`;
}

async function reload(role) {
  const d = state.ds[role];
  const body = {};
  if ($('sheet-' + role)) body.sheet = $('sheet-' + role).value;
  if ($('sep-' + role)) body.sep = $('sep-' + role).value.replace('\\t', '\t');
  if ($('enc-' + role)) body.encoding = $('enc-' + role).value;
  const r = await (await fetch(`/planilhas/api/dataset/${d.id}/reload`, {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify(body)})).json();
  if (!r.ok) { alert(r.message); return; }
  state.ds[role] = r.dataset;
  state.page[role] = {offset: 0, limit: state.page[role].limit};
  renderDataset(role);
  renderFields();
}

/* ---------------- preview paginado (linhas vêm sob demanda) ---------------- */
async function loadRows(role, offset) {
  const d = state.ds[role], pg = state.page[role];
  if (offset !== undefined) pg.offset = Math.max(0, offset);
  const box = $('rowsbody-' + role);
  box.innerHTML = '<div class="small text-secondary">carregando…</div>';
  const r = await (await fetch(
    `/planilhas/api/dataset/${d.id}/rows?offset=${pg.offset}&limit=${pg.limit}`)).json();
  if (!r.ok) { box.innerHTML = `<div class="small text-danger">${esc(r.message)}</div>`; return; }

  const fim = Math.min(r.offset + r.rows.length, r.total);
  box.innerHTML = `
    <div class="d-flex gap-2 align-items-center mb-2 flex-wrap">
      <button class="btn btn-sm btn-outline-secondary" ${pg.offset<=0?'disabled':''}
        onclick="loadRows('${role}', ${pg.offset - pg.limit})">‹ anterior</button>
      <button class="btn btn-sm btn-outline-secondary" ${fim>=r.total?'disabled':''}
        onclick="loadRows('${role}', ${pg.offset + pg.limit})">próxima ›</button>
      <span class="small text-secondary">linhas ${r.total ? r.offset+1 : 0}–${fim} de ${r.total.toLocaleString('pt-BR')}</span>
      <select class="form-select form-select-sm w-auto" onchange="setPageSize('${role}', this.value)">
        ${PAGE_SIZES.map(n => `<option ${n===pg.limit?'selected':''}>${n}</option>`).join('')}
      </select>
      <span class="small text-secondary">por página</span>
      <input class="form-control form-control-sm w-auto" style="max-width:110px"
             placeholder="ir p/ linha" onchange="loadRows('${role}', Math.max(0, (parseInt(this.value)||1)-1))">
    </div>
    <div class="preview-wrap"><table class="table table-sm table-striped table-preview mb-0">
      <thead><tr><th>#</th>${r.columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
      <tbody>${r.rows.map((row, i) => `<tr><td class="text-secondary">${r.offset + i + 1}</td>
        ${r.columns.map(c => `<td>${esc(row[c])}</td>`).join('')}</tr>`).join('')}</tbody>
    </table></div>`;
}

function setPageSize(role, v) {
  state.page[role].limit = parseInt(v) || 50;
  state.page[role].offset = 0;
  loadRows(role);
}

/* ---------------- campos da operação ---------------- */
function colsOf(role) { return (state.ds[role] || {}).columns || []; }

function selectCols(id, role, selected, onchange) {
  const cols = colsOf(role);
  if (!cols.length) return `<select id="${id}" class="form-select form-select-sm" disabled>
      <option>— envie a planilha primeiro —</option></select>`;
  return `<select id="${id}" class="form-select form-select-sm" ${onchange || ''}>
    <option value="">— escolha —</option>
    ${cols.map(c => `<option ${c===selected?'selected':''}>${esc(c)}</option>`).join('')}
  </select>`;
}

function renderFields() {
  const op = state.op;
  if (!op) return;
  const prev = collectParams(true);   // preserva o que já foi escolhido
  $('fields').innerHTML = op.fields.map(f => {
    if (f.type === 'column')
      return `<div class="col-md-4"><label class="form-label mb-0 small">${esc(f.label)}</label>
        ${selectCols('f-' + f.key, f.dataset, prev[f.key])}</div>`;
    if (f.type === 'bool')
      return `<div class="col-md-4 d-flex align-items-end"><div class="form-check">
        <input class="form-check-input" type="checkbox" id="f-${f.key}"
          ${(prev[f.key] ?? f.default) ? 'checked' : ''}>
        <label class="form-check-label small" for="f-${f.key}">${esc(f.label)}</label></div></div>`;
    if (f.type === 'text')
      return `<div class="col-md-4"><label class="form-label mb-0 small">${esc(f.label)}</label>
        <input class="form-control form-control-sm" id="f-${f.key}" value="${esc(prev[f.key] ?? f.default ?? '')}"></div>`;
    if (f.type === 'select')
      return `<div class="col-md-4"><label class="form-label mb-0 small">${esc(f.label)}</label>
        <select class="form-select form-select-sm" id="f-${f.key}">
          ${(f.options||[]).map(o => `<option value="${esc(o.value)}"
            ${o.value===(prev[f.key] ?? f.default)?'selected':''}>${esc(o.label)}</option>`).join('')}
        </select></div>`;
    if (f.type === 'rules')
      return `<div class="col-12"><label class="form-label mb-1 small fw-semibold">${esc(f.label)}</label>
        <div id="rules-${f.key}"></div>
        <div class="d-flex gap-2 mt-1">
          <button class="btn btn-sm btn-outline-primary" onclick="addRule('${f.key}')">+ regra</button>
          <button class="btn btn-sm btn-outline-secondary" onclick="autoRules('${f.key}')"
            title="Cria uma regra para cada coluna com o mesmo nome nas duas planilhas">sugerir pelo nome</button>
        </div></div>`;
    return '';
  }).join('');

  op.fields.filter(f => f.type === 'rules').forEach(f => {
    const regras = (prev[f.key] || []).filter(r => r.target || r.source);
    renderRules(f, regras.length ? regras : [{target:'', source:''}]);
  });
}

function ruleSpec(key) { return state.op.fields.find(f => f.key === key); }

function renderRules(f, regras) {
  const box = $('rules-' + f.key);
  if (!box) return;
  box.dataset.count = regras.length;
  box.innerHTML = `<table class="table table-sm align-middle mb-0">
    <thead><tr><th class="small">${esc(f.target.label)}</th><th style="width:2rem"></th>
      <th class="small">${esc(f.source.label)}</th><th style="width:3rem"></th></tr></thead>
    <tbody>${regras.map((r, i) => `<tr class="rule-row">
      <td>${selectCols(`rule-${f.key}-${i}-t`, f.target.dataset, r.target)}</td>
      <td class="text-center text-secondary">←</td>
      <td>${selectCols(`rule-${f.key}-${i}-s`, f.source.dataset, r.source)}</td>
      <td><button class="btn btn-sm btn-outline-danger" onclick="removeRule('${f.key}', ${i})">×</button></td>
    </tr>`).join('')}</tbody></table>`;
}

function currentRules(key) {
  const box = $('rules-' + key);
  if (!box) return [];
  const n = parseInt(box.dataset.count || 0), out = [];
  for (let i = 0; i < n; i++) {
    const t = $(`rule-${key}-${i}-t`), s = $(`rule-${key}-${i}-s`);
    out.push({target: t ? t.value : '', source: s ? s.value : ''});
  }
  return out;
}

function addRule(key) {
  renderRules(ruleSpec(key), currentRules(key).concat([{target:'', source:''}]));
}

function removeRule(key, i) {
  const regras = currentRules(key).filter((_, j) => j !== i);
  renderRules(ruleSpec(key), regras.length ? regras : [{target:'', source:''}]);
}

function autoRules(key) {
  const f = ruleSpec(key);
  const alvo = colsOf(f.target.dataset), ref = colsOf(f.source.dataset);
  const idAlvo = ($('f-id_alvo') || {}).value, idRef = ($('f-id_ref') || {}).value;
  const norm = s => s.trim().toLowerCase();
  const mapRef = {};
  ref.forEach(c => mapRef[norm(c)] = c);
  const regras = alvo.filter(c => mapRef[norm(c)] && c !== idAlvo && mapRef[norm(c)] !== idRef)
                     .map(c => ({target: c, source: mapRef[norm(c)]}));
  if (!regras.length) { alert('Nenhuma coluna com nome equivalente nas duas planilhas.'); return; }
  renderRules(f, regras);
}

function collectParams(quiet) {
  const out = {};
  (state.op ? state.op.fields : []).forEach(f => {
    if (f.type === 'rules') { out[f.key] = currentRules(f.key); return; }
    const el = $('f-' + f.key);
    if (!el) return;
    out[f.key] = (f.type === 'bool') ? el.checked : el.value;
  });
  return out;
}

/* ---------------- execução ---------------- */
function log(msg) {
  const el = $('log');
  el.textContent += msg + '\n';
  el.scrollTop = el.scrollHeight;
}

function resetResult() {
  $('card-result').classList.add('d-none');
  $('downloads').innerHTML = '';
  $('runmsg').textContent = '';
}

async function run() {
  const op = state.op;
  if (!op) return;
  const faltando = op.inputs.filter(i => i.required && !state.ds[i.role]);
  if (faltando.length) {
    $('runmsg').textContent = 'Falta enviar: ' + faltando.map(i => i.label).join(', ');
    return;
  }
  resetResult();
  $('btnRun').disabled = true;
  $('card-log').classList.remove('d-none');
  $('log').textContent = '';
  log('===== ' + op.label + ' =====');

  const datasets = {};
  op.inputs.forEach(i => { if (state.ds[i.role]) datasets[i.role] = state.ds[i.role].id; });

  const r = await (await fetch('/planilhas/api/run', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({operation: op.name, datasets, params: collectParams()})
  })).json();

  if (!r.ok) {
    $('runmsg').textContent = r.message || 'Falha ao iniciar.';
    log('ERRO: ' + (r.message || '?'));
    $('btnRun').disabled = false;
    return;
  }
  state.jobId = r.job_id;
  const es = new EventSource('/planilhas/api/stream/' + r.job_id);
  es.onmessage = ev => { const d = JSON.parse(ev.data); if (d.line) log(d.line); };
  es.addEventListener('done', ev => {
    es.close();
    const d = JSON.parse(ev.data);
    if (d.error) { log('ERRO:\n' + d.error); $('runmsg').textContent = 'Falhou — veja o log.'; }
    if (d.result) renderResult(d.result);
    $('btnRun').disabled = false;
  });
  es.onerror = () => { es.close(); $('btnRun').disabled = false; };
}

function renderResult(res) {
  $('card-result').classList.remove('d-none');
  const tone = t => t === 'warn' ? 'text-warning-emphasis' : (t === 'ok' ? 'text-success' : '');
  $('stats').innerHTML = res.stats.map(s => `
    <div class="col-auto"><div class="card summary-card px-3 py-1 text-center">
      <b class="${tone(s.tone)}">${Number(s.value).toLocaleString('pt-BR')}</b>
      <span class="small text-secondary">${esc(s.label)}</span></div></div>`).join('');

  $('warnings').innerHTML = (res.warnings || []).map(w =>
    `<div class="alert alert-warning py-2 px-3 small mb-2">${esc(w)}</div>`).join('');

  if (res.changes && res.changes.length) {
    const extra = res.changes_total > res.changes.length
      ? `<div class="small text-secondary mb-1">mostrando as primeiras ${res.changes.length} de
         ${res.changes_total.toLocaleString('pt-BR')} alterações</div>` : '';
    $('changes').innerHTML = extra + `<div class="preview-wrap">
      <table class="table table-sm table-striped table-preview mb-0">
        <thead><tr><th>linha</th><th>ID</th><th>coluna</th><th>de</th><th>para</th></tr></thead>
        <tbody>${res.changes.map(c => `<tr>
          <td class="text-secondary">${c.linha}</td><td>${esc(c.id)}</td><td>${esc(c.coluna)}</td>
          <td class="chg-old">${esc(c.de) || '<i class="text-secondary">vazio</i>'}</td>
          <td class="chg-new">${esc(c.para) || '<i class="text-secondary">vazio</i>'}</td></tr>`).join('')}
        </tbody></table></div>`;
  } else {
    $('changes').innerHTML = '<div class="small text-secondary">Nenhuma alteração de valor.</div>';
  }

  $('downloads').innerHTML = (res.files || []).map(f =>
    `<a class="btn btn-warning btn-sm" href="/planilhas/api/result/${state.jobId}/${f.key}">⬇ ${esc(f.label)}</a>`
  ).join('');
}

/* ---------------- histórico ---------------- */
async function loadHistory() {
  const r = await (await fetch('/planilhas/api/history?limit=100')).json();
  if (!r.ok) { $('history').innerHTML = `<div class="text-danger small">${esc(r.message)}</div>`; return; }
  if (!r.items.length) { $('history').innerHTML = '<div class="text-secondary small">Nada registrado ainda.</div>'; return; }
  $('history').innerHTML = `<table class="table table-sm table-striped table-preview mb-0">
    <thead><tr><th>quando</th><th>operação</th><th>planilha A</th><th>planilha B</th>
      <th class="text-end">linhas</th><th class="text-end">casaram</th><th class="text-end">sem match</th>
      <th class="text-end">linhas alt.</th><th class="text-end">células alt.</th></tr></thead>
    <tbody>${r.items.map(h => `<tr>
      <td>${esc((h.ts || '').replace('T', ' '))}</td>
      <td>${esc(h.operacao_label || h.operacao)}</td>
      <td>${esc(h.arquivo_alvo)}</td><td>${esc(h.arquivo_ref)}</td>
      <td class="text-end">${h.linhas_total}</td>
      <td class="text-end">${h.linhas_casadas}</td>
      <td class="text-end ${h.linhas_sem_match ? 'text-danger' : ''}">${h.linhas_sem_match}</td>
      <td class="text-end">${h.linhas_alteradas}</td>
      <td class="text-end">${h.celulas_alteradas}</td></tr>`).join('')}
    </tbody></table>
    <div class="small text-secondary mt-1">${r.total} registro(s) no total.</div>`;
}

async function clearHistory() {
  if (!confirm('Apagar todo o histórico de processamentos?')) return;
  await fetch('/planilhas/api/history', {method:'DELETE'});
  loadHistory();
}

onOperationChange();
