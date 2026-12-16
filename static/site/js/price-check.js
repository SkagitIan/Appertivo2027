// Am I priced right?: reload when a background step finishes, and search Google Places to add a restaurant.
(function () {
  var root = document.querySelector('.pc');
  if (!root) return;

  const snapshot = document.getElementById('pg-snapshot');
  function paintScan(data) {
    if (!snapshot || !data?.center) return;
    const places = data.places;
    document.getElementById('pg-places').textContent = places.length;
    document.getElementById('pg-menus').textContent = data.menus;
    document.getElementById('pg-prices').textContent = data.prices.toLocaleString();
    document.getElementById('pg-place').textContent = places.length
      ? places.slice(-3).map(p => p.name).join(' • ') : 'Looking for restaurants nearby…';
    document.getElementById('pg-dishes').textContent = data.dishes.length
      ? 'On your menu · ' + data.dishes.join(' · ') : '';
    const origin = data.center;
    if (origin.lat == null || origin.lng == null) return;
    const points = places.filter(p => p.lat != null && p.lng != null).map(p => ({
      ...p, x: (p.lng - origin.lng) * Math.cos(origin.lat * Math.PI / 180), y: origin.lat - p.lat
    }));
    const radius = Math.max(.005, ...points.map(p => Math.hypot(p.x, p.y)));
    const pins = document.getElementById('pg-pins');
    const key = JSON.stringify(points);
    if (pins.dataset.key === key) return;
    pins.dataset.key = key;
    pins.replaceChildren(...points.map(p => {
      const dot = document.createElement('button');
      dot.type = 'button';
      dot.setAttribute('aria-label', p.name);
      dot.classList.toggle('ready', p.ready);
      dot.style.left = (50 + 44 * p.x / radius) + '%';
      dot.style.top = (50 + 44 * p.y / radius) + '%';
      dot.onclick = () => document.getElementById('pg-place').textContent =
        p.name + (p.ready ? ' · Menu read' : ' · Located');
      return dot;
    }));
  }
  if (snapshot) paintScan(JSON.parse(snapshot.textContent));

  const filters = [...root.querySelectorAll('[data-filter]')];
  const rows = [...root.querySelectorAll('[data-group]')];
  const clear = document.getElementById('pg-clear');
  function filter(active) {
    filters.forEach(button => button.setAttribute('aria-pressed', String(button === active)));
    rows.forEach(row => row.hidden = Boolean(active && row.dataset.group !== active.dataset.filter));
    clear.hidden = !active;
    document.getElementById('pg-title').textContent =
      (active ? active.querySelector('span').textContent : 'All dishes') + ' · ' + rows.filter(row => !row.hidden).length;
  }
  filters.forEach(button => button.onclick = () => filter(button.getAttribute('aria-pressed') === 'true' ? null : button));
  if (clear) clear.onclick = () => filter(null);

  function explore() {
    if (location.hash !== '#explore') return;
    const dialog = document.getElementById('pc-add-choice');
    if (!dialog) {
      root.querySelector('a.button')?.focus();
    } else if (!dialog.open) dialog.showModal();
    history.replaceState(null, '', location.pathname + location.search);
  }
  window.addEventListener('hashchange', explore);
  explore();

  const dollars = cents => ' === '1') {
    setInterval(function () {
      fetch(root.dataset.statusUrl, {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) { if (!data) return;
          if (!data.working || data.signature !== root.dataset.signature) window.location.reload();
          else paintScan(data.progress); })
        .catch(function () {});
    }, 5000);
  }

  // Tap a dish to open its bottom sheet; close with the x, the backdrop or Escape.
  document.querySelectorAll('.pc-item[data-sheet]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var sheet = document.getElementById(btn.dataset.sheet);
      if (sheet && sheet.showModal) sheet.showModal();
    });
  });
  document.querySelectorAll('.pc-sheet').forEach(function (sheet) {
    sheet.addEventListener('click', function (e) {
      var r = sheet.getBoundingClientRect();
      var outside = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      if (outside || e.target.closest('.pc-sheet-close')) sheet.close();
    });
  });

  // After adding a restaurant or a menu the page reloads with #add: reopen the dialog so the progress shows.
  var addDialog = document.getElementById('pc-add-modal');
  if (addDialog && window.location.hash === '#add' && addDialog.showModal) addDialog.showModal();

  var input = document.getElementById('pc-query');
  if (!input) return;
  var list = document.getElementById('pc-results');
  var url = input.closest('.pc-add').dataset.autocompleteUrl;
  var timer = null;
  input.addEventListener('input', function () {
    clearTimeout(timer);
    var q = input.value.trim();
    if (q.length < 3) { list.hidden = true; return; }
    timer = setTimeout(function () {
      fetch(url + '?q=' + encodeURIComponent(q), {credentials: 'same-origin'})
        .then(function (r) { return r.json(); })
        .then(function (data) {
          list.innerHTML = '';
          (data.results || []).forEach(function (r) {
            var li = document.createElement('li');
            var text = document.createElement('div');
            var name = document.createElement('strong'); name.textContent = r.name;
            var addr = document.createElement('small'); addr.textContent = ' ' + r.address;
            text.appendChild(name); text.appendChild(addr); li.appendChild(text);
            li.addEventListener('click', function () {
              document.getElementById('pc-place').value = r.place_id;
              document.getElementById('pc-add-form').submit();
            });
            list.appendChild(li);
          });
          if (data.error) { var li = document.createElement('li'); li.textContent = data.error; list.appendChild(li); }
          list.hidden = !list.children.length;
        })
        .catch(function () { list.hidden = true; });
    }, 300);
  });
})();
 + (cents / 100).toFixed(2);
  root.querySelectorAll('.pg-lab').forEach(lab => {
    const slider = lab.querySelector('[type=range]');
    const original = Math.round(Number(lab.dataset.original) * 100);
    const peers = [...lab.querySelectorAll('[data-price]')].map(row => ({
      row, check: row.querySelector('input'), cents: Math.round(Number(row.dataset.price) * 100)
    })).sort((a, b) => b.cents - a.cents);
    const you = lab.querySelector('.pg-you');
    slider.min = Math.max(1, Math.floor(Math.min(original, ...peers.map(p => p.cents)) * .75));
    slider.max = Math.ceil(Math.max(original, ...peers.map(p => p.cents)) * 1.25);
    function update() {
      const price = Number(slider.value);
      const kept = peers.filter(p => p.check.checked);
      const n = kept.length;
      const mid = n ? Math.round((kept[Math.floor((n-1)/2)].cents + kept[Math.floor(n/2)].cents) / 2) : 0;
      const gap = price - mid;
      lab.querySelector('[data-median]').textContent = n ? dollars(mid) : '—';
      lab.querySelector('[data-gap]').textContent = n ? (gap < 0 ? '−' : gap > 0 ? '+' : '') + dollars(Math.abs(gap)) : '—';
      lab.querySelector('output').textContent = dollars(price);
      slider.setAttribute('aria-valuetext', dollars(price));
      const above = kept.filter(p => p.cents > price).length;
      lab.querySelector('[data-rank]').textContent = n ? above + ' of ' + n + ' nearby prices higher' +
        (n < 3 ? ' · Limited sample' : '') : 'Select a restaurant to compare';
      const scale = Math.max(price, ...kept.map(p => p.cents));
      peers.forEach((p, i) => {
        p.row.style.order = p.check.checked ? i * 2 : peers.length * 2 + i;
        p.row.style.setProperty('--width', 100 * p.cents / scale + '%');
        p.row.classList.toggle('off', !p.check.checked);
      });
      const next = peers.findIndex(p => p.cents <= price);
      you.style.order = (next < 0 ? peers.length : next) * 2 - 1;
      you.style.setProperty('--width', 100 * price / scale + '%');
      you.querySelector('b').textContent = dollars(price);
    }
    function reset() {
      slider.value = original;
      peers.forEach(p => p.check.checked = true);
      update();
    }
    lab.querySelector('[data-reset]').onclick = reset;
    lab.addEventListener('input', update);
    reset();
  });

  root.querySelectorAll('.pc-sheet-grip').forEach(grip => {
    const sheet = grip.closest('dialog');
    let start;
    grip.onpointerdown = e => {
      start = e.clientY;
      grip.setPointerCapture(e.pointerId);
    };
    grip.onpointermove = e => {
      if (start != null) sheet.style.translate = '0 ' + Math.max(0, e.clientY - start) + 'px';
    };
    grip.onlostpointercapture = e => { start = null; sheet.style.translate = ''; };
    grip.onpointerup = e => { if (start != null && e.clientY - start > 85) sheet.close(); };
  });

  if (root.dataset.working === '1') {
    setInterval(function () {
      fetch(root.dataset.statusUrl, {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) { if (data && data.signature !== root.dataset.signature) window.location.reload(); })
        .catch(function () {});
    }, 5000);
  }

  // Tap a dish to open its bottom sheet; close with the x, the backdrop or Escape.
  document.querySelectorAll('.pc-item[data-sheet]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var sheet = document.getElementById(btn.dataset.sheet);
      if (sheet && sheet.showModal) sheet.showModal();
    });
  });
  document.querySelectorAll('.pc-sheet').forEach(function (sheet) {
    sheet.addEventListener('click', function (e) {
      var r = sheet.getBoundingClientRect();
      var outside = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      if (outside || e.target.closest('.pc-sheet-close')) sheet.close();
    });
  });

  // After adding a restaurant or a menu the page reloads with #add: reopen the dialog so the progress shows.
  var addDialog = document.getElementById('pc-add-modal');
  if (addDialog && window.location.hash === '#add' && addDialog.showModal) addDialog.showModal();

  var input = document.getElementById('pc-query');
  if (!input) return;
  var list = document.getElementById('pc-results');
  var url = input.closest('.pc-add').dataset.autocompleteUrl;
  var timer = null;
  input.addEventListener('input', function () {
    clearTimeout(timer);
    var q = input.value.trim();
    if (q.length < 3) { list.hidden = true; return; }
    timer = setTimeout(function () {
      fetch(url + '?q=' + encodeURIComponent(q), {credentials: 'same-origin'})
        .then(function (r) { return r.json(); })
        .then(function (data) {
          list.innerHTML = '';
          (data.results || []).forEach(function (r) {
            var li = document.createElement('li');
            var text = document.createElement('div');
            var name = document.createElement('strong'); name.textContent = r.name;
            var addr = document.createElement('small'); addr.textContent = ' ' + r.address;
            text.appendChild(name); text.appendChild(addr); li.appendChild(text);
            li.addEventListener('click', function () {
              document.getElementById('pc-place').value = r.place_id;
              document.getElementById('pc-add-form').submit();
            });
            list.appendChild(li);
          });
          if (data.error) { var li = document.createElement('li'); li.textContent = data.error; list.appendChild(li); }
          list.hidden = !list.children.length;
        })
        .catch(function () { list.hidden = true; });
    }, 300);
  });
})();
