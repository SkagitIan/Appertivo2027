// Phone bottom tab bar: "More" opens a sheet with the other tools, account links and (staff only) staff links.
(function () {
  // Any button with data-open="<dialog id>" opens that dialog (a tool's own tab, e.g. Add a restaurant).
  document.querySelectorAll('[data-open]').forEach(function (b) {
    b.addEventListener('click', function () {
      var d = document.getElementById(b.dataset.open);
      var parent = b.closest('dialog');
      if (parent && parent !== d && parent.open) parent.close();
      if (d && d.showModal) d.showModal();
    });
  });
  var btn = document.getElementById('app-more-btn');
  var sheet = document.getElementById('app-more');
  if (btn && sheet && sheet.showModal) btn.addEventListener('click', function () { sheet.showModal(); });
  document.querySelectorAll('.app-more').forEach(function (panel) {
    if (!panel.showModal) return;
    panel.addEventListener('click', function (e) {
      var r = panel.getBoundingClientRect();
      var outside = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      if (outside || e.target.closest('.app-more-close')) panel.close();
    });
  });
})();
