"""Render a TestChamber JSONL .trajectory into an interactive HTML report.

Usage:
    PYTHONPATH=py uv run python -m testchamber.vis /tmp/eval/episode.trajectory
    PYTHONPATH=py uv run python -m testchamber.vis episode.trajectory --format png
"""

import argparse
import base64
import html
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image

_NUM = r'([+-]?\d+(?:\.\d+)?)'
_VEC3 = rf'\({_NUM},\s*{_NUM},\s*{_NUM}\)'

_PLAYER_INIT_RE = re.compile(rf'pos={_VEC3}')
_ENT_INIT_RE = re.compile(
    rf'^\s*\[(\d+)\]\s+(\S+)(?:\s+"([^"]*)")?\s+pos={_VEC3}.*?state=(\{{.*\}})'
)
_PANEL_INIT_RE = re.compile(rf'^\s*S(\d+)\s+(\S+)\s+center={_VEC3}\s+n={_VEC3}')
_BEAM_INIT_RE = re.compile(rf'^beam\[(\d+)\]\s+origin={_VEC3}.*?end={_VEC3}')

_MOVE_RE = re.compile(rf'^player moved {_VEC3}\s*->\s*{_VEC3}')
_ENT_ADD_RE = re.compile(
    rf'^\+\s+entity\s+\[(\d+)\]\s+(\S+)(?:\s+"([^"]*)")?\s+@{_VEC3}\s*(\{{.*\}})??'
)
_ENT_MOVED_RE = re.compile(rf'^~\s+\[(\d+)\]\s+(\S+)\s+moved\s+{_VEC3}\s*->\s*{_VEC3}')
_ENT_STATE_RE = re.compile(r'^~\s+\[(\d+)\]\s+(\S+):\s+(\w+):\s+(\S+)->(\S+)')
_PORTAL_SET_RE = re.compile(rf'^portal\.(blue|orange):\s+active=(\w+).*?@{_VEC3}')
_PORTAL_MOVE_RE = re.compile(
    rf'^portal\.(blue|orange)\s+moved\s+{_VEC3}\s*->\s*{_VEC3}'
)
_PORTAL_OFF_RE = re.compile(r'^portal\.(blue|orange):\s+inactive')
_BEAM_END_RE = re.compile(rf'^~\s+beam\[(\d+)\]\s+endpoint\s+{_VEC3}\s*->\s*{_VEC3}')
_PANEL_ADD_RE = re.compile(rf'^\+\s+panel\s+S(\d+)\s+(\S+)\s+center={_VEC3}')
_PANELS_SEEN_RE = re.compile(r'^panels newly seen:\s*\[([^\]]+)\]')

_SWEEP_METHODS = frozenset({'look_at', 'raycast'})

_CSS = """
:root {
  --bg:#0b0f14; --panel:#111722; --card:#151c28; --card2:#0e141d;
  --border:#263142; --fg:#e6edf3; --muted:#8b9bb0;
  --ok:#3fb950; --err:#f85149; --warn:#e3b341; --accent:#58a6ff;
  --blue:#38a6ff; --orange:#ff8c38; --purple:#c084fc; --cyan:#39d0d8;
}
* { box-sizing:border-box; }
body {
  margin:0; padding:20px 24px 64px; background:var(--bg); color:var(--fg);
  font:13.5px/1.5 -apple-system,BlinkMacSystemFont,"Inter","Segoe UI",sans-serif;
}
.wrap { max-width:1420px; margin:0 auto; }
h1 { margin:0 0 6px; font-size:21px; display:flex; align-items:center; gap:10px;
  flex-wrap:wrap; }
h3 { margin:0 0 10px; font-size:13px; text-transform:uppercase; letter-spacing:.06em;
  color:var(--muted); }
.sub { color:var(--muted); font-family:ui-monospace,monospace; font-size:12px;
  margin-bottom:16px; }
.badge { display:inline-block; padding:2px 9px; border-radius:999px; font-size:11.5px;
  font-weight:700; font-family:ui-monospace,monospace; }
.badge.ok { background:rgba(63,185,80,.18); color:var(--ok); }
.badge.err { background:rgba(248,81,73,.18); color:var(--err); }
.badge.warn { background:rgba(227,179,65,.20); color:var(--warn); }
.badge.mid { background:rgba(88,166,255,.16); color:var(--accent); }
.kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(145px,1fr));
  gap:10px; margin-bottom:14px; }
.kpi { background:var(--card); border:1px solid var(--border); border-radius:9px;
  padding:10px 13px; }
.kpi .k { color:var(--muted); font-size:10.5px; text-transform:uppercase;
  letter-spacing:.05em; }
.kpi .v { font-size:19px; font-weight:700; margin-top:2px; }
.kpi .s { color:var(--muted); font-size:11px; font-family:ui-monospace,monospace; }
.pills { display:flex; flex-wrap:wrap; gap:6px; margin-bottom:14px; }
.pill { background:var(--card); border:1px solid var(--border); border-radius:6px;
  padding:3px 8px; font-family:ui-monospace,monospace; font-size:11.5px;
  color:var(--fg); }
.pill.err { border-color:rgba(248,81,73,.5); color:#ff938a;
  background:rgba(248,81,73,.09); }
.rail-wrap { background:var(--card); border:1px solid var(--border); border-radius:10px;
  padding:12px 14px; margin-bottom:14px; }
.rail { display:flex; flex-wrap:wrap; gap:5px; }
.tchip {
  border:1px solid var(--border); background:var(--card2); color:var(--fg);
  border-radius:6px; padding:4px 7px; font-family:ui-monospace,monospace;
  font-size:11.5px; cursor:pointer; display:inline-flex; align-items:center; gap:4px;
  transition:transform .08s, border-color .12s;
}
.tchip:hover { border-color:var(--accent); transform:translateY(-1px); }
.tchip.active { border-color:var(--accent); background:rgba(88,166,255,.22);
  box-shadow:0 0 0 1px var(--accent); }
.tchip.err { border-color:rgba(248,81,73,.55); color:#ff9e96; }
.tchip.ok { border-color:rgba(63,185,80,.65); color:var(--ok); }
.tchip.warn { border-color:rgba(227,179,65,.6); color:var(--warn); }
.dash { display:grid; grid-template-columns:minmax(420px,1.08fr) minmax(360px,1fr);
  gap:14px; margin-bottom:14px; }
@media (max-width:1020px) { .dash { grid-template-columns:1fr; } }
.panel { background:var(--card); border:1px solid var(--border); border-radius:10px;
  padding:14px 16px; }
.scrub-bar { display:flex; align-items:center; gap:10px; margin:8px 0 10px;
  flex-wrap:wrap; }
.scrub-bar input[type=range] { flex:1; min-width:160px; accent-color:var(--accent); }
.btn { background:var(--card2); border:1px solid var(--border); color:var(--fg);
  border-radius:6px; padding:4px 10px; font-size:12px; cursor:pointer;
  font-family:ui-monospace,monospace; }
.btn:hover, .btn.on { border-color:var(--accent); color:var(--accent);
  background:rgba(88,166,255,.12); }
.map-svg { width:100%; height:auto; background:#090d12; border:1px solid var(--border);
  border-radius:8px; display:block; }
.legend { display:flex; flex-wrap:wrap; gap:10px; margin-top:8px; font-size:11px;
  color:var(--muted); font-family:ui-monospace,monospace; }
.dot { display:inline-block; width:9px; height:9px; border-radius:2px;
  margin-right:4px; vertical-align:middle; }
.stage-frames { display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr));
  gap:8px; margin-top:8px; }
.frame { background:#090d12; border:1px solid var(--border); border-radius:7px;
  overflow:hidden; cursor:zoom-in; }
.frame img { width:100%; display:block; }
.frame .cap { padding:4px 8px; font-family:ui-monospace,monospace; font-size:11px;
  color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.stage-meta { font-family:ui-monospace,monospace; font-size:11.5px; color:var(--muted);
  background:var(--card2); border:1px solid var(--border); border-radius:6px;
  padding:8px 10px; margin-top:8px; max-height:140px; overflow:auto;
  white-space:pre-wrap; }
.chart-svg { width:100%; height:auto; display:block; background:#090d12;
  border:1px solid var(--border); border-radius:8px; }
.toolbar { display:flex; flex-wrap:wrap; align-items:center; gap:8px;
  margin:14px 0 12px; }
.card { background:var(--card); border:1px solid var(--border); border-radius:10px;
  padding:14px 16px; margin-bottom:12px; }
.card.hl { border-color:var(--accent); box-shadow:0 0 0 1px rgba(88,166,255,.35); }
.card.hidden { display:none; }
.card-hdr { display:flex; flex-wrap:wrap; align-items:center; gap:10px;
  justify-content:space-between; border-bottom:1px solid var(--border);
  padding-bottom:8px; margin-bottom:10px; }
.meta { color:var(--muted); font-family:ui-monospace,monospace; font-size:11.5px; }
pre { background:#090d12; border:1px solid var(--border); border-radius:6px;
  padding:10px 12px; overflow:auto; font-size:12px; line-height:1.45; margin:6px 0 10px;
  max-height:420px; }
details { margin:6px 0 8px; }
summary { cursor:pointer; color:var(--accent); font-weight:600; font-size:12.5px; }
.think-prev { color:var(--muted); font-weight:400; margin-left:6px; }
table { width:100%; border-collapse:collapse; font-family:ui-monospace,monospace;
  font-size:11.5px; margin:6px 0 10px; }
th, td { text-align:left; padding:4px 7px; border-bottom:1px solid var(--border);
  vertical-align:top; }
th { color:var(--muted); font-weight:600; }
tr.fail td { color:#ff938a; background:rgba(248,81,73,.07); }
tr.sweep td { color:var(--cyan); background:rgba(57,208,216,.06); cursor:pointer; }
.frames-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(240px,1fr));
  gap:9px; margin-top:8px; }
.err-banner { color:#ff938a; background:rgba(248,81,73,.10);
  border:1px solid rgba(248,81,73,.35); border-radius:6px; padding:6px 10px;
  font-family:ui-monospace,monospace; font-size:12px; margin-bottom:8px; }
.lightbox { position:fixed; inset:0; background:rgba(4,7,11,.92); display:none;
  align-items:center; justify-content:center; flex-direction:column; gap:10px;
  z-index:999; padding:24px; cursor:zoom-out; }
.lightbox.open { display:flex; }
.lightbox img { max-width:94vw; max-height:84vh; border-radius:8px;
  border:1px solid var(--border); }
.lightbox .lb-cap { color:var(--fg); font-family:ui-monospace,monospace;
  font-size:13px; }
"""

