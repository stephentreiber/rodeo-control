// Manage -> Custom Fields: a chip builder for each custom_a / custom_b
// template (see custom_fields.py for how a template renders).
//
// A template is text like "{name} on {stock_name:title} - {score}". Here it
// is a list of parts -- each chip with the text typed in front of it --
// plus the text after the last chip. Every change rewrites the hidden
// template input and refreshes the live preview.
(function() {
  const CHIPS = JSON.parse(document.getElementById('cf-chips').textContent);
  const CHIP = Object.fromEntries(CHIPS.map(c => [c.key, c]));
  const TOKEN = /\{([a-z_]+)(?::(title))?\}/g;

  function parse(text) {
    const parts = [];
    let pos = 0, pending = '', m;
    TOKEN.lastIndex = 0;
    while ((m = TOKEN.exec(text))) {
      const before = pending + text.slice(pos, m.index);
      pending = '';
      if (CHIP[m[1]]) parts.push({before, key: m[1], title: !!m[2]});
      else pending = before + m[0];
      pos = TOKEN.lastIndex;
    }
    return {parts, after: pending + text.slice(pos)};
  }

  function serialize(model) {
    return model.parts.map(p => p.before + '{' + p.key + (p.title ? ':title' : '') + '}').join('') + model.after;
  }

  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (k === 'class') e.className = v; else if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
    });
    kids.forEach(k => e.append(k));
    return e;
  }

  document.querySelectorAll('.cf-builder').forEach(box => {
    let model = parse(box.dataset.value || '');
    const hidden = el('input', {type: 'hidden', name: box.dataset.name});
    const row = el('div', {class: 'cf-row'});
    const raw = el('input', {type: 'text', class: 'cf-raw', spellcheck: 'false', 'aria-label': 'Template'});
    const preview = el('div', {class: 'cf-preview'});
    const palette = el('div', {class: 'cf-palette'});
    CHIPS.forEach(c => palette.append(el('button', {type: 'button', class: 'cf-add', title: 'Add ' + c.label,
      onclick: () => { model.parts.push({before: model.parts.length ? ' ' : '', key: c.key, title: false}); draw(); }}, c.label)));
    box.append(
      el('div', {class: 'cf-head'}, el('strong', {}, box.dataset.label),
         el('button', {type: 'button', class: 'secondary cf-clear', onclick: () => { model = {parts: [], after: ''}; draw(); }}, 'Clear')),
      palette, row,
      el('label', {class: 'cf-raw-label'}, 'Template ', raw),
      preview, hidden);

    let dragFrom = null;
    function draw() {
      row.innerHTML = '';
      model.parts.forEach((p, i) => {
        const before = el('input', {type: 'text', class: 'cf-text', value: p.before, placeholder: i ? '+text' : '', size: Math.max(2, p.before.length + 1),
          'aria-label': 'Text before ' + CHIP[p.key].label});
        before.addEventListener('input', () => { p.before = before.value; before.size = Math.max(2, before.value.length + 1); sync(); });
        const chip = el('span', {class: 'cf-chip', draggable: 'true', title: 'Drag to move'}, CHIP[p.key].label);
        if (CHIP[p.key].title) {
          chip.append(el('button', {type: 'button', class: 'cf-aa' + (p.title ? ' on' : ''), title: 'Title Case',
            onclick: () => { p.title = !p.title; draw(); }}, 'Aa'));
        }
        chip.append(el('button', {type: 'button', class: 'cf-x', title: 'Remove',
          onclick: () => { model.parts.splice(i, 1); draw(); }}, '×'));
        chip.addEventListener('dragstart', ev => { dragFrom = i; ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', String(i)); });
        chip.addEventListener('dragover', ev => { ev.preventDefault(); chip.classList.add('cf-over'); });
        chip.addEventListener('dragleave', () => chip.classList.remove('cf-over'));
        chip.addEventListener('drop', ev => {
          ev.preventDefault();
          if (dragFrom === null || dragFrom === i) return;
          // Chips move; the text between them stays where it was, so
          // "NAME on STOCK - SCORE" with SCORE dragged first reads
          // "SCORE on NAME - STOCK", never "SCORENAME".
          const seps = model.parts.map(q => q.before);
          const [moved] = model.parts.splice(dragFrom, 1);
          model.parts.splice(i, 0, moved);
          model.parts.forEach((q, k) => { q.before = seps[k]; });
          dragFrom = null;
          draw();
        });
        row.append(el('span', {class: 'cf-part'}, before, chip));
      });
      const after = el('input', {type: 'text', class: 'cf-text', value: model.after, placeholder: model.parts.length ? '+text' : 'click chips above',
        size: Math.max(model.parts.length ? 2 : 16, model.after.length + 1), 'aria-label': 'Text after the last chip'});
      after.addEventListener('input', () => { model.after = after.value; after.size = Math.max(2, after.value.length + 1); sync(); });
      row.append(after);
      sync();
    }

    function sync() {
      const text = serialize(model);
      hidden.value = text;
      if (document.activeElement !== raw) raw.value = text;
      refresh();
    }
    raw.addEventListener('input', () => { model = parse(raw.value); hidden.value = raw.value; drawKeepRaw(); });
    function drawKeepRaw() { const v = raw.value; draw(); raw.value = v; }

    let timer = null;
    function refresh() {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const pickEl = box.dataset.preview ? document.querySelector(box.dataset.preview) : null;
        const eventId = box.dataset.event || (pickEl && pickEl.value);
        if (!hidden.value || !eventId) { preview.innerHTML = ''; return; }
        try {
          const res = await fetch('/custom-fields/preview', {method: 'POST',
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify({event_id: eventId, template: hidden.value})});
          const data = await res.json();
          const list = (title, lines) => lines.length
            ? el('div', {}, el('div', {class: 'cf-preview-title'}, title), ...lines.map(l => el('div', {class: 'cf-line'}, l || '(blank)')))
            : el('div', {class: 'cf-preview-title'}, title + ': nothing scored yet');
          preview.innerHTML = '';
          preview.append(list('Round leaderboard' + (data.round_label ? ' (' + data.round_label + ')' : ''), data.round || []),
                         list('Aggregate leaderboard', data.aggregate || []));
        } catch (e) { preview.textContent = ''; }
      }, 250);
    }
    const pick = box.dataset.preview ? document.querySelector(box.dataset.preview) : null;
    if (pick) pick.addEventListener('change', refresh);
    draw();
  });

  // "Own custom_a for this event" shows / hides that event's builder.
  document.querySelectorAll('input[data-toggle]').forEach(cb => {
    cb.addEventListener('change', () => { document.querySelector(cb.dataset.toggle).hidden = !cb.checked; });
  });
})();
