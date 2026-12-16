// Am I priced right?: reload when a background step finishes, and search Google Places to add a restaurant.
(function () {
  var root = document.querySelector('.pc');
  if (!root) return;

  // Short "checking your prices" pass on load. It is a visual pass over the stored list; the date line still shows when the prices are from.
  var scan = root.querySelector('.pc-scan');
  if (scan) {
    var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var steps = scan.querySelectorAll('.pc-scan-steps li');
    var finish = function () { root.classList.remove('pc-scanning'); root.classList.add('pc-reveal'); };
    if (still) { finish(); } else {
      steps.forEach(function (li, i) { setTimeout(function () { li.classList.add('on'); }, 200 + i * 1500); });
      setTimeout(finish, 5000);
    }
  }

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
