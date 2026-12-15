// PriceGap: the Add chooser (restaurant or menu item) and the "price a new menu item" dialog.
(function () {
  document.querySelectorAll('[data-swap]').forEach(function (b) {
    b.addEventListener('click', function () {
      var from = b.closest('dialog'), to = document.getElementById(b.dataset.swap);
      if (from) from.close();
      if (to && to.showModal) to.showModal();
    });
  });
  var dialog = document.getElementById('pc-dish-modal');
  if (!dialog) return;
  var form = document.getElementById('pd-form'), msg = document.getElementById('pd-msg'), out = document.getElementById('pd-out');
  var result = document.getElementById('pd-result'), price = document.getElementById('pd-price');
  var current = null, timer = null;
  var csrf = function () { return form.querySelector('[name=csrfmiddlewaretoken]').value; };

  function say(text) { msg.hidden = !text; msg.textContent = text || ''; }
  function show(data) {
    if (data.status === 'complete') { say(''); out.hidden = false; result.innerHTML = data.html; return; }
    if (data.status === 'failed') { say(data.error); out.hidden = true; return; }
    say('Reading nearby menus… this takes under a minute.'); out.hidden = true;
    clearTimeout(timer); timer = setTimeout(poll, 3000);
  }
  function url() { return dialog.dataset.startUrl + current + '/'; }
  function poll() {
    var q = price.value.trim() ? '?price=' + encodeURIComponent(price.value.trim()) : '';
    fetch(url() + q, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(show).catch(function () { say('Could not check the search. Reload and try again.'); });
  }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    say('Starting…'); out.hidden = true;
    fetch(dialog.dataset.startUrl, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf() }, body: new FormData(form) })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (x) { if (!x.ok) { say(x.d.error || 'Something went wrong.'); return; } current = x.d.id; show(x.d); })
      .catch(function () { say('Something went wrong. Try again.'); });
  });
  price.addEventListener('change', function () { if (current) poll(); });
  result.addEventListener('click', function (e) {
    var b = e.target.closest('.pd-remove');
    if (!b || !current) return;
    var body = new FormData(); body.append('row', b.dataset.row);
    fetch(url() + 'remove/', { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf() }, body: body }).then(function (r) { return r.json(); }).then(function () { poll(); });
  });
  dialog.addEventListener('close', function () { clearTimeout(timer); });
})();
