// Home page: the new-dish example plays like the real search. It types the dish, shows the search indicator, then the results appear one by one.
// Without JavaScript, or with reduced motion, the finished example just stays on the page. It is a made-up example, not live data.
(function () {
  var box = document.querySelector('.hg-dish[data-demo]');
  if (!box || (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)) return;
  var typed = box.querySelector('.hg-typed'), caret = box.querySelector('.hg-caret'), live = box.querySelector('.hg-live'), step = box.querySelector('.pd-live-step');
  var results = box.querySelector('.hg-results'), text = box.dataset.demo;
  var parts = results.querySelectorAll('.pd-sum > div, .pd-list li');
  var lines = ['Looking through menus nearby…', 'Finding the same kind of dish…', 'Reading their prices…'];
  var timers = [], running = false;
  function later(fn, ms) { timers.push(setTimeout(fn, ms)); }
  function clear() { timers.forEach(clearTimeout); timers = []; }
  function reset() {
    typed.textContent = ''; caret.hidden = false; live.hidden = true; results.classList.add('is-hidden');
    parts.forEach(function (p) { p.classList.remove('pd-pop'); p.style.opacity = 0; });
  }
  function play() {
    if (!running) return;
    clear(); reset();
    var t = 500;
    for (var i = 1; i <= text.length; i++) (function (n) { later(function () { typed.textContent = text.slice(0, n); }, t + n * 85); })(i);
    t += text.length * 85 + 500;
    later(function () { live.hidden = false; step.textContent = lines[0]; }, t);
    later(function () { step.textContent = lines[1]; }, t + 900);
    later(function () { step.textContent = lines[2]; }, t + 1800);
    t += 2700;
    later(function () { live.hidden = true; results.classList.remove('is-hidden'); }, t);
    parts.forEach(function (p, i) {
      later(function () { p.style.opacity = ''; p.classList.add('pd-pop'); p.style.animationDelay = '0ms'; }, t + 120 + i * 260);
    });
    t += 120 + parts.length * 260 + 6500;
    later(function () {  // erase, then start over
      for (var k = 1; k <= text.length; k++) (function (n) { later(function () { typed.textContent = text.slice(0, text.length - n); }, n * 30); })(k);
      later(play, text.length * 30 + 700);
    }, t);
  }
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (e.isIntersecting && !running) { running = true; play(); }
        else if (!e.isIntersecting && running) { running = false; clear(); reset(); box.querySelectorAll('.pd-sum > div, .pd-list li').forEach(function (p) { p.style.opacity = ''; }); results.classList.remove('is-hidden'); typed.textContent = text; caret.hidden = true; }
      });
    }, { threshold: 0.4 }).observe(box);
  }
})();
