/* Read-only source presentation. No filesystem paths or service URLs are fetched. */
'use strict';
window.HarkenCodeViewer = (() => {
  const MAX_BYTES = 256 * 1024, MAX_LINES = 20000, ROW = 23;
  const aliases = {js:'javascript',ts:'typescript',py:'python',sh:'bash',shell:'bash',cxx:'cpp','c++':'cpp',h:'cpp',hpp:'cpp',yml:'yaml',md:'markdown',patch:'diff',txt:'plaintext',text:'plaintext'};
  const languages = new Set(['python','c','cpp','javascript','typescript','bash','json','yaml','markdown','diff','css','xml','rust','go','java','sql','plaintext']);
  const split = text => { const lines = text.split('\n'); if (lines.at(-1) === '') lines.pop(); return lines; };
  const safePath = path => typeof path === 'string' && path.length <= 512 && path.length > 0 && !/[\\\x00-\x1f\x7f?:#]/.test(path) && !path.startsWith('/') && path.split('/').every(p => p && p !== '.' && p !== '..');
  const hex = (value, length) => typeof value === 'string' && new RegExp('^[a-f0-9]{' + length + '}$').test(value);
  function languageOf(value) {
    const name = typeof value === 'string' ? value.toLowerCase() : '';
    return languages.has(aliases[name] || name) ? aliases[name] || name : 'plaintext';
  }
  function highlight(text, language) {
    const code = document.createElement('code'); code.textContent = text;
    const lang = languageOf(language);
    if (text.length <= 65536 && lang !== 'plaintext' && window.hljs?.getLanguage(lang)) {
      try { code.replaceChildren(DOMPurify.sanitize(hljs.highlight(text, {language:lang,ignoreIllegals:true}).value, {RETURN_DOM_FRAGMENT:true,ALLOWED_TAGS:['span'],ALLOWED_ATTR:['class']})); } catch { /* Plain text is always safe. */ }
    }
    return code;
  }
  function sourceValid(source, expected) {
    if (!source || typeof source !== 'object' || !hex(source.id,64) || source.id !== expected || !safePath(source.path)
        || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(source.revision || '') || typeof source.language !== 'string' || source.language.length > 32
        || typeof source.text !== 'string' || new TextEncoder().encode(source.text).length > MAX_BYTES || /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(source.text)
        || !Number.isSafeInteger(source.start_line) || source.start_line < 1 || !Number.isSafeInteger(source.total_lines) || source.total_lines < 0
        || typeof source.complete !== 'boolean') return false;
    const count = split(source.text).length;
    return count <= MAX_LINES && (source.complete || count > 0) && source.start_line + count - 1 <= source.total_lines
      && (!source.complete || source.start_line === 1 && count === source.total_lines);
  }
  let hooks = null, view = null, epoch = 0, request = null, lastWindow = '', tokens = [], data = null, origin = null;
  const dialog = document.createElement('dialog'); dialog.id = 'code-viewer'; dialog.setAttribute('aria-labelledby','code-viewer-title');
  dialog.innerHTML = '<div class="code-viewer-header"><div class="code-viewer-heading"><h2 id="code-viewer-title">Code</h2><p id="code-viewer-revision"></p></div><button type="button" id="code-viewer-back">Back</button></div><form id="code-viewer-jump"><label for="code-viewer-line">Go to line</label><input id="code-viewer-line" type="number" inputmode="numeric" min="1" step="1" required><button type="submit">Go</button><button type="button" id="code-viewer-copy">Copy</button></form><p id="code-viewer-status" role="status"></p><div id="code-viewer-scroll" tabindex="0" aria-label="Read-only code"><div id="code-viewer-top" aria-hidden="true"></div><div id="code-viewer-lines"></div><div id="code-viewer-bottom" aria-hidden="true"></div></div>';
  document.body.append(dialog);
  const $ = id => dialog.querySelector('#code-viewer-' + id), scroll = $('scroll');
  function same(binding) { return hooks && hooks.current(binding); }
  function active() { return Boolean(view && same(view.binding)); }
  function close(restore = true) {
    const saved = view; view = null; epoch++; request?.abort(); request = null; data = null; tokens = []; lastWindow = '';
    document.body.classList.remove('code-viewer-open');
    if (dialog.open) dialog.close();
    $('lines').replaceChildren(); $('top').style.height = '0px'; $('bottom').style.height = '0px';
    $('title').textContent = 'Code'; $('revision').textContent = ''; $('status').textContent = ''; $('line').value = '';
    if (saved && restore && same(saved.binding)) hooks.restore(saved.returnState);
    origin = null;
  }
  function lineTokens(text, language) {
    // HTML parsers normalize bare CR to LF. Keep source's LF-only line numbers:
    // omit CRLF terminators, show embedded CR explicitly, and copy original bytes.
    const display = text.replace(/\r(?=\n|$)/g,'').replace(/\r/g,'\\r');
    const node = highlight(display,language), result = [[]];
    function walk(parent, classes = '') {
      for (const child of parent.childNodes) {
        if (child.nodeType === Node.TEXT_NODE) {
          const parts = child.textContent.split('\n');
          parts.forEach((part,i) => { if (i) result.push([]); if (part) result.at(-1).push([part.replace(/\r$/,''),classes]); });
        } else if (child.nodeType === Node.ELEMENT_NODE && child.tagName === 'SPAN') {
          const own = [...child.classList].filter(c => /^[a-zA-Z0-9_-]{1,80}$/.test(c)).join(' ');
          walk(child,[classes,own].filter(Boolean).join(' '));
        }
      }
    }
    walk(node);
    if (text.endsWith('\n')) result.pop();
    return text === '' ? [] : result;
  }
  function paint(force = false) {
    if (!active() || !data) return;
    const first = Math.max(0, Math.floor(scroll.scrollTop / ROW) - 20), end = Math.min(tokens.length,first + Math.ceil((scroll.clientHeight || 600) / ROW) + 40);
    const key = first + ':' + end + ':' + view.line;
    if (!force && key === lastWindow) return;
    lastWindow = key;
    const fragment = document.createDocumentFragment();
    for (let i = first; i < end; i++) {
      const number = data.start_line + i, row = document.createElement('div'); row.className = 'code-viewer-row'; row.dataset.line = String(number);
      if (number === view.line) { row.classList.add('code-viewer-selected'); row.setAttribute('aria-current','location'); }
      const gutter = document.createElement('span'); gutter.className = 'code-viewer-number'; gutter.textContent = String(number); gutter.setAttribute('aria-hidden','true');
      const code = document.createElement('code');
      for (const [text,classes] of tokens[i]) { const span = document.createElement('span'); span.textContent = text; if (classes) span.className = classes; code.append(span); }
      row.append(gutter,code); fragment.append(row);
    }
    $('top').style.height = first * ROW + 'px'; $('bottom').style.height = Math.max(0,tokens.length-end) * ROW + 'px'; $('lines').replaceChildren(fragment);
  }
  function jump(line) {
    if (!active() || !data || !Number.isSafeInteger(line) || line < data.start_line || line >= data.start_line + tokens.length) {
      $('status').textContent = 'That line is outside the delivered range.'; return;
    }
    view.line = line; $('line').value = String(line); scroll.scrollTop = Math.max(0,(line-data.start_line)*ROW-Math.floor(scroll.clientHeight/2)); paint(true);
  }
  function present(source, line) {
    if (!active()) return;
    data = source; tokens = lineTokens(source.text, source.language); lastWindow = '';
    // Establish the full scroll extent before jumping to an initially offscreen line.
    $('lines').replaceChildren(); $('top').style.height = '0px'; $('bottom').style.height = tokens.length * ROW + 'px';
    $('title').textContent = source.path; $('revision').textContent = source.revision ? 'Commit ' + source.revision : 'Conversation snippet - not a full source file';
    $('line').min = String(source.start_line); $('line').max = String(Math.max(source.start_line,source.start_line+tokens.length-1));
    $('line').disabled = !tokens.length; $('jump').querySelector('button[type=submit]').disabled = !tokens.length; $('copy').disabled = false;
    $('status').textContent = (source.complete ? 'Full file - ' + source.total_lines + ' lines.' : source.revision ? 'Limited range: lines ' + source.start_line + '-' + (source.start_line+tokens.length-1) + ' of ' + source.total_lines + '. Full file not supplied.' : 'Snippet only - ' + tokens.length + ' lines.') + (source.text.length > 65536 ? ' Large source shown as plain text.' : '');
    requestAnimationFrame(() => { if (active() && data === source) { if (tokens.length) jump(line || source.start_line); else paint(true); } });
  }
  function begin(binding, trigger) {
    if (!same(binding)) return false;
    close(false); origin = trigger;
    view = {binding, returnState:hooks.suspend(trigger), line:null};
    dialog.classList.toggle('code-viewer-docked',hooks.wide()); document.body.classList.toggle('code-viewer-open',hooks.wide());
    $('copy').disabled = true; $('line').disabled = true; $('status').textContent = 'Loading supplied source...';
    if (hooks.wide()) dialog.show(); else dialog.showModal();
    // Never focus the phone composer or raise its keyboard when opening code.
    $('back').focus({preventScroll:true}); return true;
  }
  async function openSource(reference,binding,trigger) {
    if (!reference || !hex(reference.source || reference.id,64) || !safePath(reference.path)
        || !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(reference.revision || '') || !begin(binding,trigger)) return;
    const id = reference.source || reference.id, currentEpoch = epoch, controller = new AbortController(); request = controller;
    try {
      const source = await hooks.read('/api/code?thread=' + encodeURIComponent(binding.thread) + '&source=' + id,controller.signal);
      if (currentEpoch !== epoch || !active()) return;
      if (!sourceValid(source,id) || source.path !== reference.path || source.revision !== reference.revision) throw Error('Invalid source');
      present(source,reference.line || source.start_line);
    } catch { if (currentEpoch === epoch && active()) $('status').textContent = 'Source unavailable or changed. No other file was opened.'; }
    finally { if (currentEpoch === epoch) request = null; }
  }
  function expand(text,language,binding,trigger) {
    if (typeof text !== 'string' || new TextEncoder().encode(text).length > MAX_BYTES || split(text).length > MAX_LINES) return;
    if (begin(binding,trigger)) present({path:'Code snippet',revision:null,language,text,start_line:1,total_lines:split(text).length,complete:false},1);
  }
  function bindReferences(container,references,binding) {
    if (!Array.isArray(references) || references.length > 128 || !same(binding)) return;
    const refs = new Map(), ambiguous = new Set();
    for (const r of references) {
      if (r && safePath(r.path) && hex(r.source,64) && /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(r.revision || '') && Number.isSafeInteger(r.line) && r.line > 0
          && r.label === r.path + ':' + r.line) {
        if (refs.has(r.label) && (refs.get(r.label).source !== r.source || refs.get(r.label).revision !== r.revision)) ambiguous.add(r.label);
        else refs.set(r.label,r);
      }
    }
    for (const label of ambiguous) refs.delete(label);
    if (!refs.size) return;
    const walker = document.createTreeWalker(container,NodeFilter.SHOW_TEXT), nodes = [];
    while (walker.nextNode()) if (!walker.currentNode.parentElement.closest('a,button,pre,.code-block')) nodes.push(walker.currentNode);
    const pattern = new RegExp([...refs.keys()].sort((a,b)=>b.length-a.length).map(s=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|'),'g');
    for (const node of nodes) {
      const text = node.textContent, fragment = document.createDocumentFragment(); let cursor = 0, found = false;
      for (const match of text.matchAll(pattern)) {
        const before = text[match.index-1] || '', after = text[match.index+match[0].length] || '';
        if (/[a-zA-Z0-9_./\\-]/.test(before) || /[a-zA-Z0-9_/:.-]/.test(after)) continue;
        fragment.append(document.createTextNode(text.slice(cursor,match.index)));
        const button = document.createElement('button'); button.type = 'button'; button.className = 'code-reference'; button.textContent = match[0];
        button.setAttribute('aria-label','View ' + match[0] + ' at commit ' + refs.get(match[0]).revision);
        button.onclick = () => openSource(refs.get(match[0]),binding,button); fragment.append(button); cursor = match.index+match[0].length; found = true;
      }
      if (found) { fragment.append(document.createTextNode(text.slice(cursor))); node.replaceWith(fragment); }
    }
  }
  $('back').onclick = () => close();
  $('jump').onsubmit = event => { event.preventDefault(); jump(Number($('line').value)); };
  $('copy').onclick = async () => {
    if (!active() || !data) return;
    const saved = data, currentEpoch = epoch;
    try { await navigator.clipboard.writeText(data.text); if (epoch === currentEpoch && data === saved) $('status').textContent = 'Copied delivered code.'; }
    catch { if (epoch === currentEpoch && data === saved) $('status').textContent = 'Copy unavailable.'; }
  };
  scroll.addEventListener('scroll',() => paint(),{passive:true});
  dialog.addEventListener('cancel',event => { event.preventDefault(); close(); });
  dialog.addEventListener('close',() => { if (view && !dialog.open) close(); });
  window.addEventListener('keydown',event => { if (view && event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); close(); } },true);
  window.addEventListener('resize',() => {
    if (!active()) return;
    const docked = dialog.classList.contains('code-viewer-docked');
    if (docked !== hooks.wide()) { close(); return; }
    paint(true);
  });
  return {configure(value){hooks=value;}, close, isOpen:()=>Boolean(view), openSource, expand, bindReferences, highlight,
    invalidate(){if(view&&!same(view.binding))close(false);}};
})();
