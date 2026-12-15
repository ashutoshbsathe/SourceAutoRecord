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
