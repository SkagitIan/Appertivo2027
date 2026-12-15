// Phone bottom tab bar: "More" opens a sheet with the other tools, account links and (staff only) staff links.
(function () {
  var btn = document.getElementById('app-more-btn');
  var sheet = document.getElementById('app-more');
  if (!btn || !sheet || !sheet.showModal) return;
  btn.addEventListener('click', function () { sheet.showModal(); });
  sheet.addEventListener('click', function (e) { if (e.target === sheet || e.target.closest('.app-more-close')) sheet.close(); });
})();
