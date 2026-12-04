const workspace = document.querySelector("#workspace");
const report = workspace?.querySelector("[data-report]");

if (report) {
  const sections = [...report.querySelectorAll("[data-section]")];
  const links = [...document.querySelectorAll("[data-section-link]")];
  let activeIndex = 0;

  function showSection(focus = false) {
    const requestedIndex = sections.findIndex(section => "#" + section.id === location.hash);
    if (requestedIndex < 0 && location.hash && focus) return;

    activeIndex = Math.max(0, requestedIndex);
    sections.forEach((section, index) => {
      section.hidden = index !== activeIndex;
      if (index === activeIndex) links[index].setAttribute("aria-current", "page");
      else links[index].removeAttribute("aria-current");
    });
    if (focus) {
      sections[activeIndex].focus({ preventScroll: true });
      window.scrollTo(0, 0);
    }
  }

  showSection();
  window.addEventListener("hashchange", () => showSection(true));

  let touchStart = null;
  report.addEventListener("touchstart", event => {
    const control = event.target.closest("a, button, input, select, summary, textarea");
    touchStart = !control && event.touches.length === 1 ? event.touches[0] : null;
  }, { passive: true });
  report.addEventListener("touchcancel", () => { touchStart = null; });
  report.addEventListener("touchend", event => {
    if (!touchStart) return;
    const touch = [...event.changedTouches].find(point => point.identifier === touchStart.identifier);
    if (touch) {
      const dx = touch.clientX - touchStart.clientX;
      const dy = touch.clientY - touchStart.clientY;
      if (Math.abs(dx) > 65 && Math.abs(dx) > Math.abs(dy) * 1.6) {
        const section = sections[activeIndex + (dx < 0 ? 1 : -1)];
        if (section) location.hash = section.id;
      }
    }
    touchStart = null;
  }, { passive: true });

  const menuControls = report.querySelector("[data-menu-controls]");
  if (menuControls) {
    const buttons = [...menuControls.querySelectorAll("button")];
    const panels = [...report.querySelectorAll("[data-menu-panel]")];
    function showMenu(panelId) {
      buttons.forEach(button => button.setAttribute("aria-pressed", button.dataset.menuView === panelId));
      panels.forEach(panel => { panel.hidden = panel.id !== panelId; });
    }
    buttons.forEach(button => button.addEventListener("click", () => showMenu(button.dataset.menuView)));
    showMenu(buttons[0].dataset.menuView);
    menuControls.hidden = false;
  }

  for (const list of report.querySelectorAll("[data-menu-list]")) {
    const input = list.querySelector("[data-menu-search]");
    const rows = [...list.querySelectorAll("[data-menu-item]")];
    input.addEventListener("input", () => {
      const query = input.value.trim().toLocaleLowerCase();
      rows.forEach(row => { row.hidden = !row.textContent.toLocaleLowerCase().includes(query); });
      list.querySelector("[data-no-matches]").hidden = rows.some(row => !row.hidden);
    });
  }

  const scenario = report.querySelector("[data-price-scenario]");
  if (scenario) {
    const reference = scenario.querySelector("#reference-price");
    const proposed = scenario.querySelector("#proposed-price");
    const controls = scenario.querySelector("[data-price-controls]");
    const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

    function showDifference() {
      const difference = Math.round((proposed.valueAsNumber - reference.valueAsNumber) * 100) / 100;
      scenario.querySelector("#proposed-amount").value = dollars.format(proposed.valueAsNumber);
      scenario.querySelector("#price-difference").textContent = difference === 0
        ? "Matches your reference price."
        : dollars.format(Math.abs(difference)) + (difference > 0 ? " above your reference." : " below your reference.");
    }

    reference.addEventListener("input", () => {
      controls.hidden = !reference.value || !reference.validity.valid;
      if (controls.hidden) return;
      proposed.max = Math.max(10, Math.ceil(reference.valueAsNumber * 2));
      proposed.value = Math.max(0.25, Math.round(reference.valueAsNumber * 4) / 4);
      showDifference();
    });
    proposed.addEventListener("input", showDifference);
    scenario.hidden = false;
  }

  const saveButtons = [...report.querySelectorAll("[data-save]")];
  const savedFilter = report.querySelector("[data-saved-filter]");
  if (savedFilter) {
    const key = "appertivo-ideas-" + workspace.dataset.storageKey;
    let saved = new Set();
    try {
      const values = JSON.parse(localStorage.getItem(key) || "[]");
      if (Array.isArray(values)) saved = new Set(values);
    } catch {
      // Saving remains available for the current visit.
    }
    const ideaCards = saveButtons.map(button => button.closest("details"));
    function updateSaved() {
      const onlySaved = savedFilter.getAttribute("aria-pressed") === "true";
      saveButtons.forEach((button, index) => {
        const selected = saved.has(button.dataset.save);
        button.setAttribute("aria-pressed", selected);
        button.textContent = selected ? "Remove saved idea" : "Save idea";
        ideaCards[index].hidden = onlySaved && !selected;
      });
      report.querySelector("[data-saved-empty]").hidden = !onlySaved || ideaCards.some(card => !card.hidden);
    }
    saveButtons.forEach(button => button.addEventListener("click", () => {
      if (saved.has(button.dataset.save)) saved.delete(button.dataset.save);
      else saved.add(button.dataset.save);
      try {
        localStorage.setItem(key, JSON.stringify([...saved]));
      } catch {
        // The current visit still retains the selection.
      }
      updateSaved();
    }));
    savedFilter.addEventListener("click", () => {
      savedFilter.setAttribute("aria-pressed", savedFilter.getAttribute("aria-pressed") !== "true");
      updateSaved();
    });
    savedFilter.hidden = false;
    updateSaved();
  }

  if (typeof HTMLDialogElement !== "undefined") {
    const sheet = document.createElement("dialog");
    sheet.className = "detail-sheet";
    sheet.setAttribute("aria-labelledby", "detail-sheet-title");
    sheet.innerHTML = '<div class="sheet-head"><h2 id="detail-sheet-title"></h2><form method="dialog"><button class="chip">Close</button></form></div>';
    document.body.append(sheet);
    let trigger = null;
    let content = null;

    report.querySelectorAll(".detail-card > summary").forEach(summary => {
      summary.addEventListener("click", event => {
        event.preventDefault();
        trigger = summary;
        content = summary.nextElementSibling;
        sheet.querySelector("h2").textContent = summary.querySelector("strong").textContent;
        sheet.append(content);
        sheet.showModal();
        sheet.scrollTop = 0;
        document.body.style.overflow = "hidden";
      });
    });

    sheet.addEventListener("click", event => {
      if (event.target !== sheet) return;
      const rect = sheet.getBoundingClientRect();
      if (event.clientY < rect.top || event.clientX < rect.left || event.clientX > rect.right) sheet.close();
    });

    sheet.addEventListener("close", () => {
      trigger.after(content);
      document.body.style.overflow = "";
      if (trigger.parentElement.hidden) savedFilter?.focus();
      else trigger.focus();
    });

    window.addEventListener("hashchange", () => { if (sheet.open) sheet.close(); });
  }
}
