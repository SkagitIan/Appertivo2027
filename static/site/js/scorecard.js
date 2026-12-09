// Scorecard: flip the move cards; tabs are handled by tabs.js.
document.addEventListener("click", function (e) {
  var card = e.target.closest(".sc-flip");
  if (!card) return;
  var on = card.getAttribute("aria-pressed") !== "true";
  card.setAttribute("aria-pressed", on ? "true" : "false");
});
