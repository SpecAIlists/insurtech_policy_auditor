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

const policies = [null, null];
let comparing = false;
let slot = 0;
let view = '0';
let busy = false;
let recommendationKey = '';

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

function updatePicker() {
  $('singleMode').setAttribute('aria-pressed', String(!comparing));
  $('compareMode').setAttribute('aria-pressed', String(comparing));
  $('pairPicker').hidden = !comparing;
  document.querySelectorAll('.policy-slot').forEach((button, index) => {
    button.setAttribute('aria-pressed', String(slot === index));
    button.querySelector('span').textContent = policies[index]?.file_name || 'Выберите PDF или пример';
  });
  const action = policies[slot] ? 'Замените' : 'Добавьте';
  $('slotHint').textContent = `${action} полис ${slot ? 'B' : 'A'} ниже или выберите сразу два файла. Сравнение откроется автоматически.`;
}

function setMode(pair) {
  comparing = pair;
  slot = pair && policies[0] ? 1 : 0;
  $('uploadError').hidden = true;
  updatePicker();
  if (pair && policies.every(Boolean)) showView('both');
  else if (!pair && policies[0]) showView('0');
  else $('results').hidden = true;
}

$('singleMode').onclick = () => setMode(false);
$('compareMode').onclick = () => setMode(true);
$('addPolicy').onclick = () => {
  setMode(true);
  $('start').scrollIntoView({behavior:'smooth'});
};
document.querySelectorAll('.policy-slot').forEach((button, index) => {
  button.onclick = () => { slot = index; updatePicker(); };
});

function showError(message) {
  $('uploadError').textContent = message;
  $('uploadError').hidden = false;
  $('uploadError').scrollIntoView({behavior:'smooth', block:'center'});
}

const handwriting = $('handwriting');
handwriting?.addEventListener('change', () => {
  $('handwritingOptions').hidden = !handwriting.checked;
});

async function requestTranscript(form) {
  const unavailable = 'На этом сервере нет распознавания. Перезапустите приложение и обновите страницу.';
  if (!handwriting?.dataset.url) throw new Error(unavailable);
  try {
    return await fetchJson(handwriting.dataset.url, {method: 'POST', body: form});
  } catch (error) {
    if (error.status === 404) throw new Error(unavailable);
    throw error;
  }
}

