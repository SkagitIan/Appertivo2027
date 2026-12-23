// Home page: the new-dish example plays like the real search, once: the dish is typed, the search runs, the result opens.
// Without JavaScript, or with reduced motion, the finished example just stays on the page. It is made-up data, not a live search.
(function () {
  var box = document.querySelector('.hg-demo[data-demo]');
  if (!box || !window.IntersectionObserver || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var typed = box.querySelector('.hg-typed'), live = box.querySelector('.ds-nd-live'), found = box.querySelector('.hg-found'), text = box.dataset.demo;
  var observer = new IntersectionObserver(function (entries) {
    if (!entries[0].isIntersecting) return;
    observer.disconnect();
    typed.textContent = '';
    found.hidden = true;
    var at = 0;
    var typing = setInterval(function () {
      typed.textContent = text.slice(0, ++at);
      if (at < text.length) return;
      clearInterval(typing);
      live.hidden = false;
      setTimeout(function () { live.hidden = true; found.hidden = false; }, 1600);
    }, 80);
  }, { threshold: 0.4 });
  observer.observe(box);
})();
