// PriceGap owner report: scan progress, decision filters, responsive detail drawer and watch list.
(function () {
  var root = document.querySelector('.pc');
  if (!root) return;

  const snapshot = document.getElementById('pg-snapshot');
  function paintScan(data) {
    if (!snapshot || !data?.center) return;
    const places = data.places || [];
    const placesEl = document.getElementById('pg-places');
    const menusEl = document.getElementById('pg-menus');
    const pricesEl = document.getElementById('pg-prices');
    if (placesEl) placesEl.textContent = places.length;
    if (menusEl) menusEl.textContent = data.menus;
    if (pricesEl) pricesEl.textContent = (data.prices || 0).toLocaleString();
    const placeEl = document.getElementById('pg-place');
    const dishesEl = document.getElementById('pg-dishes');
    if (placeEl) placeEl.textContent = places.length ? places.slice(-3).map(p => p.name).join(' • ') : 'Looking for restaurants nearby…';
    if (dishesEl) dishesEl.textContent = data.dishes?.length ? 'On your menu · ' + data.dishes.join(' · ') : '';
    const origin = data.center;
    if (origin.lat == null || origin.lng == null) return;
    const points = places.filter(p => p.lat != null && p.lng != null).map(p => ({
      ...p, x: (p.lng - origin.lng) * Math.cos(origin.lat * Math.PI / 180), y: origin.lat - p.lat
    }));
    const radius = Math.max(.005, ...points.map(p => Math.hypot(p.x, p.y)));
    const pins = document.getElementById('pg-pins');
    if (!pins) return;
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
      dot.onclick = () => { if (placeEl) placeEl.textContent = p.name + (p.ready ? ' · Menu read' : ' · Located'); };
      return dot;
    }));
  }
  if (snapshot) paintScan(JSON.parse(snapshot.textContent));

  const filters = [...root.querySelectorAll('[data-filter]')];
  const views = [...root.querySelectorAll('[data-view]')];
  function selectView(active) {
    filters.forEach(button => {
      const selected = button.dataset.filter === active;
      button.setAttribute('aria-selected', String(selected));
      button.classList.toggle('is-selected', selected);
    });
    views.forEach(view => {
      const visible = active === 'review'
        ? (view.dataset.view === 'review' || view.dataset.view === 'all')
        : view.dataset.view === active;
      view.hidden = !visible;
    });
  }
  filters.forEach(button => button.addEventListener('click', () => selectView(button.dataset.filter)));

  let opener = null;
  const drawer = document.getElementById('pg-detail-drawer');
  const drawerContent = document.getElementById('pg-detail-content');

  function updateDishParam(key) {
    if (!key) return;
    const url = new URL(window.location.href);
    url.searchParams.set('dish', key);
    window.history.replaceState({}, '', url);
  }
  function clearDishParam() {
    const url = new URL(window.location.href);
    if (!url.searchParams.has('dish')) return;
    url.searchParams.delete('dish');
    window.history.replaceState({}, '', url);
  }

  function openStaticSheet(sheet, button) {
    if (!sheet || !sheet.showModal) return;
    opener = button || null;
    sheet.showModal();
  }

  function bindDetailActions(container) {
    if (!container) return;
    const inspect = container.querySelector('[data-inspect-evidence]');
    if (inspect) inspect.addEventListener('click', () => {
      const evidence = container.querySelector('.pc-evidence');
      if (evidence) { evidence.scrollIntoView({behavior: 'smooth', block: 'start'}); evidence.focus(); }
    });
    container.querySelectorAll('.pc-watch-action').forEach(button => button.addEventListener('click', () => toggleWatch(button)));
  }

  function bindDrawerContent() {
    if (!drawerContent) return;
    const heading = drawerContent.querySelector('h2[id]');
    if (heading && drawer) drawer.setAttribute('aria-labelledby', heading.id);
    const close = drawerContent.querySelector('[data-detail-close]');
    if (close) {
      close.addEventListener('click', () => drawer.close());
      close.focus();
    }
    bindDetailActions(drawerContent);
  }

  function openRemoteDetail(button) {
    if (!drawer || !drawerContent || !button.dataset.detailUrl || button.dataset.busy === '1') return;
    opener = button;
    button.dataset.busy = '1';
    drawerContent.innerHTML = '<div class="pc-detail-loading" role="status">Loading comparison evidence…</div>';
    drawer.showModal();
    updateDishParam(button.dataset.dishKey);
    fetch(button.dataset.detailUrl, {credentials: 'same-origin', headers: {'Accept': 'text/html'}})
      .then(response => { if (!response.ok) throw new Error('detail'); return response.text(); })
      .then(html => { drawerContent.innerHTML = html; bindDrawerContent(); })
      .catch(() => { drawerContent.innerHTML = '<div class="ds-no-results" role="alert"><h3>Comparison unavailable</h3><p>Close this panel and try the dish again.</p></div>'; })
      .finally(() => { button.dataset.busy = '0'; });
  }

  function closeDrawer(dialog) {
    clearDishParam();
    if (opener) { opener.focus(); opener = null; }
    if (dialog === drawer && drawerContent) drawerContent.replaceChildren();
  }

  function openRow(row) {
    const button = row.querySelector('.ds-dish');
    if (!button) return;
    if (button.dataset.detailUrl) openRemoteDetail(button);
    else openStaticSheet(document.getElementById(button.dataset.sheet), button);
  }

  document.querySelectorAll('.pc-item[data-status]').forEach(function (row) {
    row.addEventListener('click', function (event) {
      if (event.target.closest('.pc-watch-toggle, .pc-watch-action')) return;
      openRow(row);
    });
    row.addEventListener('keydown', function (event) {
      if ((event.key === 'Enter' || event.key === ' ') && !event.target.closest('.pc-watch-toggle, .pc-watch-action')) {
        event.preventDefault();
        openRow(row);
      }
    });
  });

  document.querySelectorAll('.pc-sheet:not(#pg-detail-drawer)').forEach(function (sheet) {
    bindDetailActions(sheet);
    sheet.addEventListener('click', function (event) {
      const bounds = sheet.getBoundingClientRect();
      const outside = event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom;
      if (outside || event.target.closest('.pc-sheet-close')) sheet.close();
    });
    sheet.addEventListener('close', function () { closeDrawer(sheet); });
  });
  if (drawer) {
    drawer.addEventListener('click', function (event) {
      const bounds = drawer.getBoundingClientRect();
      const outside = event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom;
      if (outside) drawer.close();
    });
    drawer.addEventListener('close', function () { closeDrawer(drawer); });
  }

  const watchUrl = root.dataset.watchUrl;
  const csrf = root.dataset.csrf;
  function syncWatch(dish, watched) {
    document.querySelectorAll('.pc-watch-toggle, .pc-watch-action').forEach(function (other) {
      if (other.dataset.dish !== dish) return;
      other.dataset.watched = watched ? '1' : '0';
      other.classList.toggle('is-watched', watched);
      other.setAttribute('aria-pressed', String(watched));
      if (other.classList.contains('pc-watch-action')) {
        const label = other.querySelector('span:last-child');
        if (label) label.textContent = watched ? 'Watching this price' : 'Watch this price';
      }
      else {
        other.setAttribute('aria-label', watched ? 'Remove ' + dish + ' from watch list' : 'Add ' + dish + ' to watch list');
        other.title = watched ? 'Remove from watch list' : 'Add to watch list';
      }
    });
  }
  function toggleWatch(button) {
    if (!watchUrl || !button || button.dataset.busy === '1') return;
    button.dataset.busy = '1';
    fetch(watchUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'X-CSRFToken': csrf || '', 'Content-Type': 'application/x-www-form-urlencoded'},
      body: 'dish=' + encodeURIComponent(button.dataset.dish || '')
    }).then(response => response.json().then(data => ({ok: response.ok, data})))
      .then(result => {
        if (!result.ok) throw new Error(result.data.error || 'Could not update watch list');
        syncWatch(button.dataset.dish, Boolean(result.data.watched));
        if (root.dataset.watchlist === '1' && !result.data.watched) {
          const row = button.closest('.pc-item');
          if (row) row.remove();
          const target = root.querySelector('.pc-item .pc-watch-toggle') || root.querySelector('.ds-no-results');
          if (target) target.focus();
        }
      })
      .catch(() => window.Appertivo.toast('Could not update the watch list. Please try again.', {type: 'error'}))
      .finally(() => { button.dataset.busy = '0'; });
  }
  document.querySelectorAll('.pc-watch-toggle').forEach(button => button.addEventListener('click', event => { event.stopPropagation(); toggleWatch(button); }));

  const initialDish = new URL(window.location.href).searchParams.get('dish');
  if (initialDish) {
    const button = root.querySelector('[data-dish-key="' + CSS.escape(initialDish) + '"]');
    if (button) openRemoteDetail(button);
  }
  window.addEventListener('popstate', function () {
    const key = new URL(window.location.href).searchParams.get('dish');
    const button = key && root.querySelector('[data-dish-key="' + CSS.escape(key) + '"]');
    if (button) openRemoteDetail(button);
    else if (drawer?.open) drawer.close();
  });

  if (root.dataset.working === '1') {
    setInterval(function () {
      fetch(root.dataset.statusUrl, {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
        .then(response => response.ok ? response.json() : null)
        .then(data => {
          if (!data) return;
          if (!data.working || data.signature !== root.dataset.signature) window.location.reload();
          else paintScan(data.progress);
        }).catch(() => {});
    }, 5000);
  }
})();
