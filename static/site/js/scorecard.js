// Scorecard: flip the move cards; tabs are handled by tabs.js.
document.addEventListener("click", function (e) {
  var card = e.target.closest(".sc-flip, .sc-wow");
  if (!card) return;
  var on = card.getAttribute("aria-pressed") !== "true";
  card.setAttribute("aria-pressed", String(on));
  const side = card.querySelector(on ? ".sc-wow-back, .sc-back" : ".sc-wow-front, .sc-front");
  if (side) card.setAttribute("aria-label", side.textContent.trim());
});

// "Save as PDF" opens the browser's print dialog; print styles in scorecard.css lay the report out for paper.
document.addEventListener("click", function (e) {
  if (e.target.closest("[data-print]")) window.print();
});
