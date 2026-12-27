/* Read-only delivered sources and bounded, project-scoped file browsing. */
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
  const PREVIEW_BYTES = 64 * 1024, PREVIEW_LINES = 2000, PREVIEW_NODES = 5000, PREVIEW_DEPTH = 32;
  const escapePreview = text => String(text).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
  function markdownPreview(text) {
    if (new TextEncoder().encode(text).length > PREVIEW_BYTES || split(text).length > PREVIEW_LINES
        || !window.marked?.Marked || !window.DOMPurify?.isSupported) throw Error('Preview unavailable');
    // A separate parser has no conversation controls, URLs, includes or plugins.
    // Neutralize raw HTML/images/links before any HTML parser sees their output.
    const renderer = new marked.Renderer();
    renderer.html = ({text}) => escapePreview(text);
    const renderText = renderer.text, rawText = new WeakSet();
    renderer.text = function(token) {
      // Only lexer-origin raw text needs escaping; the parser also synthesizes
      // escaped:true text from already-safe rendered paragraphs.
      return rawText.has(token) ? escapePreview(token.text) : renderText.call(this,token);
    };
    renderer.image = ({text}) => escapePreview(text);
    renderer.link = function({tokens}) { return this.parser.parseInline(tokens); };
    renderer.code = ({text}) => '<pre><code>' + escapePreview(text) + '</code></pre>';
    renderer.listitem = function(item) {
      // Keep task markers inert without Marked's pre-escaping token mutation.
      return '<li>' + (item.task ? (item.checked ? '[x] ' : '[ ] ') : '') + this.parser.parse(item.tokens,!!item.loose) + '</li>\n';
    };
    renderer.checkbox = ({checked}) => checked ? '[x] ' : '[ ] ';
    const parser = new marked.Marked({renderer,gfm:true,breaks:false,async:false});
    const previewTokens = parser.lexer(text);
    parser.walkTokens(previewTokens,token=>{if(token.type === 'text' && token.escaped === true && !token.tokens) rawText.add(token);});
    const html = parser.parser(previewTokens);
    if (typeof html !== 'string' || html.length > 512 * 1024) throw Error('Preview limit');
    const fragment = DOMPurify.sanitize(html,{RETURN_DOM_FRAGMENT:true,
      ALLOWED_TAGS:['p','br','strong','em','del','h1','h2','h3','h4','h5','h6','ul','ol','li','blockquote','pre','code','table','thead','tbody','tr','th','td','hr'],
      ALLOWED_ATTR:['start'],ALLOW_DATA_ATTR:false,ALLOW_ARIA_ATTR:false});
    const stack = [...fragment.childNodes].map(node=>[node,1]); let count = 0;
    while (stack.length) {
      const [node,depth] = stack.pop();
      if (++count > PREVIEW_NODES || depth > PREVIEW_DEPTH) throw Error('Preview limit');
      if (node.nodeType === Node.ELEMENT_NODE) {
        // Defense in depth: no URL, style, IDs, custom classes, or event attributes.
        for (const attribute of [...node.attributes]) if (!(node.tagName === 'OL' && attribute.name === 'start' && /^\d{1,6}$/.test(attribute.value))) node.removeAttribute(attribute.name);
        for (const child of node.childNodes) stack.push([child,depth+1]);
      }
    }
    return fragment;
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
  const projectPath = value => value === '' || safePath(value);
  function projectRecord(value, path) {
    if (!value || typeof value !== 'object' || value.path !== path || !projectPath(path)) return false;
    if (value.kind === 'directory') {
      if (!Array.isArray(value.entries) || value.entries.length > 500 || typeof value.truncated !== 'boolean') return false;
      const names = new Set();
      return value.entries.every(entry => {
        if (!entry || typeof entry.name !== 'string' || !safePath(entry.name) || entry.name.includes('/') || entry.name.startsWith('.')
            || !['file','directory'].includes(entry.kind) || entry.path !== (path ? path + '/' : '') + entry.name || !safePath(entry.path) || names.has(entry.name)) return false;
        names.add(entry.name); return true;
      });
    }
    return value.kind === 'file' && path !== '' && hex(value.sha256,64)
      && value.start_line === 1 && value.complete === true
      && sourceValid({...value,id:value.sha256,revision:value.sha256},value.sha256);
  }
  const dialog = document.createElement('dialog'); dialog.id = 'code-viewer'; dialog.setAttribute('aria-labelledby','code-viewer-title');
  dialog.innerHTML = '<div class="code-viewer-header"><div class="code-viewer-heading"><h2 id="code-viewer-title">Code</h2><p id="code-viewer-revision"></p></div><button type="button" id="code-viewer-back" aria-label="Close code viewer">Close</button></div><form id="code-viewer-jump"><label for="code-viewer-line">Go to line</label><input id="code-viewer-line" type="number" inputmode="numeric" min="1" step="1" required><button type="submit">Go</button><button type="button" id="code-viewer-copy">Copy</button></form><p id="code-viewer-status" role="status"></p><div id="code-viewer-scroll" tabindex="0" aria-label="Read-only code"><div id="code-viewer-top" aria-hidden="true"></div><div id="code-viewer-lines"></div><div id="code-viewer-bottom" aria-hidden="true"></div></div>';
  document.body.append(dialog);
  const $ = id => dialog.querySelector('#code-viewer-' + id), scroll = $('scroll');
  const navigation = document.createElement('nav'); navigation.id = 'code-viewer-navigation'; navigation.hidden = true;
  navigation.setAttribute('aria-label','Project file navigation');
  navigation.innerHTML = '<button type="button" id="code-viewer-root">Project root</button><button type="button" id="code-viewer-up">Up</button><button type="button" id="code-viewer-folder">Containing folder</button><button type="button" id="code-viewer-refresh">Refresh</button>';
  $('jump').before(navigation);
  const listing = document.createElement('div'); listing.id = 'code-viewer-files'; listing.hidden = true;
  listing.setAttribute('role','region'); listing.setAttribute('aria-label','Project files'); listing.tabIndex = 0;
  scroll.before(listing);
  const browseButton = document.createElement('button'); browseButton.type = 'button'; browseButton.id = 'project-files-toggle';
  browseButton.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M10 20H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v4"/><circle cx="16" cy="16" r="4"/><path d="m19 19 3 3"/></svg>';
  browseButton.title = 'Browse project files (read-only)'; browseButton.setAttribute('aria-label','Browse project files');
  browseButton.disabled = true;
  document.querySelector('.top-actions').prepend(browseButton);
  const modes = document.createElement('div'); modes.id = 'code-viewer-modes'; modes.hidden = true; modes.setAttribute('role','group'); modes.setAttribute('aria-label','File presentation');
  modes.innerHTML = '<button type="button" id="code-viewer-source" aria-pressed="true">Source</button><button type="button" id="code-viewer-preview-toggle" aria-pressed="false">Preview</button>';
  $('jump').before(modes);
  const preview = document.createElement('div'); preview.id = 'code-viewer-preview'; preview.hidden = true; preview.tabIndex = 0;
  preview.setAttribute('role','region'); preview.setAttribute('aria-label','Read-only Markdown preview'); scroll.before(preview);
  let previewMode = false, sourceScroll = 0, previewScroll = 0, sourceStatus = '';
  function resetPreview() {
    previewMode = false; sourceScroll = 0; previewScroll = 0; sourceStatus = ''; preview.hidden = true; preview.replaceChildren(); modes.hidden = true;
    $('source').setAttribute('aria-pressed','true'); $('preview-toggle').setAttribute('aria-pressed','false');
    for (const element of [$('jump').querySelector('label'),$('line'),$('jump').querySelector('button[type=submit]')]) element.hidden = false;
  }
  function setPreview(enabled) {
    if (!active() || !data || modes.hidden) return;
    if (enabled === previewMode) return;
    if (enabled) {
      try { if (!preview.childNodes.length) preview.append(markdownPreview(data.text)); }
      catch { $('status').textContent = 'Preview unavailable or exceeds safety limits. Source remains available.'; $('preview-toggle').disabled = true; return; }
      sourceScroll = scroll.scrollTop;
    } else previewScroll = preview.scrollTop;
    previewMode = enabled; preview.hidden = !enabled; scroll.hidden = enabled;
    for (const element of [$('jump').querySelector('label'),$('line'),$('jump').querySelector('button[type=submit]')]) element.hidden = enabled;
    $('source').setAttribute('aria-pressed',String(!enabled)); $('preview-toggle').setAttribute('aria-pressed',String(enabled));
    $('status').textContent = enabled ? 'Markdown preview - links are inert; images are alt text; raw HTML is text. Copy copies exact source.' : sourceStatus;
    if (enabled) preview.scrollTop = previewScroll; else { scroll.scrollTop = sourceScroll; paint(true); }
  }
  $('source').onclick = () => setPreview(false); $('preview-toggle').onclick = () => setPreview(true);
  function same(binding) { return hooks && hooks.current(binding); }
  function active() { return Boolean(view && same(view.binding)); }
  function close(restore = true) {
    browseButton.disabled = !same(hooks?.binding?.());
    resetPreview();
    const saved = view; view = null; epoch++; request?.abort(); request = null; data = null; tokens = []; lastWindow = '';
    document.body.classList.remove('code-viewer-open');
    if (dialog.open) dialog.close();
    $('lines').replaceChildren(); $('top').style.height = '0px'; $('bottom').style.height = '0px';
    $('title').textContent = 'Code'; $('revision').textContent = ''; $('status').textContent = ''; $('line').value = '';
    if (saved && restore && same(saved.binding)) hooks.restore(saved.returnState);
    origin = null; navigation.hidden = true; listing.hidden = true; listing.replaceChildren(); scroll.hidden = false; $('jump').hidden = false;
  }
  function clearSource() {
    resetPreview(); data = null; tokens = []; lastWindow = ''; $('lines').replaceChildren();
    $('top').style.height = '0px'; $('bottom').style.height = '0px'; scroll.scrollTop = 0;
    $('copy').disabled = true; $('line').disabled = true; $('jump').querySelector('button[type=submit]').disabled = true; $('line').value = '';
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
    resetPreview(); data = source; tokens = lineTokens(source.text, source.language); lastWindow = '';
    // Establish the full scroll extent before jumping to an initially offscreen line.
    $('lines').replaceChildren(); $('top').style.height = '0px'; $('bottom').style.height = tokens.length * ROW + 'px';
    $('title').textContent = source.path; $('revision').textContent = source.kind === 'file' ? 'Working-tree file - SHA256 ' + source.sha256 + ' (not a commit)' : source.revision ? 'Commit ' + source.revision : 'Conversation snippet - not a full source file';
    $('line').min = String(source.start_line); $('line').max = String(Math.max(source.start_line,source.start_line+tokens.length-1));
    $('line').disabled = !tokens.length; $('jump').querySelector('button[type=submit]').disabled = !tokens.length; $('copy').disabled = false;
    $('status').textContent = (source.complete ? 'Full file - ' + source.total_lines + ' lines.' : source.revision ? 'Limited range: lines ' + source.start_line + '-' + (source.start_line+tokens.length-1) + ' of ' + source.total_lines + '. Full file not supplied.' : 'Snippet only - ' + tokens.length + ' lines.') + (source.text.length > 65536 ? ' Large source shown as plain text.' : '');
    sourceStatus = $('status').textContent;
    if (source.kind === 'file' && source.complete && /\.md$/i.test(source.path)) {
      modes.hidden = false;
      $('preview-toggle').disabled = new TextEncoder().encode(source.text).length > PREVIEW_BYTES || tokens.length > PREVIEW_LINES || !window.marked?.Marked || !window.DOMPurify?.isSupported;
      if ($('preview-toggle').disabled) { sourceStatus += ' Markdown preview unavailable or exceeds its 64 KiB / 2,000-line limit.'; $('status').textContent = sourceStatus; }
    }
    requestAnimationFrame(() => { if (active() && data === source) { if (tokens.length) jump(line || source.start_line); else paint(true); } });
  }
  function begin(binding, trigger) {
    if (!same(binding)) return false;
    close(false); origin = trigger;
    view = {binding, returnState:hooks.suspend(trigger), line:null};
    dialog.classList.toggle('code-viewer-docked',hooks.wide()); document.body.classList.toggle('code-viewer-open',hooks.wide());
    $('copy').disabled = true; $('line').disabled = true; $('status').textContent = 'Loading supplied source...';
    if (hooks.wide()) dialog.show(); else dialog.showModal();
    hooks.activate();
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
  async function loadProjectPath(path) {
    if (!active() || !view.projectBrowser || !projectPath(path)) return;
    const focusBefore = document.activeElement, moveFocus = dialog.contains(focusBefore) && focusBefore !== $('back');
    request?.abort(); const currentEpoch = ++epoch, controller = new AbortController(); request = controller;
    view.path = path; view.kind = null; clearSource(); listing.hidden = true; listing.replaceChildren(); scroll.hidden = true; $('jump').hidden = true;
    navigation.hidden = false; $('title').textContent = path || 'Project files'; $('revision').textContent = 'Selected project - read-only working tree';
    $('status').textContent = 'Loading project entry...';
    for (const button of navigation.querySelectorAll('button')) button.disabled = true;
    try {
      const value = await hooks.read('/api/project-files?thread=' + encodeURIComponent(view.binding.thread) + '&path=' + encodeURIComponent(path),controller.signal);
      if (currentEpoch !== epoch || !active()) return;
      if (!projectRecord(value,path)) throw Error('Invalid project entry');
      view.kind = value.kind;
      if (value.kind === 'file') { scroll.hidden = false; $('jump').hidden = false; present(value,1); }
      else {
        const fragment = document.createDocumentFragment();
        for (const entry of value.entries) {
          const button = document.createElement('button'); button.type = 'button'; button.dataset.path = entry.path; button.dataset.kind = entry.kind;
          button.textContent = (entry.kind === 'directory' ? 'Folder: ' : 'File: ') + entry.name;
          button.onclick = () => { if (button.isConnected && active()) void loadProjectPath(entry.path); }; fragment.append(button);
        }
        listing.replaceChildren(fragment); listing.hidden = false;
        $('status').textContent = (value.entries.length ? value.entries.length + ' visible entries.' : 'No viewable entries.')
          + (value.truncated ? ' Listing limited; some entries are not shown.' : '')
          + ' Sensitive, hidden, linked and unsupported entries are excluded. Only bounded UTF-8 text files can be opened.';
      }
    } catch {
      if (currentEpoch === epoch && active()) { clearSource(); $('status').textContent = 'Project entry unavailable, blocked, binary or too large. No other file was opened.'; }
    } finally {
      if (currentEpoch === epoch && active()) {
        request = null; $('root').disabled = false; $('up').disabled = !path; $('folder').disabled = view.kind !== 'file'; $('refresh').disabled = false;
        if (moveFocus && (document.activeElement === document.body || document.activeElement === focusBefore)) {
          (view.kind === 'file' ? scroll : view.kind === 'directory' ? listing.querySelector('button') || listing : $('refresh')).focus({preventScroll:true});
        }
      }
    }
  }
  function browse(binding,trigger) {
    if (!same(binding)) return;
    // Switching from a delivered source keeps its original PR/conversation return state.
    if (active() || begin(binding,trigger)) { view.projectBrowser = true; void loadProjectPath(''); }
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
  browseButton.onclick = () => { const binding = hooks?.binding?.(); if (same(binding)) browse(binding,browseButton); };
  $('root').onclick = () => { void loadProjectPath(''); };
  const parentPath = () => (view?.path || '').split('/').slice(0,-1).join('/');
  $('up').onclick = $('folder').onclick = () => { void loadProjectPath(parentPath()); };
  $('refresh').onclick = () => { void loadProjectPath(view?.path || ''); };
  $('back').onclick = () => close();
  $('jump').onsubmit = event => { event.preventDefault(); jump(Number($('line').value)); };
  $('copy').onclick = async () => {
    if (!active() || !data) return;
    const saved = data, currentEpoch = epoch;
    try { await navigator.clipboard.writeText(data.text); if (epoch === currentEpoch && data === saved) $('status').textContent = saved.kind === 'file' ? 'Copied project file.' : 'Copied delivered code.'; }
    catch { if (epoch === currentEpoch && data === saved) $('status').textContent = 'Copy unavailable.'; }
  };
  scroll.addEventListener('scroll',() => paint(),{passive:true});
  dialog.addEventListener('close',() => { if (view && !dialog.open) close(); });
  window.addEventListener('resize',() => {
    if (!active()) return;
    const docked = dialog.classList.contains('code-viewer-docked');
    if (docked !== hooks.wide()) { close(); return; }
    paint(true);
  });
  return {configure(value){hooks=value;}, close, isOpen:()=>Boolean(view), openSource, browse, expand, bindReferences, highlight,
    invalidate(){browseButton.disabled = !same(hooks?.binding?.()); if(view&&!same(view.binding))close(false);}};
})();
