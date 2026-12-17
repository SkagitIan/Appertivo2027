// Keep existing fragment targets intact, including public landing-page links.
(() => {
  const main = document.querySelector('main, #landing, .auth-layout, .app-main-v2');
  const skip = document.querySelector('.ds-skip');
  if (!main || !skip) return;
  const target = document.querySelector('main') || main;
  if (!target.id) target.id = 'main-content';
  target.tabIndex = -1;
  skip.href = '#' + target.id;
  document.querySelectorAll('.app-nav-item .material-symbols-rounded, .app-tab .material-symbols-rounded, .app-more-list .material-symbols-rounded')
    .forEach(icon => icon.setAttribute('aria-hidden', 'true'));
})();
