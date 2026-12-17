// Server-rendered comparison rows and their evidence panels.
document.querySelectorAll('[data-tabs]').forEach((group, index) => {
  const tabs = Array.from(group.querySelectorAll('[data-tab]'));
  if (!tabs.length) return;
  const panels = Array.from(group.querySelectorAll('[data-panel]'));
  const list = tabs[0].parentElement;
  list.setAttribute('role', 'tablist');
  list.setAttribute('aria-label', 'Compare a dish');
  list.setAttribute('aria-orientation', 'vertical');
  function select(tab) {
    for (const button of tabs) {
      button.setAttribute('aria-selected', String(button === tab));
      button.tabIndex = button === tab ? 0 : -1;
    }
    for (const panel of panels) panel.hidden = panel.dataset.panel !== tab.dataset.tab;
  }
  tabs.forEach((tab, position) => {
    const panel = panels.find(item => item.dataset.panel === tab.dataset.tab);
    if (!panel) return;
    tab.id = 'dish-tab-' + index + '-' + position;
    panel.id = tab.id + '-panel';
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', panel.id);
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', tab.id);
    panel.tabIndex = 0;
    tab.addEventListener('click', () => select(tab));
    tab.addEventListener('keydown', event => {
      const next = {ArrowDown: position + 1, ArrowUp: position - 1, Home: 0, End: tabs.length - 1}[event.key];
      if (next === undefined) return;
      event.preventDefault();
      const target = tabs[(next + tabs.length) % tabs.length];
      select(target);
      target.focus();
    });
  });
  select(tabs.find(tab => tab.getAttribute('aria-selected') === 'true') || tabs[0]);
});