function reviewTranscript(file, {pages, baseline}, isPhoto) {
  const dialog = $('reviewDialog');
  const preview = $('reviewPhoto');
  const status = $('previewStatus');
  const editor = $('reviewText');
  const marker = $('noteHighlight');
  const viewport = $('reviewOriginal');
  const canvas = $('reviewCanvas');
  const noteLinks = new Map();
  let selectedNote = null;
  const edits = pages.map(page => page.text);
  const added = pages.map(() => new Set());
  const listeners = new AbortController();
  const on = (id, event, handler) => $(id).addEventListener(event, handler, {signal: listeners.signal});
  let index = 0, zoom = 100, pending, imageUrl;
  $('reviewFile').textContent = file.name;
  dialog.returnValue = '';

  function centerMarker() {
    if (marker.hidden || preview.hidden) return;
    const list = $('reviewSuggestions');
    const active = noteLinks.get(selectedNote);
    if (active) {
      const {top, bottom} = active.getBoundingClientRect();
      const panel = list.getBoundingClientRect();
      if (bottom > panel.bottom || top < panel.top)
        list.scrollTop += (top + bottom - panel.top - panel.bottom) / 2;
    }
    const area = viewport.getBoundingClientRect();
    const box = marker.getBoundingClientRect();
    viewport.scrollBy({
      left: box.left + box.width / 2 - area.left - viewport.clientWidth / 2,
      top: box.top + box.height / 2 - area.top - viewport.clientHeight / 2
    });
  }
  const observer = new ResizeObserver(centerMarker);
  observer.observe(canvas);
  observer.observe(viewport);

  function highlight(note) {
    noteLinks.get(selectedNote)?.setAttribute('aria-pressed', 'false');
    selectedNote = note;
    noteLinks.get(note)?.setAttribute('aria-pressed', 'true');
    marker.hidden = !note?.box;
    const hint = $('positionHint');
    hint.textContent = '';
    if (!note) return;
    if (!note.box) {
      hint.textContent = 'Место записи определить не удалось. Сверьте её вручную.';
      return;
    }
    const [x, y, right, bottom] = note.box;
    Object.assign(marker.style, {
      left: x * 100 + '%', top: y * 100 + '%',
      width: (right - x) * 100 + '%', height: (bottom - y) * 100 + '%'
    });
    hint.textContent = note.source === 'estimate' ? 'Примерная область по оценке GigaChat. Проверьте запись.'
      : note.source === 'ocr' ? 'Строка найдена при распознавании скана.' : 'Фрагмент из текста PDF.';
    centerMarker();
  }

  function noteButton(note) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'note-link' + (note.box ? '' : ' unlocated');
    button.textContent = note.text;
    button.setAttribute('aria-label', note.text);
    button.title = note.box ? 'Показать на оригинале' : 'Место не определено';
    button.setAttribute('aria-pressed', 'false');
    button.onclick = () => highlight(selectedNote === note ? null : note);
    noteLinks.set(note, button);
    return button;
  }

  function releaseImage() {
    pending?.abort();
    preview.hidden = true;
    preview.removeAttribute('src');
    if (imageUrl) URL.revokeObjectURL(imageUrl);
    imageUrl = null;
  }

  async function loadOriginal(number) {
    releaseImage();
    const request = pending = new AbortController();
    status.textContent = 'Загружаем оригинал…';
    try {
      let blob = file;
      if (!isPhoto) {
        const form = new FormData();
        form.append('file', file);
        form.append('page', number);
        const response = await fetch(handwriting.dataset.url + '/preview', {
          method: 'POST', body: form, signal: request.signal
        });
        if (!response.ok) throw new Error();
        blob = await response.blob();
      }
      if (request.signal.aborted) return;
      imageUrl = URL.createObjectURL(blob);
      preview.src = imageUrl;
      await preview.decode();
      if (request.signal.aborted) return;
      status.textContent = '';
      preview.hidden = false;
      viewport.scrollTo(0, 0);
      centerMarker();
    } catch {
      if (!request.signal.aborted) status.textContent = 'Не удалось открыть оригинал. Сверьте текст с исходным файлом.';
    }
  }

  function setZoom(value) {
    zoom = value;
    canvas.style.width = value + '%';
    $('zoomFit').textContent = value + '%';
    $('zoomOut').disabled = value <= 50;
    $('zoomIn').disabled = value >= 300;
  }

  function save() {
    edits[index] = editor.value;
    editor.setCustomValidity('');
    $('resetText').disabled = editor.value === pages[index].text;
    const changed = pages.some((page, i) => !page.has_base || edits[i] !== page.text);
    const insured = baseline?.fields?.insured?.value;
    $('reviewHint').textContent = !changed && baseline
      ? (insured ? 'Объект из текста PDF · ' + insured : 'Без правок сохраним исходный разбор PDF.')
      : 'Проверьте суммы, даты, номера и названия перед подтверждением.';
  }

  function showPage(i) {
    highlight(null);
    noteLinks.clear();
    index = i;
    const page = pages[i];
    $('reviewNumber').textContent = 'Страница ' + page.number + (pages.length > 1 ? ' · ' + (i + 1) + ' из ' + pages.length : '');
    $('prevPage').hidden = $('nextPage').hidden = pages.length === 1;
    $('prevPage').disabled = i === 0;
    $('nextPage').disabled = i === pages.length - 1;
    editor.value = edits[i];
    editor.scrollTop = 0;
    save();
    const notes = page.notes || (page.suggestions || '').split('\n').map(text => text.trim())
      .filter(Boolean).map(text => ({text, suggestion: true}));
    const lines = notes.filter(note => note.suggestion);
    const existing = notes.filter(note => !note.suggestion);
    $('reviewWarning').textContent = page.warning || (!page.has_base
      ? 'Текст распознан по изображению. Сверьте его с оригиналом.'
      : lines.length ? '' : 'GigaChat не нашёл дополнительных пометок.');
    $('reviewSuggestions').hidden = !notes.length;
    $('notesHeading').textContent = lines.length ? 'Возможные пометки · GigaChat' : 'Записи в тексте';
    $('notesHelp').textContent = 'Нажмите на запись, чтобы найти её на оригинале.'
      + (lines.length ? ' Добавляйте только проверенные строки.' : '');
    $('originalLines').replaceChildren();
    if (lines.length && existing.length) {
      const heading = document.createElement('h3');
      heading.textContent = 'Уже в тексте';
      $('originalLines').append(heading);
    }
    $('originalLines').append(...existing.map(noteButton));
    $('suggestionLines').replaceChildren(...lines.map(note => {
      const line = note.text;
      const row = document.createElement('div');
      const button = document.createElement('button');
      button.type = 'button';
      button.disabled = added[i].has(line);
      button.textContent = button.disabled ? 'Добавлено' : 'Добавить';
      button.onclick = () => {
        const next = editor.value.trimEnd() + '\n' + line;
        if (next.length > editor.maxLength) {
          $('reviewWarning').textContent = 'Сократите текст страницы до 30 000 символов.';
          return;
        }
        added[i].add(line);
        button.disabled = true;
        button.textContent = 'Добавлено';
        editor.value = next;
        editor.focus();
        editor.setSelectionRange(next.length - line.length, next.length);
        editor.scrollTop = editor.scrollHeight;
        save();
      };
      row.append(noteButton(note), button);
      return row;
    }));
    $('reviewSuggestions').scrollTop = 0;
    loadOriginal(page.number);
  }

  on('prevPage', 'click', () => showPage(index - 1));
  on('nextPage', 'click', () => showPage(index + 1));
  on('zoomIn', 'click', () => setZoom(zoom + 25));
  on('zoomOut', 'click', () => setZoom(zoom - 25));
  on('zoomFit', 'click', () => setZoom(100));
  on('reviewText', 'input', save);
  on('reviewText', 'click', () => {
    const pos = editor.selectionStart;
    const matches = [];
    for (const note of noteLinks.keys()) {
      if (note.suggestion && !added[index].has(note.text)) continue;
      const offset = editor.value.lastIndexOf(note.text, pos);
      if (offset >= 0 && pos <= offset + note.text.length) matches.push(note);
    }
    // For repeated identical entries only the individual list buttons are unambiguous.
    matches.sort((a, b) => b.text.length - a.text.length);
    highlight(matches[0]?.text !== matches[1]?.text ? matches[0] : null);
  });
  on('reviewPhoto', 'click', () => highlight(null));
  on('resetText', 'click', () => {
    edits[index] = pages[index].text;
    added[index].clear();
    showPage(index);
  });
  on('reviewForm', 'submit', event => {
    if (event.submitter?.value !== 'accept') return;
    const invalid = edits.findIndex(s => !s.trim() || s.trim().length > editor.maxLength);
    if (invalid < 0) return;
    event.preventDefault();
    if (invalid !== index) showPage(invalid);
    editor.setCustomValidity('Введите от 1 до 30 000 символов на странице.');
    editor.reportValidity();
  });
  return new Promise(resolve => {
    on('reviewDialog', 'close', () => {
      const transcript = {};
      pages.forEach((page, i) => {
        if (!page.has_base || edits[i] !== page.text) transcript[page.number] = edits[i];
      });
      listeners.abort();
      observer.disconnect();
      highlight(null);
      noteLinks.clear();
      releaseImage();
      $('originalLines').replaceChildren();
      $('suggestionLines').replaceChildren();
      editor.value = '';
      $('reviewFile').textContent = $('reviewHint').textContent = $('reviewWarning').textContent = '';
      resolve(dialog.returnValue === 'accept' ? transcript : null);
    });
    setZoom(100);
    showPage(0);
    dialog.showModal();
  });
}

