// PriceGap: the "price a new menu item" dialog.
// The dish search types example dishes into the box, shows a live search indicator while the job runs, and reveals the results one by one.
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
  var result = document.getElementById('pd-result');
  var live = document.getElementById('pd-live'), liveText = document.getElementById('pd-live-text'), liveStep = document.getElementById('pd-live-step');
  var input = form.querySelector('[name=query]');
  var quick = document.getElementById('pc-quick');
  if (quick) {
    quick.addEventListener('submit', function (e) {
      e.preventDefault();
      var text = quick.querySelector('input').value.trim();
      if (!text) { quick.querySelector('input').focus(); return; }
      input.value = text;
      quick.querySelector('input').value = '';
      if (dialog.showModal && !dialog.open) dialog.showModal();
      if (form.requestSubmit) form.requestSubmit(); else form.dispatchEvent(new Event('submit', { cancelable: true }));
    });
  }
  // "Find more places" on the watch list arrives here with the dish filled in; the owner still presses Find.
  var wanted = new URLSearchParams(location.search).get('find');
  if (wanted && dialog.showModal) { input.value = wanted.replace(/\*/g, '').slice(0, 120); dialog.showModal(); }
  var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var current = null, timer = null, startedAt = 0, stepTimers = [], typer = null;
  var csrf = function () { return form.querySelector('[name=csrfmiddlewaretoken]').value; };

  // 1. Example dishes typed into the empty box, so it's clear what to type.
  var examples = ['fish sandwich', 'prime rib dip', 'lobster mac and cheese', 'chicken pot pie', 'veggie burger', 'shrimp tacos'];
  function typeExamples() {
    stopTyping();
    if (still || input.value) return;
    var word = 0, pos = 0, erasing = false;
    (function tick() {
      if (input.value || document.activeElement === input) { input.placeholder = 'e.g. ' + examples[0]; return; }
      var text = examples[word];
      pos += erasing ? -1 : 1;
      input.placeholder = 'e.g. ' + text.slice(0, pos);
      var wait = erasing ? 28 : 70;
      if (!erasing && pos === text.length) { erasing = true; wait = 1400; }
      else if (erasing && pos === 0) { erasing = false; word = (word + 1) % examples.length; wait = 350; }
      typer = setTimeout(tick, wait);
    })();
  }
  function stopTyping() { clearTimeout(typer); typer = null; }
  input.addEventListener('focus', stopTyping);
  input.addEventListener('blur', typeExamples);

  // 2. The live search indicator.
  var steps = ['Looking through menus within 20 miles…', 'Finding the same kind of dish…', 'Reading their prices…'];
  function showLive(text) {
    live.hidden = false; liveText.textContent = text;
    stepTimers.forEach(clearTimeout); stepTimers = [];
    liveStep.textContent = steps[0];
    steps.slice(1).forEach(function (line, i) { stepTimers.push(setTimeout(function () { liveStep.textContent = line; }, (i + 1) * 6000)); });
  }
  function hideLive() { live.hidden = true; stepTimers.forEach(clearTimeout); stepTimers = []; }

  function say(text) { msg.hidden = !text; msg.textContent = text || ''; }

  // 3. Results appear one by one and the prices count up.
  function money(n) { return '$' + (Math.round(n * 100) % 100 === 0 ? String(Math.round(n)) : n.toFixed(2)); }
  function countUp(el, delay) {
    var m = /^\$(\d+(?:\.\d+)?)$/.exec(el.textContent.trim());
    if (!m) return;
    var target = parseFloat(m[1]), begin = null, original = el.textContent;
    el.textContent = '$0';
    setTimeout(function () {
      requestAnimationFrame(function step(ts) {
        if (begin === null) begin = ts;
        var t = Math.min(1, (ts - begin) / 650);
        el.textContent = t < 1 ? money(target * (1 - Math.pow(1 - t, 3))) : original;
        if (t < 1) requestAnimationFrame(step);
      });
    }, delay);
  }
  function reveal(box) {
    if (still) return;
    var items = box.querySelectorAll('.pd-sum > div, .pd-pos, .pd-list li, .ft-hint');
    items.forEach(function (el, i) {
      el.classList.add('pd-pop'); el.style.animationDelay = (i * 110) + 'ms';
      el.querySelectorAll('.pd-price, .pd-sum b').forEach(function (n) { countUp(n, i * 110); });
    });
  }

  function show(data) {
    if (data.status === 'complete') {
      var wait = Math.max(0, 900 - (Date.now() - startedAt));
      setTimeout(function () { hideLive(); say(''); out.hidden = false; result.innerHTML = data.html; reveal(result); }, wait);
      return;
    }
    if (data.status === 'failed') { hideLive(); say(data.error); out.hidden = true; return; }
    out.hidden = true;
    clearTimeout(timer); timer = setTimeout(poll, 3000);
  }
  function url() { return dialog.dataset.startUrl + current + '/'; }
  function poll() {
    fetch(url(), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (d) {
      if (d.status === 'complete' && out.hidden === false) { result.innerHTML = d.html; return; }  // a price typed after the results: update in place
      show(d);
    }).catch(function () { hideLive(); say('Could not check the search. Reload and try again.'); });
  }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    stopTyping(); say(''); out.hidden = true; startedAt = Date.now(); showLive(text);
    fetch(dialog.dataset.startUrl, { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf() }, body: new FormData(form) })
      .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
      .then(function (x) { if (!x.ok) { hideLive(); say(x.d.error || 'Something went wrong.'); return; } current = x.d.id; show(x.d); })
      .catch(function () { hideLive(); say('Something went wrong. Try again.'); });
  });
  result.addEventListener('click', function (e) {
    var b = e.target.closest('.pd-remove');
    if (!b || !current) return;
    var li = b.closest('li'); if (li) li.classList.add('pd-gone');
    var body = new FormData(); body.append('row', b.dataset.row);
    fetch(url() + 'remove/', { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf() }, body: body }).then(function (r) { return r.json(); }).then(function (d) { result.innerHTML = d.html || result.innerHTML; });
  });
  new MutationObserver(function () { if (dialog.open) typeExamples(); else { stopTyping(); clearTimeout(timer); } }).observe(dialog, { attributes: true, attributeFilter: ['open'] });
  dialog.addEventListener('close', function () { clearTimeout(timer); stopTyping(); });
})();
