// Appertivo site + app behavior. Progressive enhancement only: every page works without this file.
(function () {
  // Opt-in click tracking. Only elements with an explicit data-track attribute are reported,
  // and only the event name and the link target (or tag name) are sent. No typed text or form values.
  var csrfInput = document.querySelector('[name=csrfmiddlewaretoken]');
  document.addEventListener('click', function (event) {
    var element = event.target.closest('[data-track]');
    if (!element || !csrfInput) return;
    fetch('/events/track/', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfInput.value},
      body: JSON.stringify({event_type: element.dataset.track, element: element.getAttribute('href') || element.tagName.toLowerCase()}),
      keepalive: true
    }).catch(function () {});
  });

  // Tool filter on the app overview.
  var filters = document.querySelectorAll('.tool-filter [data-filter]');
  filters.forEach(function (button) {
    button.addEventListener('click', function () {
      filters.forEach(function (b) { b.classList.toggle('active', b === button); });
      document.querySelectorAll('.tool-card-v2').forEach(function (card) {
        card.hidden = button.dataset.filter !== 'all' && !card.classList.contains(button.dataset.filter);
      });
    });
  });

  // Service worker for the installable app. It only caches the offline page, never account data.
  if ('serviceWorker' in navigator && window.isSecureContext) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', {scope: '/'}).catch(function () {});
    });
  }
})();
