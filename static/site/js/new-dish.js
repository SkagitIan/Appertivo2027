// PriceGap: "Price a new dish". Starts a search, polls until it is done, then works out the upside and the differences.
(function () {
  var root = document.getElementById('nd'), form = document.getElementById('nd-form');
  if (!root || !form) return;
  var out = document.getElementById('nd-result'), live = document.getElementById('nd-live'), msg = document.getElementById('nd-msg');
  var current = out.dataset.id || null, timer = null;
  var money = function (n) { return '$' + n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }); };
  var csrf = function () { return form.querySelector('[name=csrfmiddlewaretoken]').value; };
  function say(text) { msg.hidden = !text; msg.textContent = text || ''; }
  function number(el) { var n = parseFloat(el && el.value); return isFinite(n) && n >= 0 ? n : null; }

  function wire() {
    var box = out.querySelector('.ds-nd');
    if (!box) return;
    var price = box.querySelector('[data-price]'), cost = box.querySelector('[data-cost]'), sales = box.querySelector('[data-sales]');
    var key = 'pg-new-dish:' + box.dataset.query.toLowerCase(), saved = {};
    try { saved = JSON.parse(localStorage.getItem(key)) || {}; } catch (error) { saved = {}; }
    if (saved.price != null) price.value = saved.price;
    if (saved.cost != null) cost.value = saved.cost;
    if (saved.sales != null) sales.value = saved.sales;
    function paint() {
      var p = number(price), c = number(cost), s = number(sales);
      var total = p === null || s === null ? null : (p - (c || 0)) * s * 30;
      box.querySelector('[data-upside]').textContent = total === null ? '—' : (total < 0 ? '−' : '') + money(Math.abs(total));
      box.querySelector('[data-basis]').textContent = c === null ? 'in sales in 30 days' : 'after food cost in 30 days';
      box.querySelectorAll('[data-preset]').forEach(function (b) { b.setAttribute('aria-pressed', String(Number(b.dataset.preset) === s)); });
      box.querySelectorAll('[data-diff]').forEach(function (cell) {
        var gap = p === null ? null : p - parseFloat(cell.dataset.diff);
        cell.textContent = gap === null ? '—' : (gap > 0.004 ? '+' : gap < -0.004 ? '−' : '') + money(Math.abs(gap));
        cell.className = gap > 0.004 ? 'position-above' : gap < -0.004 ? 'position-below' : '';
      });
    }
    function remember() {
      try { localStorage.setItem(key, JSON.stringify({ price: price.value, cost: cost.value, sales: sales.value })); } catch (error) { /* this visit only */ }
      paint();
    }
    [price, cost, sales].forEach(function (input) { input.addEventListener('input', remember); });
    box.querySelectorAll('[data-preset]').forEach(function (b) { b.addEventListener('click', function () { sales.value = b.dataset.preset; remember(); }); });
    paint();
  }

  function show(data) {
    if (data.status === 'complete') { live.hidden = true; say(''); out.innerHTML = data.html; wire(); return; }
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
  wire();
  if (form.hasAttribute('data-autostart')) {
    history.replaceState(null, '', location.pathname);  // a reload must not search again
    form.requestSubmit();
  }
})();
