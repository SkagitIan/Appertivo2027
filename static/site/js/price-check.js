// Am I priced right?: reload when a background step finishes, and search Google Places to add a restaurant.
(function () {
  var root = document.querySelector('.pc');
  if (!root) return;

  if (root.dataset.working === '1') {
    setInterval(function () {
      fetch(root.dataset.statusUrl, {headers: {'Accept': 'application/json'}, credentials: 'same-origin'})
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) { if (data && data.signature !== root.dataset.signature) window.location.reload(); })
        .catch(function () {});
    }, 5000);
  }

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