_JS = """
(() => {
  const S = window.__TC_DATA__;
  if (!S) return;
  let cur = Math.max(0, S.snapshots.length - 1);
  let playing = false;
  let timer = null;

  const slider = document.getElementById('turn-slider');
  const label = document.getElementById('turn-label');
  const playBtn = document.getElementById('play-btn');
  const mapEl = document.getElementById('map-svg');
  const stageFrames = document.getElementById('stage-frames');
  const stageMeta = document.getElementById('stage-meta');
  const chips = Array.from(document.querySelectorAll('.tchip'));
  const cards = Array.from(document.querySelectorAll('.card[data-turn]'));
  const lb = document.getElementById('lightbox');
  const lbImg = document.getElementById('lb-img');
  const lbCap = document.getElementById('lb-cap');

  // Hydrate deduplicated card frame <img> tags once from S.frames.
  document.querySelectorAll('img[data-fid]').forEach(img => {
    const src = S.frames[Number(img.dataset.fid)];
    if (src) img.src = src;
  });

  const clsColor = {
    prop_weighted_cube: '#f0c674',
    prop_monster_box: '#f0c674',
    prop_floor_button: '#3fb950',
    prop_floor_cube_button: '#3fb950',
    prop_floor_ball_button: '#3fb950',
    prop_under_floor_button: '#3fb950',
    prop_button: '#56d364',
    point_laser_target: '#c084fc',
    env_portal_laser: '#ff7b72',
    prop_testchamber_door: '#79c0ff',
    trigger_portal_cleanser: '#39d0d8',
    prop_tractor_beam: '#58a6ff',
    prop_wall_projector: '#39d0d8',
    trigger_catapult: '#f78166',
    npc_portal_turret_floor: '#f85149',
    func_movelinear: '#d29922',
    info_paint_sprayer: '#79c0ff',
  };

  function zColor(z) {
    const span = Math.max(1, S.bounds.maxZ - S.bounds.minZ);
    const t = Math.max(0, Math.min(1, (z - S.bounds.minZ) / span));
    const h = Math.round(25 + t * 185);
    return `hsl(${h}, 85%, 60%)`;
  }

  const W = 620, H = 460, PAD = 28;
  const spanX = Math.max(1, S.bounds.maxX - S.bounds.minX);
  const spanY = Math.max(1, S.bounds.maxY - S.bounds.minY);
  const scale = Math.min((W - PAD * 2) / spanX, (H - PAD * 2) / spanY);
  const offX = (W - spanX * scale) / 2;
  const offY = (H - spanY * scale) / 2;
  const sx = x => offX + (x - S.bounds.minX) * scale;
  const sy = y => H - offY - (y - S.bounds.minY) * scale;
  const f1 = v => v.toFixed(1);

  function renderMap(idx) {
    const snap = S.snapshots[idx];
    const parts = [];
    const step = 256;
    const gx0 = Math.floor(S.bounds.minX / step) * step;
    const gy0 = Math.floor(S.bounds.minY / step) * step;
    for (let x = gx0; x <= S.bounds.maxX; x += step) {
      const lx = f1(sx(x));
      parts.push(
        `<line x1="${lx}" y1="0" x2="${lx}" y2="${H}" stroke="#182130"/>`
      );
    }
    for (let y = gy0; y <= S.bounds.maxY; y += step) {
      const ly = f1(sy(y));
      parts.push(
        `<line x1="0" y1="${ly}" x2="${W}" y2="${ly}" stroke="#182130"/>`
      );
    }
    for (const p of snap.panels) {
      const px = sx(p.x), py = sy(p.y);
      const isC = p.kind === 'ceiling' || p.kind === 'floor';
      const sz = isC ? 20 : 14, hs = sz / 2;
      const fill = isC ? 'rgba(230,237,243,.10)' : 'rgba(230,237,243,.22)';
      const dash = isC ? '3,2' : 'none';
      parts.push(
        `<rect x="${f1(px - hs)}" y="${f1(py - hs)}" width="${sz}" ` +
        `height="${sz}" rx="2" fill="${fill}" stroke="#d0dae6" ` +
        `stroke-dasharray="${dash}" stroke-width="1.4"/>` +
        `<text x="${f1(px + 9)}" y="${f1(py - 5)}" fill="#c9d6e4" ` +
        `font-size="10" font-family="monospace">S${p.id}</text>`
      );
    }
    for (const b of snap.beams) {
      parts.push(
        `<line x1="${f1(sx(b.x0))}" y1="${f1(sy(b.y0))}" ` +
        `x2="${f1(sx(b.x1))}" y2="${f1(sy(b.y1))}" ` +
        `stroke="#ff4d6d" stroke-width="2.5" stroke-dasharray="6,4" ` +
        `opacity="0.9"/>`
      );
    }
    if (S.path.length >= 2) {
      const pts = S.path.map(p => `${f1(sx(p.x))},${f1(sy(p.y))}`).join(' ');
      parts.push(
        `<polyline points="${pts}" fill="none" stroke="#2c3a4f" ` +
        `stroke-width="1.5" stroke-dasharray="3,3"/>`
      );
      for (let i = 1; i <= idx && i < S.path.length; i++) {
        const a = S.path[i - 1], b = S.path[i];
        const col = zColor((a.z + b.z) * 0.5);
        const sw = i === idx ? 3.5 : 2.2;
        const op = i === idx ? 1 : 0.85;
        parts.push(
          `<line x1="${f1(sx(a.x))}" y1="${f1(sy(a.y))}" ` +
          `x2="${f1(sx(b.x))}" y2="${f1(sy(b.y))}" ` +
          `stroke="${col}" stroke-width="${sw}" opacity="${op}"/>`
        );
      }
    }
    for (const e of snap.entities) {
      const ex = sx(e.x), ey = sy(e.y);
      const c = clsColor[e.cls] || '#8b9bb0';
      const st = e.state || {};
      const act = st.powered === 'True' || st.pressed === 'True'
        || st.open === 'True';
      const fOff = e.cls === 'trigger_portal_cleanser'
        && st.active === 'False';
      parts.push(
        `<rect x="${f1(ex - 6)}" y="${f1(ey - 6)}" width="12" height="12" ` +
        `rx="2.5" fill="${fOff ? 'none' : c}" stroke="${act ? '#fff' : c}" ` +
        `stroke-width="${act ? 2.2 : 1.3}" ` +
        `stroke-dasharray="${fOff ? '2,2' : 'none'}" ` +
        `opacity="${fOff ? 0.55 : 0.92}"/>` +
        `<text x="${f1(ex + 8)}" y="${f1(ey + 4)}" fill="${c}" ` +
        `font-size="10.5" font-family="monospace">[${e.mark}]` +
        `${act ? '*' : ''}</text>`
      );
    }
    const pDefs = [['blue', '#38a6ff', 'Pb'], ['orange', '#ff8c38', 'Po']];
    for (const [key, col, lbl] of pDefs) {
      const pt = snap.portals[key];
      if (!pt) continue;
      const px = sx(pt.x), py = sy(pt.y);
      parts.push(
        `<circle cx="${f1(px)}" cy="${f1(py)}" r="8" fill="none" ` +
        `stroke="${col}" stroke-width="2.6"/>` +
        `<text x="${f1(px + 10)}" y="${f1(py + 4)}" fill="${col}" ` +
        `font-size="11" font-weight="700" font-family="monospace">${lbl}</text>`
      );
    }
    for (let i = 0; i < S.path.length; i++) {
      const p = S.path[i];
      const isC = i === idx;
      const r = isC ? 6.5 : 3.2;
      const col = isC ? '#ffffff' : zColor(p.z);
      const rx = Math.round(p.x), ry = Math.round(p.y), rz = Math.round(p.z);
      parts.push(
        `<circle cx="${f1(sx(p.x))}" cy="${f1(sy(p.y))}" r="${r}" ` +
        `fill="${col}" stroke="${isC ? '#58a6ff' : '#090d12'}" ` +
        `stroke-width="${isC ? 2.5 : 1}" style="cursor:pointer" ` +
        `data-jump="${i}"><title>T${i}: (${rx}, ${ry}, z=${rz})` +
        `</title></circle>`
      );
      if (isC) {
        parts.push(
          `<text x="${f1(sx(p.x) + 9)}" y="${f1(sy(p.y) - 7)}" ` +
          `fill="#fff" font-size="11.5" font-weight="700" ` +
          `font-family="monospace">T${i} z=${rz}</text>`
        );
      }
    }
    mapEl.innerHTML = parts.join('');
    mapEl.querySelectorAll('[data-jump]').forEach(el => {
      el.addEventListener('click', () => setTurn(Number(el.dataset.jump), true));
    });
  }

  function renderStage(idx) {
    const snap = S.snapshots[idx];
    const p = S.path[idx] || {x: 0, y: 0, z: 0};
    const pos = `(${Math.round(p.x)}, ${Math.round(p.y)}, ${Math.round(p.z)})`;
    const pad2 = String(idx).padStart(2, '0');
    label.textContent = idx === 0
      ? `Initial (T00) · pos=${pos}`
      : `Turn ${pad2}/${S.snapshots.length - 1} · ${snap.stop} · pos=${pos}`;
    const frames = snap.frames || [];
    if (!frames.length) {
      stageFrames.innerHTML = '<div class="meta">No frames on this turn.</div>';
    } else {
      stageFrames.innerHTML = frames.map(f => {
        const src = S.frames[f.fid] || '';
        return (
          `<div class="frame" data-fid="${f.fid}" ` +
          `data-cap="T${pad2} · ${f.label}">` +
          `<img src="${src}" alt="${f.label}"/>` +
          `<div class="cap">${f.label}</div></div>`
        );
      }).join('');
      bindLightbox(stageFrames);
    }
    stageMeta.textContent = snap.meta || '(no state diff)';
  }

  function setTurn(idx, scrollCard = false) {
    cur = Math.max(0, Math.min(S.snapshots.length - 1, idx));
    slider.value = String(cur);
    renderMap(cur);
    renderStage(cur);
    chips.forEach(c => {
      c.classList.toggle('active', Number(c.dataset.turn) === cur);
    });
    cards.forEach(c => {
      const hit = Number(c.dataset.turn) === cur;
      c.classList.toggle('hl', hit);
      if (hit && scrollCard) {
        c.scrollIntoView({behavior: 'smooth', block: 'nearest'});
      }
    });
  }

  function bindLightbox(root) {
    root.querySelectorAll('.frame').forEach(el => {
      el.addEventListener('click', () => {
        const img = el.querySelector('img');
        const fid = el.dataset.fid;
        lbImg.src = fid !== undefined ? (S.frames[Number(fid)] || '') : (
          img ? img.src : ''
        );
        const capEl = el.querySelector('.cap');
        lbCap.textContent = el.dataset.cap || (capEl ? capEl.textContent : '');
        lb.classList.add('open');
      });
    });
  }

  lb.addEventListener('click', () => lb.classList.remove('open'));
  slider.addEventListener('input', () => setTurn(Number(slider.value)));
  chips.forEach(c => {
    c.addEventListener('click', () => setTurn(Number(c.dataset.turn), true));
  });
  playBtn.addEventListener('click', () => {
    playing = !playing;
    playBtn.textContent = playing ? 'Pause' : 'Play';
    if (playing) {
      if (cur >= S.snapshots.length - 1) setTurn(0);
      timer = setInterval(() => {
        if (cur >= S.snapshots.length - 1) {
          playing = false;
          playBtn.textContent = 'Play';
          clearInterval(timer);
        } else {
          setTurn(cur + 1);
        }
      }, 900);
    } else {
      clearInterval(timer);
    }
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') lb.classList.remove('open');
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
    if (e.key === 'ArrowRight' || e.key === 'j') setTurn(cur + 1);
    if (e.key === 'ArrowLeft' || e.key === 'k') setTurn(cur - 1);
  });

  const filterBtns = Array.from(document.querySelectorAll('[data-filter]'));
  filterBtns.forEach(btn => btn.addEventListener('click', () => {
    filterBtns.forEach(b => b.classList.remove('on'));
    btn.classList.add('on');
    const mode = btn.dataset.filter;
    cards.forEach(c => {
      const show = mode === 'all'
        || (mode === 'err' && c.dataset.err === '1')
        || (mode === 'key' && c.dataset.key === '1')
        || (mode === 'tools' && c.dataset.tools === '1');
      c.classList.toggle('hidden', !show);
    });
  }));

  const thinkBtn = document.getElementById('toggle-think');
  let thinkOpen = false;
  if (thinkBtn) {
    thinkBtn.addEventListener('click', () => {
      thinkOpen = !thinkOpen;
      document.querySelectorAll('details.think-box').forEach(d => {
        d.open = thinkOpen;
      });
      thinkBtn.textContent = thinkOpen
        ? 'Collapse Thinking'
        : 'Expand All Thinking';
    });
  }

  const promptBtn = document.getElementById('toggle-prompts');
  let promptOpen = false;
  if (promptBtn) {
    promptBtn.addEventListener('click', () => {
      promptOpen = !promptOpen;
      document.querySelectorAll('details.prompt-box').forEach(d => {
        d.open = promptOpen;
      });
      promptBtn.textContent = promptOpen
        ? 'Collapse Prompts'
        : 'Expand All Prompts';
    });
  }

  document.querySelectorAll('tr.sweep').forEach(row => {
    row.addEventListener('click', () => {
      const target = document.getElementById(row.dataset.target);
      if (target) {
        target.style.display = target.style.display === 'none' ? '' : 'none';
      }
    });
  });

  bindLightbox(document);
  setTurn(cur);
})();
"""


