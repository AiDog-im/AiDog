'use strict';
// Guide highlight renderer: receives one event from the Desktop shell and
// draws an outline (box) or ring (point). Labels are text only — never HTML.

function clearGuideDom() {
  const root = document.getElementById('guideRoot');
  if (root) root.textContent = '';
}

function pct(value) {
  const n = Number(value);
  if (!isFinite(n)) return '0%';
  const clamped = Math.max(0, Math.min(1, n));
  return (clamped * 100).toFixed(4) + '%';
}

function renderGuide(ev) {
  const root = document.getElementById('guideRoot');
  if (!root) return false;
  clearGuideDom();
  if (!ev || (ev.kind !== 'box' && ev.kind !== 'point')) return false;
  const el = document.createElement('div');
  if (ev.kind === 'box' && ev.box) {
    el.className = 'g-box';
    el.style.left = pct(ev.box.x);
    el.style.top = pct(ev.box.y);
    el.style.width = pct(ev.box.w);
    el.style.height = pct(ev.box.h);
  } else if (ev.kind === 'point' && ev.point) {
    el.className = 'g-point';
    el.style.left = pct(ev.point.x);
    el.style.top = pct(ev.point.y);
  } else {
    return false;
  }
  const label = String(ev.label || '').trim();
  if (label) {
    const tag = document.createElement('span');
    tag.className = 'g-label';
    tag.textContent = label.slice(0, 80);
    el.appendChild(tag);
  }
  root.appendChild(el);
  return true;
}

window.renderGuide = renderGuide;
window.clearGuide = clearGuideDom;
