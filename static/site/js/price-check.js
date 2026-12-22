// PriceGap owner report: scan progress, report filters, takeaways, watch list and the add-restaurant sheet.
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
  const groups = [...root.querySelectorAll('.pc-menu-group')];
  const clear = document.getElementById('pg-clear');
  function filter(active) {
    filters.forEach(button => button.setAttribute('aria-pressed', String(button === active)));
    rows.forEach(row => row.hidden = Boolean(active && row.dataset.group !== active.dataset.filter));
    groups.forEach(group => group.hidden = Boolean(active && !group.querySelector('.pc-item:not([hidden])')));
    if (clear) clear.hidden = !active;
    const title = document.getElementById('pg-title');
    if (title) { const n = rows.filter(row => !row.hidden).length; title.innerHTML = (active ? active.querySelector('span').textContent : (title.dataset.base || 'All dishes')) + ' <small>' + n + (n === 1 ? ' dish' : ' dishes') + '</small>'; }
  }
  filters.forEach(button => button.onclick = () => filter(button.getAttribute('aria-pressed') === 'true' ? null : button));
  if (clear) clear.onclick = () => filter(null);

  // The compact picker uses the same sort state as the column headings.
  root.querySelectorAll('.ds-sort select').forEach(function (picker) {
    picker.addEventListener('change', function () {
      const head = root.querySelector('.pc-thead [data-sort="' + picker.value + '"]');
      if (head) head.click();
      picker.selectedIndex = 0;
    });
  });

  // Desktop table: click a column heading to sort; click again to reverse.
  document.querySelectorAll('.pc-thead [data-sort]').forEach(function (head) {
    head.addEventListener('click', function () {
      const report = head.closest('.ds-report');
      const lists = [...report.querySelectorAll('.pc-menu-group .pc-list')];
      const key = head.dataset.sort;
      const dir = head.dataset.dir === 'asc' ? -1 : 1;
      report.querySelectorAll('.pc-thead [data-sort]').forEach(function (other) { delete other.dataset.dir; });
      head.dataset.dir = dir === 1 ? 'asc' : 'desc';
      const picker = report.querySelector('.ds-sort select');
      if (picker) {
        for (const option of picker.options) {
          if (option.value) option.textContent = option.textContent.replace(/ [↑↓]$/, '');
          if (option.value === key) option.textContent += dir === 1 ? ' ↑' : ' ↓';
        }
      }
      const status = report.querySelector('[data-sort-status]');
      if (status) status.textContent = head.textContent.trim() + (dir === 1 ? ', ascending' : ', descending');
      const value = function (row) { return key === 'name' ? row.dataset.name : parseFloat(row.dataset[key]) || 0; };
      lists.forEach(function (list) {
        [...list.querySelectorAll('.pc-item')]
          .sort(function (a, b) { const x = value(a), y = value(b); return (x < y ? -1 : x > y ? 1 : 0) * dir; })
          .forEach(function (row) { list.appendChild(row); });
      });
    });
  });

  function openSheet(sheet) {
    if (sheet && sheet.showModal && !sheet.open) sheet.showModal();
  }
  // Money on the table = amount below the local price x sales per day. Kept in this browser only.
  document.querySelectorAll('.ds-report').forEach(function (report) {
    const key = report.dataset.salesKey;
    const count = value => /^\d{1,3}$/.test(String(value).trim()) ? Number(value) : null;
    let sales = 1;
    try { sales = count(localStorage.getItem(key)) ?? 1; } catch (error) { /* storage blocked */ }
    function paint() {
      report.querySelectorAll('[data-sales-label]').forEach(label => label.textContent = sales + '/day');
      report.querySelectorAll('[data-sales]').forEach(button => button.setAttribute('aria-pressed', String(Number(button.dataset.sales) === sales)));
      report.querySelectorAll('[data-sales-custom]').forEach(function (input) {
        if (document.activeElement !== input) input.value = [1, 5, 10].includes(sales) ? '' : sales;
      });
      report.querySelectorAll('[data-short]').forEach(function (cell) {
        const amount = Math.round(Number(cell.dataset.short) * 100) * sales / 100;
        cell.textContent = amount.toLocaleString('en-US', {style: 'currency', currency: 'USD'});
      });
    }
    function choose(value) {
      sales = value;
      try { localStorage.setItem(key, sales); } catch (error) { /* still works for this visit */ }
      paint();
    }
    report.querySelectorAll('[data-sales]').forEach(button => button.onclick = function () {
      button.closest('details').open = false;
      choose(Number(button.dataset.sales));
    });
    report.querySelectorAll('[data-sales-custom]').forEach(input => input.oninput = function () {
      if (count(input.value) !== null) choose(count(input.value));
    });
    report.querySelectorAll('.ds-sales').forEach(function (picker) {
      document.addEventListener('click', event => { if (!picker.contains(event.target)) picker.open = false; });
      picker.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') { picker.open = false; picker.querySelector('summary').focus(); }
      });
    });
    paint();
  });

  function openFromRow(row) { openSheet(document.getElementById(row.dataset.sheet)); }
  document.querySelectorAll('.pg-wow-card').forEach(function (card) {
    card.addEventListener('click', function () { openSheet(document.getElementById(card.dataset.sheet)); });
  });
  document.querySelectorAll('.pc-item[data-sheet]').forEach(function (row) {
    row.addEventListener('click', function (event) {
      if (event.target.closest('.pc-watch-toggle')) return;
      openFromRow(row);
    });
    row.addEventListener('keydown', function (event) {
      if ((event.key === 'Enter' || event.key === ' ') && !event.target.closest('.pc-watch-toggle')) {
        event.preventDefault();
        openFromRow(row);
      }
    });
  });
  document.querySelectorAll('.pc-sheet').forEach(function (sheet) {
    sheet.addEventListener('click', function (e) {
      var r = sheet.getBoundingClientRect();
      var outside = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      if (outside || e.target.closest('.pc-sheet-close')) sheet.close();
    });
  });

  // Star a dish without navigating away. The same dish appears in the row and its detail sheet.
  const watchUrl = root.dataset.watchUrl;
  const csrf = root.dataset.csrf;
  document.querySelectorAll('.pc-watch-toggle').forEach(function (button) {
    button.addEventListener('click', function (event) {
      event.stopPropagation();
      if (!watchUrl || button.dataset.busy === '1') return;
      button.dataset.busy = '1';
      fetch(watchUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {'X-CSRFToken': csrf || '', 'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'dish=' + encodeURIComponent(button.dataset.dish || '')
      }).then(function (response) { return response.json().then(data => ({ok: response.ok, data})); })
        .then(function (result) {
          if (!result.ok) throw new Error(result.data.error || 'Could not update watch list');
          const watched = Boolean(result.data.watched);
          document.querySelectorAll('.pc-watch-toggle').forEach(function (other) {
            if (other.dataset.dish !== button.dataset.dish) return;
            other.dataset.watched = watched ? '1' : '0';
            other.classList.toggle('is-watched', watched);
            other.setAttribute('aria-pressed', String(watched));
            other.setAttribute('aria-label', watched ? 'Remove ' + other.dataset.dish + ' from watch list' : 'Add ' + other.dataset.dish + ' to watch list');
            other.title = watched ? 'Remove from watch list' : 'Add to watch list';
          });
          if (root.dataset.watchlist === '1' && !watched) {
            document.querySelectorAll('.pc-item').forEach(function (row) {
              const star = row.querySelector('.pc-watch-toggle');
              if (star && star.dataset.dish === button.dataset.dish) row.remove();
            });
            const sheet = button.closest('dialog');
            if (sheet) sheet.close();
            const left = document.querySelectorAll('.pc-list .pc-item').length;
            const count = document.querySelector('#pg-title small');
            if (count) count.textContent = left + (left === 1 ? ' dish' : ' dishes');
            const target = root.querySelector(left ? '.pc-item .pc-watch-toggle' : '.ds-no-results');
            if (target) target.focus();
          }
        })
        .catch(function () {
          window.Appertivo.toast('Could not update the watch list. Please try again.', {type: 'error'});
        })
        .finally(function () { button.dataset.busy = '0'; });
    });
  });

  if (root.dataset.working === '1') {
    setInterval(function () {
      fetch(root.dataset.statusUrl, {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (!data) return;
          if (!data.working || data.signature !== root.dataset.signature) window.location.reload();
          else paintScan(data.progress);
        })
        .catch(function () {});
    }, 5000);
  }

})();
