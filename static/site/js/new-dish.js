// PriceGap: "Price a new dish". Starts a search, polls until it is done and shows the answer.
(function () {
  var root = document.getElementById('nd'), form = document.getElementById('nd-form');
  if (!root || !form) return;
  var past = document.getElementById('nd-history'), out = document.getElementById('nd-result'), live = document.getElementById('nd-live'), msg = document.getElementById('nd-msg');
  var current = out.dataset.id || null, timer = null;
  var csrf = function () { return form.querySelector('[name=csrfmiddlewaretoken]').value; };
  function say(text) { msg.hidden = !text; msg.textContent = text || ''; }

  function show(data) {
    if (data.status === 'complete') { live.hidden = true; say(''); out.innerHTML = data.html; past.innerHTML = data.history; return; }
    if (data.status === 'failed') { live.hidden = true; say(data.error); return; }
    clearTimeout(timer); timer = setTimeout(poll, 3000);
  }
  function url() { return root.dataset.startUrl + current + '/'; }
  function poll() {
    fetch(url(), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(show)
      .catch(function () { live.hidden = true; say('Could not check the search. Reload and try again.'); });
  }
  function post(to, body) {
    return fetch(to, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf() }, body: body })
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.error); return d; }); });
  }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var text = form.querySelector('[name=query]').value.trim();
    if (!text) return;
    clearTimeout(timer); say(''); out.innerHTML = ''; live.hidden = false;
    document.getElementById('nd-live-text').textContent = text;
    post(root.dataset.startUrl, new FormData(form)).then(function (d) { current = d.id; show(d); })
      .catch(function (error) { live.hidden = true; say(error.message || 'Something went wrong. Try again.'); });
  });
  out.addEventListener('click', function (e) {
    var button = e.target.closest('[data-remove]');
    if (!button || !current) return;
    button.disabled = true;
    var body = new FormData(); body.append('row', button.dataset.remove);
    post(url() + 'remove/', body).then(show).catch(function () { button.disabled = false; say('Could not remove that. Try again.'); });
  });
  if (form.hasAttribute('data-autostart')) {
    history.replaceState(null, '', location.pathname);  // a reload must not search again
    form.requestSubmit();
  }
})();
