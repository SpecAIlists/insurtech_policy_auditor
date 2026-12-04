let currentAnalysisId = null;
let currentAnalysis = null;
let selectedScenario = '';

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
  if (!response.ok) throw new Error(data.detail || data.message || `Ошибка ${response.status}`);
  return data;
}

function reveal(element) {
  element.hidden = false;
  element.classList.remove('revealed');
  // Restart the entrance animation when a block is shown again.
  void element.offsetWidth;
  element.classList.add('revealed');
}

function showLoading(loading, label = '') {
  const indicator = $('analysisLoading');
  const titleEl = $('analysisLoadingTitle');
  indicator.hidden = !loading;
  if (loading && titleEl) {
    titleEl.textContent = label ? `Работаем с полисом: ${label}` : 'Работаем с полисом…';
  }
  document.querySelectorAll('.analyze-sample').forEach(btn => {
    btn.disabled = loading;
    btn.classList.toggle('is-loading', loading && btn.matches(':active'));
  });
  $('pdfInput').disabled = loading;
  $('dropZone').classList.toggle('is-loading', loading);
  document.body.classList.toggle('analysis-running', loading);
  if (loading) {
    // Never leave results from the previous document visible while another is pending.
    $('results').hidden = true;
    $('results').classList.remove('revealed');
    $('simulationResult').hidden = true;
    $('answerResult').hidden = true;
    currentAnalysis = null;
    currentAnalysisId = null;
    indicator.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
}

function showActionPending(element, message) {
  element.hidden = false;
  element.classList.remove('revealed');
  element.classList.add('is-pending');
  element.innerHTML = `<span class="inline-spinner" aria-hidden="true"></span><span>${escapeHtml(message)}</span>`;
  reveal(element);
}

function formatValue(value) {
  if (Array.isArray(value)) return value.join('\n');
  return String(value ?? '');
}

function renderAnalysis(data) {
  currentAnalysis = data;
  currentAnalysisId = data.analysis_id;
  const results = $('results');
  results.hidden = true;
  results.classList.remove('is-pending');
  $('resultTitle').textContent = data.file_name || 'Полис разобран';
  $('resultMeta').textContent = `${data.page_count ? data.page_count + ' стр. · ' : ''}извлечено ${Object.values(data.fields || {}).filter(Boolean).length} из ${Object.keys(data.fields || {}).length} типов условий`;
  const partial = Boolean(data.skipped_pages?.length);
  $('aiBadge').textContent = partial ? 'Частичный разбор' : 'ИИ-анализ выполнен';
  const warning = $('aiWarning');
  warning.hidden = !data.ai_warning;
  warning.textContent = data.ai_warning || '';
  renderMarkdown($('narrative'), data.narrative || 'Не удалось подготовить сводку.');

  const labels = {
    policy_number:'Номер полиса', insurance_type:'Вид страхования', insurer:'Страховщик', policyholder:'Страхователь', insured:'Объект / застрахованное лицо',
    insurance_sum:'Страховая сумма / лимит', premium:'Страховая премия', deductible:'Франшиза', term:'Срок действия', territory:'Территория',
    covered_risks:'Что покрывается', exclusions:'Исключения', claim_procedure:'Порядок обращения', claim_deadline:'Срок уведомления', documents:'Документы для выплаты'
  };
  const fields = data.fields || {};
  const keys = Object.keys(labels);
  const found = keys.filter(k => fields[k] && fields[k].value);
  $('fieldCounter').textContent = `${found.length} / ${keys.length}`;
  $('fieldsGrid').innerHTML = keys.map(key => {
    const item = fields[key];
    const value = item ? formatValue(item.value) : (partial ? 'Не найдено в проверенной части' : 'Не найдено в извлечённом тексте');
    const evidence = item?.evidence ? `<details class="field-evidence"><summary>Фрагмент из полиса</summary><p>${escapeHtml(item.evidence)}</p></details>` : '';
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

  const stripTitlePrefix = (title, text) => {
    const cleanTitle = String(title || '').trim();
    const cleanText = String(text || '').trim();
    if (!cleanTitle || !cleanText) return cleanText;
    const lowTitle = cleanTitle.toLowerCase();
    const lowText = cleanText.toLowerCase();
    if (lowText.startsWith(lowTitle)) {
      const after = cleanText.slice(cleanTitle.length).trimStart();
      if (after && /^[:—–.-]/.test(after)) {
        const rest = after.replace(/^[\s:—–.-]+/, '');
        if (rest.length >= 10) return rest.charAt(0).toUpperCase() + rest.slice(1);
      }
    }
    return cleanText;
  };

  const scenarios = (data.scenarios || []).map((item, i) => {
    if (item && typeof item === 'object') {
      const titleText = String(item.title || item.event || `Сценарий ${i + 1}`).trim();
      const rawEvent = String(item.event || item.title || '').trim();
      const eventText = stripTitlePrefix(titleText, rawEvent);
      return { title: titleText, event: eventText };
    }
    const raw = String(item ?? '').trim();
    const colon = raw.indexOf(':');
    if (colon > 1 && colon < 48) {
      const title = raw.slice(0, colon).trim();
      const rest = raw.slice(colon + 1).trim();
      if (rest.length >= 10) {
        return { title, event: rest.charAt(0).toUpperCase() + rest.slice(1) };
      }
    }
    const title = raw.length > 56 ? `${raw.slice(0, 53).trim()}…` : (raw || `Сценарий ${i + 1}`);
    return { title, event: raw };
  }).filter(item => item.event.length >= 5);

  $('scenarioChips').innerHTML = scenarios.map((s, i) => {
    const sameText = !s.event || s.event.toLowerCase() === s.title.toLowerCase();
    const desc = sameText ? '' : `\n<span class="scenario-chip-desc">${escapeHtml(s.event)}</span>`;
    return `<button type="button" class="scenario-chip ${i === 0 ? 'active' : ''}" data-event="${escapeHtml(s.event)}"><span class="scenario-chip-title">${escapeHtml(s.title)}</span>${desc}</button>`;
  }).join('');
  selectedScenario = scenarios[0]?.event || '';
  $('customEvent').value = '';
  $('simulationResult').hidden = true;
  $('answerResult').hidden = true;
  showLoading(false);
  reveal(results);
  results.scrollIntoView({behavior:'smooth', block:'start'});
}

async function analyzeSample(id, label = '') {
  showLoading(true, label);
  try {
    const data = await fetchJson(`/api/analyze/sample/${encodeURIComponent(id)}`, {method:'POST'});
    renderAnalysis(data);
  } catch (error) {
    alert(error.message);
  } finally { showLoading(false); }
}

document.querySelectorAll('.analyze-sample').forEach(btn => {
  btn.addEventListener('click', () => {
    const label = btn.querySelector('.sample-card-title')?.textContent?.trim() || btn.dataset.id;
    analyzeSample(btn.dataset.id, label);
  });
});

$('pdfInput').addEventListener('change', async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  $('selectedFile').textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} МБ`;
  showLoading(true, file.name);
  try {
    const form = new FormData(); form.append('file', file);
    const data = await fetchJson('/api/analyze', {method:'POST', body:form});
    renderAnalysis(data);
  } catch (error) { alert(error.message); }
  finally { showLoading(false); event.target.value = ''; }
});

const dropZone = $('dropZone');
dropZone.addEventListener('dragover', e => {e.preventDefault(); dropZone.classList.add('dragover');});
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
dropZone.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('dragover');
  const file = e.dataTransfer.files?.[0];
  if (!file) return;
  const input = $('pdfInput');
  const transfer = new DataTransfer(); transfer.items.add(file); input.files = transfer.files;
  input.dispatchEvent(new Event('change', {bubbles:true}));
});

$('scenarioChips').addEventListener('click', (event) => {
  const button = event.target.closest('.scenario-chip');
  if (!button) return;
  document.querySelectorAll('.scenario-chip').forEach(el => el.classList.remove('active'));
  button.classList.add('active');
  selectedScenario = button.dataset.event || '';
  $('customEvent').value = '';
});

$('runSimulation').addEventListener('click', async () => {
  if (!currentAnalysisId) return alert('Сначала разберите полис.');
  const eventText = $('customEvent').value.trim() || selectedScenario;
  if (eventText.length < 5) return alert('Опишите страховое событие.');
  const btn = $('runSimulation');
  btn.disabled = true;
  btn.classList.add('is-busy');
  btn.innerHTML = '<span class="button-spinner" aria-hidden="true"></span> Проверяем…';
  const resultBox = $('simulationResult');
  showActionPending(resultBox, 'Проверяем сценарий по условиям полиса…');
  try {
    const data = await fetchJson('/api/simulate', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({analysis_id:currentAnalysisId, event:eventText})});
    resultBox.classList.remove('is-pending');
    if (data.result) {
      renderMarkdown(resultBox, data.result);
    } else {
      const markdown = [
        data.ai_warning ? `> ⚠️ ${data.ai_warning}` : '',
        `### ${data.status || 'Результат'}`,
        data.explanation || '',
        `**Покрытие:** ${data.relevant_coverage || 'Не найдено'}`,
        `**Исключения:** ${data.relevant_exclusions || 'Не найдено'}`,
        '**Что сделать дальше:**',
        ...(data.next_steps || []).map(step => `- ${step}`),
        data.disclaimer || ''
      ].filter(Boolean).join('\n\n');
      renderMarkdown(resultBox, markdown);
    }
  } catch (error) {
    resultBox.classList.remove('is-pending');
    renderMarkdown(resultBox, `**Не удалось проверить сценарий.** ${error.message}`);
  }
  finally {
    btn.disabled = false;
    btn.classList.remove('is-busy');
    btn.innerHTML = 'Проверить сценарий <span>→</span>';
  }
});

