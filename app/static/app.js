document.body.classList.add('app-ready');

const $ = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const asText = (value) => Array.isArray(value) ? value.join('\n') : String(value ?? '');

// Render a safe Markdown subset. All source text is HTML-escaped first; only
// generated tags and http(s)/same-origin links are inserted into the page.
function markdownInline(source) {
  let text = escapeHtml(source);
  const codeTokens = [];
  text = text.replace(/`([^`]+)`/g, (_m, code) => {
    const token = `@@INLINE_CODE_${codeTokens.length}@@`;
    codeTokens.push(`<code>${code}</code>`);
    return token;
  });
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+|\/[^\s)]*)\)/g, (_m, label, href) => {
    return `<a href="${href}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });
  text = text.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/__(.+?)__/g, '<strong>$1</strong>')
    .replace(/~~(.+?)~~/g, '<del>$1</del>')
    .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
  codeTokens.forEach((html, index) => { text = text.replace(`@@INLINE_CODE_${index}@@`, html); });
  return text;
}

function markdownToHtml(markdown) {
  const lines = String(markdown ?? '').replace(/\r\n?/g, '\n').split('\n');
  const output = [];
  let paragraph = [];
  let listType = null;
  let listItems = [];
  const flushParagraph = () => {
    if (paragraph.length) { output.push(`<p>${paragraph.map(markdownInline).join('<br>')}</p>`); paragraph = []; }
  };
  const flushList = () => {
    if (listItems.length) {
      const tag = listType === 'ol' ? 'ol' : 'ul';
      output.push(`<${tag}>${listItems.map(item => `<li>${markdownInline(item)}</li>`).join('')}</${tag}>`);
      listItems = []; listType = null;
    }
  };
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {
      flushParagraph(); flushList();
      const code = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) { code.push(lines[i]); i++; }
      output.push(`<pre><code>${escapeHtml(code.join('\n'))}</code></pre>`);
      continue;
    }
    if (!line.trim()) { flushParagraph(); flushList(); continue; }
    const heading = line.match(/^\s*(#{1,4})\s+(.+)$/);
    if (heading) { flushParagraph(); flushList(); const level = heading[1].length; output.push(`<h${level}>${markdownInline(heading[2])}</h${level}>`); continue; }
    if (/^\s*(---+|\*\*\*|___)\s*$/.test(line)) { flushParagraph(); flushList(); output.push('<hr>'); continue; }
    const bullet = line.match(/^\s*[-*+]\s+(.+)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (bullet || ordered) {
      flushParagraph();
      const type = ordered ? 'ol' : 'ul';
      if (listType && listType !== type) flushList();
      listType = type; listItems.push((bullet || ordered)[1]);
      continue;
    }
    const quote = line.match(/^\s*>\s?(.*)$/);
    if (quote) { flushParagraph(); flushList(); output.push(`<blockquote>${markdownInline(quote[1])}</blockquote>`); continue; }
    if (/^\s*\|.*\|\s*$/.test(line)) {
      flushParagraph(); flushList();
      const rows = [line];
      while (i + 1 < lines.length && /^\s*\|.*\|\s*$/.test(lines[i + 1])) rows.push(lines[++i]);
      const cells = rows.map(row => row.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim()));
      const isSeparator = row => row.every(cell => /^:?-{3,}:?$/.test(cell));
      const hasHeader = cells.length > 1 && isSeparator(cells[1]);
      const header = hasHeader ? cells[0] : null;
      const body = hasHeader ? cells.slice(2) : cells;
      output.push(`<div class="markdown-table-wrap"><table>${header ? `<thead><tr>${header.map(c => `<th>${markdownInline(c)}</th>`).join('')}</tr></thead>` : ''}<tbody>${body.map(row => `<tr>${row.map(c => `<td>${markdownInline(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
      continue;
    }
    flushList(); paragraph.push(line);
  }
  flushParagraph(); flushList();
  return output.join('');
}

function renderMarkdown(element, markdown) {
  element.classList.add('markdown-body');
  element.innerHTML = markdownToHtml(markdown);
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = typeof data.detail === 'string' ? data.detail : data.message || 'Проверьте введённые данные.';
    throw Object.assign(new Error(message), {status: response.status});
  }
  return data;
}

function reveal(element) {
  element.hidden = false;
  element.classList.remove('revealed');
  // Restart the entrance animation when a block is shown again.
  void element.offsetWidth;
  element.classList.add('revealed');
}

function showActionPending(element, message) {
  element.hidden = false;
  element.classList.remove('revealed');
  element.classList.add('is-pending');
  element.innerHTML = `<span class="inline-spinner" aria-hidden="true"></span><span>${escapeHtml(message)}</span>`;
  reveal(element);
}

const labels = {
  policy_number:'Номер полиса', insurance_type:'Вид страхования', insurer:'Страховщик', policyholder:'Страхователь', insured:'Объект / застрахованное лицо',
  insurance_sum:'Страховая сумма / лимит', premium:'Страховая премия', deductible:'Франшиза', term:'Срок действия', territory:'Территория',
  covered_risks:'Что покрывается', exclusions:'Исключения', claim_procedure:'Порядок обращения', claim_deadline:'Срок уведомления', documents:'Документы для выплаты'
};

const MAX_POLICIES = 3;
let slots = [null];
let activeSlot = 0;
let view = '0';
let busy = false;
let recommendationKey = '';

const policyLabel = (i) => `Полис ${i + 1}`;
const policyName = (i) => `${policyLabel(i)} · ${slots[i].file_name}`;

function post(url, payload) {
  return fetchJson(url, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  });
}

function setBusy(value) {
  busy = value;
  document.querySelectorAll('#start button, #results button, #customEvent, #start input').forEach(el => {
    el.disabled = value;
  });
  $('dropZone').setAttribute('aria-disabled', String(value));
}

function showLoading(loading, label = '') {
  $('analysisLoading').hidden = !loading;
  $('analysisLoadingTitle').textContent = label;
  $('dropZone').classList.toggle('is-loading', loading);
  document.body.classList.toggle('analysis-running', loading);
  if (loading) {
    $('results').hidden = true;
    $('analysisLoading').scrollIntoView({behavior: 'smooth', block: 'nearest'});
  }
}

function renderSlots() {
  const canRemove = slots.length > 1;
  const items = slots.map((policy, index) => {
    const fileName = policy?.file_name || 'Выберите PDF или пример';
    const badge = policy ? '<span class="policy-slot-badge">Загружен</span>' : '';
    const remove = canRemove
      ? `<button type="button" class="policy-slot-remove" data-remove="${index}" aria-label="Убрать ${policyLabel(index)}" title="Убрать ${policyLabel(index)}">×</button>`
      : '';
    return `<div class="policy-slot-item${canRemove ? ' has-remove' : ''}" data-slot="${index}">
      <button type="button" class="policy-slot" data-slot="${index}" aria-pressed="${index === activeSlot}">
        <span class="policy-slot-head"><b>${policyLabel(index)}</b>${badge}</span>
        <span class="policy-slot-file">${escapeHtml(fileName)}</span>
      </button>${remove}
    </div>`;
  });
  if (slots.length < MAX_POLICIES) {
    items.push(`<button type="button" id="addPolicySlot" class="add-slot-button" aria-label="Добавить ещё полис (до ${MAX_POLICIES})">
      <span class="add-slot-plus" aria-hidden="true">+</span>
      <span>Добавить полис</span>
    </button>`);
  }
  const container = $('slots');
  container.innerHTML = items.join('');
  container.querySelectorAll('button').forEach(btn => { btn.disabled = busy; });

  if (slots.length === 1) {
    $('slotHint').textContent = slots[0]
      ? 'Полис загружен. Нажмите «+», чтобы добавить ещё полис для сравнения (до 3), или замените текущий.'
      : 'Загрузите PDF или выберите пример ниже. Нажмите «+», чтобы добавить до 3 полисов для сравнения.';
  } else {
    const empty = slots.filter(s => !s).length;
    const action = slots[activeSlot] ? 'Замените' : 'Добавьте';
    $('slotHint').textContent = empty
      ? `${action} ${policyLabel(activeSlot).toLowerCase()} ниже или перетащите сразу несколько PDF. Когда все будут загружены, откроется сравнение.`
      : `Все ${slots.length} полиса загружены. Нажмите на нужный полис, чтобы заменить его, или «+», чтобы добавить ещё.`;
  }
}

function addSlot() {
  if (busy || slots.length >= MAX_POLICIES) return;
  slots.push(null);
  activeSlot = slots.length - 1;
  recommendationKey = '';
  $('uploadError').hidden = true;
  $('results').hidden = true;
  renderSlots();
}

function removeSlot(index) {
  if (busy || slots.length <= 1) return;
  slots.splice(index, 1);
  if (activeSlot >= slots.length) activeSlot = slots.length - 1;
  else if (activeSlot > index) activeSlot -= 1;
  recommendationKey = '';
  $('uploadError').hidden = true;
  renderSlots();
  if (slots.every(Boolean)) showView(slots.length > 1 ? 'all' : '0', false);
  else $('results').hidden = true;
}

$('slots').addEventListener('click', e => {
  if (busy) return;
  const removeBtn = e.target.closest('.policy-slot-remove');
  if (removeBtn) return removeSlot(Number(removeBtn.dataset.remove));
  if (e.target.closest('#addPolicySlot')) return addSlot();
  const slotBtn = e.target.closest('.policy-slot');
  if (slotBtn) {
    activeSlot = Number(slotBtn.dataset.slot);
    renderSlots();
  }
});

$('addPolicy').onclick = () => {
  if (slots.length < MAX_POLICIES) addSlot();
  $('start').scrollIntoView({behavior: 'smooth'});
};

function showError(message) {
  $('uploadError').textContent = message;
  $('uploadError').hidden = false;
  $('uploadError').scrollIntoView({behavior:'smooth', block:'center'});
}

async function analyze(inputs) {
  if (busy || !inputs.length) return;
  if (inputs.length > MAX_POLICIES) return showError(`Можно выбрать максимум ${MAX_POLICIES} файла.`);
  $('uploadError').hidden = true;

  let targets;
  if (inputs.length === 1) {
    targets = [activeSlot];
  } else {
    const emptyIndices = slots.map((s, i) => (s ? -1 : i)).filter(i => i >= 0);
    if (emptyIndices.length >= inputs.length) {
      if (!slots[activeSlot]) {
        const rest = emptyIndices.filter(i => i !== activeSlot);
        targets = [activeSlot, ...rest].slice(0, inputs.length);
      } else {
        targets = emptyIndices.slice(0, inputs.length);
      }
    } else {
      slots = Array(inputs.length).fill(null);
      targets = inputs.map((_, i) => i);
      activeSlot = 0;
      recommendationKey = '';
    }
  }

  setBusy(true);
  let failed = false;
  try {
    for (let idx = 0; idx < inputs.length; idx++) {
      const input = inputs[idx];
      const target = targets[idx];
      activeSlot = target;
      renderSlots();
      showLoading(true, (slots.length > 1 ? `${policyLabel(target)} · ` : 'Разбираем ') + input.name);
      let result;
      if (input.sample) {
        result = await fetchJson('/api/analyze/sample/' + encodeURIComponent(input.sample), {method:'POST'});
      } else {
        const form = new FormData();
        form.append('file', input);
        result = await fetchJson('/api/analyze', {method:'POST', body:form});
      }
      slots[target] = result;
      recommendationKey = '';
      const nextEmpty = slots.findIndex(s => !s);
      if (nextEmpty >= 0) activeSlot = nextEmpty;
    }
  } catch (error) {
    failed = true;
    showError(error.message);
  } finally {
    showLoading(false);
    $('analysisLoadingText').textContent = 'Читаем страницы, извлекаем условия и подбираем сценарии GigaChat…';
    setBusy(false);
    renderSlots();
  }
  if (slots.every(Boolean)) {
    showView(slots.length > 1 ? 'all' : '0', !failed);
  } else if (!failed) {
    $('policyMenu').scrollIntoView({behavior:'smooth', block:'center'});
  }
}

document.querySelectorAll('.analyze-sample').forEach(button => {
  button.onclick = () => analyze([{sample: button.dataset.id, name: button.querySelector('.sample-type').textContent}]);
});
document.querySelectorAll('.demo-compare-btn').forEach(button => {
  button.onclick = () => {
    const ids = (button.dataset.compareSamples || '').split(',').map(s => s.trim()).filter(Boolean);
    if (ids.length < 2) return;
    const inputs = ids.map(id => {
      const card = document.querySelector(`.analyze-sample[data-id="${id}"]`);
      return {sample: id, name: card?.querySelector('.sample-type')?.textContent || id};
    });
    analyze(inputs);
  };
});
$('pdfInput').onchange = e => {
  const files = Array.from(e.target.files);
  e.target.value = '';
  analyze(files);
};
const dropZone = $('dropZone');
dropZone.onkeydown = e => {
  if (busy) return;
  if (['Enter', ' '].includes(e.key)) { e.preventDefault(); $('pdfInput').click(); }
};
dropZone.ondragover = e => { e.preventDefault(); dropZone.classList.add('dragover'); };
dropZone.ondragleave = () => dropZone.classList.remove('dragover');
dropZone.ondrop = e => {
  e.preventDefault();
  dropZone.classList.remove('dragover');
  if (busy) return;
  analyze(Array.from(e.dataTransfer.files));
};

function evidenceHtml(text) {
  return text ? `<details class="field-evidence"><summary>Фрагмент из полиса</summary><p>${escapeHtml(text)}</p></details>` : '';
}

const comparisonKeys = ['insurance_type', 'premium', 'insurance_sum', 'deductible', 'covered_risks',
  'exclusions', 'term', 'territory', 'claim_deadline', 'claim_procedure', 'documents',
  'insured', 'insurer', 'policyholder', 'policy_number'];

const keyComparisonFields = new Set(['premium', 'insurance_sum', 'deductible', 'covered_risks', 'exclusions']);

function shortKpi(field, fallback = 'Не указано') {
  if (!field || !field.value) return fallback;
  const raw = Array.isArray(field.value) ? field.value[0] : String(field.value);
  const clean = String(raw || '').replace(/\s+/g, ' ').trim();
  if (!clean) return fallback;
  return clean.length > 52 ? clean.slice(0, 49).trimEnd() + '…' : clean;
}

function policyShortType(policy) {
  const sid = policy?.sample_id || '';
  if (sid === 'osago-demo') return 'ОСАГО';
  if (sid === 'kasko-demo') return 'КАСКО';
  if (sid === 'dms-demo') return 'ДМС';
  const raw = String(policy?.fields?.insurance_type?.value || '');
  const upper = raw.toUpperCase();
  if (upper.includes('ОСАГО')) return 'ОСАГО';
  if (upper.includes('КАСКО')) return 'КАСКО';
  if (upper.includes('ДМС')) return 'ДМС';
  return '';
}

function formatCellValue(item, missing) {
  if (!item) return `<div class="field-value">${escapeHtml(missing)}</div>`;
  if (Array.isArray(item.value)) {
    const items = item.value.map(v => `<li>${escapeHtml(v)}</li>`).join('');
    return `<ul class="compare-bullets">${items}</ul>`;
  }
  return `<div class="field-value">${escapeHtml(asText(item.value))}</div>`;
}

function renderRows() {
  const colsStyle = `--cols:${slots.length}`;
  const rows = comparisonKeys.map(key => {
    const items = slots.map(p => p.fields[key]);
    const normalized = items.map(item => asText(item?.value).trim().replace(/\s+/g,' ').toLowerCase());
    const different = new Set(normalized).size > 1;
    if (!different && $('onlyDifferences').checked) return '';
    const cells = items.map((item, i) => {
      const missing = slots[i].skipped_pages?.length ? 'Не найдено в проверенной части' : 'Не найдено в тексте';
      return `<div class="policy-cell policy-cell--col-${i}${item ? '' : ' policy-cell--missing'}"><b>${i + 1}</b>${formatCellValue(item, missing)}${evidenceHtml(item?.evidence)}</div>`;
    });
    const rowClasses = ['compare-row'];
    if (keyComparisonFields.has(key)) rowClasses.push('compare-row--key');
    if (different) rowClasses.push('compare-row--diff');
    const diffPill = slots.length > 1
      ? `<span class="diff-pill ${different ? 'is-diff' : 'is-same'}">${different ? 'Отличается' : 'Совпадает'}</span>`
      : '';
    return `<article class="${rowClasses.join(' ')}"><div class="compare-row-head"><h4>${labels[key]}</h4>${diffPill}</div><div class="compare-columns" style="${colsStyle}">${cells.join('')}</div></article>`;
  });
  $('comparisonRows').innerHTML = rows.join('') || '<p>Различий в извлечённых значениях нет.</p>';
}
$('onlyDifferences').onchange = renderRows;

async function getRecommendations() {
  const box = $('recommendationText');
  const ids = slots.map(p => p.analysis_id);
  recommendationKey = ids.join('/');
  $('retryRecommendation').hidden = true;
  $('compareModeBadge').hidden = true;
  $('recommendationHeading').textContent = 'Рекомендации GigaChat';
  setBusy(true);
  showActionPending(box, 'Сопоставляем условия полисов…');
  try {
    const data = await post('/api/compare', {analysis_ids: ids});
    $('compareModeBadge').hidden = !data.is_mock;
    $('recommendationHeading').textContent = data.is_mock ? 'Наглядное сравнение и выводы' : 'Рекомендации GigaChat';

    if (data.headline || data.highlights?.length) {
      const relPill = data.relationship ? `<span class="compare-rel-pill">${escapeHtml(data.relationship)}</span>` : '';
      const headlineHtml = data.headline ? `<p class="compare-headline">${escapeHtml(data.headline)}</p>` : '';
      const highlightsHtml = data.highlights?.length
        ? `<div class="compare-highlights">${data.highlights.map(h =>
            `<article class="compare-highlight-card accent-${escapeHtml(h.accent || 'emerald')}">
              <span class="highlight-label">${escapeHtml(h.label)}</span>
              <p>${escapeHtml(h.text)}</p>
            </article>`
          ).join('')}</div>`
        : '';
      const adviceCards = data.policies.map((p, i) => {
        const kpiRow = (p.price_label || p.limit_label || p.deductible_label)
          ? `<div class="advice-kpis">
              ${p.price_label ? `<span>${escapeHtml(p.price_label)}</span>` : ''}
              ${p.limit_label ? `<span>${escapeHtml(p.limit_label)}</span>` : ''}
              ${p.deductible_label ? `<span>${escapeHtml(p.deductible_label)}</span>` : ''}
            </div>`
          : '';
        const pros = (p.strengths || []).length
          ? `<ul class="advice-list advice-list--pros">${p.strengths.map(s => `<li>${escapeHtml(s)}</li>`).join('')}</ul>`
          : '';
        const cons = (p.watchouts || []).length
          ? `<ul class="advice-list advice-list--cons">${p.watchouts.map(s => `<li>${escapeHtml(s)}</li>`).join('')}</ul>`
          : '';
        const bestFor = p.best_for
          ? `<div class="advice-best-for"><b>Когда выручит:</b> ${escapeHtml(p.best_for)}</div>`
          : '';
        return `<article class="advice-card advice-card--col-${i}">
          <div class="advice-card-head">
            <span class="advice-card-num">${policyLabel(i)}</span>
            ${p.tag ? `<span class="advice-card-tag">${escapeHtml(p.tag)}</span>` : ''}
          </div>
          ${p.title ? `<h4 class="advice-card-title">${escapeHtml(p.title)}</h4>` : ''}
          ${kpiRow}
          <p class="advice-summary">${escapeHtml(p.advice)}</p>
          ${pros}${cons}${bestFor}
          ${evidenceHtml((p.citations || []).join('\n\n'))}
        </article>`;
      });
      box.innerHTML = `<div class="compare-hero-summary">${relPill}${headlineHtml}<p>${escapeHtml(data.summary)}</p></div>
        ${highlightsHtml}
        <div class="compare-columns advice" style="--cols:${slots.length}">${adviceCards.join('')}</div>
        <div class="compare-check-box"><b>Что уточнить перед выбором:</b> ${escapeHtml(data.check)}</div>
        ${(data.warnings || []).map(w => `<p class="ai-warning">${escapeHtml(w)}</p>`).join('')}`;
    } else {
      const advice = data.policies.map((p, i) => `<div><b>${policyLabel(i)}</b>
        <p>${escapeHtml(p.advice)}</p>${evidenceHtml(p.citations.join('\n\n'))}</div>`);
      box.innerHTML = `<p>${escapeHtml(data.summary)}</p>
        <div class="compare-columns advice" style="--cols:${slots.length}">${advice.join('')}</div>
        <p><b>Что уточнить</b> · ${escapeHtml(data.check)}</p>
        ${data.warnings.map(w => `<p class="ai-warning">${escapeHtml(w)}</p>`).join('')}`;
    }
  } catch (error) {
    box.textContent = error.message;
    $('retryRecommendation').hidden = error.status === 422 || error.status === 404;
  } finally {
    box.classList.remove('is-pending');
    setBusy(false);
  }
}
$('retryRecommendation').onclick = getRecommendations;

function renderComparison() {
  const pairNames = $('pairNames');
  pairNames.style.setProperty('--cols', String(slots.length));
  pairNames.innerHTML = slots.map((p, i) => {
    const tag = policyShortType(p);
    const fields = p.fields || {};
    return `<article class="compare-policy-card compare-policy-card--col-${i}">
      <div class="compare-policy-top">
        <span class="compare-policy-slot">${policyLabel(i)}</span>
        ${tag ? `<span class="compare-policy-type">${escapeHtml(tag)}</span>` : ''}
      </div>
      <b>${escapeHtml(policyName(i))}</b>
      <div class="policy-kpi-grid">
        <div class="policy-kpi"><span>Премия</span><strong>${escapeHtml(shortKpi(fields.premium))}</strong></div>
        <div class="policy-kpi"><span>Лимит</span><strong>${escapeHtml(shortKpi(fields.insurance_sum))}</strong></div>
        <div class="policy-kpi"><span>Франшиза</span><strong>${escapeHtml(shortKpi(fields.deductible))}</strong></div>
      </div>
      ${p.ai_warning ? `<p class="ai-warning">${escapeHtml(p.ai_warning)}</p>` : ''}
      <button type="button" class="policy-card-link" data-open-policy="${i}">Полный разбор →</button>
    </article>`;
  }).join('');
  renderRows();
  if (slots.map(p => p.analysis_id).join('/') !== recommendationKey) getRecommendations();
}

$('pairNames').addEventListener('click', e => {
  const btn = e.target.closest('[data-open-policy]');
  if (btn && !busy) showView(btn.dataset.openPolicy);
});

function renderAnalysis(data) {
  $('resultTitle').textContent = data.file_name || 'Полис разобран';
  $('resultMeta').textContent = `${data.page_count ? data.page_count + ' стр. · ' : ''}извлечено ${Object.values(data.fields || {}).filter(Boolean).length} из ${Object.keys(data.fields || {}).length} типов условий`;
  const partial = Boolean(data.skipped_pages?.length);
  const badge = $('aiBadge');
  badge.classList.toggle('local', Boolean(data.is_mock && !partial));
  badge.textContent = partial
    ? 'Частичный разбор'
    : (data.is_mock ? 'Готовый пример · демо-данные' : 'ИИ-анализ выполнен');
  const warning = $('aiWarning');
  warning.hidden = !data.ai_warning;
  warning.textContent = data.ai_warning || '';
  renderMarkdown($('narrative'), data.narrative || 'Не удалось подготовить сводку.');

  const fields = data.fields || {};
  const exclField = fields.exclusions;
  const exclPanel = $('exclusionsPanel');
  const exclList = $('exclusionsList');
  if (exclField && (exclField.citations?.length || exclField.value)) {
    const rawItems = exclField.citations?.length
      ? exclField.citations.map(c => ({pages: c.pages || [], text: c.value || c.quote || ''})).filter(x => x.text)
      : [{pages: [], text: asText(exclField.value)}];
    const deduped = [];
    const byText = new Map();
    for (const item of rawItems) {
      const normalized = String(item.text || '').trim();
      if (!normalized) continue;
      const existing = byText.get(normalized);
      if (existing) {
        for (const p of item.pages || []) {
          if (!existing.pages.includes(p)) existing.pages.push(p);
        }
      } else {
        const entry = {pages: [...(item.pages || [])], text: normalized};
        byText.set(normalized, entry);
        deduped.push(entry);
      }
    }
    exclList.innerHTML = deduped.map(item => {
      const pageHead = item.pages.length
        ? `<div class="exclusion-item-head"><span class="exclusion-page">Стр. ${escapeHtml(item.pages.join(', '))}</span></div>`
        : '';
      return `<article class="exclusion-item">${pageHead}<p class="exclusion-text">${escapeHtml(item.text)}</p></article>`;
    }).join('');
    exclPanel.hidden = deduped.length === 0;
  } else {
    exclList.innerHTML = '';
    exclPanel.hidden = true;
  }

  const keys = Object.keys(labels);
  const found = keys.filter(k => fields[k] && fields[k].value);
  $('fieldCounter').textContent = `${found.length} / ${keys.length}`;
  $('fieldsGrid').innerHTML = keys.map(key => {
    const item = fields[key];
    const value = item ? asText(item.value) : (partial ? 'Не найдено в проверенной части' : 'Не найдено в извлечённом тексте');
    const evidence = evidenceHtml(item?.evidence);
    return `<article class="field-item ${item ? '' : 'missing'}"><div class="field-label">${escapeHtml(labels[key])}</div><div class="field-value">${escapeHtml(value)}</div>${evidence}</article>`;
  }).join('');

  const audit = data.audit || {};
  const pct = Number(audit.completeness || 0);
  $('auditScore').textContent = `${pct}%`;
  $('auditProgressBar').style.width = `${pct}%`;
  $('auditCaption').textContent = `${partial ? 'В проверенной части найдено' : 'Найдено'} ${audit.found || 0} из ${audit.checked || 0} контрольных блоков. Незаполненные пункты — поводы проверить полный комплект документов, а не автоматические нарушения.`;
  $('auditNote').textContent = audit.note || '';
  const gaps = audit.gaps || [];
  $('gapsList').innerHTML = gaps.length ? gaps.map(gap => `<div class="gap-item"><span class="gap-dot"></span><div><b>${escapeHtml(gap.label)}</b><p>${escapeHtml(gap.why)} ${escapeHtml(gap.recommendation || '')}</p></div><span class="severity">${escapeHtml(gap.severity || 'проверить')}</span></div>`).join('') : '<div class="audit-footnote">По контрольному списку незаполненных блоков не обнаружено. Всё равно проверьте приложения и полные правила.</div>';

  const coverageGaps = audit.coverage_gaps || [];
  const coverageBlock = $('coverageGapsBlock');
  const coverageList = $('coverageGapsList');
  if (coverageGaps.length) {
    coverageList.innerHTML = coverageGaps.map(gap => {
      const safeUrl = /^https?:\/\//i.test(gap.source_url || '') ? gap.source_url : '';
      const sourceMeta = gap.source
        ? `<div class="gap-source">Источник: ${safeUrl ? `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(gap.source)}</a>` : escapeHtml(gap.source)}</div>`
        : '';
      return `<div class="gap-item coverage-gap-item"><span class="gap-dot"></span><div><b>${escapeHtml(gap.title)}</b><p>${escapeHtml(gap.why)} ${escapeHtml(gap.recommendation || '')}</p>${sourceMeta}</div><span class="severity">${escapeHtml(gap.severity || 'проверить')}</span></div>`;
    }).join('');
    coverageBlock.hidden = false;
  } else {
    coverageList.innerHTML = '';
    coverageBlock.hidden = true;
  }

  const auditSources = audit.sources || [];
  const sourcesBlock = $('auditSourcesBlock');
  if (auditSources.length) {
    const seen = new Set();
    const links = auditSources.filter(s => {
      const key = `${s.source || ''}|${s.url || ''}`;
      if (!s.source || seen.has(key)) return false;
      seen.add(key);
      return true;
    }).map(s => {
      const safeUrl = /^https?:\/\//i.test(s.url || '') ? s.url : '';
      return safeUrl
        ? `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.source)}</a>`
        : `<span>${escapeHtml(s.source)}</span>`;
    });
    sourcesBlock.innerHTML = `<b>База публичных правил:</b> ${links.join(' · ')}`;
    sourcesBlock.hidden = false;
  } else {
    sourcesBlock.innerHTML = '';
    sourcesBlock.hidden = true;
  }
}

function activeIndices() {
  return view === 'all' ? slots.map((_, i) => i) : [Number(view)];
}

function renderViews() {
  const container = $('views');
  if (slots.length <= 1) {
    container.innerHTML = '';
    return;
  }
  const buttons = [`<button type="button" data-view="all" aria-pressed="${view === 'all'}">Сравнение</button>`];
  slots.forEach((_, i) => {
    const v = String(i);
    buttons.push(`<button type="button" data-view="${v}" aria-pressed="${view === v}">${policyLabel(i)}</button>`);
  });
  container.innerHTML = buttons.join('');
}

$('views').addEventListener('click', e => {
  const button = e.target.closest('button[data-view]');
  if (button && !busy) showView(button.dataset.view);
});

function showView(next, scroll = true) {
  view = next;
  const multi = view === 'all';
  $('singleReport').hidden = $('qa').hidden = multi;
  $('comparison').hidden = !multi;
  $('views').hidden = slots.length <= 1;
  $('addPolicy').hidden = slots.length >= MAX_POLICIES;
  renderViews();
  $('questionInput').value = '';
  $('answerResult').hidden = true;
  $('simulationResult').hidden = true;
  renderScenarios();
  if (multi) renderComparison();
  else renderAnalysis(slots[Number(view)]);
  reveal($('results'));
  if (scroll) $('results').scrollIntoView({behavior: 'smooth', block: 'start'});
}

function renderScenarios() {
  $('simulationScope').textContent = view === 'all' ? 'Одно событие для всех полисов' : policyName(Number(view));
  $('runSimulation').textContent = view === 'all' ? 'Проверить все полисы →' : 'Проверить сценарий →';
  const seen = new Set();
  const group = (title, items) => {
    const chips = items.map(s => {
      const event = s.event.trim();
      const key = event.toLowerCase();
      if (!event || seen.has(key)) return '';
      seen.add(key);
      const desc = s.title.toLowerCase() === key ? '' : `<span class="scenario-chip-desc">${escapeHtml(event)}</span>`;
      return `<button type="button" class="scenario-chip" aria-pressed="false" data-event="${escapeHtml(event)}">
        <span class="scenario-chip-title">${escapeHtml(s.title)}</span>${desc}</button>`;
    }).join('');
    return chips ? `<h4>${title}</h4>${chips}` : '';
  };
  const indices = activeIndices();
  const firstPresets = JSON.stringify(slots[0]?.presets);
  const common = view === 'all' && slots.every(s => JSON.stringify(s.presets) === firstPresets);
  const groups = indices.map(i => {
    const {scenarios = [], presets = []} = slots[i];
    const items = scenarios.filter(item => !presets.some(p => p.event === item.event));
    const tailored = group(view === 'all' ? `Из полиса ${i + 1}` : 'По вашему полису', items);
    if (common) return tailored;
    const title = view === 'all' ? `Типовые события · полис ${i + 1}` : 'Типовые события';
    return tailored + group(title, presets);
  });
  if (common) groups.push(group('Типовые события для всех полисов', slots[0].presets || []));
  $('scenarioChips').innerHTML = groups.join('');
  $('customEvent').value = '';
  chooseScenario($('scenarioChips').querySelector('button'));
}

function chooseScenario(button) {
  $('customEvent').setCustomValidity('');
  $('selectedEvent').textContent = button
    ? 'Выбрано событие «' + button.querySelector('.scenario-chip-title').textContent + '»'
    : 'Выбран свой сценарий';
  $('scenarioChips').querySelectorAll('button').forEach(chip => {
    chip.classList.toggle('active', chip === button);
    chip.setAttribute('aria-pressed', String(chip === button));
  });
  $('simulationResult').hidden = true;
}

$('scenarioChips').onclick = e => {
  const button = e.target.closest('.scenario-chip');
  if (!button) return;
  $('customEvent').value = '';
  chooseScenario(button);
};
$('customEvent').oninput = () => {
  chooseScenario($('customEvent').value.trim() ? null : $('scenarioChips').querySelector('button'));
};

$('runSimulation').onclick = async () => {
  const event = $('customEvent').value.trim() || $('scenarioChips').querySelector('.active')?.dataset.event;
  if (!event || event.length < 2) {
    $('customEvent').setCustomValidity('Опишите событие хотя бы двумя символами.');
    $('customEvent').reportValidity();
    return;
  }
  setBusy(true);
  const indices = activeIndices();
  const box = $('simulationResult');
  const colsClass = indices.length > 1 ? `compare-columns` : '';
  const colsStyle = indices.length > 1 ? ` style="--cols:${indices.length}"` : '';
  box.innerHTML = `<b>${escapeHtml(event)}</b><div class="${colsClass}"${colsStyle}>` +
    indices.map(i => `<section><h4>${escapeHtml(policyName(i))}</h4><div id="outcome${i}">В очереди…</div></section>`).join('') + '</div>';
  reveal(box);
  box.scrollIntoView({behavior:'smooth', block:'nearest'});
  try {
    // Each policy has its own citations and errors. Keep requests sequential for GigaChat.
    for (const i of indices) {
      const target = $('outcome' + i);
      showActionPending(target, 'Проверяем условия…');
      try {
        const data = await post('/api/simulate', {analysis_id: slots[i].analysis_id, event});
        renderMarkdown(target, data.result);
      } catch (error) {
        target.textContent = 'Не удалось проверить сценарий. ' + error.message;
      } finally {
        target.classList.remove('is-pending');
      }
    }
  } finally {
    setBusy(false);
  }
};

function statusBadgeClass(status) {
  const s = String(status || '').toLowerCase();
  if (s.includes('предварительно')) return 'status-covered';
  if (s.includes('не покрывается')) return 'status-excluded';
  return 'status-uncertain';
}

$('runAllScenarios').onclick = async () => {
  const chips = Array.from($('scenarioChips').querySelectorAll('.scenario-chip')).slice(0, 5);
  if (!chips.length) return;
  const indices = activeIndices();
  const box = $('simulationResult');
  setBusy(true);
  box.innerHTML = `<b>Пакетная проверка ${chips.length} событий</b><div class="batch-results">` +
    chips.map((chip, idx) => {
      const title = chip.querySelector('.scenario-chip-title')?.textContent || `Событие ${idx + 1}`;
      return `<article class="batch-item">
        <div class="batch-item-head"><b>${escapeHtml(title)}</b><span class="batch-event">${escapeHtml(chip.dataset.event)}</span></div>
        <div class="batch-outcomes">${indices.map(i => `<div class="batch-outcome" id="batch-${idx}-${i}"><span class="batch-policy">${escapeHtml(policyLabel(i))}</span><span class="status-pill status-pending">В очереди…</span></div>`).join('')}</div>
      </article>`;
    }).join('') + '</div>';
  reveal(box);
  box.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  try {
    for (let idx = 0; idx < chips.length; idx++) {
      const event = chips[idx].dataset.event;
      for (const i of indices) {
        const cell = $(`batch-${idx}-${i}`);
        if (cell) {
          cell.innerHTML = `<span class="batch-policy">${escapeHtml(policyLabel(i))}</span><span class="status-pill status-pending"><span class="inline-spinner" aria-hidden="true"></span>Проверяем…</span>`;
        }
        try {
          const data = await post('/api/simulate', {analysis_id: slots[i].analysis_id, event});
          const status = data.status || 'недостаточно данных';
          if (cell) {
            cell.innerHTML = `<span class="batch-policy">${escapeHtml(policyLabel(i))}</span>
              <span class="status-pill ${statusBadgeClass(status)}">${escapeHtml(status)}</span>
              <details class="batch-details"><summary>Подробности и цитаты</summary><div class="batch-markdown"></div></details>`;
            renderMarkdown(cell.querySelector('.batch-markdown'), data.result || '');
          }
        } catch (error) {
          if (cell) {
            cell.innerHTML = `<span class="batch-policy">${escapeHtml(policyLabel(i))}</span><span class="status-pill status-excluded">Ошибка</span><p class="ai-warning">${escapeHtml(error.message)}</p>`;
          }
        }
      }
    }
  } finally {
    setBusy(false);
  }
};

$('askForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const currentAnalysisId = slots[Number(view)].analysis_id;
  const question = $('questionInput').value.trim(); if (!question) return;
  const box = $('answerResult');
  const submitButton = $('askForm').querySelector('button[type="submit"]');
  setBusy(true);
  submitButton.classList.add('is-busy');
  showActionPending(box, 'Ищем ответ в полисе и справочных материалах…');
  try {
    const data = await post('/api/ask', {analysis_id: currentAnalysisId, question});
    const answerParts = [data.answer || 'Ответ не найден.'];
    if (data.sources?.length) {
      const seenSources = new Set();
      const uniqueSources = data.sources.filter(source => {
        const key = `${source.source || ''}|${source.url || ''}`;
        if (seenSources.has(key)) return false;
        seenSources.add(key);
        return true;
      });
      answerParts.push('**Источники:**\n' + uniqueSources.map(source =>
        source.url ? `- [${source.source}](${source.url})` : `- ${source.source}`
      ).join('\n'));
    }
    box.classList.remove('is-pending');
    renderMarkdown(box, answerParts.join('\n\n'));
  } catch (error) {
    box.classList.remove('is-pending');
    renderMarkdown(box, `**Не удалось получить ответ.** ${error.message}`);
  } finally {
    setBusy(false);
    submitButton.classList.remove('is-busy');
  }
});

async function loadStatus() {
  const warning = $('startupWarning');
  try {
    let data = await fetchJson('/api/health');
    if (data.gigachat_configured && data.gigachat_probe?.status === 'unavailable') {
      try {
        data = await fetchJson('/api/health?refresh=true');
      } catch (_) {
        // Keep the initial health payload if the live refresh request fails.
      }
    }
    if (data.gigachat_available) {
      warning.hidden = true;
      warning.textContent = '';
    } else if (!data.gigachat_configured) {
      warning.hidden = false;
      warning.textContent = 'Для разбора своих PDF задайте GIGACHAT_API_KEY в файле .env и перезапустите сервис. Готовые примеры и их сравнение ниже работают сразу без подключения к GigaChat.';
    } else if (data.gigachat_probe?.status === 'unavailable') {
      const reason = data.gigachat_probe?.message ? ` (${data.gigachat_probe.message})` : '';
      warning.hidden = false;
      warning.textContent = `При запуске GigaChat не ответил${reason}. Готовые примеры и их сравнение ниже работают сразу без подключения к GigaChat.`;
    } else {
      warning.hidden = true;
    }
  } catch (error) {
    warning.hidden = false;
    warning.textContent = 'Не удалось проверить состояние сервиса. Попробуйте обновить страницу.';
  }
}

renderSlots();
loadStatus();