async function analyze(inputs) {
  if (busy || !inputs.length) return;
  if (inputs.length > 2) return showError('Можно выбрать максимум два файла.');
  $('uploadError').hidden = true;
  if (inputs.length === 2) {
    comparing = true;
    slot = 0;
  }
  setBusy(true);
  let failed = false;
  try {
    for (const input of inputs) {
      updatePicker();
      showLoading(true, (comparing ? `Полис ${slot ? 'B' : 'A'} · ` : 'Разбираем ') + input.name);
      let result;
      if (input.sample) {
        result = await fetchJson('/api/analyze/sample/' + encodeURIComponent(input.sample), {method:'POST'});
      } else {
        const form = new FormData();
        form.append('file', input);
        const isPhoto = /\.(jpe?g|png)$/i.test(input.name);
        if (isPhoto || handwriting?.checked) {
          const label = $('analysisLoadingTitle').textContent;
          $('analysisLoadingTitle').textContent = 'Распознаём текст · ' + input.name;
          $('analysisLoadingText').textContent = isPhoto ? 'После распознавания откроется окно проверки.'
            : 'Сначала разбираем текст PDF, затем ищем рукописные пометки на выбранных страницах…';
          if (!isPhoto) form.append('pages', $('ocrPages').value.trim());
          const draft = await requestTranscript(form);
          const reviewed = await reviewTranscript(input, draft, isPhoto);
          if (!reviewed) { failed = true; break; }
          form.delete('pages');
          if (Object.keys(reviewed).length) form.append('transcript', JSON.stringify(reviewed));
          else result = draft.baseline;
          $('analysisLoadingTitle').textContent = label;
          $('analysisLoadingText').textContent = 'Извлекаем условия и подбираем сценарии…';
        }
        if (!result) result = await fetchJson('/api/analyze', {method:'POST', body:form});
      }
      policies[slot] = result;
      if (!comparing || inputs.length === 2 && slot === 0) policies[1] = null;
      if (comparing && !policies[1 - slot]) slot = 1 - slot;
    }
  } catch (error) {
    failed = true;
    showError(error.message);
  } finally {
    showLoading(false);
    $('analysisLoadingText').textContent = 'Извлекаем условия и подбираем сценарии…';
    setBusy(false);
    updatePicker();
  }
  if (policies[0] && (!comparing || policies[1])) {
    showView(comparing ? 'both' : '0', !failed);
  } else if (!failed) {
    $('pairPicker').scrollIntoView({behavior:'smooth', block:'center'});
  }
}

