// Toast messages: a small stack that shows what is happening, then clears itself.
// window.Appertivo.toast("Saved", {type: "success"}) returns {update(message, type), dismiss()}.
// Success/info toasts clear after a few seconds. Errors stay until closed. At most 4 show at once.
(function () {
  var region = document.getElementById('toast-region');
  if (!region) return;
  var MAX = 4;
  var ICONS = {success: 'check_circle', info: 'info', error: 'error'};
  var DURATION = {success: 4500, info: 4500, error: 0};

  function normalize(type) { return ICONS[type] ? type : (type === 'warning' ? 'error' : 'info'); }

  function toast(message, options) {
    options = options || {};
    var type = normalize(options.type);
    var el = document.createElement('div');
    el.className = 'toast toast-' + type;
    el.setAttribute('role', type === 'error' ? 'alert' : 'status');
    el.innerHTML = '<span class="material-symbols-rounded toast-icon" aria-hidden="true"></span><span class="toast-text"></span>' +
      '<button type="button" class="toast-close" aria-label="Dismiss">×</button>';
    var timer = null;

    function schedule(ms) {
      clearTimeout(timer);
      if (ms) timer = setTimeout(dismiss, ms);
    }
    function render(msg, t) {
      type = normalize(t);
      el.className = 'toast toast-' + type;
      el.setAttribute('role', type === 'error' ? 'alert' : 'status');
      el.querySelector('.toast-icon').textContent = ICONS[type];
      el.querySelector('.toast-text').textContent = msg;
    }
    function dismiss() {
      clearTimeout(timer);
      el.classList.add('is-leaving');
      setTimeout(function () { el.remove(); }, 200);
    }
    render(message, type);
    el.querySelector('.toast-close').addEventListener('click', dismiss);
    region.appendChild(el);
    while (region.children.length > MAX) region.firstElementChild.remove();
    schedule(options.duration !== undefined ? options.duration : DURATION[type]);
    return {
      dismiss: dismiss,
      update: function (msg, t) { render(msg, t); schedule(DURATION[normalize(t)]); }
    };
  }

  window.Appertivo = window.Appertivo || {};
  window.Appertivo.toast = toast;

  // Messages queued by Django (shown as a plain list when JavaScript is off).
  var source = document.getElementById('toast-source');
  if (source) {
    source.querySelectorAll('li').forEach(function (li) { toast(li.textContent, {type: li.dataset.type}); });
    source.remove();
  }
})();
