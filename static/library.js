// Manage -> Library pages: search filter, and editing library records.
// The library is shared by every rodeo, so every change or delete is
// confirmed, listing exactly what changes.
(function() {
  const box = document.getElementById('library-filter');
  if (box) {
    box.addEventListener('input', function() {
      const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
      document.querySelectorAll('.library-people tr[data-search]').forEach(tr => {
        tr.hidden = !words.every(w => tr.dataset.search.includes(w));
      });
    });
  }

  document.querySelectorAll('form.library-row, form.library-row-single').forEach(form => {
    const save = form.querySelector('.library-save');
    const fields = (form.dataset.fields || 'name hometown sponsor').split(' ');
    const input = f => form.elements[f];
    const now = f => (input(f).value || '').trim().toUpperCase();
    const was = f => (form.dataset[f] || '').toUpperCase();
    const changed = () => fields.filter(f => input(f) && now(f) !== was(f));
    const update = () => { save.hidden = changed().length === 0; };
    fields.forEach(f => {
      if (!input(f)) return;
      input(f).addEventListener('input', update);
      input(f).addEventListener('keydown', ev => {
        if (ev.key !== 'Enter') return;
        ev.preventDefault();  // Enter saves (nothing happens if unchanged)
        if (!save.hidden) form.requestSubmit(save);
      });
    });
    form.addEventListener('submit', ev => {
      const del = ev.submitter && ev.submitter.name === 'delete';
      let msg;
      if (del) {
        msg = 'Remove ' + form.dataset.label + ' from the library, with everything recorded for them? This doesn\'t change any rodeo.';
      } else {
        const diffs = changed().map(f => f + ': "' + (form.dataset[f] || '(blank)') + '" → "' + (now(f) || '(blank)') + '"');
        if (!diffs.length) { ev.preventDefault(); return; }
        msg = 'Change ' + form.dataset.label + ' in the library?\n\n' + diffs.join('\n');
      }
      if (!confirm(msg)) ev.preventDefault();
    });
  });
})();