document.querySelectorAll('.analyze-sample').forEach(button => {
  button.onclick = () => analyze([{sample: button.dataset.id, name: button.querySelector('.sample-type').textContent}]);
});
$('pdfInput').onchange = e => {
  const files = Array.from(e.target.files);
  e.target.value = '';
  analyze(files);
};
const dropZone = $('dropZone');
dropZone.onkeydown = e => {
  if (['Enter', ' '].includes(e.key)) { e.preventDefault(); $('pdfInput').click(); }
};
dropZone.ondragover = e => { e.preventDefault(); dropZone.classList.add('dragover'); };
dropZone.ondragleave = () => dropZone.classList.remove('dragover');
dropZone.ondrop = e => {
  e.preventDefault();
  dropZone.classList.remove('dragover');
  analyze(Array.from(e.dataTransfer.files));
};

function policyName(i) {
  return `Полис ${i ? 'B' : 'A'} · ${policies[i].file_name}`;
}

function evidenceHtml(text) {
  return text ? `<details class="field-evidence"><summary>Фрагмент из полиса</summary><p>${escapeHtml(text)}</p></details>` : '';
}

const comparisonKeys = ['insurance_type', 'premium', 'insurance_sum', 'deductible', 'covered_risks',
  'exclusions', 'term', 'territory', 'claim_deadline', 'claim_procedure', 'documents',
  'insured', 'insurer', 'policyholder', 'policy_number'];

function renderRows() {
  const rows = comparisonKeys.map(key => {
    const items = policies.map(p => p.fields[key]);
    const normalized = items.map(item => asText(item?.value).trim().replace(/\s+/g,' ').toLowerCase());
    const different = normalized[0] !== normalized[1];
    if (!different && $('onlyDifferences').checked) return '';
    const cells = items.map((item, i) => {
      const missing = policies[i].skipped_pages?.length ? 'Не найдено в проверенной части' : 'Не найдено в тексте';
      return `<div class="policy-cell"><b>${i ? 'B' : 'A'}</b><div class="field-value">${escapeHtml(item ? asText(item.value) : missing)}</div>${evidenceHtml(item?.evidence)}</div>`;
    });
    return `<article class="compare-row"><h4>${labels[key]}</h4><div class="two-columns">${cells.join('')}</div></article>`;
  });
  $('comparisonRows').innerHTML = rows.join('') || '<p>Различий в извлечённых значениях нет.</p>';
}
$('onlyDifferences').onchange = renderRows;

