// Tabs for server-rendered panels: a [data-tabs] group holds buttons with data-tab="x" and panels with data-panel="x".
document.querySelectorAll("[data-tabs]").forEach(function (group) {
  group.addEventListener("click", function (event) {
    var button = event.target.closest("[data-tab]");
    if (!button || !group.contains(button)) return;
    var key = button.getAttribute("data-tab");
    group.querySelectorAll("[data-tab]").forEach(function (b) { b.setAttribute("aria-selected", b === button ? "true" : "false"); });
    group.querySelectorAll("[data-panel]").forEach(function (p) { p.hidden = p.getAttribute("data-panel") !== key; });
  });
});
