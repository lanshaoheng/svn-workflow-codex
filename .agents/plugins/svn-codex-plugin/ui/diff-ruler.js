function createDiffRuler(scroller, track, rowSelector, headerSelector) {
  const marks = document.createElement("div");
  marks.className = "ruler-marks";
  const viewport = document.createElement("div");
  viewport.className = "ruler-viewport";
  viewport.setAttribute("aria-hidden", "true");
  track.replaceChildren(marks, viewport);
  function updateViewport() {
    const total = Math.max(scroller.scrollHeight, 1);
    const height = track.clientHeight;
    viewport.style.top = (scroller.scrollTop / total * height) + "px";
    viewport.style.height = Math.max(3, scroller.clientHeight / total * height) + "px";
  }
  function refresh() {
    marks.replaceChildren();
    track.hidden = false;
    const height = track.clientHeight;
    const total = scroller.scrollHeight;
    track.hidden = !height || !total;
    if (!height || !total) return;
    const origin = scroller.getBoundingClientRect().top - scroller.scrollTop;
    const fragment = document.createDocumentFragment();
    const labels = {insert:"新增", delete:"删除", replace:"修改"};
    let group = null;
    function flush() {
      if (!group) return;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "ruler-mark " + group.kind;
      button.style.top = Math.max(0, Math.min(height - 3, group.start / total * height)) + "px";
      button.style.height = Math.max(3, Math.min(height, (group.end - group.start) / total * height)) + "px";
      button.title = labels[group.kind] + " · 跳转到变更";
      button.setAttribute("aria-label", button.title);
      const top = group.start;
      button.onclick = () => {
        const header = scroller.querySelector(headerSelector);
        scroller.scrollTop = Math.max(0, top - (header?.offsetHeight || 0) - 4);
      };
      fragment.appendChild(button);
      group = null;
    }
    for (const row of scroller.querySelectorAll(rowSelector)) {
      const kind = row.dataset.kind;
      const rect = row.getBoundingClientRect();
      if (!labels[kind] || !rect.height) { flush(); continue; }
      const start = rect.top - origin;
      const end = start + rect.height;
      if (group && group.kind === kind && Math.abs(group.end - start) < 2) group.end = end;
      else { flush(); group = {kind, start, end}; }
    }
    flush();
    marks.appendChild(fragment);
    updateViewport();
  }
  scroller.addEventListener("scroll", updateViewport, {passive:true});
  window.addEventListener("resize", refresh);
  return {refresh, updateViewport};
}