async function getRecommendations() {
  const box = $('recommendationText');
  const ids = policies.map(p => p.analysis_id);
  recommendationKey = ids.join('/');
  $('retryRecommendation').hidden = true;
  setBusy(true);
  showActionPending(box, 'Сопоставляем условия обоих договоров…');
  try {
    const data = await post('/api/compare', {analysis_ids: ids});
    const advice = data.policies.map((p, i) => `<div><b>Полис ${i ? 'B' : 'A'}</b>
      <p>${escapeHtml(p.advice)}</p>${evidenceHtml(p.citations.join('\n\n'))}</div>`);
    box.innerHTML = `<p>${escapeHtml(data.summary)}</p>
      <div class="two-columns advice">${advice.join('')}</div>
      <p><b>Что уточнить</b> · ${escapeHtml(data.check)}</p>
      ${data.warnings.map(w => `<p class="ai-warning">${escapeHtml(w)}</p>`).join('')}`;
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
  $('pairNames').innerHTML = policies.map((p, i) => `<div><b>${escapeHtml(policyName(i))}</b>
    ${p.ai_warning ? `<p class="ai-warning">${escapeHtml(p.ai_warning)}</p>` : ''}</div>`).join('');
  renderRows();
  if (policies.map(p => p.analysis_id).join('/') !== recommendationKey) getRecommendations();
}

function renderAnalysis(data) {
  $('resultTitle').textContent = data.file_name || 'Полис разобран';
  $('resultMeta').textContent = `${data.page_count ? data.page_count + ' стр. · ' : ''}извлечено ${Object.values(data.fields || {}).filter(Boolean).length} из ${Object.keys(data.fields || {}).length} типов условий`;
  const partial = Boolean(data.skipped_pages?.length);
  $('aiBadge').textContent = partial ? 'Частичный разбор' : 'ИИ-анализ выполнен';
  const warning = $('aiWarning');
  warning.hidden = !data.ai_warning;
  warning.textContent = data.ai_warning || '';
  renderMarkdown($('narrative'), data.narrative || 'Не удалось подготовить сводку.');

  const fields = data.fields || {};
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
}

function activeIndices() {
  return view === 'both' ? [0, 1] : [Number(view)];
}

function showView(next, scroll = true) {
  view = next;
  const pair = view === 'both';
  $('singleReport').hidden = $('qa').hidden = pair;
  $('comparison').hidden = !pair;
  $('views').hidden = !comparing;
  $('addPolicy').hidden = comparing;
  document.querySelectorAll('#views button').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.view === view));
  });
  $('questionInput').value = '';
  $('answerResult').hidden = true;
  $('simulationResult').hidden = true;
  renderScenarios();
  if (pair) renderComparison();
  else renderAnalysis(policies[Number(view)]);
  reveal($('results'));
  if (scroll) $('results').scrollIntoView({behavior: 'smooth', block: 'start'});
}

document.querySelectorAll('#views button').forEach(button => {
  button.onclick = () => showView(button.dataset.view);
});

function renderScenarios() {
  $('simulationScope').textContent = view === 'both' ? 'Одно событие для обоих полисов' : policyName(Number(view));
  $('runSimulation').textContent = view === 'both' ? 'Проверить оба полиса →' : 'Проверить сценарий →';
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
  const common = view === 'both' && JSON.stringify(policies[0].presets) === JSON.stringify(policies[1].presets);
  const groups = indices.map(i => {
    const {scenarios = [], presets = []} = policies[i];
    const items = scenarios.filter(item => !presets.some(p => p.event === item.event));
    const side = i ? 'B' : 'A';
    const tailored = group(view === 'both' ? `Из полиса ${side}` : 'По вашему полису', items);
    if (common) return tailored;
    const title = view === 'both' ? `Типовые события · полис ${side}` : 'Типовые события';
    return tailored + group(title, presets);
  });
  if (common) groups.push(group('Типовые события для обоих полисов', policies[0].presets || []));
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
  box.innerHTML = `<b>${escapeHtml(event)}</b><div class="${indices.length === 2 ? 'two-columns' : ''}">` +
    indices.map(i => `<section><h4>${escapeHtml(policyName(i))}</h4><div id="outcome${i}">В очереди…</div></section>`).join('') + '</div>';
  reveal(box);
  box.scrollIntoView({behavior:'smooth', block:'nearest'});
  try {
    // Each policy has its own citations and errors. Keep requests sequential for GigaChat.
    for (const i of indices) {
      const target = $('outcome' + i);
      showActionPending(target, 'Проверяем условия…');
      try {
        const data = await post('/api/simulate', {analysis_id: policies[i].analysis_id, event});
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

$('askForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const currentAnalysisId = policies[Number(view)].analysis_id;
  const question = $('questionInput').value.trim(); if (!question) return;
  const box = $('answerResult');
  const submitButton = $('askForm').querySelector('button[type="submit"]');
  setBusy(true);
  submitButton.classList.add('is-busy');
  showActionPending(box, 'Ищем ответ в полисе и справочных материалах…');
  try {
    const data = await post('/api/ask', {analysis_id: currentAnalysisId, question});
    const answerParts = [data.answer || 'Ответ не найден.'];
    if (data.sources?.length) answerParts.push('**Источники:**\n' + data.sources.map(source => `- [${source.source}](${source.url})`).join('\n'));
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
