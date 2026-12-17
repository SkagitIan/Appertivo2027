// Onboarding: styled restaurant search, confirmation, background foundation-data load, tool picker.
(function () {
  var root = document.querySelector('.onboarding');
  if (!root) return;
  var toast = (window.Appertivo && window.Appertivo.toast) || function () { return {update: function () {}, dismiss: function () {}}; };
  var csrf = (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value || '';
  var el = function (id) { return document.getElementById(id); };

  function postJson(url, body) {
    return fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf}, body: JSON.stringify(body || {})})
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (data) { return {ok: r.ok, data: data}; }); });
  }

  // ---- Foundation data (runs while the owner picks tools) ----
  function loadFoundation() {
    var progress = toast('Importing your restaurant details…', {type: 'info', duration: 0});
    postJson(root.dataset.foundationUrl).then(function (res) {
      if (res.ok && res.data.ok) progress.update('Foundation data saved.', 'success');
      else progress.update(res.data.error || "We couldn't import your restaurant details yet. You can retry from My restaurant.", 'error');
    }).catch(function () {
      progress.update("We couldn't import your restaurant details yet. You can retry from My restaurant.", 'error');
    });
  }

  // ---- Tool picker ----
  var modal = el('tools-modal');
  function openPicker(name) {
    if (name) el('picker-restaurant').textContent = name;
    el('onb-find').hidden = true;
    modal.hidden = false;
    var first = modal.querySelector('input:not([disabled]), a, button');
    if (first) first.focus();
  }
  function recalc() {
    var paid = modal.querySelectorAll('input[name=tools]');
    var checked = Array.prototype.filter.call(paid, function (i) { return i.checked; });
    var bundle = el('bundle');
    if (!bundle) return;
    bundle.checked = checked.length === paid.length;
    var total = checked.length === paid.length ? Number(bundle.dataset.price) :
      checked.reduce(function (sum, i) { return sum + Number(i.dataset.price); }, 0);
    el('picker-total').textContent = '$' + total;
  }
  modal.addEventListener('change', function (event) {
    if (event.target.id === 'bundle') {
      modal.querySelectorAll('input[name=tools]').forEach(function (i) { i.checked = event.target.checked; });
    }
    recalc();
  });
  recalc();

  // ---- Search ----
  var input = el('onb-query'), list = el('onb-results'), attrib = el('onb-attrib');
  var confirmBox = el('onb-confirm'), chosen = null, timer = null, controller = null, active = -1;

  function clearResults() { input.removeAttribute('aria-activedescendant'); list.innerHTML = ''; list.hidden = true; input.setAttribute('aria-expanded', 'false'); active = -1; }
  function renderResults(data) {
    clearResults();
    attrib.hidden = false;
    if (!data.results.length) {
      attrib.textContent = 'No results. Try the restaurant name and city.';
      return;
    }
    data.results.forEach(function (r, i) {
      var li = document.createElement('li');
      li.setAttribute('role', 'option');
      li.id = 'onb-option-' + i;
      li.innerHTML = '<span class="material-symbols-rounded" aria-hidden="true">storefront</span><span><strong></strong><small></small></span>';
      li.querySelector('strong').textContent = r.name;
      li.querySelector('small').textContent = r.address;
      li.addEventListener('mousedown', function (e) { e.preventDefault(); choose(r); });
      list.appendChild(li);
    });
    attrib.textContent = 'Search powered by ' + data.attribution;
    attrib.hidden = false;
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }
  function search() {
    var q = input.value.trim();
    if (q.length < 3) { clearResults(); return; }
    if (controller) controller.abort();
    controller = new AbortController();
    fetch(root.dataset.autocompleteUrl + '?q=' + encodeURIComponent(q), {signal: controller.signal, headers: {'Accept': 'application/json'}})
      .then(function (r) { return r.json().then(function (d) { return {ok: r.ok, data: d}; }); })
      .then(function (res) {
        if (!res.ok) { clearResults(); toast(res.data.error || 'Search is unavailable right now.', {type: 'error'}); return; }
        renderResults(res.data);
      })
      .catch(function (e) { if (e.name !== 'AbortError') { clearResults(); toast('Search is unavailable right now.', {type: 'error'}); } });
  }
  input.addEventListener('input', function () { clearTimeout(timer);
    if (controller) controller.abort();
    clearResults();
    attrib.hidden = true;
    timer = setTimeout(search, 300); });
  input.addEventListener('keydown', function (e) {
    var items = list.querySelectorAll('li');
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (!items.length) return;
      e.preventDefault();
      active = (active + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      items.forEach(function (li, i) {
        li.classList.toggle('is-active', i === active);
        li.setAttribute('aria-selected', String(i === active));
      });
      input.setAttribute('aria-activedescendant', items[active].id);
      items[active].scrollIntoView({block: 'nearest'});
    } else if (e.key === 'Enter' && active >= 0) {
      e.preventDefault();
      items[active].dispatchEvent(new MouseEvent('mousedown'));
    } else if (e.key === 'Escape') { clearResults(); }
  });
  input.addEventListener('blur', function () { setTimeout(clearResults, 120); });

  function choose(result) {
    chosen = result;
    clearResults(); attrib.hidden = true;
    el('onb-confirm-name').textContent = result.name;
    el('onb-confirm-address').textContent = result.address;
    confirmBox.hidden = false;
    el('onb-search-wrap').hidden = true;
  }
  el('onb-change').addEventListener('click', function () {
    confirmBox.hidden = true; el('onb-search-wrap').hidden = false; chosen = null; input.focus();
  });
  el('onb-yes').addEventListener('click', function () {
    if (!chosen) return;
    var button = this; button.disabled = true;
    postJson(root.dataset.confirmUrl, {place_id: chosen.place_id}).then(function (res) {
      if (res.ok && res.data.ok) {
        if (root.dataset.direct) {
          button.textContent = 'Loading your menu…';
          el('onb-change').disabled = true;
          return postJson(root.dataset.foundationUrl, {direct_scan: true}).then(function (result) {
            if (result.ok && result.data.can_scan) el('pg-start').submit();
            else window.location.assign(root.dataset.direct);
          }).catch(function () { window.location.assign(root.dataset.direct); });
        }
        toast('Restaurant confirmed.', {type: 'success'});
        openPicker(res.data.restaurant);
        loadFoundation();
      } else {
        button.disabled = false;
        toast(res.data.error || 'Something went wrong. Please try again.', {type: 'error'});
      }
    }).catch(function () { button.disabled = false; toast('Something went wrong. Please try again.', {type: 'error'}); });
  });

  // ---- Manual entry ----
  el('onb-manual-toggle')?.addEventListener('click', function () {
    var form = el('onb-manual'); form.hidden = !form.hidden;
    if (!form.hidden) form.querySelector('input[type=text]').focus();
  });

  // A prospect preview seeds the exact place the owner was sent, so the first
  // onboarding action is confirmation rather than another search.
  if (root.dataset.prefillPlaceId) {
    chosen = {place_id: root.dataset.prefillPlaceId};
    confirmBox.hidden = false;
    el('onb-search-wrap').hidden = true;
  }

  if (root.dataset.step === 'tools') {
    openPicker();
    if (root.dataset.autoload === '1') loadFoundation();
  }
})();