def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _encode_frame(png_bytes: bytes, fmt: str) -> str:
    """Encode PNG bytes into a data URI (WebP q=88 by default for compact HTML)."""
    if fmt == 'webp':
        try:
            with Image.open(io.BytesIO(png_bytes)) as img:
                buf = io.BytesIO()
                img.save(buf, format='WEBP', quality=88, method=4)
                b64 = base64.b64encode(buf.getvalue()).decode('ascii')
                return f'data:image/webp;base64,{b64}'
        except Exception:
            pass
    b64 = base64.b64encode(png_bytes).decode('ascii')
    return f'data:image/png;base64,{b64}'


def _collect_turn_frames(
    rec: dict[str, Any], frames_dir: Path | None, fmt: str
) -> list[tuple[str, str]]:
    """Return list of (label, data_uri) for a turn record."""
    out: list[tuple[str, str]] = []
    for c in rec.get('ckpts', []):
        b64 = c.get('frame_b64')
        if b64:
            out.append(
                (c.get('label') or 'ckpt', _encode_frame(base64.b64decode(b64), fmt))
            )
    if rec.get('final_frame_b64'):
        out.append(
            ('final', _encode_frame(base64.b64decode(rec['final_frame_b64']), fmt))
        )
    if out or frames_dir is None or not frames_dir.is_dir():
        return out
    turn = int(rec.get('turn', 0))
    for path in sorted(frames_dir.glob(f't{turn:02d}_*.png')):
        stem = path.stem.split('_', 2)[-1]
        out.append((stem, _encode_frame(path.read_bytes(), fmt)))
    return out


