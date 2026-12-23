// The homepage revenue example stays intentionally small: one dish and one possible price.
(function () {
  var price = document.getElementById('hg-revenue-price');
  var total = document.getElementById('hg-revenue-total');
  if (!price || !total) return;
  var proposed = 40;
  var base = 38;
  var volume = 20;
  var annualWeeks = 52;
  function render() {
    var dollars = Math.max(0, (proposed - base) * volume * annualWeeks);
    price.textContent = '$' + proposed;
    total.textContent = '+$' + dollars.toLocaleString('en-US');
  }
  document.querySelectorAll('[data-revenue-step]').forEach(function (button) {
    button.addEventListener('click', function () {
      proposed = Math.max(39, Math.min(44, proposed + Number(button.dataset.revenueStep || 0)));
      render();
    });
  });
  render();
})();
