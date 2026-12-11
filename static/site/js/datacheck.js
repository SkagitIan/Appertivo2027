// While the data check shows a "working" row (for example reviews being fetched), reload the page every 15 seconds so it updates itself.
(function () {
  if (!document.querySelector('.dc-row.is-working')) return;
  setTimeout(function () { window.location.reload(); }, 15000);
})();
