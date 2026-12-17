// Examples only. Keep every interaction local to this document.
(() => {
  const gallery = document.querySelector('.gallery');
  const modal = gallery.querySelector('#example-confirm');
  const notify = () => window.Appertivo.toast('Example menu saved', {type: 'success'});
  gallery.querySelectorAll('[data-confirm]').forEach(button => {
    button.onclick = () => { modal.returnValue = ''; modal.showModal(); };
  });
  modal.onclose = () => { if (modal.returnValue === 'save') notify(); };
  gallery.querySelector('[data-toast]').onclick = notify;
  gallery.querySelector('[data-find]').onclick = () => gallery.querySelector('#example-search').focus();
  gallery.querySelector('[data-mobile]').onclick = event => {
    const narrow = gallery.querySelector('.ds-report').classList.toggle('mobile-example');
    event.currentTarget.setAttribute('aria-pressed', String(narrow));
  };
  const price = gallery.querySelector('input[type=number]');
  price.oninput = () => {
    price.setAttribute('aria-invalid', String(!price.validity.valid));
    gallery.querySelector('#price-help').hidden = price.validity.valid;
  };
  gallery.querySelectorAll('.swatches i, .steps i').forEach(sample => {
    const style = getComputedStyle(sample);
    sample.parentNode.querySelector('small').textContent =
      sample.closest('.steps') ? style.width : style.backgroundColor;
  });
  gallery.querySelectorAll('.pc-watch-toggle').forEach(button => {
    button.onclick = () => {
      const watched = button.getAttribute('aria-pressed') !== 'true';
      gallery.querySelectorAll('.pc-watch-toggle').forEach(other => {
        if (button.dataset.dish !== other.dataset.dish) return;
        other.classList.toggle('is-watched', watched);
        other.setAttribute('aria-pressed', String(watched));
        other.title = watched ? 'Remove from watch list' : 'Add to watch list';
        other.setAttribute('aria-label', other.title + ' — ' + other.dataset.dish);
      });
    };
  });
})();
