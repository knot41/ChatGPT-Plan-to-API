"use strict";

// Sort a copy for display only. Selectors and routing keep the registry order.
function setupCardOrder() {
  const grid = $("cards"), reset = $("resetOrder");
  let drag = null, saving = false, frame = 0;
  const cards = () => Array.from(grid.querySelectorAll("article[data-account]"));
  const names = () => cards().map(card => card.dataset.account);
  const busy = () => Boolean(drag || saving);
  function rank(user) {
    if (!user.signed || user.health === "oauth") return 2;
    if (["limit", "empty"].includes(user.health)) return 1;
    const sync = user.cockpit;
    if (!sync || sync.error || !sync.sample) return 0;
    const now = Date.now() / 1000;
    if (now - sync.sample.at > sync.ttl) return 0;
    return ["short", "week"].some(key => {
      const w = sync.sample[key];
      return w?.value === 0 && (!w.reset || w.reset > now);
    }) ? 1 : 0;
  }
  function paint(users, pref, html) {
    if (busy()) return;
    const custom = pref.names.length > 0;
    const position = new Map(pref.names.map((name, i) => [name, i]));
    const index = user => custom ? position.get(user.name) ?? users.length : rank(user);
    const focused = document.activeElement.closest(".grip")?.closest("article").dataset.account;
    const open = new Set(cards().filter(c => c.querySelector("details[open]")).map(c => c.dataset.account));
    grid.innerHTML = html([...users].sort((a, b) => index(a) - index(b)));
    reset.hidden = !custom;
    $("orderHint").hidden = users.length < 2;
    for (const card of cards()) {
      if (open.has(card.dataset.account)) card.querySelector("details")?.setAttribute("open", "");
      if (focused === card.dataset.account) card.querySelector(".grip")?.focus({preventScroll:true});
    }
  }
  async function save(order) {
    if (busy()) return;
    saving = reset.disabled = true;
    const version = state.cardOrder.version;
    grid.setAttribute("aria-busy", "true");
    try {
      const result = await api("card-order", {names:order, version});
      state.cardOrder = result;
      notice(result.conflict ? "其他页面已修改排序，已同步最新顺序" :
        order.length ? "账号显示顺序已保存" : "已恢复可用优先");
    } catch {
      notice("未能确认保存，正在重新读取账号顺序");
    } finally {
      saving = reset.disabled = false;
      grid.removeAttribute("aria-busy");
      render();
      await refresh();
    }
  }
  reset.onclick = () => save([]);
  function move(card, target) {
    const items = cards();
    const from = items.indexOf(card);
    if (target === from || !items[target]) return false;
    grid.insertBefore(card, target > from ? items[target].nextSibling : items[target]);
    return true;
  }
  grid.addEventListener("keydown", event => {
    if (!event.target.matches(".grip") || busy()) return;
    const step = {ArrowLeft:-1, ArrowUp:-1, ArrowRight:1, ArrowDown:1}[event.key];
    if (!step) return;
    event.preventDefault();
    const card = event.target.closest("article");
    if (move(card, cards().indexOf(card) + step)) {
      event.target.focus({preventScroll:true});
      card.scrollIntoView({block:"nearest"});
      save(names());
    }
  });
  function preview() {
    const {card, x, y, ghost} = drag;
    ghost.style.left = Math.max(0, Math.min(x + 12, innerWidth - ghost.offsetWidth)) + "px";
    ghost.style.top = Math.max(0, Math.min(y + 12, innerHeight - ghost.offsetHeight)) + "px";
    const target = document.elementFromPoint(x, y)?.closest("#cards article[data-account]");
    if (target && target !== card) move(card, cards().indexOf(target));
  }
  function scrollEdge() {
    if (!drag?.ghost) return;
    const delta = drag.y < 52 ? -12 : drag.y > innerHeight - 52 ? 12 : 0;
    if (delta) {
      const before = scrollY;
      window.scrollBy(0, delta);
      if (scrollY !== before) preview();
    }
    frame = requestAnimationFrame(scrollEdge);
  }
  function finish(commit) {
    if (!drag) return;
    const {id, card, ghost, original} = drag;
    drag = null;
    cancelAnimationFrame(frame);
    if (grid.hasPointerCapture(id)) grid.releasePointerCapture(id);
    ghost?.remove();
    card.classList.remove("moving");
    document.body.classList.remove("sorting");
    if (commit && ghost && cards().indexOf(card) !== original) save(names());
    else if (ghost) render();
  }
  grid.addEventListener("pointerdown", e => {
    if (busy() || !e.isPrimary || e.button !== 0 || !e.target.closest(".grip")) return;
    const card = e.target.closest("article");
    grid.setPointerCapture(e.pointerId);
    drag = {id:e.pointerId, x:e.clientX, y:e.clientY, card, original:cards().indexOf(card)};
  });
  grid.addEventListener("pointermove", e => {
    if (drag?.id !== e.pointerId) return;
    if (!drag.ghost) {
      if (Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 5) return;
      drag.ghost = document.createElement("div");
      drag.ghost.className = "order-preview";
      drag.ghost.textContent = "⠿  " + drag.card.dataset.account;
      document.body.append(drag.ghost);
      drag.card.classList.add("moving");
      document.body.classList.add("sorting");
      frame = requestAnimationFrame(scrollEdge);
    }
    drag.x = e.clientX;
    drag.y = e.clientY;
    preview();
  });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    grid.addEventListener(type, e => {
      if (drag?.id === e.pointerId) finish(type === "pointerup");
    });
  }
  window.addEventListener("blur", () => finish(false));
  window.addEventListener("keydown", e => { if (e.key === "Escape") finish(false); });
  return {busy, paint};
}