$('askForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!currentAnalysisId) return alert('Сначала разберите полис.');
  const question = $('questionInput').value.trim(); if (!question) return;
  const box = $('answerResult');
  const submitButton = $('askForm').querySelector('button[type="submit"]');
  submitButton.disabled = true;
  submitButton.classList.add('is-busy');
  showActionPending(box, 'Ищем ответ в полисе и справочных материалах…');
  try {
    const data = await fetchJson('/api/ask', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({analysis_id:currentAnalysisId, question})});
    const answerParts = [data.answer || 'Ответ не найден.'];
    if (data.sources?.length) answerParts.push('**Источники:**\n' + data.sources.map(source => `- [${source.source}](${source.url})`).join('\n'));
    box.classList.remove('is-pending');
    renderMarkdown(box, answerParts.join('\n\n'));
  } catch (error) {
    box.classList.remove('is-pending');
    renderMarkdown(box, `**Не удалось получить ответ.** ${error.message}`);
  } finally {
    submitButton.disabled = false;
    submitButton.classList.remove('is-busy');
  }
});

async function loadStatus() {
  const warning = $('startupWarning');
  try {
    const data = await fetchJson('/api/health');
    if (data.gigachat_available) {
      warning.hidden = true;
      warning.textContent = '';
    } else if (!data.gigachat_configured) {
      warning.hidden = false;
      warning.textContent = 'Для разбора PDF задайте GIGACHAT_API_KEY в файле .env и перезапустите сервис.';
    } else if (data.gigachat_probe?.status === 'unavailable') {
      warning.hidden = false;
      warning.textContent = 'При запуске GigaChat не ответил. Проверьте настройки подключения и повторите разбор.';
    } else {
      warning.hidden = true;
    }
  } catch (error) {
    warning.hidden = false;
    warning.textContent = 'Не удалось проверить состояние сервиса. Попробуйте обновить страницу.';
  }
}

loadStatus();