def _parse_state_kv(raw: str | None) -> dict[str, str]:
    """Extract simple key: value string pairs from a Python dict repr."""
    if not raw:
        return {}
    return dict(re.findall(r"'(\w+)':\s*([^,}]+)", raw))


def _build_timeline_data(
    header: dict[str, Any],
    turns: list[dict[str, Any]],
    turn_frames: list[list[tuple[str, int]]],
    frame_uris: list[str],
) -> dict[str, Any]:
    """Reconstruct per-turn spatial snapshots (player, entities, portals, beams)."""
    summary = header.get('initial_summary', '')
    entities: dict[int, dict[str, Any]] = {}
    panels: dict[int, dict[str, Any]] = {}
    beams: dict[int, dict[str, float]] = {}
    portals: dict[str, dict[str, float] | None] = {'blue': None, 'orange': None}

    cur_pos = [0.0, 0.0, 0.0]
    first_line = summary.splitlines()[0] if summary else ''
    pm = _PLAYER_INIT_RE.search(first_line)
    if pm:
        cur_pos = [float(pm.group(1)), float(pm.group(2)), float(pm.group(3))]

    for line in summary.splitlines():
        em = _ENT_INIT_RE.match(line)
        if em:
            mark, cls, name = int(em.group(1)), em.group(2), em.group(3) or ''
            if 'airlock' in name:
                continue
            entities[mark] = {
                'mark': mark,
                'cls': cls,
                'name': name,
                'x': float(em.group(4)),
                'y': float(em.group(5)),
                'z': float(em.group(6)),
                'state': _parse_state_kv(em.group(7)),
            }
            continue
        pnm = _PANEL_INIT_RE.match(line)
        if pnm:
            pid = int(pnm.group(1))
            panels[pid] = {
                'id': pid,
                'kind': pnm.group(2),
                'x': float(pnm.group(3)),
                'y': float(pnm.group(4)),
                'z': float(pnm.group(5)),
            }
            continue
        bm = _BEAM_INIT_RE.match(line)
        if bm:
            bid = int(bm.group(1))
            beams[bid] = {
                'id': bid,
                'x0': float(bm.group(2)),
                'y0': float(bm.group(3)),
                'x1': float(bm.group(5)),
                'y1': float(bm.group(6)),
            }

    # Pick up newly discovered panel coordinates if printed in stdout (egocentric).
    panel_stdout_re = re.compile(
        rf'\((\d+),\s*\'(wall|floor|ceiling|angled)\',\s*'
        rf'\[{_NUM},\s*{_NUM},\s*{_NUM}\]'
    )

    def _snapshot(
        stop: str, frames: list[tuple[str, int]], meta: str
    ) -> dict[str, Any]:
        return {
            'stop': stop,
            'entities': [{**e, 'state': dict(e['state'])} for e in entities.values()],
            'panels': list(panels.values()),
            'beams': [dict(b) for b in beams.values()],
            'portals': {
                k: dict(v) if v is not None else None for k, v in portals.items()
            },
            'frames': [{'label': lbl, 'fid': fid} for lbl, fid in frames],
            'meta': meta,
        }

    path: list[dict[str, float]] = [{'x': cur_pos[0], 'y': cur_pos[1], 'z': cur_pos[2]}]
    snapshots: list[dict[str, Any]] = [_snapshot('INIT', [], summary.strip())]

    for t, t_frames in zip(turns, turn_frames, strict=True):
        diff = t.get('state_diff', '') or ''
        for line in diff.splitlines():
            mm = _MOVE_RE.match(line)
            if mm:
                cur_pos = [float(mm.group(4)), float(mm.group(5)), float(mm.group(6))]
                continue
            ea = _ENT_ADD_RE.match(line)
            if ea:
                mark, cls, name = int(ea.group(1)), ea.group(2), ea.group(3) or ''
                if 'airlock' not in name:
                    entities[mark] = {
                        'mark': mark,
                        'cls': cls,
                        'name': name,
                        'x': float(ea.group(4)),
                        'y': float(ea.group(5)),
                        'z': float(ea.group(6)),
                        'state': _parse_state_kv(ea.group(7)),
                    }
                continue
            emv = _ENT_MOVED_RE.match(line)
            if emv:
                mark = int(emv.group(1))
                if mark in entities:
                    entities[mark]['x'] = float(emv.group(6))
                    entities[mark]['y'] = float(emv.group(7))
                    entities[mark]['z'] = float(emv.group(8))
                continue
            est = _ENT_STATE_RE.match(line)
            if est:
                mark = int(est.group(1))
                if mark in entities:
                    entities[mark]['state'][est.group(3)] = est.group(5)
                continue
            ps = _PORTAL_SET_RE.match(line)
            if ps:
                color = ps.group(1)
                if ps.group(2) == 'True':
                    portals[color] = {
                        'x': float(ps.group(3)),
                        'y': float(ps.group(4)),
                        'z': float(ps.group(5)),
                    }
                else:
                    portals[color] = None
                continue
            pmv = _PORTAL_MOVE_RE.match(line)
            if pmv:
                portals[pmv.group(1)] = {
                    'x': float(pmv.group(5)),
                    'y': float(pmv.group(6)),
                    'z': float(pmv.group(7)),
                }
                continue
            poff = _PORTAL_OFF_RE.match(line)
            if poff:
                portals[poff.group(1)] = None
                continue
            be = _BEAM_END_RE.match(line)
            if be:
                bid = int(be.group(1))
                if bid in beams:
                    beams[bid]['x1'] = float(be.group(5))
                    beams[bid]['y1'] = float(be.group(6))
                continue
            pa = _PANEL_ADD_RE.match(line)
            if pa:
                pid = int(pa.group(1))
                panels[pid] = {
                    'id': pid,
                    'kind': pa.group(2),
                    'x': float(pa.group(3)),
                    'y': float(pa.group(4)),
                    'z': float(pa.group(5)),
                }
                continue
            pns = _PANELS_SEEN_RE.match(line)
            if pns:
                for m in panel_stdout_re.finditer(t.get('stdout', '') or ''):
                    pid = int(m.group(1))
                    if pid not in panels:
                        panels[pid] = {
                            'id': pid,
                            'kind': m.group(2),
                            'x': float(m.group(3)),
                            'y': float(m.group(4)),
                            'z': float(m.group(5)),
                        }

        path.append({'x': cur_pos[0], 'y': cur_pos[1], 'z': cur_pos[2]})
        meta_parts = [diff.strip()] if diff.strip() else []
        if t.get('error_detail'):
            meta_parts.insert(0, f'ERROR: {t["error_detail"]}')
        snapshots.append(
            _snapshot(t.get('stop_reason', ''), t_frames, '\n'.join(meta_parts))
        )

    xs: list[float] = [p['x'] for p in path]
    ys: list[float] = [p['y'] for p in path]
    zs: list[float] = [p['z'] for p in path]
    for s in snapshots:
        for e in s['entities']:
            xs.append(e['x'])
            ys.append(e['y'])
        for pn in s['panels']:
            xs.append(pn['x'])
            ys.append(pn['y'])
        for pt in s['portals'].values():
            if pt is not None:
                xs.append(pt['x'])
                ys.append(pt['y'])

    pad = 96.0
    bounds = {
        'minX': (min(xs) if xs else 0.0) - pad,
        'maxX': (max(xs) if xs else 100.0) + pad,
        'minY': (min(ys) if ys else 0.0) - pad,
        'maxY': (max(ys) if ys else 100.0) + pad,
        'minZ': min(zs) if zs else 0.0,
        'maxZ': max(zs) if zs else 256.0,
    }
    return {
        'bounds': bounds,
        'path': path,
        'snapshots': snapshots,
        'frames': frame_uris,
    }


