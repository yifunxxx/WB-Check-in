(() => {
  const MOBILE_MQ = matchMedia("(max-width: 760px)");
  const navDrawer = document.getElementById("navDrawer");
  const navBtn = document.getElementById("navBtn");
  const navVeil = document.getElementById("navVeil");

  function drawerSet(open) {
    if (navDrawer) navDrawer.classList.toggle("open", open);
    if (navVeil) navVeil.classList.toggle("on", open);
    if (navBtn) navBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  function drawerClose() { drawerSet(false); }
  function drawerToggle() { drawerSet(!(navDrawer && navDrawer.classList.contains("open"))); }

  if (navBtn) navBtn.addEventListener("click", drawerToggle);
  if (navVeil) navVeil.addEventListener("click", drawerClose);
  if (navDrawer) navDrawer.addEventListener("click", (ev) => { if (ev.target.closest("a")) drawerClose(); });
  addEventListener("keydown", (ev) => { if (ev.key === "Escape") drawerClose(); });

  function drawerResetIfWide() { if (!MOBILE_MQ.matches) drawerClose(); }
  if (MOBILE_MQ.addEventListener) MOBILE_MQ.addEventListener("change", drawerResetIfWide);
  addEventListener("resize", drawerResetIfWide);

  function thLabel(th) {
    let t = "";
    for (const n of th.childNodes) if (n.nodeType === 3) t += n.nodeValue;
    return t.replace(/\s+/g, " ").trim();
  }

  function labelTable(table) {
    const head = table.tHead;
    if (!head || !head.rows.length) return;
    const labels = Array.from(head.rows[head.rows.length - 1].cells).map(thLabel);
    for (const body of table.tBodies) {
      for (const tr of body.rows) {
        let col = 0;
        for (const td of tr.cells) {
          const span = td.colSpan > 1 ? td.colSpan : 1;
          const label = span === 1 ? (labels[col] || "") : "";
          if (label) td.setAttribute("data-l", label);
          else td.removeAttribute("data-l");
          col += span;
        }
      }
    }
  }

  let pending = false;
  function queueLabels() {
    if (pending) return;
    pending = true;
    setTimeout(() => {
      pending = false;
      document.querySelectorAll("table").forEach(labelTable);
    }, 0);
  }
  queueLabels();
  new MutationObserver(queueLabels).observe(document.body, { childList: true, subtree: true });
})();
