// Scorecard: flip the move cards; tabs are handled by tabs.js.
document.addEventListener("click", function (e) {
  var card = e.target.closest(".sc-flip");
  if (!card) return;
  var on = card.getAttribute("aria-pressed") !== "true";
  card.setAttribute("aria-pressed", on ? "true" : "false");
});

// "Save as PDF" opens the browser's print dialog; print styles in scorecard.css lay the report out for paper.
document.addEventListener("click", function (e) {
  if (e.target.closest("[data-print]")) window.print();
});