def _render_token_chart_svg(turns: list[dict[str, Any]]) -> str:
    """Build a stacked bar SVG of cached, uncached prompt, and thinking tokens."""
    if not turns:
        return ''
    w, h = 580.0, 175.0
    pad_l, pad_r, pad_t, pad_b = 46.0, 12.0, 14.0, 26.0
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    totals = [int(t.get('usage', {}).get('total_tokens', 0)) for t in turns]
    max_tok = max(1, max(totals))
    n = len(turns)
    step = plot_w / max(1, n)
    bar_w = max(4.0, min(22.0, step * 0.72))

    parts = [f'<svg class="chart-svg" viewBox="0 0 {int(w)} {int(h)}">']
    for frac in (0.25, 0.5, 0.75, 1.0):
        y = pad_t + plot_h * (1.0 - frac)
        lbl = f'{int(max_tok * frac / 1000)}k'
        parts.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w - pad_r}" y2="{y:.1f}" '
            'stroke="#1d2738" stroke-width="1"/>'
            f'<text x="{pad_l - 5}" y="{y + 3:.1f}" text-anchor="end" '
            f'fill="#7b8ba1" font-size="9.5" font-family="monospace">{lbl}</text>'
        )

    for i, t in enumerate(turns):
        u = t.get('usage', {})
        cached = int(u.get('cached_tokens', 0))
        prompt = int(u.get('prompt_tokens', 0))
        uncached = max(0, prompt - cached)
        think = int(u.get('thinking_tokens', 0))
        x = pad_l + i * step + (step - bar_w) * 0.5

        y_cur = pad_t + plot_h
        for val, col in (
            (cached, '#2a4d7a'),
            (uncached, '#58a6ff'),
            (think, '#c084fc'),
        ):
            bh = (val / max_tok) * plot_h
            if bh > 0.3:
                y_cur -= bh
                parts.append(
                    f'<rect x="{x:.1f}" y="{y_cur:.1f}" width="{bar_w:.1f}" '
                    f'height="{bh:.1f}" fill="{col}">'
                    f'<title>T{t["turn"]:02d}: total={totals[i]:,} '
                    f'(cached={cached:,}, new_in={uncached:,}, think={think:,})'
                    '</title></rect>'
                )
        if n <= 15 or i % 2 == 0 or i == n - 1:
            parts.append(
                f'<text x="{x + bar_w * 0.5:.1f}" y="{h - 8:.1f}" '
                'text-anchor="middle" fill="#8b9bb0" font-size="9" '
                f'font-family="monospace">{t["turn"]}</text>'
            )

    parts.append('</svg>')
    return '\n'.join(parts)


