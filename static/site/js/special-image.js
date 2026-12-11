// Fills in the generated photo when it is ready. Polls a small status URL; no other data is sent.
(function () {
  document.querySelectorAll('[data-special-photo]').forEach(function (box) {
    if (box.dataset.status === 'ready' || box.dataset.status === 'failed' || box.dataset.status === 'none') return;
    var tries = 0;
    var timer = setInterval(function () {
      tries += 1;
      if (tries > 60) { clearInterval(timer); return; }
      fetch(box.dataset.statusUrl, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (d) {
        if (d.status === 'ready') {
          clearInterval(timer);
          var img = new Image();
          img.alt = box.dataset.alt || '';
          img.onload = function () { box.innerHTML = ''; box.appendChild(img); box.classList.remove('is-loading'); };
          img.src = box.dataset.imageUrl;
        } else if (d.status === 'failed') {
          clearInterval(timer); box.classList.remove('is-loading'); box.classList.add('is-empty');
        }
      }).catch(function () {});
    }, 4000);
  });
})();
