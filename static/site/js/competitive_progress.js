// Competitive analysis progress: poll the owner's run status, refresh lanes, reload when the phase changes.
// The review step also searches Google Places (the onboarding endpoint) to add a competitor.
(function () {
  var root = document.querySelector('.cp');
  if (!root) return;

  function poll() {
    fetch(root.dataset.statusUrl, {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data) return;
        if (data.phase !== root.dataset.phase) { window.location.reload(); return; }
        var facts = document.getElementById('cp-facts');
        if (facts && data.facts && data.facts.length) {
          facts.innerHTML = '';
          data.facts.forEach(function (text) { var li = document.createElement('li'); li.textContent = text; facts.appendChild(li); });
        }
        (data.lanes || []).forEach(function (lane) {
          var row = root.querySelector('[data-lane="' + lane.key + '"]');
          if (!row) { window.location.reload(); return; }
          row.querySelector('i').style.width = lane.pct + '%';
          row.querySelector('b').textContent = lane.done + ' / ' + lane.total;
        });
      })
      .catch(function () {});
  }
  if (root.dataset.phase !== 'review') setInterval(poll, 5000);

  var input = document.getElementById('cp-query');
  if (!input) return;
  var list = document.getElementById('cp-results');
  var url = input.closest('.cp-add').dataset.autocompleteUrl;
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
              document.getElementById('cp-place').value = r.place_id;
              document.getElementById('cp-add-form').submit();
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