def _turn_milestones(t: dict[str, Any]) -> tuple[list[str], bool]:
    """Return compact milestone icons and whether the turn had key state changes."""
    icons: list[str] = []
    tr = t.get('trace', [])
    diff = t.get('state_diff', '') or ''
    stop = t.get('stop_reason', '')

    if stop == 'SOLVED':
        icons.append('✓')
    elif stop not in ('COMPLETED',):
        icons.append('×')
    if any(a.get('method') == 'shoot' for a in tr):
        icons.append('◎')
    if any(a.get('method') in ('grab', 'place', 'press') for a in tr):
        icons.append('■')
    if sum(1 for a in tr if a.get('method') == 'raycast') >= 4:
        icons.append('⌖')
    if any(a.get('method') in ('save', 'load', 'auto_rollback') for a in tr):
        icons.append('⤺')
    if any(ev.get('kind') == 'tool_call' for ev in t.get('sdk_events', [])):
        icons.append('⚙')

    is_key = bool(
        stop != 'COMPLETED'
        or 'portal.' in diff
        or 'active:' in diff
        or 'powered:' in diff
        or 'pressed:' in diff
        or 'open:' in diff
        or 'held:' in diff
        or '+ entity' in diff
    )
    return icons, is_key


def _render_trace_table(turn_num: int, trace: list[dict[str, Any]]) -> str:
    """Render an action trace table with consecutive raycast/look sweeps collapsed."""
    if not trace:
        return ''
    rows: list[str] = []
    i = 0
    sweep_idx = 0
    while i < len(trace):
        if trace[i].get('method') in _SWEEP_METHODS:
            j = i
            while j < len(trace) and trace[j].get('method') in _SWEEP_METHODS:
                j += 1
            if j - i >= 4:
                sweep_idx += 1
                chunk = trace[i:j]
                cnt = Counter(a.get('method', '') for a in chunk)
                ticks = sum(int(a.get('ticks', 0)) for a in chunk)
                summary = ', '.join(f'{k}×{v}' for k, v in cnt.most_common())
                sid = f'sw-{turn_num}-{sweep_idx}'
                rows.append(
                    f'<tr class="sweep" data-target="{sid}">'
                    f'<td colspan="3">▸ raycast sweep ({_esc(summary)}) '
                    f'— click to expand {len(chunk)} calls</td>'
                    f'<td>{ticks}</td><td>collapsed</td></tr>'
                )
                sub_rows = ''.join(
                    f'<tr><td>{_esc(a.get("method"))}</td>'
                    f'<td>{_esc(a.get("args"))}</td>'
                    f'<td>{"OK" if a.get("ok") else _esc(a.get("code"))}</td>'
                    f'<td>{a.get("ticks", 0)}</td>'
                    f'<td>{_esc(a.get("detail"))}</td></tr>'
                    for a in chunk
                )
                rows.append(
                    f'<tr id="{sid}" style="display:none"><td colspan="5">'
                    f'<table><tbody>{sub_rows}</tbody></table></td></tr>'
                )
                i = j
                continue

        a = trace[i]
        ok = bool(a.get('ok'))
        cls = '' if ok else ' class="fail"'
        ok_s = 'OK' if ok else _esc(a.get('code', 'FAIL'))
        rows.append(
            f'<tr{cls}><td>{_esc(a.get("method"))}</td>'
            f'<td>{_esc(a.get("args"))}</td>'
            f'<td>{ok_s}</td>'
            f'<td>{a.get("ticks", 0)}</td>'
            f'<td>{_esc(a.get("detail"))}</td></tr>'
        )
        i += 1

    return (
        '<table><thead><tr><th>Method</th><th>Args</th><th>Code</th>'
        '<th>Ticks</th><th>Detail</th></tr></thead><tbody>'
        + ''.join(rows)
        + '</tbody></table>'
    )


def _thinking_preview(thinking: str) -> str:
    """Return a clean one-line heading/preview of a turn's thinking block."""
    for line in thinking.splitlines():
        s = line.strip().strip('*# ').strip()
        if s:
            return s[:110] + ('…' if len(s) > 110 else '')
    return ''


def _render_sdk_events(events: list[dict[str, Any]]) -> str:
    """Render chronological AGY SDK brain events when tool calls occurred."""
    tool_calls = [ev for ev in events if ev.get('kind') == 'tool_call']
    if not tool_calls:
        return ''
    parts: list[str] = []
    for ev in events:
        kind = ev.get('kind', '')
        if kind == 'thought':
            txt = str(ev.get('text', '')).strip()
            if txt:
                prev = _esc(_thinking_preview(txt))
                parts.append(
                    f'<details><summary>Thought'
                    f'<span class="think-prev">{prev}</span></summary>'
                    f'<pre>{_esc(txt)}</pre></details>'
                )
        elif kind == 'tool_call':
            args_s = json.dumps(ev.get('args', {}), ensure_ascii=False, indent=2)
            parts.append(
                f'<details open><summary>Tool Call: {_esc(ev.get("name", ""))}'
                f'</summary><pre>{_esc(args_s)}</pre></details>'
            )
        elif kind == 'tool_result':
            err = ev.get('error') or ev.get('exception')
            badge = (
                '<span class="badge err">ERR</span>'
                if err
                else '<span class="badge ok">OK</span>'
            )
            body = err if err else ev.get('result', '')
            parts.append(
                f'<details><summary>Tool Result: {_esc(ev.get("name", ""))} '
                f'{badge}</summary><pre>{_esc(body)}</pre></details>'
            )
    names = ', '.join(str(tc.get('name', '?')) for tc in tool_calls)
    return (
        f'<details class="tool-box"><summary>SDK Tool Calls ({len(tool_calls)}): '
        f'<span class="think-prev">{_esc(names)}</span></summary>'
        + ''.join(parts)
        + '</details>'
    )


