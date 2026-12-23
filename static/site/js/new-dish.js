// PriceGap: "Price a new dish". Starts a search, polls until it is done, then works out the upside and the differences.
(function () {
  var root = document.getElementById('nd'), form = document.getElementById('nd-form');
  if (!root || !form) return;
  var past = document.getElementById('nd-history'), out = document.getElementById('nd-result'), live = document.getElementById('nd-live'), msg = document.getElementById('nd-msg');
  var current = out.dataset.id || null, timer = null;
  var money = function (n) { return '$' + n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }); };
  var csrf = function () { return form.querySelector('[name=csrfmiddlewaretoken]').value; };
  function say(text) { msg.hidden = !text; msg.textContent = text || ''; }
  function number(el) { var n = parseFloat(el && el.value); return isFinite(n) && n >= 0 ? n : null; }

  function mark(cls, at, title) {
    var el = document.createElement('i');
    el.className = cls; el.style.setProperty('--at', at); if (title) el.title = title;
    return el;
  }
  // Where a price lands: against the nearby restaurants, then among the owner's own main dishes.
  function verdict(p, rivals) {
    var used = rivals.filter(function (r) { return !r.out; });
    if (!used.length) return 'No nearby price to compare with, so this one is yours to set.';
    var under = used.filter(function (r) { return r.price < p - 0.004; }).length, over = used.filter(function (r) { return r.price > p + 0.004; }).length;
    var same = used.length - under - over, parts = [];
    if (under) parts.push(under + (under === 1 ? ' charges less' : ' charge less'));
    if (over) parts.push(over + (over === 1 ? ' charges more' : ' charge more'));
    if (same) parts.push(same + (same === 1 ? ' charges the same' : ' charge the same'));
    return 'At ' + money(p) + ', of ' + used.length + ' nearby: ' + parts.join(', ') + '.';
  }
  function among(p, mains) {
    if (!mains.length) return '';
    var below = mains.filter(function (m) { return m.price <= p; }), above = mains.filter(function (m) { return m.price > p; });
    var lower = below[below.length - 1], higher = above[0], name = function (m) { return m.name + ' (' + money(m.price) + ')'; };
    if (!lower) return 'It would be your lowest-priced main, under ' + name(higher) + '.';
    if (!higher) return 'It would be your top-priced main, level with or above ' + name(lower) + '.';
    return 'On your menu it sits between ' + name(lower) + ' and ' + name(higher) + '.';
  }

  function wire() {
    var box = out.querySelector('.ds-nd'), data = box && box.querySelector('#nd-line');
    if (!data) return;
    var line = JSON.parse(data.textContent), price = box.querySelector('[data-price]'), slide = box.querySelector('[data-slide]');
    var cost = box.querySelector('[data-cost]'), sales = box.querySelector('[data-sales]');
    var key = 'pg-new-dish:' + box.dataset.query.toLowerCase(), saved = {}, low = 0, high = 1;
    try { saved = JSON.parse(localStorage.getItem(key)) || {}; } catch (error) { saved = {}; }
    if (saved.price != null) price.value = saved.price;
    if (saved.cost != null) cost.value = saved.cost;
    if (saved.sales != null) sales.value = saved.sales;
    var at = function (n) { return (n - low) / (high - low); };
    function draw() {
      var all = line.rivals.map(function (r) { return r.price; }).concat(line.start, number(price) === null ? line.start : number(price));
      low = Math.floor(Math.min.apply(null, all) * 0.7); high = Math.ceil(Math.max.apply(null, all) * 1.3) || low + 1;
      slide.min = low; slide.max = high;
      var marks = box.querySelector('[data-marks]');
      marks.textContent = '';
      line.mains.forEach(function (m) { if (m.price >= low && m.price <= high) marks.appendChild(mark('is-main', at(m.price), m.name + ' ' + money(m.price))); });
      var stack = {};
      line.rivals.forEach(function (r) {
        var spot = Math.round(at(r.price) * 40), dot = mark('is-rival' + (r.out ? ' is-out' : ''), at(r.price), r.name + ' ' + money(r.price));
        dot.style.setProperty('--stack', stack[spot] || 0); stack[spot] = (stack[spot] || 0) + 1;
        marks.appendChild(dot);
      });
      box.querySelector('[data-low]').textContent = money(low);
      box.querySelector('[data-high]').textContent = money(high);
    }
    function paint() {
      var p = number(price), c = number(cost), s = number(sales);
      if (p !== null) slide.value = p;
      slide.setAttribute('aria-valuetext', money(p || 0));
      box.querySelector('[data-verdict]').textContent = p === null ? '' : verdict(p, line.rivals);
      box.querySelector('[data-menu]').textContent = p === null ? '' : among(p, line.mains);
      var total = p === null || s === null ? null : (p - (c || 0)) * s * 30;
      box.querySelector('[data-upside]').textContent = total === null ? '—' : (total < 0 ? '−' : '') + money(Math.abs(total));
      box.querySelector('[data-basis]').textContent = c === null ? 'Sales in 30 days' : 'After food cost, 30 days';
      box.querySelector('[data-margin]').textContent = p === null || c === null ? 'Add food cost' : (p < c ? '−' : '') + money(Math.abs(p - c));
      box.querySelector('[data-share]').textContent = p && c !== null ? Math.round(c / p * 100) + '%' : '—';
      box.querySelectorAll('[data-preset]').forEach(function (b) { b.setAttribute('aria-pressed', String(Number(b.dataset.preset) === s)); });
    }
    function remember() {
      try { localStorage.setItem(key, JSON.stringify({ price: price.value, cost: cost.value, sales: sales.value })); } catch (error) { /* this visit only */ }
      paint();
    }
    slide.addEventListener('input', function () { price.value = Number(slide.value).toFixed(2); remember(); });
    price.addEventListener('change', function () { draw(); paint(); });
    [price, cost, sales].forEach(function (input) { input.addEventListener('input', remember); });
    box.querySelectorAll('[data-preset]').forEach(function (b) { b.addEventListener('click', function () { sales.value = b.dataset.preset; remember(); }); });
    draw(); paint();
  }

  function show(data) {
    if (data.status === 'complete') { live.hidden = true; say(''); out.innerHTML = data.html; past.innerHTML = data.history; wire(); return; }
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