def render_html(
    traj_path: Path,
    *,
    frames_dir: Path | None = None,
    scratch_dir: Path | None = None,
    image_format: str = 'webp',
) -> str:
    """Render a JSONL trajectory file into a self-contained interactive HTML report."""
    records = [
        json.loads(line)
        for line in traj_path.read_text(encoding='utf-8').splitlines()
        if line.strip()
    ]
    header = next((r for r in records if r.get('type') == 'header'), {})
    summary = next((r for r in records if r.get('type') == 'summary'), {})
    turns = [r for r in records if r.get('type') == 'turn']

    if frames_dir is None:
        cand = traj_path.parent / 'frames'
        if cand.is_dir():
            frames_dir = cand
    if scratch_dir is None:
        cand = traj_path.parent / 'agent' / 'scratch'
        if cand.is_dir():
            scratch_dir = cand

    frame_uris: list[str] = []
    turn_frames: list[list[tuple[str, int]]] = []
    for t in turns:
        refs: list[tuple[str, int]] = []
        for lbl, uri in _collect_turn_frames(t, frames_dir, image_format):
            fid = len(frame_uris)
            frame_uris.append(uri)
            refs.append((lbl, fid))
        turn_frames.append(refs)
    timeline = _build_timeline_data(header, turns, turn_frames, frame_uris)

    stop = summary.get('stop_reason', 'UNKNOWN')
    ledger = summary.get('ledger', {})
    tickrate = float(header.get('physics', {}).get('tickrate') or 60.0)
    tot_ticks = int(ledger.get('total_ticks', 0))
    tot_tokens = sum(int(t.get('usage', {}).get('total_tokens', 0)) for t in turns)
    prompt_tokens = sum(int(t.get('usage', {}).get('prompt_tokens', 0)) for t in turns)
    think_tokens = sum(int(t.get('usage', {}).get('thinking_tokens', 0)) for t in turns)
    cached_tokens = sum(int(t.get('usage', {}).get('cached_tokens', 0)) for t in turns)
    cache_pct = (100.0 * cached_tokens / prompt_tokens) if prompt_tokens else 0.0
    badge_cls = 'ok' if stop == 'SOLVED' else 'err'

    method_counts: Counter[str] = Counter()
    err_counts: Counter[str] = Counter()
    for t in turns:
        for a in t.get('trace', []):
            m = str(a.get('method', ''))
            method_counts[m] += 1
            if not a.get('ok'):
                err_counts[f'{m}:{a.get("code", "FAIL")}'] += 1

    action_pills = ''.join(
        f'<span class="pill">{_esc(m)} <strong>{c}</strong></span>'
        for m, c in method_counts.most_common()
    )
    err_pills = ''.join(
        f'<span class="pill err">{_esc(k)} <strong>×{c}</strong></span>'
        for k, c in err_counts.most_common()
    )

    rail_chips = ['<button class="tchip" data-turn="0">T00</button>']
    turn_cards: list[str] = []
    default_open_think = len(turns) <= 6

    for t, t_frames in zip(turns, turn_frames, strict=True):
        tnum = int(t.get('turn', 0))
        tstop = str(t.get('stop_reason', ''))
        tcls = (
            'ok'
            if tstop == 'SOLVED'
            else 'mid'
            if tstop == 'COMPLETED'
            else 'warn'
            if tstop == 'DIED_ROLLBACK'
            else 'err'
        )
        icons, is_key = _turn_milestones(t)
        icon_s = f'<span>{"".join(icons)}</span>' if icons else ''
        rail_chips.append(
            f'<button class="tchip {tcls}" data-turn="{tnum}" '
            f'title="Turn {tnum:02d}: {_esc(tstop)}">T{tnum:02d}{icon_s}</button>'
        )

        usage = t.get('usage', {})
        t_led = t.get('ledger', {})
        err_line = ''
        if t.get('error_detail'):
            ln = f' (line {t["stopped_at_line"]})' if t.get('stopped_at_line') else ''
            err_line = (
                f'<div class="err-banner">{_esc(tstop)}{ln}: '
                f'{_esc(t["error_detail"])}</div>'
            )

        trace_tbl = _render_trace_table(tnum, t.get('trace', []))
        frames_html = ''
        if t_frames:
            items = ''.join(
                f'<div class="frame" data-fid="{fid}" '
                f'data-cap="T{tnum:02d} · {_esc(lbl)}">'
                f'<img data-fid="{fid}" alt="{_esc(lbl)}" loading="lazy"/>'
                f'<div class="cap">{_esc(lbl)}</div></div>'
                for lbl, fid in t_frames
            )
            frames_html = f'<div class="frames-grid">{items}</div>'

        prompt_text = t.get('prompt_text', '') or ''
        prompt_block = ''
        if prompt_text:
            prompt_block = (
                f'<details class="prompt-box"><summary>'
                f'Prompt Sent to Model ({len(prompt_text):,} chars)</summary>'
                f'<pre>{_esc(prompt_text)}</pre></details>'
            )

        sdk_events = t.get('sdk_events', []) or []
        tools_block = _render_sdk_events(sdk_events)
        has_tools = (
            '1' if any(ev.get('kind') == 'tool_call' for ev in sdk_events) else '0'
        )

        thinking = t.get('thinking', '') or ''
        thinking_block = ''
        if thinking:
            prev = _esc(_thinking_preview(thinking))
            open_attr = ' open' if default_open_think else ''
            thinking_block = (
                f'<details class="think-box"{open_attr}><summary>'
                f'Thinking ({int(usage.get("thinking_tokens", 0)):,} tok)'
                f'<span class="think-prev">{prev}</span></summary>'
                f'<pre>{_esc(thinking)}</pre></details>'
            )

        stdout_block = (
            '<details><summary>Stdout</summary>'
            f'<pre>{_esc(t.get("stdout", ""))}</pre></details>'
            if t.get('stdout')
            else ''
        )
        diff_block = (
            '<details open><summary>State Diff</summary>'
            f'<pre>{_esc(t.get("state_diff", ""))}</pre></details>'
            if t.get('state_diff')
            else ''
        )
        code_block = (
            '<details open><summary>bendycode</summary>'
            f'<pre>{_esc(t.get("code", ""))}</pre></details>'
        )

        has_err = '1' if tstop not in ('COMPLETED', 'SOLVED') else '0'
        key_flag = '1' if is_key else '0'
        turn_cards.append(
            f'<div class="card" id="turn-{tnum}" data-turn="{tnum}" '
            f'data-err="{has_err}" data-key="{key_flag}" data-tools="{has_tools}">'
            f'<div class="card-hdr">'
            f'<div><strong>Turn {tnum:02d}</strong> '
            f'<span class="badge {tcls}">{_esc(tstop)}</span></div>'
            f'<div class="meta">acts={len(t.get("trace", []))} '
            f'(cum={t_led.get("total_actions", 0)}) · '
            f'ticks={t_led.get("total_ticks", 0)} · '
            f'rollbacks={t_led.get("rollbacks_used", 0)} · '
            f'tokens={int(usage.get("total_tokens", 0)):,} '
            f'(think={int(usage.get("thinking_tokens", 0)):,}, '
            f'cached={int(usage.get("cached_tokens", 0)):,})</div></div>'
            f'{err_line}{prompt_block}{tools_block}{thinking_block}{code_block}'
            f'{trace_tbl}{stdout_block}{diff_block}{frames_html}</div>'
        )

    sys_prompt = header.get('system_prompt', '') or ''
    sys_prompt_html = (
        '<div class="panel" style="margin-bottom:14px">'
        f'<details><summary>System Prompt ({len(sys_prompt):,} chars)</summary>'
        f'<pre>{_esc(sys_prompt)}</pre></details></div>'
        if sys_prompt
        else ''
    )

    scratch_html = ''
    if scratch_dir is not None and scratch_dir.is_dir():
        notes = []
        for p in sorted(scratch_dir.glob('*')):
            if p.is_file():
                body = p.read_text(encoding='utf-8', errors='replace')
                notes.append(f'<strong>{_esc(p.name)}</strong><pre>{_esc(body)}</pre>')
        if notes:
            scratch_html = (
                '<div class="panel" style="margin-bottom:14px">'
                '<h3>Agent Scratchpad</h3>' + ''.join(notes) + '</div>'
            )

    token_chart = _render_token_chart_svg(turns)
    data_json = json.dumps(timeline, separators=(',', ':')).replace('</', '<\\/')

    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<title>TestChamber: {_esc(header.get("map_name", ""))}</title>'
        f'<style>{_CSS}</style></head><body><div class="wrap">'
        f'<h1>TestChamber Trajectory <span class="badge {badge_cls}">'
        f'{_esc(stop)}</span></h1>'
        f'<div class="sub">map={_esc(header.get("map_name", ""))} · '
        f'obs_mode={_esc(header.get("obs_mode", ""))} · '
        f'max_turns={header.get("max_turns", "")} · '
        f'max_rollbacks={header.get("max_rollbacks", "")} · '
        f'source={_esc(traj_path.name)}</div>'
        '<div class="kpis">'
        f'<div class="kpi"><div class="k">Turns</div>'
        f'<div class="v">{summary.get("turns", len(turns))}</div>'
        f'<div class="s">cap {header.get("max_turns", "?")}</div></div>'
        f'<div class="kpi"><div class="k">Actions</div>'
        f'<div class="v">{ledger.get("total_actions", 0):,}</div>'
        f'<div class="s">{sum(len(f) for f in turn_frames)} frames</div></div>'
        f'<div class="kpi"><div class="k">Engine Ticks</div>'
        f'<div class="v">{tot_ticks:,}</div>'
        f'<div class="s">~{tot_ticks / tickrate:.1f}s in-game</div></div>'
        f'<div class="kpi"><div class="k">Rollbacks</div>'
        f'<div class="v">{ledger.get("rollbacks_used", 0)}</div>'
        f'<div class="s">budget {ledger.get("max_rollbacks", "?")}</div></div>'
        f'<div class="kpi"><div class="k">Total Tokens</div>'
        f'<div class="v">{tot_tokens:,}</div>'
        f'<div class="s">{cache_pct:.1f}% prompt cached</div></div>'
        f'<div class="kpi"><div class="k">Thinking Tokens</div>'
        f'<div class="v">{think_tokens:,}</div>'
        f'<div class="s">{(100.0 * think_tokens / max(1, tot_tokens)):.1f}% of total'
        '</div></div>'
        '</div>'
        f'<div class="pills">{action_pills}{err_pills}</div>'
        '<div class="rail-wrap">'
        '<h3>Timeline Rail (click to scrub · ←/→ or j/k to step · ◎ portal · '
        '■ manip · ⌖ raycast sweep · ⤺ save/load · ⚙ tool call · × error)</h3>'
        f'<div class="rail">{"".join(rail_chips)}</div></div>'
        '<div class="dash">'
        '<div class="panel">'
        '<h3>Interactive Spatial Map (Z-Elevation Path · Live Portals · Entities)</h3>'
        '<div class="scrub-bar">'
        '<button class="btn" id="play-btn">Play</button>'
        f'<input id="turn-slider" type="range" min="0" max="{len(turns)}" '
        f'value="{len(turns)}"/>'
        '<span class="meta" id="turn-label"></span></div>'
        '<svg id="map-svg" class="map-svg" viewBox="0 0 620 460"></svg>'
        '<div class="legend">'
        '<span><i class="dot" style="background:#f59e0b"></i>low Z</span>'
        '<span><i class="dot" style="background:#38bdf8"></i>high Z</span>'
        '<span><i class="dot" style="background:#f0c674"></i>cube</span>'
        '<span><i class="dot" style="background:#3fb950"></i>button</span>'
        '<span><i class="dot" style="background:#ff7b72"></i>laser</span>'
        '<span><i class="dot" style="background:#c084fc"></i>catcher</span>'
        '<span><i class="dot" style="background:#39d0d8"></i>fizzler</span>'
        '<span><i class="dot" style="background:#38a6ff"></i>Pb</span>'
        '<span><i class="dot" style="background:#ff8c38"></i>Po</span>'
        '<span><i class="dot" style="background:#d0dae6"></i>panel</span>'
        '</div></div>'
        '<div class="panel">'
        '<h3>Token &amp; Thinking Curve per Turn</h3>'
        f'{token_chart}'
        '<div class="legend" style="margin-bottom:12px">'
        '<span><i class="dot" style="background:#2a4d7a"></i>cached prompt</span>'
        '<span><i class="dot" style="background:#58a6ff"></i>new input</span>'
        '<span><i class="dot" style="background:#c084fc"></i>thinking</span></div>'
        '<h3>Selected Turn View &amp; Diff</h3>'
        '<div id="stage-frames" class="stage-frames"></div>'
        '<div id="stage-meta" class="stage-meta"></div>'
        '</div></div>'
        f'{sys_prompt_html}{scratch_html}'
        '<div class="toolbar">'
        '<button class="btn on" data-filter="all">All Turns</button>'
        '<button class="btn" data-filter="key">Key State Changes</button>'
        '<button class="btn" data-filter="err">Errors Only</button>'
        '<button class="btn" data-filter="tools">Tool Calls</button>'
        '<button class="btn" id="toggle-think">Expand All Thinking</button>'
        '<button class="btn" id="toggle-prompts">Expand All Prompts</button>'
        '</div>' + '\n'.join(turn_cards) + '</div>'
        '<div id="lightbox" class="lightbox">'
        '<img id="lb-img" alt="zoomed frame"/><div id="lb-cap" class="lb-cap"></div>'
        '</div>'
        f'<script>window.__TC_DATA__={data_json};</script>'
        f'<script>{_JS}</script></body></html>\n'
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entry point to render a .trajectory file to interactive HTML."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trajectory', type=Path, help='input JSONL .trajectory file')
    parser.add_argument('-o', '--output', type=Path, default=None, help='output .html')
    parser.add_argument('--frames-dir', type=Path, default=None, help='frames dir')
    parser.add_argument('--scratch-dir', type=Path, default=None, help='scratch dir')
    parser.add_argument(
        '--format',
        choices=('webp', 'png'),
        default='webp',
        help='embedded screenshot encoding (default: webp for compact HTML)',
    )
    args = parser.parse_args(argv)

    out_path = args.output or args.trajectory.with_suffix('.trajectory.html')
    html_text = render_html(
        args.trajectory,
        frames_dir=args.frames_dir,
        scratch_dir=args.scratch_dir,
        image_format=args.format,
    )
    out_path.write_text(html_text, encoding='utf-8')
    print(f'Wrote {out_path} ({len(html_text):,} bytes)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
