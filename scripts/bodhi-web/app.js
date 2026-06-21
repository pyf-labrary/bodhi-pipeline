/* BODHI Dashboard SPA · vanilla JS + Tailwind
   路由：hash-based。视图函数返回 HTML string，由 main 容器替换。 */

// ── 工具 ───────────────────────────────────────────────────────
const $ = (sel) => document.querySelector(sel);
const h = (tag, props = {}, ...children) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') el.className = v;
    else if (k === 'style') { if (typeof v === 'string') el.style.cssText = v; else Object.assign(el.style, v); }
    else if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
};
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtCny = (n) => '¥' + (Number(n) || 0).toFixed(2);
const fmtDate = (ts) => ts ? ts.slice(0, 16).replace('T', ' ') : '—';

async function api(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path} → ${r.status}`);
  return r.json();
}
async function apiPost(path, body) {
  const r = await fetch(path, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) });
  return r.json();
}
async function apiPatch(path, body) {
  const r = await fetch(path, { method: 'PATCH', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) });
  return r.json();
}

const mediaUrl = (rel) => rel ? `/media/${rel.split('/').map(encodeURIComponent).join('/')}` : '';
const thumbUrl = (rel, size='sm') => rel ? `/thumb/${size}/${rel.split('/').map(encodeURIComponent).join('/')}` : '';

// 全局单音轨：同一时刻只允许一个音频播放——某 audio 一 play 就暂停其余所有 audio
// （系列包装卡片 + cue modal、声音 tab 的 MX/配音/音效 通吃）。play 事件不冒泡，用
// 捕获相 listener 在 document 上接。整个 SPA 只注册一次。
document.addEventListener('play', (e) => {
  const el = e.target;
  if (!el || el.tagName !== 'AUDIO') return;
  document.querySelectorAll('audio').forEach(a => { if (a !== el && !a.paused) a.pause(); });
}, true);

// rw 是常量（进程启动时决定），缓存避免每开 modal / 每次编辑都打一次 /api/rw
let _rwCache = null;
async function getRw() {
  if (_rwCache == null) {
    try { _rwCache = !!(await api('/api/rw')).rw; } catch { _rwCache = false; }
  }
  return _rwCache;
}

// 剧集清单极少变（episodes.json 手改）；整会话缓存，避免每个 view 各拉一次
// （auto-refresh 每 10s 一轮时尤甚）。与 _rwCache / _refAssetsCache 同模式，硬刷新即更新。
let _seriesCache = null;
async function getSeries() {
  if (!_seriesCache) {
    try { _seriesCache = (await api('/api/series')).episodes || []; } catch { _seriesCache = []; }
  }
  return _seriesCache;
}

// shot 详情卡缩略图：选中 take strip > 首条 take strip > first-frame
function shotPreviewSrc(s) {
  const sel = s.selected ? s.takes.find(t => t.take === s.selected.take) : null;
  return (sel?.strip) || (s.takes[0]?.strip) || s.first_frame?.path || null;
}

// ── Lightbox 全屏图片查看 ─────────────────────────────────────
// 用法 1：openLightbox('path/to/img.png', '可选 caption')
// 用法 2：openLightbox([{src, caption}, ...], 当前 index)
let _lbState = null;
function openLightbox(images, startIdx = 0, caption = '') {
  if (typeof images === 'string') {
    images = [{ src: images, caption: caption || '' }];
    startIdx = 0;
  }
  _lbState = { images, idx: startIdx };
  renderLightbox();
}
function renderLightbox() {
  const lb = document.getElementById('lightbox-root');
  lb.innerHTML = '';
  if (!_lbState) return;
  const { images, idx } = _lbState;
  const cur = images[idx];
  const hasMulti = images.length > 1;
  if (_lbState.scale == null) Object.assign(_lbState, { scale: 1, tx: 0, ty: 0 });
  const overlay = h('div', { class:'lightbox', onclick: closeLightbox });
  const img = h('img', { class: 'lightbox-img', src: mediaUrl(cur.src) });
  const zlabel = h('span', { class:'lightbox-zoom-label' }, '100%');
  const apply = () => {
    img.style.transform = `translate(${_lbState.tx}px, ${_lbState.ty}px) scale(${_lbState.scale})`;
    img.style.cursor = _lbState.scale > 1 ? 'grab' : 'zoom-out';
    zlabel.textContent = Math.round(_lbState.scale * 100) + '%';
  };
  const setZoom = (s) => {
    _lbState.scale = Math.min(2, Math.max(0.5, Math.round(s * 100) / 100));
    if (_lbState.scale === 1) { _lbState.tx = 0; _lbState.ty = 0; }
    apply();
  };
  // 放大后拖拽平移；点击（未拖动）：放大态→复位 100%，原始态→关闭
  let drag = null, moved = 0;
  img.addEventListener('mousedown', (e) => {
    if (_lbState.scale <= 1) return;
    e.preventDefault();
    drag = { x: e.clientX, y: e.clientY, tx: _lbState.tx, ty: _lbState.ty };
    moved = 0;
    img.style.transition = 'none';
    img.style.cursor = 'grabbing';
  });
  overlay.addEventListener('mousemove', (e) => {
    if (!drag) return;
    moved = Math.max(moved, Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y));
    _lbState.tx = drag.tx + (e.clientX - drag.x);
    _lbState.ty = drag.ty + (e.clientY - drag.y);
    apply();
  });
  overlay.addEventListener('mouseup', () => {
    if (drag) { drag = null; img.style.transition = ''; apply(); }
  });
  overlay.addEventListener('wheel', (e) => {
    e.preventDefault();
    setZoom(_lbState.scale * (e.deltaY < 0 ? 1.1 : 1 / 1.1));
  }, { passive: false });
  img.addEventListener('click', (e) => {
    e.stopPropagation();
    if (moved > 5) { moved = 0; return; }
    if (_lbState.scale !== 1) setZoom(1);
    else closeLightbox();
  });
  apply();
  overlay.append(img);
  overlay.append(
    h('div', { class:'lightbox-zoom', onclick: (e) => e.stopPropagation() },
      h('button', { title:'缩小', onclick: () => setZoom(_lbState.scale - 0.25) }, '−'),
      zlabel,
      h('button', { title:'放大（最大 200%）', onclick: () => setZoom(_lbState.scale + 0.25) }, '＋'),
    )
  );
  overlay.append(
    h('div', { class:'lightbox-close', onclick: (e) => { e.stopPropagation(); closeLightbox(); } }, '×')
  );
  if (hasMulti) {
    overlay.append(
      h('div', {
        class:'lightbox-nav prev',
        onclick: (e) => { e.stopPropagation(); Object.assign(_lbState, { idx: (idx - 1 + images.length) % images.length, scale: 1, tx: 0, ty: 0 }); renderLightbox(); }
      }, '‹'),
      h('div', {
        class:'lightbox-nav next',
        onclick: (e) => { e.stopPropagation(); Object.assign(_lbState, { idx: (idx + 1) % images.length, scale: 1, tx: 0, ty: 0 }); renderLightbox(); }
      }, '›'),
    );
  }
  overlay.append(
    h('div', { class:'lightbox-meta', onclick: (e) => e.stopPropagation() },
      hasMulti && h('span', {}, `${idx+1} / ${images.length}`),
      cur.caption && h('span', {}, cur.caption),
      h('a', { href: mediaUrl(cur.src), target:'_blank', title:'在新标签打开原图' }, '原图 ↗'),
    )
  );
  lb.append(overlay);
}
function closeLightbox() {
  _lbState = null;
  const lb = document.getElementById('lightbox-root');
  if (lb) lb.innerHTML = '';
}
// ESC 关闭 + 左右切换
window.addEventListener('keydown', (e) => {
  if (!_lbState) return;
  // 抢在 modal 的 ESC 监听之前消费：lightbox 开着时 ESC 只关 lightbox，退回底层 modal
  if (e.key === 'Escape') { e.stopImmediatePropagation(); closeLightbox(); }
  else if (e.key === 'ArrowLeft' && _lbState.images.length > 1) {
    Object.assign(_lbState, { idx: (_lbState.idx - 1 + _lbState.images.length) % _lbState.images.length, scale: 1, tx: 0, ty: 0 });
    renderLightbox();
  } else if (e.key === 'ArrowRight' && _lbState.images.length > 1) {
    Object.assign(_lbState, { idx: (_lbState.idx + 1) % _lbState.images.length, scale: 1, tx: 0, ty: 0 });
    renderLightbox();
  }
});

// 参考图选择器 ESC 关闭（优先于 lightbox / modal）
window.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  const pr = document.getElementById('picker-root');
  if (pr && pr.firstChild) { e.preventDefault(); e.stopPropagation(); pr.innerHTML = ''; }
}, true);  // capture：抢在 modal/lightbox 的冒泡监听之前处理

// 给 <img> 加 zoomable + click 打开 lightbox
function zoomImg(props, src, caption='') {
  return h('img', {
    ...props,
    src: thumbUrl(src, props['data-size'] || 'md'),
    class: (props.class || '') + ' zoomable',
    onclick: (e) => { e.stopPropagation(); openLightbox(src, 0, caption); },
  });
}

// 极简 Markdown → HTML（不引依赖）。支持：标题/列表/引用/粗体/行内代码/代码块/管道表格
function md(text) {
  if (!text) return '';
  // 提前抽出 fenced code block，避免里面的特殊字符被进一步处理
  const codeBlocks = [];
  text = text.replace(/```(\w*)\n?([\s\S]*?)```/g, (m, lang, c) => {
    codeBlocks.push(`<pre><code>${esc(c.replace(/\n$/, ''))}</code></pre>`);
    return ` CODE${codeBlocks.length - 1} `;
  });
  text = esc(text);
  // 标题
  text = text.replace(/^### (.+)$/gm, '<h3>$1</h3>');
  text = text.replace(/^## (.+)$/gm, '<h2>$1</h2>');
  text = text.replace(/^# (.+)$/gm, '<h1>$1</h1>');
  // 粗体 / 行内代码
  text = text.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  text = text.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  // 引用
  text = text.replace(/^&gt; (.+)$/gm, '<blockquote>$1</blockquote>');
  // 管道表格：
  //   | h1 | h2 |
  //   |---|---|
  //   | a | b |
  text = text.replace(/(^\|[^\n]+\|\n\|[\s\-:|]+\|\n(?:\|[^\n]*\|\n?)+)/gm, (m) => {
    const lines = m.trim().split('\n');
    const header = lines[0].slice(1, -1).split('|').map(c => c.trim());
    const rows = lines.slice(2).map(l => l.slice(1, -1).split('|').map(c => c.trim()));
    const thead = '<thead><tr>' + header.map(c => `<th>${c}</th>`).join('') + '</tr></thead>';
    const tbody = '<tbody>' + rows.map(r => '<tr>' + r.map(c => `<td>${c}</td>`).join('') + '</tr>').join('') + '</tbody>';
    return `<table>${thead}${tbody}</table>`;
  });
  // 列表
  text = text.replace(/((?:^- .+\n?)+)/gm, (m) => {
    const items = m.trim().split('\n').map(l => `<li>${l.slice(2)}</li>`).join('');
    return `<ul>${items}</ul>`;
  });
  text = text.replace(/((?:^\d+\. .+\n?)+)/gm, (m) => {
    const items = m.trim().split('\n').map(l => `<li>${l.replace(/^\d+\. /, '')}</li>`).join('');
    return `<ol>${items}</ol>`;
  });
  // 段落
  text = text.split(/\n{2,}/).map(p => {
    p = p.trim();
    if (!p) return '';
    if (/^<(h\d|ul|ol|pre|blockquote|table)/.test(p)) return p;
    if (/^ CODE\d+ $/.test(p)) return p;
    return `<p>${p.replace(/\n/g, '<br>')}</p>`;
  }).join('\n');
  // 还原代码块
  text = text.replace(/ CODE(\d+) /g, (m, i) => codeBlocks[+i]);
  return text;
}

// ── 路由 ───────────────────────────────────────────────────────
const routes = [
  { hash: '#/',                  view: viewDashboard,  label: '仪表盘',    icon: '◉' },
  { hash: '#/shots',             view: viewShots,      label: '镜次面板',  icon: '▦' },
  { hash: '#/script',            view: viewScript,     label: '剧情 / 分镜', icon: '✎' },
  { hash: '#/continuity',        view: viewContinuity, label: '场记 / 一致性', icon: '⚐' },
  { hash: '#/characters',        view: viewCharacters, label: '角色',      icon: '☺' },
  { hash: '#/scenes',            view: viewAssetList,  label: '场景',      icon: '⌂', param: 'scenes' },
  { hash: '#/props',             view: viewAssetList,  label: '道具',      icon: '◇', param: 'props' },
  { hash: '#/packaging',         view: viewPackaging,  label: '系列包装',  icon: '❖' },
  { hash: '#/audio',             view: viewAudio,      label: '声音',      icon: '♪' },
  { hash: '#/budget',            view: viewBudget,     label: '预算',      icon: '¥' },
  { hash: '#/progress',          view: viewProgress,   label: '进度 / 健康', icon: '⊙' },
  { hash: '#/events',            view: viewEvents,     label: '活动时间线', icon: '⏱' },
  { hash: '#/runs',              view: viewRuns,       label: '运行日志',  icon: '≡' },
];

function renderNav() {
  const nav = $('#nav');
  nav.innerHTML = '';
  const cur = location.hash || '#/';
  // 镜次面板默认带 E01；剧情视图选择题
  const adjust = (h) => h === '#/shots' ? '#/shots/E01' : h === '#/script' ? '#/script/E01' : h;
  for (const r of routes) {
    const target = adjust(r.hash);
    const active = cur.startsWith(r.hash.replace(/\/$/, ''));
    const link = h('a', {
      class: 'nav-link' + (active ? ' active' : ''),
      href: target,
    },
      h('span', {class:'w-4 text-center'}, r.icon),
      h('span', {}, r.label),
    );
    nav.append(link);
  }
}

// ── 滚动位置记忆（按 hash 持久化到 sessionStorage）─────────────────
// 整页刷新（F5）会丢失内部 #main 的 scrollTop（浏览器只恢复 window 级），且 SPA 内容是
// 异步渲染的；故自存自恢复：用户滚动→存，route() 渲染完→按当前 hash 读回。一并覆盖
// 整页刷新 / 手动 ↻ / auto-refresh / 同 hash 重渲；切到没记录的新页则回顶部。
let _restoringScroll = false;
const _scrollKey = () => 'bodhi:scroll:' + (location.hash || '#/');
function saveScroll() {
  const m = $('#main');
  if (m && !_restoringScroll) { try { sessionStorage.setItem(_scrollKey(), String(m.scrollTop)); } catch {} }
}
function restoreScroll() {
  const m = $('#main');
  if (!m) return;
  const v = sessionStorage.getItem(_scrollKey());
  m.scrollTop = v ? (parseInt(v, 10) || 0) : 0;
}

async function route() {
  renderNav();
  const main = $('#main');
  _restoringScroll = true;  // 重建期间屏蔽 scroll→save（innerHTML 清空会触发 scrollTop=0）
  main.innerHTML = '<div class="text-ink-400 text-sm">loading…</div>';
  const hash = location.hash || '#/';
  const path = hash.split('?')[0];
  // 找最长匹配前缀（query 不参与匹配）
  let matched = null;
  for (const r of routes.slice().sort((a,b)=>b.hash.length-a.hash.length)) {
    if (path === r.hash || path.startsWith(r.hash + '/')) {
      matched = r;
      break;
    }
  }
  if (!matched) matched = routes[0];
  try {
    await matched.view(main, hash, matched.param);
  } catch (e) {
    main.innerHTML = `<div class="text-red-500">Error: ${esc(e.message)}</div>`;
    console.error(e);
  }
  restoreScroll();  // 按当前 hash 恢复（无记录→回顶）；整页刷新 / 重渲 / 切页都走这
  requestAnimationFrame(() => { _restoringScroll = false; });  // 等本帧布局稳定再放开保存
}

// ── MX cue 详情 modal：A/B 候选 · 简介说明 · 历史版本（含 legacy）──
function openMxModal(m) {
  $('#modal-root').innerHTML = '';
  const modal = h('div', {class:'modal-overlay', onclick: closeModal});
  const card = h('div', {class:'modal-card p-6 space-y-5', onclick: (e)=>e.stopPropagation()});

  const versions = (m.versions || []).slice();  // 后端已按 version 降序
  const isLegacy = (tool) => /vertex|lyria/i.test(tool || '');
  const toolBadge = (tool) => h('span', {
    class:'text-xs px-1.5 py-0.5 rounded ' + (isLegacy(tool)
      ? 'bg-ink-100 dark:bg-ink-800 text-ink-400'
      : 'bg-gold-500/10 text-gold-600 dark:text-gold-400')},
    isLegacy(tool) ? 'Lyria · legacy' : (tool || 'suno'));

  const verRow = (v) => h('div', {class:'rounded-lg border p-3 space-y-1.5 ' + (v.published
      ? 'border-gold-500/60 bg-gold-500/5'
      : 'border-ink-200 dark:border-ink-800')},
    h('div', {class:'flex items-center gap-2 flex-wrap'},
      h('span', {class:'font-mono text-xs px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500'},
        'v' + String(v.version).padStart(3,'0')),
      toolBadge(v.tool),
      v.published ? h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-green-500/15 text-green-600 dark:text-green-400'}, '★ 当前 published') : null,
      h('span', {class:'text-xs text-ink-400 ml-auto'},
        [v.cost_cny != null ? fmtCny(v.cost_cny) : null, fmtDate(v.ts)].filter(Boolean).join(' · ')),
    ),
    v.note ? h('div', {class:'text-xs text-ink-500'}, v.note) : null,
    // cue 实际采用的窗口（短）
    v.path
      ? h('div', {class:'flex items-center gap-2'},
          h('span', {class:'text-[10px] px-1 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500 shrink-0'}, '窗口'),
          h('audio', {controls:'', preload:'none', class:'flex-1 min-w-0 h-9', src: mediaUrl(v.path)}))
      : h('div', {class:'text-xs text-red-500'}, '文件缺失'),
    // 全片（Suno 整曲，来自 packaging）
    v.full_path
      ? h('div', {class:'flex items-center gap-2'},
          h('span', {class:'text-[10px] px-1 py-0.5 rounded bg-gold-500/10 text-gold-600 dark:text-gold-400 shrink-0'}, '全片'),
          h('audio', {controls:'', preload:'none', class:'flex-1 min-w-0 h-9', src: mediaUrl(v.full_path)}))
      : null,
  );

  // A/B：按 note 里【首个】「候选A/候选B」标签归类，取最新（降序 find）。
  // 不能用 presence（/候选B/），因 A 版 note 常含「与候选B同次 gen」交叉引用会误判成 B（撞车）。
  const candAB = (v) => { const m = /候选\s*([AB])/.exec(v.note || ''); return m ? m[1] : null; };
  const aV = versions.find(v => candAB(v) === 'A');
  const bV = versions.find(v => candAB(v) === 'B');
  // 历史版本：剔除当前 published 与当前 A/B 候选（这些已在上方单列，不算"历史"）
  const curVers = new Set([aV, bV].filter(Boolean).map(v => v.version));
  const history = versions.filter(v => !v.published && !curVers.has(v.version));
  const abCol = (label, v) => h('div', {class:'space-y-1'},
    h('div', {class:'text-sm font-medium'}, label + (v && v.published ? ' ★' : '')),
    v ? verRow(v) : h('div', {class:'text-xs text-ink-400 border border-dashed border-ink-300 dark:border-ink-700 rounded-lg p-3'}, '暂无'),
  );

  card.append(...[
    h('div', {class:'flex items-start justify-between gap-3'},
      h('div', {class:'flex items-center gap-2 flex-wrap'},
        h('h3', {class:'text-lg font-semibold tracking-tight', title: m.cue}, m.label || m.cue),
        h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500'},
          m.category === 'scene' ? '场景氛围' : '整篇主题'),
      ),
      h('button', {class:'text-ink-400 hover:text-ink-700 dark:hover:text-ink-200 text-2xl leading-none shrink-0', onClick: closeModal}, '×'),
    ),
    // 简介说明
    (m.desc || m.spec_note || m.style) ? h('div', {class:'space-y-2'},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400'}, '简介说明'),
      m.desc ? h('div', {class:'text-sm text-ink-600 dark:text-ink-300'}, m.desc) : null,
      m.spec_note ? h('div', {class:'text-xs text-ink-500 leading-relaxed'}, m.spec_note) : null,
      m.style ? h('details', {class:'text-xs'},
        h('summary', {class:'cursor-pointer text-ink-400 hover:text-ink-600'}, '风格 tags'),
        h('div', {class:'font-mono text-ink-400 bg-ink-50 dark:bg-ink-800 rounded p-2 mt-1'}, m.style)) : null,
    ) : null,
    // A/B 候选
    (aV || bV) ? h('div', {class:'space-y-2'},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400'}, 'A / B 候选'),
      h('div', {class:'grid grid-cols-1 md:grid-cols-2 gap-3'}, abCol('候选 A', aV), abCol('候选 B', bV)),
    ) : null,
    // 历史版本（剔除当前 published + 当前 A/B 候选，只留被取代的旧版，含 legacy）
    h('div', {class:'space-y-2'},
      h('div', {class:'flex items-baseline gap-2'},
        h('div', {class:'text-xs uppercase tracking-wide text-ink-400'}, '历史版本 · 含 legacy'),
        h('span', {class:'text-xs text-ink-400'}, history.length + ' 版'),
      ),
      history.length
        ? h('div', {class:'space-y-2 max-h-[42vh] overflow-y-auto pr-1'}, ...history.map(verRow))
        : h('div', {class:'text-xs text-ink-400'}, '（无更早版本，仅当前 A/B）'),
    ),
  ].filter(Boolean));

  modal.append(card);
  $('#modal-root').append(modal);
  bindModalKeys((e) => { if (e.key === 'Escape') closeModal(); });
}

// ── 试听样本 modal：本次 gen 全部结果（CLI 一次出两首 A/B × 全曲 + 30s 高潮）+ 乐器配方 ──
function openAuditionModal(a) {
  $('#modal-root').innerHTML = '';
  const modal = h('div', {class:'modal-overlay', onclick: closeModal});
  const card = h('div', {class:'modal-card p-6 space-y-5', onclick: (e)=>e.stopPropagation()});

  const playerRow = (v) => h('div', {class:'flex items-center gap-2'},
    h('span', {class:'text-[10px] px-1 py-0.5 rounded shrink-0 ' + (v.kind === 'clip'
      ? 'bg-gold-500/10 text-gold-600 dark:text-gold-400'
      : 'bg-ink-100 dark:bg-ink-800 text-ink-500')}, v.kind === 'clip' ? '30s 高潮' : '全曲'),
    h('audio', {controls:'', preload:'none', class:'flex-1 min-w-0 h-9', src: mediaUrl(v.path)}),
  );
  const col = (vk, label) => {
    const items = (a.variants || []).filter(x => x.variant === vk);
    return h('div', {class:'space-y-1.5'},
      h('div', {class:'text-sm font-medium'}, label),
      items.length
        ? h('div', {class:'space-y-2'}, ...items.map(playerRow))
        : h('div', {class:'text-xs text-ink-400 border border-dashed border-ink-300 dark:border-ink-700 rounded-lg p-3'}, '暂无'),
    );
  };

  card.append(...[
    h('div', {class:'flex items-start justify-between gap-3'},
      h('div', {class:'flex items-center gap-2 flex-wrap'},
        h('h3', {class:'text-lg font-semibold tracking-tight'}, a.mood),
        h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500'}, '试听样本'),
      ),
      h('button', {class:'text-ink-400 hover:text-ink-700 dark:hover:text-ink-200 text-2xl leading-none shrink-0', onClick: closeModal}, '×'),
    ),
    // 乐器配方（学习重点）
    a.instruments ? h('div', {class:'text-sm leading-relaxed bg-gold-500/5 border border-gold-500/20 rounded p-3'},
      h('span', {class:'text-gold-600 dark:text-gold-400 font-medium'}, '🎛 乐器配方：'), a.instruments) : null,
    a.use_for ? h('div', {class:'text-xs text-ink-500'}, h('span', {class:'text-ink-400'}, '用于：'), a.use_for) : null,
    a.desc ? h('div', {class:'text-sm text-ink-600 dark:text-ink-300'}, a.desc) : null,
    // 本次 gen 全部结果：A/B 两列，各含 全曲 + 30s 高潮
    h('div', {class:'space-y-2'},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400'}, '本次生成全部结果 · CLI 一次出两首'),
      h('div', {class:'grid grid-cols-1 md:grid-cols-2 gap-4'}, col('A', '第一首 A'), col('B', '第二首 B')),
    ),
    // Suno 配方原文
    a.style ? h('details', {class:'text-xs'},
      h('summary', {class:'cursor-pointer text-ink-400 hover:text-ink-600'}, 'Suno 配方（style tags，可复用）'),
      h('div', {class:'font-mono text-[11px] text-ink-400 bg-ink-50 dark:bg-ink-800 rounded p-2 mt-1 break-words'}, a.style)) : null,
    a.note ? h('div', {class:'text-[11px] text-ink-400 leading-relaxed'}, a.note) : null,
  ].filter(Boolean));

  modal.append(card);
  $('#modal-root').append(modal);
  bindModalKeys((e) => { if (e.key === 'Escape') closeModal(); });
}

// ── 视图: 声音（MX 配乐母带 / 逐镜配音）─────────────────────────
async function viewAudio(main, hash, param) {
  const ep = 'E01';
  const d = await api('/api/audio/' + ep);
  let tab = new URLSearchParams(hash.split('?')[1] || '').get('tab') || 'mx';
  let mxCat = 'all';      // MX 筛选：分类（all/theme/scene）
  let mxQuery = '';        // MX 筛选：cue/备注 文本

  main.innerHTML = '';
  const body = h('div', {});

  const subtab = (key, label, count) => h('button', {
    class: 'px-3 py-1.5 rounded text-sm border transition-colors ' + (tab === key
      ? 'border-gold-500 text-gold-600 dark:text-gold-400 bg-gold-500/10 font-medium'
      : 'border-ink-200 dark:border-ink-800 text-ink-500 hover:bg-ink-50 dark:hover:bg-ink-800'),
    onClick: () => { tab = key; render(); },
  }, label + (count != null ? ` · ${count}` : ''));

  function placeholder(text) {
    return h('div', {class:'text-sm text-ink-400 border border-dashed border-ink-300 dark:border-ink-700 rounded-lg p-8 text-center'}, ...[].concat(text));
  }

  function mxCard(m) {
    return h('div', {
        class:'bg-white dark:bg-ink-900 rounded-lg p-4 border border-ink-200 dark:border-ink-800 cursor-pointer hover:border-gold-500/60 hover:shadow-sm transition-colors',
        onClick: () => openMxModal(m),
        title: '点击：A/B · 简介 · 历史版本（含 legacy）',
      },
      h('div', {class:'flex items-center justify-between mb-2 gap-2'},
        h('div', {class:'flex items-center gap-2 min-w-0'},
          h('span', {class:'font-medium truncate', title: m.cue}, m.label || m.cue),
          h('span', {class:'text-xs font-mono px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500 shrink-0'},
            'v' + String(m.version).padStart(3, '0') + (m.manifest_versions > 1 ? ` · ${m.manifest_versions} 版` : '')),
        ),
        h('span', {class:'text-xs text-ink-400 shrink-0'},
          [m.cost_cny != null ? fmtCny(m.cost_cny) : null, fmtDate(m.ts)].filter(Boolean).join(' · ')),
      ),
      m.note && h('div', {class:'text-xs text-ink-500 mb-2 line-clamp-2', title: m.note}, m.note),
      // 卡上保留 published 快听；点播放器不触发 modal
      h('div', {onClick: (e)=>e.stopPropagation()},
        m.path
          ? h('audio', {controls: '', preload: 'none', class: 'w-full', src: mediaUrl(m.path)})
          : h('div', {class:'text-xs text-red-500'}, 'published 指向的文件缺失')),
    );
  }

  function mxSection(title, subtitle, items) {
    return h('div', {class:'space-y-2'},
      h('div', {class:'flex items-baseline gap-2'},
        h('h3', {class:'text-sm font-semibold tracking-tight'}, title),
        h('span', {class:'text-xs font-mono px-1.5 py-0.5 rounded bg-gold-500/10 text-gold-600 dark:text-gold-400'}, String(items.length)),
        h('span', {class:'text-xs text-ink-400'}, subtitle),
      ),
      items.length
        ? h('div', {class:'grid grid-cols-1 md:grid-cols-2 gap-3'}, ...items.map(mxCard))
        : h('div', {class:'text-xs text-ink-400 pl-1'}, '（暂无）'),
    );
  }

  // MX 分类筛选定义（test 判定一条 cue 属不属于该类）
  const MX_CATS = [
    {key:'all',   label:'全部',     test: () => true},
    {key:'theme', label:'整篇主题', test: m => (m.category || 'theme') !== 'scene'},
    {key:'scene', label:'场景氛围', test: m => (m.category || 'theme') === 'scene'},
  ];

  function renderMx() {
    const mx = d.mx || [];
    if (!mx.length) return placeholder([
      '尚无母带，生成后在此试听 —— ',
      h('code', {class:'text-xs font-mono text-ink-500'}, 'bodhi-run --prompt-ref episodes/' + ep + '_…/.prompts/mx/<cue>.music.json'),
    ]);

    // 容器：筛选栏（pills + 搜索，构建一次保持输入焦点）+ 网格（按筛选实时重填）
    const grid = h('div', {class:'space-y-6'});
    const pills = h('div', {class:'flex flex-wrap gap-1.5'});
    const search = h('input', {
      type:'search', placeholder:'筛选 cue / 备注…', value: mxQuery,
      class:'px-2.5 py-1 text-sm border border-ink-200 dark:border-ink-700 rounded bg-ink-50 dark:bg-ink-800 focus:outline-none focus:ring-2 focus:ring-gold-500 w-44',
      onInput: (e) => { mxQuery = e.target.value; fill(); },
    });

    function passes(m) {
      const cat = MX_CATS.find(c => c.key === mxCat) || MX_CATS[0];
      if (!cat.test(m)) return false;
      const q = mxQuery.trim().toLowerCase();
      if (q && !((m.cue||'').toLowerCase().includes(q) || (m.label||'').toLowerCase().includes(q) || (m.note||'').toLowerCase().includes(q))) return false;
      return true;
    }

    function renderPills() {
      pills.innerHTML = '';
      for (const c of MX_CATS) {
        const n = mx.filter(c.test).length;
        const active = mxCat === c.key;
        pills.append(h('button', {
          class:'px-2.5 py-1 rounded-full text-xs border transition-colors ' + (active
            ? 'border-gold-500 text-gold-600 dark:text-gold-400 bg-gold-500/10 font-medium'
            : 'border-ink-200 dark:border-ink-800 text-ink-500 hover:bg-ink-50 dark:hover:bg-ink-800'),
          onClick: () => { mxCat = c.key; renderPills(); fill(); },
        }, c.label + ' · ' + n));
      }
    }

    function fill() {
      grid.innerHTML = '';
      const shown = mx.filter(passes);
      if (!shown.length) {
        grid.append(h('div', {class:'text-xs text-ink-400 pl-1 py-6'}, '无匹配 cue'));
        return;
      }
      if (mxCat === 'all') {
        // 全部：仍按主题/场景分段，各自 2 列网格
        const theme = shown.filter(MX_CATS[1].test);
        const scene = shown.filter(MX_CATS[2].test);
        if (theme.length) grid.append(mxSection('整篇主题 · leitmotif', '全片复现 + 变奏的身份动机', theme));
        if (scene.length) grid.append(mxSection('即时烘托 · 场景氛围', '绑定特定场景/情绪的氛围底色', scene));
      } else {
        grid.append(h('div', {class:'grid grid-cols-1 md:grid-cols-2 gap-3'}, ...shown.map(mxCard)));
      }
    }

    renderPills();
    fill();
    return h('div', {class:'space-y-4'},
      h('div', {class:'flex items-center justify-between gap-3 flex-wrap'}, pills, search),
      grid,
    );
  }

  function renderVoice() {
    const voice = d.voice || [];
    if (!voice.length) return placeholder('尚无配音音轨（DX / VO）。');
    const byScene = {};
    for (const v of voice) (byScene[v.scene || '—'] ||= []).push(v);
    return h('div', {class:'space-y-4'},
      ...Object.keys(byScene).sort().map(scene => h('div', {},
        h('div', {class:'text-xs font-mono text-ink-400 mb-1.5'}, scene),
        h('div', {class:'space-y-1.5'},
          ...byScene[scene].map(v => h('div', {class:'flex items-center gap-3 bg-white dark:bg-ink-900 rounded p-2 border border-ink-200 dark:border-ink-800'},
            h('span', {class:'font-mono text-xs text-ink-500 w-12 shrink-0'}, v.shot),
            h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500 uppercase shrink-0'}, v.kind),
            h('audio', {controls: '', preload: 'none', class: 'flex-1 h-8', src: mediaUrl(v.path)}),
          ))
        )
      ))
    );
  }

  function renderFx() {
    const fx = d.fx || [];
    if (!fx.length) return placeholder([
      '尚无音效（FX/AX）。生成后在此试听 —— ',
      h('code', {class:'text-xs font-mono text-ink-500'}, 'ElevenLabs Sound Effects → bodhi-run --stage sfx --asset episodes/' + ep + '_…/audio/fx/<id>'),
    ]);
    return h('div', {class:'grid grid-cols-1 md:grid-cols-2 gap-3'},
      ...fx.map(x => h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-4 border border-ink-200 dark:border-ink-800'},
        h('div', {class:'flex items-center justify-between mb-2 gap-2'},
          h('div', {class:'flex items-center gap-2 min-w-0'},
            h('span', {class:'font-medium truncate'}, x.id),
            x.kind && h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500 shrink-0'}, x.kind),
            h('span', {class:'text-xs font-mono px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500 shrink-0'},
              'v' + String(x.version).padStart(3, '0') + (x.manifest_versions > 1 ? ` · ${x.manifest_versions} 版` : '')),
          ),
          h('span', {class:'text-xs text-ink-400 shrink-0'},
            [x.cost_cny != null ? fmtCny(x.cost_cny) : null, fmtDate(x.ts)].filter(Boolean).join(' · ')),
        ),
        x.desc && h('div', {class:'text-xs text-ink-500 mb-2 line-clamp-2', title: x.desc}, x.desc),
        x.path
          ? h('audio', {controls: '', preload: 'none', class: 'w-full', src: mediaUrl(x.path)})
          : h('div', {class:'text-xs text-red-500'}, 'published 指向的文件缺失'),
      )),
    );
  }

  function renderAudition() {
    const aud = d.audition || [];
    if (!aud.length) return placeholder([
      '尚无试听样本。生成后在此按情绪试听 —— ',
      h('code', {class:'text-xs font-mono text-ink-500'}, 'suno custom --instrumental … → bodhi-run --adopt-file --stage music-gen --asset episodes/' + ep + '_…/audio/audition/<mood>'),
    ]);
    return h('div', {class:'space-y-3'},
      h('div', {class:'text-xs text-ink-400'}, '情绪 → 乐器 配方样本：每条一种气氛 + 它常用的乐器。卡片快听 A 的 30s 高潮，点开看本次 gen 全部结果（CLI 一次出两首 A/B × 全曲 + 30s 高潮）。'),
      h('div', {class:'grid grid-cols-1 md:grid-cols-2 gap-3'},
        ...aud.map(a => h('div', {
            class:'bg-white dark:bg-ink-900 rounded-lg p-4 border border-ink-200 dark:border-ink-800 cursor-pointer hover:border-gold-500/60 hover:shadow-sm transition-colors space-y-2',
            onClick: () => openAuditionModal(a),
            title: '点击：A/B 两首 × 全曲 + 30s 高潮',
          },
          h('div', {class:'flex items-center justify-between gap-2'},
            h('span', {class:'font-medium'}, a.mood),
            h('span', {class:'text-xs text-ink-400 shrink-0'}, ((a.variants||[]).length) + ' 个结果'),
          ),
          a.instruments && h('div', {class:'text-xs leading-relaxed bg-gold-500/5 border border-gold-500/20 rounded p-2'},
            h('span', {class:'text-gold-600 dark:text-gold-400 font-medium'}, '🎛 乐器：'),
            a.instruments),
          a.use_for && h('div', {class:'text-xs text-ink-500'}, h('span', {class:'text-ink-400'}, '用于：'), a.use_for),
          // 卡上快听 A 的 30s 高潮；点播放器不触发 modal
          a.rep_path
            ? h('div', {onClick:(e)=>e.stopPropagation()},
                h('div', {class:'text-[10px] text-ink-400 mb-0.5'}, 'A · 30s 高潮快听'),
                h('audio', {controls:'', preload:'none', class:'w-full', src: mediaUrl(a.rep_path)}))
            : h('div', {class:'text-xs text-amber-600'}, '音频生成中…'),
          h('div', {class:'text-[11px] text-gold-600 dark:text-gold-400'}, '点击看本次全部结果（A/B × 全曲/30s）›'),
        )),
      ),
    );
  }

  function render() {
    body.innerHTML = '';
    body.append(tab === 'mx' ? renderMx() : tab === 'audition' ? renderAudition() : tab === 'fx' ? renderFx() : renderVoice());
  }

  main.append(
    h('div', {class:'max-w-5xl mx-auto space-y-4'},
      h('div', {class:'flex items-baseline justify-between'},
        h('h2', {class:'text-2xl font-semibold tracking-tight'}, '声音 · ' + ep),
        h('div', {class:'text-xs text-ink-400'}, 'MX 母带 · 试听样本 · 音效 · 配音'),
      ),
      h('div', {class:'flex gap-2 flex-wrap'},
        subtab('mx', 'MX 母带', (d.mx || []).length),
        subtab('audition', '试听', (d.audition || []).length),
        subtab('fx', '音效', (d.fx || []).length),
        subtab('voice', '配音', (d.voice || []).length),
      ),
      body,
    )
  );
  render();
}

// ── 视图: 仪表盘 ───────────────────────────────────────────────
async function viewDashboard(main) {
  const d = await api('/api/dashboard');
  const series = d.series || {};
  const eps = d.episodes || [];
  const p = d.active_progress || {};
  const total = p.total || 0;
  const done = (p.selected || 0);
  const pct = total ? Math.round(done * 100 / total) : 0;

  main.innerHTML = '';
  main.append(
    h('div', {class:'max-w-6xl mx-auto space-y-6'},
      // Header
      h('div', {class:'flex items-baseline justify-between'},
        h('div', {},
          h('h2', {class:'text-2xl font-semibold tracking-tight'}, series.title || 'BODHI'),
          h('p', {class:'text-sm text-ink-500 mt-1 max-w-2xl'}, series.logline || '')
        ),
        h('div', {class:'text-right text-xs text-ink-400'}, '更新于 ' + new Date().toLocaleTimeString('zh-CN'))
      ),
      // 顶部 4 数字卡
      h('div', {class:'grid grid-cols-4 gap-3'},
        statCard('集计划', eps.length, eps.filter(e=>e.status==='render').length + ' 在制'),
        statCard('活跃集', d.active_episode || '—', (eps.find(e=>e.id===d.active_episode)||{}).title || ''),
        statCard('累计花费', fmtCny(d.budget_total), '总预算 ' + fmtCny(eps.reduce((s,e)=>s+(e.budget_cap_cny||0),0))),
        statCard('选片完成度', pct + '%', done + ' / ' + total + ' 镜'),
      ),
      // 活跃集进度
      d.active_episode && h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
        h('div', {class:'flex items-center justify-between mb-4'},
          h('h3', {class:'font-medium'}, '当前活跃 · ' + d.active_episode + ' 进度'),
          h('a', {href:'#/shots/'+d.active_episode, class:'text-sm text-gold-500 hover:underline'}, '查看镜次面板 →')
        ),
        h('div', {class:'grid grid-cols-5 gap-2'},
          progressPill('未写 prompt', p.missing_prompt||0, 'state-missing-prompt'),
          progressPill('已写 prompt', p.has_prompt||0, 'state-has-prompt'),
          progressPill('已生 first-frame', p.has_firstframe||0, 'state-has-firstframe'),
          progressPill('已生 take', p.has_take||0, 'state-has-take'),
          progressPill('已选片', p.selected||0, 'state-selected'),
        )
      ),
      // Episode 列表
      h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
        h('h3', {class:'font-medium mb-3'}, '集计划'),
        h('div', {class:'space-y-1.5'},
          ...eps.map(e => h('a', {
            class:'flex items-center justify-between px-3 py-2 rounded hover:bg-ink-50 dark:hover:bg-ink-800 text-sm',
            href:'#/script/'+e.id
          },
            h('div', {class:'flex items-center gap-3'},
              h('span', {class:'font-mono text-xs text-ink-400 w-8'}, e.id),
              h('span', {class:'font-medium'}, e.title || e.slug),
              h('span', {class:'text-ink-500'}, e.logline || ''),
            ),
            h('div', {class:'flex items-center gap-3'},
              h('span', {class:'text-xs text-ink-400'}, (e.duration_min||'—')+'min · '+(e.budget_tier||'')),
              statusBadge(e.status),
            )
          ))
        )
      ),
      // 预算 + sparkline 双列
      h('div', {class:'grid grid-cols-1 lg:grid-cols-2 gap-4'},
        h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
          h('h3', {class:'font-medium mb-3'}, '花费按 stage'),
          h('div', {class:'space-y-2'},
            ...(d.by_stage || []).map(s => stageBar(s.stage, s.cost, Math.max(...d.by_stage.map(x=>x.cost), 1)))
          )
        ),
        h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
          h('h3', {class:'font-medium mb-3'}, '近 14 天日花费'),
          sparklineChart(d.sparkline_14d || [])
        ),
      ),
      // 最近活动
      (d.recent_events || []).length > 0 && h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
        h('div', {class:'flex items-center justify-between mb-3'},
          h('h3', {class:'font-medium'}, '最近活动'),
          h('a', {href:'#/events', class:'text-sm text-gold-500 hover:underline'}, '完整时间线 →')
        ),
        h('div', {class:'space-y-1'},
          ...(d.recent_events || []).slice(0, 8).map(eventRow)
        )
      ),
    )
  );
}

function sparklineChart(days) {
  if (!days.length) return h('div', {class:'text-ink-400 text-sm'}, '（无数据）');
  const maxCost = Math.max(...days.map(d => d.cost), 0.01);
  return h('div', {},
    h('div', {class:'flex items-end gap-1 h-32'},
      ...days.map(d => h('div', {
        class:'flex-1 bg-gold-500 hover:bg-gold-600 rounded-t transition-all',
        style: {height: Math.max(2, (d.cost / maxCost) * 100) + '%'},
        title: `${d.day}: ${fmtCny(d.cost)}`,
      }))
    ),
    h('div', {class:'flex justify-between mt-1 text-xs text-ink-400 font-mono'},
      h('span', {}, days[0]?.day || ''),
      h('span', {}, days[days.length-1]?.day || ''),
    ),
    h('div', {class:'text-xs text-ink-500 mt-1 text-right font-mono'},
      'peak ' + fmtCny(maxCost)
    )
  );
}

function statCard(label, value, sub='') {
  return h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-4 border border-ink-200 dark:border-ink-800'},
    h('div', {class:'text-xs text-ink-500 uppercase tracking-wide'}, label),
    h('div', {class:'text-2xl font-semibold mt-1'}, String(value)),
    sub && h('div', {class:'text-xs text-ink-400 mt-1'}, sub),
  );
}

function progressPill(label, n, cls) {
  return h('div', {class:'p-3 rounded text-center ' + cls},
    h('div', {class:'text-2xl font-semibold'}, String(n)),
    h('div', {class:'text-xs mt-0.5'}, label),
  );
}

function statusBadge(status) {
  const cls = {
    'plan':'bg-ink-100 text-ink-600 dark:bg-ink-800 dark:text-ink-300',
    'script':'bg-blue-100 text-blue-700 dark:bg-blue-900 dark:text-blue-200',
    'storyboard':'bg-indigo-100 text-indigo-700 dark:bg-indigo-900 dark:text-indigo-200',
    'render':'bg-purple-100 text-purple-700 dark:bg-purple-900 dark:text-purple-200',
    'cut':'bg-amber-100 text-amber-700 dark:bg-amber-900 dark:text-amber-200',
    'final':'bg-emerald-100 text-emerald-700 dark:bg-emerald-900 dark:text-emerald-200',
    'published':'bg-gold-500 text-white',
  }[status] || 'bg-ink-100 text-ink-600';
  return h('span', {class:'text-xs px-2 py-0.5 rounded ' + cls}, status || '—');
}

function stageBar(label, cost, max) {
  const pct = Math.round((cost / max) * 100);
  return h('div', {class:'flex items-center gap-3 text-sm'},
    h('div', {class:'w-32 text-ink-600 dark:text-ink-300'}, label),
    h('div', {class:'flex-1 h-4 bg-ink-100 dark:bg-ink-800 rounded overflow-hidden'},
      h('div', {class:'h-full bg-gold-500', style:{width: pct + '%'}})
    ),
    h('div', {class:'w-20 text-right font-mono text-xs text-ink-500'}, fmtCny(cost))
  );
}

// ── 视图: 镜次面板 ─────────────────────────────────────────────
async function viewShots(main, hash) {
  const qIdx = hash.indexOf('?');
  const ep = ((hash.split('/')[2]) || 'E01').split('?')[0];
  const eps = await getSeries();
  const data = await api('/api/shots/' + ep);
  const shots = data.shots || [];
  const scenes = data.scenes || [];
  const params = new URLSearchParams(qIdx >= 0 ? hash.slice(qIdx + 1) : '');
  // 场景导航：默认落在第一个场景（避免 85 镜一屏堆叠）；__all = 全部
  const sceneFilter = params.get('scene') || (scenes[0]?.id || '__all');
  const stateFilter = params.get('state') || '';
  const view = params.get('view') === 'table' ? 'table' : 'card';

  // 构造保留其他参数的 hash
  const mkHash = (over) => {
    const q = Object.assign({scene: sceneFilter, state: stateFilter, view}, over);
    const sp = new URLSearchParams();
    if (q.scene && q.scene !== '__all') sp.set('scene', q.scene);
    if (q.state) sp.set('state', q.state);
    if (q.view && q.view !== 'card') sp.set('view', q.view);
    const qs = sp.toString();
    return '#/shots/' + ep + (qs ? '?' + qs : '');
  };

  // 每场景的 总数/已选片，用于 chip 进度
  const sceneStat = {};
  for (const s of shots) {
    const k = s.scene_id || '?';
    (sceneStat[k] = sceneStat[k] || {total:0, done:0}).total++;
    if (s.state === 'selected' || s.state === 'cut') sceneStat[k].done++;
  }

  // 当前场景的镜头
  const sceneShots = sceneFilter === '__all' ? shots : shots.filter(s => s.scene_id === sceneFilter);
  const stateCounts = sceneShots.reduce((m, s) => (m[s.state]=(m[s.state]||0)+1, m), {});
  const filtered = stateFilter ? sceneShots.filter(s => s.state === stateFilter) : sceneShots;
  const curScene = scenes.find(sc => sc.id === sceneFilter);

  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-4'},
      h('div', {class:'flex items-center justify-between flex-wrap gap-3'},
        h('div', {},
          h('div', {class:'flex items-center gap-3'},
            h('h2', {class:'text-xl font-semibold'}, '镜次面板'),
            episodeSelect(eps, ep, (newEp) => location.hash = '#/shots/'+newEp),
          ),
          h('div', {class:'text-xs text-ink-500 mt-1'},
            (data.title || '') + ' · v' + (data.version || '?') + ' · ' +
            shots.length + ' 镜 / ' + scenes.length + ' 场 · ' +
            (data.total_duration_sec||0) + 's / target ' + (data.target_duration_sec||0) + 's'
          )
        ),
        // 卡片 / 表格 视图切换
        h('div', {class:'flex items-center gap-1 bg-ink-100 dark:bg-ink-800 rounded p-0.5'},
          ...[['card','▦ 卡片'],['table','▤ 表格']].map(([v,label]) => h('a', {
            href: mkHash({view:v}),
            class: 'text-xs px-2.5 py-1 rounded ' + (view===v
              ? 'bg-white dark:bg-ink-700 text-ink-900 dark:text-white shadow-sm'
              : 'text-ink-500 hover:text-ink-700 dark:hover:text-ink-200')
          }, label))
        )
      ),
      // 场景标签导航
      h('div', {class:'flex items-center gap-1.5 flex-wrap'},
        sceneChipEl('__all', '全部', {total: shots.length, done: Object.values(sceneStat).reduce((a,b)=>a+b.done,0)}, sceneFilter, mkHash),
        ...scenes.map(sc => sceneChipEl(sc.id, sc.id, sceneStat[sc.id]||{total:sc.count||0,done:0}, sceneFilter, mkHash, sc.name)),
      ),
      // 当前场景副标题 + 状态筛选
      h('div', {class:'flex items-center justify-between flex-wrap gap-2'},
        h('div', {class:'text-sm text-ink-600 dark:text-ink-300'},
          sceneFilter === '__all' ? '全部场景' :
            (sceneFilter + (curScene?.name ? ' · ' + curScene.name : '') + (curScene?.time_of_day ? ' · ' + curScene.time_of_day : ''))
        ),
        h('div', {class:'flex items-center gap-1.5 flex-wrap'},
          stateFilterChip('', '全部 (' + sceneShots.length + ')', stateFilter, mkHash),
          ...['missing-prompt','has-prompt','has-firstframe','has-take','selected'].map(s =>
            stateFilterChip(s, s.replace('-', ' ') + ' (' + (stateCounts[s]||0) + ')', stateFilter, mkHash)
          )
        )
      ),
      // 当前场景的场景板（location_lock + scene_ref 解析）
      sceneFilter !== '__all' && curScene && (curScene.boards||[]).length ? h('div', {class:'flex items-center gap-2 flex-wrap'},
        h('span', {class:'text-xs text-ink-400 shrink-0'}, '⌂ 场景板'),
        ...curScene.boards.map((b, i) => h('img', {
          src: thumbUrl(b.path, 'sm'),
          title: b.stem,
          class: 'h-14 rounded border border-ink-200 dark:border-ink-700 cursor-pointer zoomable object-cover',
          onclick: () => openLightbox(curScene.boards.map(x => ({src: x.path, caption: x.stem})), i),
        })),
        h('a', {href:'#/scenes', class:'text-xs text-ink-400 hover:text-gold-500 ml-1'}, '→ 场景库'),
      ) : null,
      filtered.length === 0
        ? h('div', {class:'text-ink-400 text-sm py-8 text-center'}, '此场景 / 筛选下无镜头')
        : view === 'table'
          ? shotListTable(filtered, ep)
          : h('div', {class:'shot-grid'},
              ...filtered.map(s => shotCard(s, ep, filtered))
            )
    )
  );
}

function sceneChipEl(id, label, stat, current, mkHash, title='') {
  const active = id === current;
  const total = stat.total || 0, done = stat.done || 0;
  const full = total > 0 && done >= total;
  return h('a', {
    href: mkHash({scene:id, state:''}),
    title: title || '',
    class: 'text-xs px-2.5 py-1 rounded flex items-center gap-1.5 ' + (active
      ? 'bg-ink-900 text-white dark:bg-white dark:text-ink-900'
      : 'bg-ink-100 text-ink-600 dark:bg-ink-800 dark:text-ink-300 hover:bg-ink-200 dark:hover:bg-ink-700')
  },
    h('span', {class:'font-mono font-medium'}, label),
    h('span', {class: active ? 'opacity-70' : (full ? 'text-emerald-600 dark:text-emerald-400' : 'text-ink-400')},
      done + '/' + total)
  );
}

function stateFilterChip(s, label, current, mkHash) {
  const active = (s === current) || (s==='' && !current);
  return h('a', {
    href: mkHash({state: s}),
    class: 'text-xs px-2 py-1 rounded ' + (active ? 'bg-ink-900 text-white dark:bg-white dark:text-ink-900' : 'bg-ink-100 text-ink-600 dark:bg-ink-800 dark:text-ink-300 hover:bg-ink-200 dark:hover:bg-ink-700')
  }, label);
}

function episodeSelect(eps, current, onChange) {
  const sel = h('select', {
    class:'bg-white dark:bg-ink-800 border border-ink-200 dark:border-ink-700 rounded px-2 py-1 text-sm',
    onchange: (e) => onChange(e.target.value),
  },
    ...eps.map(e => h('option', {value:e.id, selected: e.id===current}, e.id + ' · ' + (e.title||e.slug)))
  );
  return sel;
}

function shotCard(s, ep, siblings) {
  const stateClass = 'state-' + s.state;
  const stateLabel = {
    'missing-prompt':'⚠ 缺 prompt',
    'has-prompt':'○ 仅 prompt',
    'has-firstframe':'◐ 仅 first-frame',
    'has-take':'◑ 有 take 未选',
    'selected':'✓ 已选片',
    'cut':'✓ 已剪',
  }[s.state] || s.state;

  // 缩略图：首选 selected take strip，其次 first-frame，其次 first take strip
  const sel = s.selected;
  const selectedTake = sel ? s.takes.find(t => t.take === sel.take) : null;
  const preferStrip = (selectedTake?.strip) || (s.takes[0]?.strip);
  const previewSrc = preferStrip || s.first_frame?.path;
  const totalTakes = s.takes.length;

  return h('div', {
    class:'bg-white dark:bg-ink-900 rounded-lg overflow-hidden border border-ink-200 dark:border-ink-800 lift cursor-pointer',
    onclick: () => openShotDetail(ep, s.id, {shot: s, siblings}),
  },
    // 16:9 strip 预览：单帧 + hover 扫播；或 first-frame 单图
    previewSrc
      ? preferStrip
        ? h('div', {class:'strip-frame', style:{backgroundImage:`url('${mediaUrl(preferStrip)}')`}},
            h('div', {class:'strip-meta'}, '5 frames · t' + (selectedTake?.take || s.takes[0].take).toString().padStart(3,'0') + (totalTakes>1 ? ' / '+totalTakes : '')),
            h('div', {class:'strip-play'}, '▶'),
          )
        : h('div', {class:'aspect-16-9 bg-ink-900'},
            h('img', {
              src: thumbUrl(s.first_frame.path, 'md'),
              class:'w-full h-full object-cover zoomable',
              loading:'lazy',
              onclick: (e) => { e.stopPropagation(); openLightbox(s.first_frame.path, 0, `${s.id} first-frame v${s.first_frame.version}`); },
            })
          )
      : h('div', {class:'aspect-16-9 bg-ink-100 dark:bg-ink-800 flex items-center justify-center text-ink-400 text-sm'}, '无预览'),

    h('div', {class:'p-3'},
      h('div', {class:'flex items-start justify-between mb-1.5'},
        h('div', {class:'flex items-center gap-2'},
          h('span', {class:'font-mono text-sm font-semibold'}, s.id),
          h('span', {class:'state-badge ' + stateClass}, stateLabel)
        ),
        h('div', {class:'text-xs text-ink-400 font-mono'},
          (s.duration_sec || '?') + 's' +
          (s.raw_take_duration_sec ? ` (raw ${s.raw_take_duration_sec}s)` : '')
        )
      ),
      h('div', {class:'text-xs text-ink-600 dark:text-ink-300 line-clamp-1'}, s.scene || '—'),
      h('div', {class:'text-xs text-ink-500 mt-0.5'},
        [s.shot_size, s.movement, s.time_of_day].filter(Boolean).join(' · '),
      ),
      (s.characters?.length || s.props?.length) ?
        h('div', {class:'text-xs text-ink-400 mt-1 line-clamp-1'},
          [...(s.characters||[]), ...(s.props||[]).map(p=>p.split('/').pop().replace('.png',''))].join(' · ')
        ) : null,
      h('div', {class:'mt-2 flex items-center justify-between text-xs'},
        h('div', {class:'flex items-center gap-1.5 text-ink-500'},
          s.prompt ? h('span', {title:'prompt'}, '📝') : null,
          (s.storyboards||[]).length ? h('span', {title:'分镜板 ×'+s.storyboards.length}, '📋') : null,
          s.first_frame ? h('span', {title:'first-frame v'+s.first_frame.version}, '🖼v'+s.first_frame.version) : null,
          s.takes.length ? h('span', {title:'takes'}, '🎬×'+s.takes.length) : null,
          (s.audio||[]).length ? h('span', {title:'配音 ×'+s.audio.length}, '🔊×'+s.audio.length) : null,
          s.voice_ref ? h('span', {title:'声音参考 (Omni) ' + (s.voice_ref.token||'')}, '🎙') : null,
          sel ? h('span', {class:'text-emerald-600 dark:text-emerald-400', title:'selected t'+sel.take}, '✓ t'+sel.take) : null,
        ),
        h('div', {class:'font-mono text-ink-500'}, fmtCny(s.cost_cny))
      )
    )
  );
}

// ── Shot 详情 modal ────────────────────────────────────────────
// opts.shot：已有 shot 对象时直接传入，省一次 /api/shots 全量拉取
// opts.siblings：当前筛选列表（用于 modal 内 ←/→ 切上一镜 / 下一镜）
async function openShotDetail(ep, sid, opts = {}) {
  let s = opts.shot;
  if (!s || s.id !== sid) {
    const data = await api('/api/shots/' + ep);
    s = data.shots.find(x => x.id === sid);
  }
  if (!s) return;
  const siblings = opts.siblings || null;
  let prevShot = null, nextShot = null;
  if (siblings) {
    const i = siblings.findIndex(x => x.id === sid);
    if (i >= 0) { prevShot = siblings[i-1] || null; nextShot = siblings[i+1] || null; }
  }
  const go = (t) => t && openShotDetail(ep, t.id, {shot: t, siblings});

  let prompt = null;
  if (s.prompt) {
    try { prompt = await fetch(mediaUrl(s.prompt)).then(r=>r.json()); }
    catch(e) { prompt = null; }
  }
  const rw = await getRw();
  const reload = () => openShotDetail(ep, sid, {siblings});  // 改 ref / channel 后重拉

  $('#modal-root').innerHTML = '';  // 切镜时复用同一层，避免堆叠
  const modal = h('div', {class:'modal-overlay', onclick: closeModal});
  const card = h('div', {class:'modal-card p-6 space-y-4', onclick: (e)=>e.stopPropagation()});

  // Esc 关闭 + ←/→ 切镜（lightbox 打开时让位给 lightbox）
  bindModalKeys((e) => {
    if (_lbState || ['INPUT','TEXTAREA'].includes(document.activeElement?.tagName)) return;
    if (e.key === 'Escape') { e.preventDefault(); closeModal(); }
    else if (e.key === 'ArrowLeft' && prevShot) { e.preventDefault(); go(prevShot); }
    else if (e.key === 'ArrowRight' && nextShot) { e.preventDefault(); go(nextShot); }
  });

  // 过滤 null/false：原生 Element.append 会把假值 stringify 成 "null"/"false" 文本节点
  card.append(...[
    h('div', {class:'flex items-start justify-between'},
      h('div', {},
        h('div', {class:'text-xs text-ink-400 font-mono'}, ep + ' · ' + s.scene),
        h('h2', {class:'text-2xl font-semibold mt-0.5'},
          s.id + ' · ',
          h('span', {class:'text-base text-ink-500'}, s.shot_size + ' · ' + (s.duration_sec||'?') + 's')
        )
      ),
      h('div', {class:'flex items-center gap-1'},
        siblings && h('button', {
          class:'text-xl px-2 rounded ' + (prevShot ? 'text-ink-500 hover:text-ink-900 hover:bg-ink-100 dark:hover:bg-ink-800' : 'text-ink-300 dark:text-ink-700 cursor-default'),
          title: prevShot ? '上一镜 ' + prevShot.id + ' (←)' : '已是第一镜',
          onclick: () => go(prevShot),
        }, '‹'),
        siblings && h('button', {
          class:'text-xl px-2 rounded ' + (nextShot ? 'text-ink-500 hover:text-ink-900 hover:bg-ink-100 dark:hover:bg-ink-800' : 'text-ink-300 dark:text-ink-700 cursor-default'),
          title: nextShot ? '下一镜 ' + nextShot.id + ' (→)' : '已是最后一镜',
          onclick: () => go(nextShot),
        }, '›'),
        h('button', {
          class:'text-lg px-2 rounded text-ink-500 hover:text-ink-900 hover:bg-ink-100 dark:hover:bg-ink-800 ml-1',
          title:'刷新此镜（拉取新生成的 take / first-frame）',
          onclick: (e) => { e.currentTarget.textContent = '…'; reload(); },
        }, '↻'),
        h('button', {class:'text-2xl text-ink-400 hover:text-ink-700 ml-1', onclick: closeModal}, '×')
      )
    ),

    // 参考图（ref_images）：视觉优先，放在最上面（rw 下每张可换图）
    refsSection(s, ep, rw, reload),

    // 分镜板（storyboard）：04b_keyframes/<scene>/E01.MXX.storyboard*.vNNN.png
    (s.storyboards||[]).length ? h('div', {},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1.5'},
        '分镜板 (' + s.storyboards.length + ')',
        h('span', {class:'normal-case ml-2 text-ink-400'}, '灰白稿 storyboard · 点开放大')
      ),
      h('div', {class:'flex gap-3 overflow-x-auto pb-1'},
        ...s.storyboards.map((b, i) => h('img', {
          src: thumbUrl(b.path, 'lg'),
          class:'h-44 rounded zoomable cursor-pointer object-cover border border-ink-200 dark:border-ink-700',
          title: b.name,
          loading:'lazy',
          onclick: () => openLightbox(s.storyboards.map(x => ({src: x.path, caption: x.name})), i),
        }))
      )
    ) : null,

    // first-frame + takes 并排
    h('div', {class:'grid grid-cols-2 gap-3'},
      h('div', {},
        h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, 'first-frame ' + (s.first_frame ? 'v'+s.first_frame.version : '—')),
        s.first_frame?.path
          ? h('img', {
              src: thumbUrl(s.first_frame.path, 'lg'),
              class:'w-full rounded zoomable',
              onclick: () => openLightbox(s.first_frame.path, 0, `${s.id} first-frame v${s.first_frame.version}`),
            })
          : h('div', {class:'aspect-16-9 bg-ink-100 dark:bg-ink-800 rounded flex items-center justify-center text-ink-400 text-sm'}, '无 first-frame')
      ),
      h('div', {},
        h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, 'takes (' + s.takes.length + ')'),
        s.takes.length
          ? h('div', {class:'space-y-2'}, ...s.takes.map(t => takeRow(t, s, ep, rw)))
          : h('div', {class:'aspect-16-9 bg-ink-100 dark:bg-ink-800 rounded flex items-center justify-center text-ink-400 text-sm'}, '无 take')
      )
    ),

    // 生成通道 + stage / 直接生成（intl 选端口 / CN·libtv 直接生成）
    prompt && generateSection(ep, s, prompt, rw),

    // 配音 / DX 音频：audio/<scene>/<ep>.<shot>.<kind>.mp3（锁定音色 TTS）
    (s.audio||[]).length ? h('div', {},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, '配音 / 声音 (' + s.audio.length + ')'),
      h('div', {class:'space-y-1.5'},
        ...s.audio.map(a => h('div', {class:'flex items-center gap-2 bg-ink-50 dark:bg-ink-800 rounded px-2 py-1.5'},
          h('span', {class:'text-[10px] font-mono uppercase text-ink-500 shrink-0 w-8 text-center'}, a.kind),
          h('audio', {controls: true, preload:'none', src: mediaUrl(a.path), class:'flex-1 h-8 min-w-0'}),
          h('a', {href: mediaUrl(a.path), download: a.path.split('/').pop(), class:'text-ink-400 hover:text-ink-700 shrink-0 text-sm', title:'下载'}, '⬇'),
        ))
      )
    ) : null,

    // 🎙 声音参考 (即梦 Omni voice ref)：挂进生成框让人物用此音色说台词；可在此试听 + 下载
    s.voice_ref ? h('div', {},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, '🎙 声音参考 · Omni'),
      h('div', {class:'flex items-center gap-2 bg-violet-50 dark:bg-violet-900/30 rounded px-2 py-1.5'},
        h('span', {class:'text-sm shrink-0', title: s.voice_ref.label || ''}, '♪'),
        h('audio', {controls: true, preload:'none', src: mediaUrl(s.voice_ref.path), class:'flex-1 h-8 min-w-0'}),
        h('a', {href: mediaUrl(s.voice_ref.path), download: s.voice_ref.path.split('/').pop(), class:'text-ink-400 hover:text-ink-700 shrink-0 text-sm', title:'下载'}, '⬇'),
      ),
      h('div', {class:'text-[10px] text-ink-400 mt-0.5 font-mono truncate', title: s.voice_ref.token}, s.voice_ref.token),
    ) : null,

    // Action / Dialogue
    (s.action || s.dialogue || s.vo) && h('div', {class:'bg-ink-50 dark:bg-ink-800 rounded p-3 space-y-2 text-sm'},
      s.action && h('div', {}, h('span', {class:'font-semibold mr-2'}, '动作:'), s.action),
      s.dialogue && h('div', {}, h('span', {class:'font-semibold mr-2'}, '台词:'), s.dialogue),
      s.vo && h('div', {}, h('span', {class:'font-semibold mr-2'}, '旁白:'), s.vo),
    ),
    s.composition && h('div', {class:'text-sm'},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, '构图'),
      h('div', {class:'text-ink-600 dark:text-ink-300'}, s.composition)
    ),
    s.notes_to_dp && h('div', {class:'text-sm'},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, 'notes to DP'),
      h('div', {class:'text-ink-600 dark:text-ink-300 whitespace-pre-wrap'}, s.notes_to_dp)
    ),
    // 生成 prompt：正文可读（@图片N 悬浮预览 + rw 可编辑）+ 负面词 chip + 原始 JSON 折叠
    prompt && promptSection(prompt, s.refs, ep, s.id, s.prompt, rw),
  ].filter(c => c != null && c !== false));

  modal.append(card);
  $('#modal-root').append(modal);
}

// 参考图区：每个 ref 一张缩略图卡（slot 号 + published 锁 + 绑定说明）；断链显示占位
// rw + promptPath 下每张可「换图」（弹搜索框选别的资产替换该 slot）
function refsSection(s, ep, rw, reload) {
  const refs = s.refs || [];
  if (!refs.length) return null;
  const ok = refs.filter(r => r.path);
  const ctx = {ep, rw, promptPath: s.prompt, reload, sceneId: s.scene_id};
  return h('div', {},
    h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1.5'},
      '参考图 (' + refs.length + ')',
      h('span', {class:'normal-case ml-2 text-ink-400'},
        '点开放大 · 喂给生成模型的 ref' + (rw && s.prompt ? ' · ✎ 换图可替换' : ''))
    ),
    h('div', {class:'flex gap-3 overflow-x-auto pb-1'},
      ...refs.map((r, i) => refCard(r, i, ok, ctx))
    )
  );
}

function refCard(r, i, okRefs, ctx) {
  const slot = h('span', {class:'absolute top-1 left-1 bg-black/70 text-white text-xs font-mono px-1.5 py-0.5 rounded'},
    '图' + r.slot + (r.published ? ' 🔒' : ''));
  const thumbBox = r.path
    ? h('div', {class:'relative aspect-square rounded overflow-hidden bg-ink-900 cursor-pointer'},
        h('img', {
          src: thumbUrl(r.path, 'md'),
          class:'w-full h-full object-cover',
          loading:'lazy',
          onclick: () => {
            // lightbox 串起所有可用 ref，可左右切
            const imgs = okRefs.map(x => ({src: x.path, caption: `图${x.slot}${x.published?' 🔒':''} · ${x.label || x.token}`}));
            openLightbox(imgs, Math.max(0, okRefs.findIndex(x => x.token === r.token)));
          },
        }),
        slot
      )
    : h('div', {class:'relative aspect-square rounded bg-ink-100 dark:bg-ink-800 border border-dashed border-ink-300 dark:border-ink-700 flex items-center justify-center text-center p-2'},
        h('div', {class:'text-xs text-ink-400'}, '⚠ 断链', h('div', {class:'mt-1 font-mono text-[10px] break-all line-clamp-3'}, r.token)),
        slot
      );
  return h('div', {class:'shrink-0 w-36'},
    thumbBox,
    r.label && h('div', {class:'text-xs text-ink-500 mt-1 line-clamp-2', title: r.label}, r.label),
    h('div', {class:'text-[10px] font-mono text-ink-400 mt-0.5 line-clamp-1', title: r.token}, r.token.split('/').slice(-2).join('/')),
    (ctx && ctx.rw && ctx.promptPath) ? h('button', {
      class:'mt-1 w-full text-[10px] px-1 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500 hover:bg-gold-500/15 hover:text-gold-600',
      title:'换成别的参考图（搜索 + 按类别筛选）',
      onclick: (e) => { e.stopPropagation(); openRefPicker(ctx, r.slot, r.token); },
    }, '✎ 换图') : null,
  );
}

// ── 参考图选择器（搜索 + 类别筛选，替换某 slot）─────────────────
let _refAssetsCache = null;
async function loadRefAssets() {
  if (!_refAssetsCache) _refAssetsCache = (await api('/api/ref-assets')).items || [];
  return _refAssetsCache;
}
const _CAT_LABEL = {character: '角色', scene: '场景', prop: '道具', storyboard: '分镜板'};
const _KIND_ORDER = ['base', 'expressions', 'costumes', 'poses'];
const sceneNum = (sid) => { const m = /S0*(\d+)/.exec(sid || ''); return m ? +m[1] : 9999; };
function closeRefPicker() { const r = $('#picker-root'); if (r) r.innerHTML = ''; }
async function openRefPicker(ctx, slot, currentToken) {
  const items = await loadRefAssets();
  let cat = '', sub = '', q = '';
  let chosen = null;  // 点候选图选中（高亮），点「确定」才真正替换
  let sceneSel = ctx.sceneId || '__all';  // 默认选中当前场景

  // 角色子类别（kind + multiview）
  const charItems = items.filter(it => it.category === 'character');
  const charKinds = _KIND_ORDER.filter(k => charItems.some(it => it.kind === k));
  const hasMV = charItems.some(it => /multiview/i.test(it.stem));
  const subOptions = [['', '全部'], ...(hasMV ? [['multiview', 'multiview']] : []),
                      ...charKinds.map(k => [k, k])];

  // 场景下拉选项：本集 storyboard 出现过的 S0X ∪ 当前场景
  const epSceneIds = [...new Set(items
    .filter(it => it.category === 'storyboard' && it.ep === ctx.ep && it.scene)
    .map(it => it.scene))];
  if (ctx.sceneId && !epSceneIds.includes(ctx.sceneId)) epSceneIds.push(ctx.sceneId);
  epSceneIds.sort((a, b) => sceneNum(a) - sceneNum(b));

  const root = $('#picker-root');
  root.innerHTML = '';
  const grid = h('div', {class:'picker-grid'});
  const catBar = h('div', {class:'flex items-center gap-1 flex-wrap'});
  const subBar = h('div', {class:'flex items-center gap-1 flex-wrap'});
  const count = h('span', {class:'text-xs text-ink-400 shrink-0'}, '');

  const matchScene = (it) => {
    if (sceneSel === '__all') return true;
    // 分镜板限定本集
    if (it.category === 'storyboard' && it.ep && it.ep !== ctx.ep) return false;
    const hasSceneInfo = it.scene || (it.scenes && it.scenes.length);
    if (!hasSceneInfo) return true;  // 角色/道具等无场景属性 → 不被场景过滤
    return it.scene === sceneSel || (it.scenes || []).includes(sceneSel);
  };

  const passFilters = (it) => {
    if (cat && it.category !== cat) return false;
    // 分镜板只看本集（即使 全部场）
    if (it.category === 'storyboard' && it.ep && it.ep !== ctx.ep) return false;
    if (cat === 'character' && sub) {
      if (sub === 'multiview') { if (!/multiview/i.test(it.stem)) return false; }
      else if (it.kind !== sub) return false;
    }
    if (!matchScene(it)) return false;
    if (q) {
      const blob = `${it.token} ${it.label || ''} ${it.group || ''} ${it.stem || ''}`.toLowerCase();
      if (!blob.includes(q.toLowerCase())) return false;
    }
    return true;
  };

  const renderCats = () => {
    catBar.innerHTML = '';
    const cats = [['', '全部'], ['character', '角色'], ['scene', '场景'], ['prop', '道具'], ['storyboard', '分镜板']];
    for (const [k, label] of cats) {
      const n = k ? items.filter(it => it.category === k && !(k === 'storyboard' && it.ep && it.ep !== ctx.ep)).length : items.length;
      catBar.append(h('button', {
        class:'text-xs px-2.5 py-1 rounded ' + (cat === k
          ? 'bg-ink-900 text-white dark:bg-white dark:text-ink-900'
          : 'bg-ink-100 dark:bg-ink-800 text-ink-500 hover:bg-ink-200 dark:hover:bg-ink-700'),
        onclick: () => { cat = k; if (k !== 'character') sub = ''; renderCats(); renderSub(); renderGrid(); },
      }, `${label} (${n})`));
    }
  };
  const renderSub = () => {
    subBar.innerHTML = '';
    if (cat !== 'character') { subBar.classList.add('hidden'); return; }
    subBar.classList.remove('hidden');
    subBar.append(h('span', {class:'text-[11px] text-ink-400 mr-1'}, '子类'));
    for (const [k, label] of subOptions) {
      subBar.append(h('button', {
        class:'text-xs px-2 py-0.5 rounded ' + (sub === k
          ? 'bg-gold-500 text-white'
          : 'bg-ink-100 dark:bg-ink-800 text-ink-500 hover:bg-ink-200 dark:hover:bg-ink-700'),
        onclick: () => { sub = k; renderSub(); renderGrid(); },
      }, label));
    }
  };
  const renderGrid = () => {
    grid.innerHTML = '';
    const filtered = items.filter(passFilters);
    count.textContent = filtered.length + ' 个' + (filtered.length > 400 ? '（显示前 400）' : '');
    if (!filtered.length) { grid.append(h('div', {class:'picker-empty'}, '无匹配资产')); return; }
    for (const it of filtered.slice(0, 400)) {
      const cur = it.token === currentToken;
      const card = h('div', {
        class:'picker-card' + (cur ? ' picker-card-cur' : '') + (it.token === chosen ? ' picker-card-sel' : ''),
        title: it.token,
      },
        it.path
          ? h('img', {src: thumbUrl(it.path, 'md'), class:'picker-thumb', loading:'lazy'})
          : h('div', {class:'picker-thumb picker-thumb-empty'}, '无图'),
        cur && h('span', {class:'picker-cur-badge'}, '当前'),
        h('div', {class:'picker-cap', title: it.label || it.stem}, it.label || it.stem),
        h('div', {class:'picker-sub'},
          (_CAT_LABEL[it.category] || it.category) +
          (it.kind && it.category === 'character' ? ' · ' + it.kind : '') +
          (it.published ? ' 🔒' : '')),
      );
      // 单击=选中高亮（不立即修改）；双击=选中并确定
      card.addEventListener('click', () => {
        chosen = it.token;
        grid.querySelectorAll('.picker-card-sel').forEach(el => el.classList.remove('picker-card-sel'));
        card.classList.add('picker-card-sel');
        updateConfirm();
      });
      card.addEventListener('dblclick', () => { chosen = it.token; commitChoice(); });
      grid.append(card);
    }
  };
  const searchInput = h('input', {
    type:'search', placeholder:'搜索资产名 / 角色 / token …',
    class:'picker-search',
    oninput: (e) => { q = e.target.value.trim(); renderGrid(); },
  });
  const sceneSelect = h('select', {
    class:'text-xs px-2 py-1 rounded border border-ink-200 dark:border-ink-700 bg-white dark:bg-ink-900',
    title:'按场景 S0X 过滤（分镜板 / 场景板）；默认当前场景',
    onchange: (e) => { sceneSel = e.target.value; renderGrid(); },
  },
    h('option', {value:'__all', selected: sceneSel === '__all'}, '全部场'),
    ...epSceneIds.map(sid => h('option', {value: sid, selected: sceneSel === sid}, sid)),
  );

  // 确定 / 取消 + 选中提示（两步：先选后确定）
  const selInfo = h('span', {class:'text-xs text-ink-400 flex-1 min-w-0 truncate'}, '');
  const confirmBtn = h('button', {
    class:'text-xs px-3 py-1 rounded bg-gold-500 text-white hover:bg-gold-600 disabled:opacity-40 disabled:cursor-not-allowed',
    disabled: true,
  }, '确定换图');
  const cancelBtn = h('button', {
    class:'text-xs px-3 py-1 rounded bg-ink-200 dark:bg-ink-700 text-ink-700 dark:text-ink-200 hover:bg-ink-300 dark:hover:bg-ink-600',
    onclick: closeRefPicker,
  }, '取消');
  const updateConfirm = () => {
    const ok = chosen && chosen !== currentToken;
    confirmBtn.disabled = !ok;
    selInfo.textContent = chosen
      ? (chosen === currentToken ? '已选＝当前图，换别的' : '已选: ' + chosen)
      : '点候选图选中，再「确定换图」生效';
  };
  const commitChoice = async () => {
    if (!chosen || chosen === currentToken) return;
    confirmBtn.disabled = true; confirmBtn.textContent = '保存中…';
    try {
      const r = await apiPost('/api/ref-image', {path: ctx.promptPath, slot, token: chosen});
      if (r.ok) { closeRefPicker(); ctx.reload(); }
      else { alert('换图失败: ' + (r.error || JSON.stringify(r))); confirmBtn.textContent = '确定换图'; confirmBtn.disabled = false; }
    } catch (e) { alert('换图失败: ' + e.message); confirmBtn.textContent = '确定换图'; confirmBtn.disabled = false; }
  };
  confirmBtn.addEventListener('click', commitChoice);

  const panel = h('div', {class:'picker-panel', onclick: (e) => e.stopPropagation()},
    h('div', {class:'flex items-center justify-between gap-3 mb-2 shrink-0'},
      h('div', {class:'font-semibold'}, '换参考图 · 图' + slot),
      h('button', {class:'text-2xl text-ink-400 hover:text-ink-700 leading-none', onclick: closeRefPicker}, '×'),
    ),
    h('div', {class:'text-[11px] text-ink-400 mb-2 font-mono line-clamp-1 shrink-0', title: currentToken}, '当前: ' + currentToken),
    h('div', {class:'flex items-center gap-2 shrink-0'},
      searchInput,
      h('span', {class:'text-xs text-ink-400 shrink-0'}, '场景'),
      sceneSelect,
    ),
    h('div', {class:'flex items-center justify-between gap-2 mt-2 shrink-0'}, catBar, count),
    subBar,
    grid,
    h('div', {class:'flex items-center gap-2 mt-2 pt-2 border-t border-ink-200 dark:border-ink-700 shrink-0'},
      selInfo, cancelBtn, confirmBtn,
    ),
    h('div', {class:'text-[10px] text-ink-400 mt-1 shrink-0'}, '单击候选图选中、双击直接确定；只替换 ref_images 该槽位的 token，绑定说明 ref_binding 文字需另行手动校对'),
  );
  renderCats();
  renderSub();
  renderGrid();
  updateConfirm();
  root.append(h('div', {class:'picker-overlay', onclick: closeRefPicker}, panel));
  setTimeout(() => searchInput.focus(), 30);
}

// ── 生成通道 + stage / 直接生成 ────────────────────────────────
const CHANNELS = {
  intl:  {label: '即梦国际版', cls: 'bg-sky-500/15 text-sky-600 dark:text-sky-300'},
  libtv: {label: 'LibTV',     cls: 'bg-violet-500/15 text-violet-600 dark:text-violet-300'},
  cn:    {label: '即梦国内版', cls: 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-300'},
};
function inferChannel(p) {
  if (p && p.channel && CHANNELS[p.channel]) return p.channel;
  const t = ((p && p.tool) || '').toLowerCase();
  if (t === 'libtv') return 'libtv';
  if (t.includes('intl')) return 'intl';
  return 'cn';
}
const INTL_PORT_KEY = 'bodhi_intl_cdp_port';
const getIntlPort = () => localStorage.getItem(INTL_PORT_KEY) || '9224';
const setIntlPort = (v) => localStorage.setItem(INTL_PORT_KEY, String(v || '9224'));
const genBtnCls = (color) => 'text-xs px-2.5 py-1 rounded text-white disabled:opacity-50 ' + (
  color === 'gold' ? 'bg-gold-500 hover:bg-gold-600' : 'bg-emerald-600 hover:bg-emerald-700');

function generateSection(ep, s, p, rw) {
  const promptPath = s.prompt;
  let channel = inferChannel(p);
  const wrap = h('div', {class:'bg-ink-50 dark:bg-ink-800/60 rounded-lg p-3 space-y-2 border border-ink-200 dark:border-ink-700'});

  const render = () => {
    wrap.innerHTML = '';
    const explicit = !!(p.channel && CHANNELS[p.channel]);
    // 头：当前通道 + tool + 通道切换
    wrap.append(h('div', {class:'flex items-center justify-between flex-wrap gap-2'},
      h('div', {class:'flex items-center gap-2'},
        h('span', {class:'text-xs uppercase tracking-wide text-ink-400'}, '生成通道'),
        h('span', {class:'text-xs px-1.5 py-0.5 rounded ' + CHANNELS[channel].cls}, CHANNELS[channel].label),
        p.tool && h('span', {class:'text-[10px] font-mono text-ink-400'}, p.tool),
        !explicit && h('span', {class:'text-[10px] text-ink-400', title:'未显式标 channel，按 tool 推断'}, '(推断)'),
      ),
      h('div', {class:'flex items-center gap-1'},
        ...Object.entries(CHANNELS).map(([key, meta]) => h('button', {
          class:'text-xs px-2 py-1 rounded ' + (channel === key
            ? 'bg-ink-900 text-white dark:bg-white dark:text-ink-900'
            : 'bg-white dark:bg-ink-900 text-ink-500 border border-ink-200 dark:border-ink-700 hover:text-ink-800 dark:hover:text-ink-200'),
          disabled: !rw,
          title: rw ? '设为 ' + meta.label : '只读模式（重启加 --rw）',
          onclick: async () => {
            if (!rw || channel === key) return;
            const r = await apiPost('/api/shot-channel', {path: promptPath, channel: key});
            if (r.ok) { p.channel = key; channel = key; render(); }
            else alert('切换通道失败: ' + (r.error || JSON.stringify(r)));
          },
        }, meta.label)),
      ),
    ));

    // 动作行：按通道
    const status = h('span', {class:'text-xs text-ink-400'}, '');
    const actions = h('div', {class:'flex items-center gap-2 flex-wrap'});
    if (channel === 'intl') {
      const portInput = h('input', {
        type:'number', value: getIntlPort(), min:'1024', step:'1',
        class:'w-20 px-2 py-1 text-xs font-mono border border-ink-200 dark:border-ink-700 rounded bg-white dark:bg-ink-900',
        title:'CDP 端口（存 localStorage，多账号并行时切换）',
        oninput: (e) => setIntlPort(e.target.value.trim()),
      });
      const stageBtn = h('button', {class: genBtnCls('gold'), disabled: !rw}, 'Stage 摆场');
      const genBtn = h('button', {class: genBtnCls('emerald'), disabled: !rw}, '直接生成');
      const runIntl = (generate) => async () => {
        if (!rw) return;
        stageBtn.disabled = genBtn.disabled = true;
        status.textContent = generate ? '摆场 + 可信 CDP 点生成中…' : '摆场中…';
        try {
          const r = await apiPost('/api/intl-stage', {ep, shot: s.id, port: getIntlPort(), generate});
          if (r.exit === 0) status.textContent = generate ? '✓ 已自动点生成，出片后 pull' : '✓ 已摆场到 Chrome，去点「生成」';
          else status.textContent = '失败(exit ' + r.exit + '): ' + ((r.stderr || r.stdout || r.error || '').trim().slice(-180));
        } catch (e) { status.textContent = '失败: ' + e.message; }
        stageBtn.disabled = genBtn.disabled = false;
      };
      stageBtn.addEventListener('click', runIntl(false));
      genBtn.addEventListener('click', runIntl(true));
      actions.append(h('span', {class:'text-xs text-ink-400'}, 'CDP 端口'), portInput, stageBtn, genBtn);
      wrap.append(actions, h('div', {class:'flex items-center gap-2'}, status));
      wrap.append(h('div', {class:'text-[10px] text-ink-400'}, 'Stage=只摆场到 Chrome（人工点生成，便于二审）· 直接生成=可信 CDP 自动点生成'));
    } else {
      const genBtn = h('button', {class: genBtnCls('emerald'), disabled: !rw}, '直接生成');
      genBtn.addEventListener('click', async () => {
        if (!rw) return;
        if (!confirm(`确认直接生成 ${ep}.${s.id}？\n后台跑 make render（video-dreamina ${channel === 'libtv' ? 'libtv' : 'CN'}，耗时数分钟），进度看运行日志。`)) return;
        genBtn.disabled = true; status.textContent = '提交中…';
        try {
          const r = await apiPost('/api/generate', {ep, shot: s.id});
          status.textContent = r.ok ? ('✓ ' + (r.note || '已后台提交') + ' · 出片后点上方 ↻ 刷新看新 take') : ('失败: ' + (r.error || JSON.stringify(r)));
        } catch (e) { status.textContent = '失败: ' + e.message; }
        genBtn.disabled = false;
      });
      actions.append(genBtn, h('span', {class:'text-xs text-ink-400'}, channel === 'libtv' ? '走 make render（libtv）· 无 stage' : '走 make render（即梦CN video-dreamina）· 无 stage'));
      wrap.append(actions, h('div', {class:'flex items-center gap-2'}, status));
    }
  };
  render();
  return wrap;
}

// ── @图片N 悬浮 ref 预览 tip ───────────────────────────────────
let _refTipEl = null;
function hideRefTip() {
  if (_refTipEl) { _refTipEl.remove(); _refTipEl = null; }
}
function showRefTip(anchor, ref) {
  hideRefTip();
  const tip = h('div', {class:'ref-tip'},
    h('img', {src: thumbUrl(ref.path, 'md'), class:'ref-tip-img', alt:''}),
    h('div', {class:'ref-tip-cap'}, `图${ref.slot}${ref.published ? ' 🔒' : ''} · ${ref.label || ref.token}`)
  );
  document.body.append(tip);
  _refTipEl = tip;
  const rc = anchor.getBoundingClientRect();
  const tw = tip.offsetWidth || 248;
  let left = Math.min(rc.left, window.innerWidth - tw - 12);
  tip.style.left = Math.max(8, left) + 'px';
  const th = tip.offsetHeight;
  let top = rc.bottom + 8;
  if (top + th > window.innerHeight - 8) top = rc.top - th - 8;
  tip.style.top = Math.max(8, top) + 'px';
}

// 把 prompt 正文里的 @图片N / @Image N 渲染成可悬浮预览 + 点开放大的 mention
function renderPromptBody(container, text, refBySlot) {
  container.innerHTML = '';
  const re = /@\s*图片\s*(\d+)|@Image\s*(\d+)/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) container.append(document.createTextNode(text.slice(last, m.index)));
    const slot = parseInt(m[1] || m[2], 10);
    const ref = refBySlot[slot];
    const span = h('span', {class: 'ref-mention' + (ref && ref.path ? '' : ' ref-mention-broken')}, m[0]);
    if (ref && ref.path) {
      span.addEventListener('mouseenter', () => showRefTip(span, ref));
      span.addEventListener('mouseleave', hideRefTip);
      span.addEventListener('click', () => { hideRefTip(); openLightbox(ref.path, 0, `图${slot} · ${ref.label || ref.token}`); });
    } else {
      span.title = ref ? ref.token : `图片${slot}：未在 ref_images 找到对应槽位`;
    }
    container.append(span);
    last = m.index + m[0].length;
  }
  if (last < text.length) container.append(document.createTextNode(text.slice(last)));
}

// 生成 prompt：正文文本（@图片N 悬浮预览 + rw 可编辑保存）+ 负面词 chip + 折叠原始 JSON
function promptSection(p, refs, ep, shotId, promptPath, rw) {
  const negs = Array.isArray(p.negative_terms) ? p.negative_terms : [];
  const refBySlot = {};
  (refs || []).forEach(r => { refBySlot[r.slot] = r; });

  const body = h('div', {class:'mt-2 bg-ink-50 dark:bg-ink-800 p-3 rounded text-ink-700 dark:text-ink-200 leading-relaxed whitespace-pre-wrap'});
  renderPromptBody(body, p.prompt || '', refBySlot);

  function enterEdit() {
    hideRefTip();
    const ta = h('textarea', {
      class:'mt-2 w-full bg-white dark:bg-ink-900 border border-gold-400 rounded p-3 text-sm text-ink-800 dark:text-ink-100 leading-relaxed font-mono',
      style:'min-height:14rem;resize:vertical;',
    });
    ta.value = p.prompt || '';
    const status = h('span', {class:'text-xs text-ink-400 ml-1'}, '');
    const saveBtn = h('button', {class:'text-xs px-2.5 py-1 rounded bg-gold-500 text-white hover:bg-gold-600'}, '保存');
    const cancelBtn = h('button', {class:'text-xs px-2.5 py-1 rounded bg-ink-200 dark:bg-ink-700 hover:bg-ink-300 dark:hover:bg-ink-600'}, '取消');
    const editWrap = h('div', {class:'mt-2'}, ta,
      h('div', {class:'flex items-center gap-2 mt-1.5'}, saveBtn, cancelBtn, status));
    saveBtn.addEventListener('click', async () => {
      saveBtn.disabled = true; status.textContent = '保存中…';
      try {
        const r = await apiPost('/api/prompt', {path: promptPath, prompt: ta.value});
        if (r.ok) {
          p.prompt = ta.value;
          renderPromptBody(body, p.prompt, refBySlot);
          editWrap.replaceWith(body);
        } else {
          status.textContent = '失败: ' + (r.error || JSON.stringify(r)); saveBtn.disabled = false;
        }
      } catch (err) { status.textContent = '失败: ' + err.message; saveBtn.disabled = false; }
    });
    cancelBtn.addEventListener('click', () => editWrap.replaceWith(body));
    body.replaceWith(editWrap);
    ta.focus();
  }
  const editBtn = (rw && promptPath) ? h('button', {
    class:'normal-case ml-2 text-xs text-gold-500 hover:underline',
    title:'直接修改并保存到 .prompts JSON',
    onclick: (e) => { e.preventDefault(); e.stopPropagation(); enterEdit(); },
  }, '✎ 编辑') : null;

  return h('div', {class:'space-y-2'},
    p.prompt != null && h('details', {class:'text-sm', open: ''},
      h('summary', {class:'cursor-pointer text-xs uppercase tracking-wide text-ink-400'},
        'prompt 正文',
        p.model_version && h('span', {class:'normal-case ml-2 font-mono text-ink-400'}, p.model_version),
        p.intended_takes && h('span', {class:'normal-case ml-2 text-ink-400'}, '· intended ×' + p.intended_takes),
        editBtn,
      ),
      body,
    ),
    negs.length > 0 && h('div', {},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, 'negative (' + negs.length + ')'),
      h('div', {class:'flex flex-wrap gap-1'},
        ...negs.map(n => h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-red-500/10 text-red-600 dark:text-red-300 font-mono'}, n))
      )
    ),
    h('details', {class:'text-sm'},
      h('summary', {class:'cursor-pointer text-xs uppercase tracking-wide text-ink-400'}, '原始 prompt JSON'),
      h('pre', {class:'mt-2 bg-ink-50 dark:bg-ink-800 p-3 rounded text-xs overflow-x-auto'}, JSON.stringify(p, null, 2))
    ),
  );
}

function takeRow(t, shot, ep, rw) {
  const isSelected = shot.selected?.take === t.take;
  const videoLoaded = {value: false};
  const wrap = h('div', {class:'bg-ink-50 dark:bg-ink-800 rounded overflow-hidden'});
  const stripPlayer = h('div', {class:'relative cursor-pointer aspect-16-9 bg-ink-900', onclick: () => {
    if (videoLoaded.value) return;
    videoLoaded.value = true;
    const video = h('video', {
      src: mediaUrl(t.video),
      controls: '',
      autoplay: '',
      class:'w-full h-full',
    });
    stripPlayer.innerHTML = '';
    stripPlayer.append(video);
  }},
    t.strip ? h('img', {src: mediaUrl(t.strip), class:'w-full h-full object-contain bg-black'}) : null,
    h('div', {class:'absolute inset-0 flex items-center justify-center bg-black/30 text-white text-2xl'}, '▶'),
  );
  wrap.append(stripPlayer);
  wrap.append(
    h('div', {class:'flex items-center justify-between p-2 text-xs'},
      h('div', {class:'flex items-center gap-2'},
        h('span', {class:'font-mono font-semibold'}, 't' + String(t.take).padStart(3,'0')),
        isSelected && h('span', {class:'state-badge state-selected'}, '✓ selected')
      ),
      rw && !isSelected && h('button', {
        class:'text-gold-500 hover:underline',
        onclick: async () => {
          const reason = prompt('选这条 take 的理由？');
          if (reason == null) return;
          const r = await apiPost('/api/select', {ep, shot: shot.id, take: t.take, reason});
          if (r.exit === 0) {
            closeModal();
            route();
          } else {
            alert('select 失败: ' + (r.stderr || JSON.stringify(r)));
          }
        }
      }, 'select this take')
    )
  );
  return wrap;
}

let _modalKeyHandler = null;
function bindModalKeys(handler) {
  if (_modalKeyHandler) window.removeEventListener('keydown', _modalKeyHandler);
  _modalKeyHandler = handler;
  if (handler) window.addEventListener('keydown', handler);
}

function closeModal() {
  $('#modal-root').innerHTML = '';
  bindModalKeys(null);
}

// ── 视图: 剧情 / 分镜 ──────────────────────────────────────────
async function viewScript(main, hash) {
  const parts = hash.split('/');
  const ep = parts[2] || 'E01';
  const tab = parts[3] || 'script';
  const eps = await getSeries();
  const data = await api('/api/episode/' + ep);

  const tabs = [
    ['script', '剧本'],
    ['outline', '分场大纲'],
    ['beat_sheet', 'Beat Sheet'],
    ['shotlist_md', '分镜头脚本'],
    ['audio_script', '音频脚本'],
    ['characters_md', '角色画像'],
    ['promo', '宣传'],
  ];

  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-4 max-w-5xl'},
      h('div', {class:'flex items-center gap-3'},
        h('h2', {class:'text-xl font-semibold'}, '剧情 / 分镜'),
        episodeSelect(eps, ep, (newEp) => location.hash = '#/script/'+newEp+'/'+tab),
      ),
      h('div', {class:'flex flex-wrap gap-1 border-b border-ink-200 dark:border-ink-800'},
        ...tabs.map(([key, label]) => h('a', {
          href:'#/script/'+ep+'/'+key,
          class:'px-3 py-1.5 text-sm border-b-2 ' + (tab===key
            ? 'border-gold-500 text-ink-900 dark:text-white'
            : 'border-transparent text-ink-500 hover:text-ink-700 dark:hover:text-ink-200')
        }, label))
      ),
      tab === 'promo'
        ? promoGallery(data.promo)
        : h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-6 border border-ink-200 dark:border-ink-800'},
            md_panel(data[tab])
          )
    )
  );
}

// 宣传物料画廊：海报 / 群星图 / 字卡（episodes/<EP>/promo/）。整图不裁剪，点开 lightbox。
function promoGallery(items) {
  items = items || [];
  if (!items.length) {
    return h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-6 border border-ink-200 dark:border-ink-800 text-sm text-ink-400'},
      '（暂无宣传物料）放进 ', h('code', {class:'font-mono text-xs'}, 'episodes/<EP>/promo/'), ' 下的图片会出现在这里。');
  }
  const lbImages = items.map(it => ({src: it.path, caption: it.name}));
  return h('div', {class:'grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4'},
    ...items.map((it, i) => h('figure', {
        class:'group bg-white dark:bg-ink-900 rounded-lg border border-ink-200 dark:border-ink-800 overflow-hidden cursor-zoom-in hover:border-gold-500 transition-colors',
        onclick: () => openLightbox(lbImages, i),
      },
      h('div', {class:'bg-ink-100 dark:bg-ink-950 flex items-center justify-center', style:'aspect-ratio:16/9'},
        h('img', {src: thumbUrl(it.path, 'lg'), alt: it.name, loading:'lazy',
                  class:'max-w-full max-h-full object-contain group-hover:scale-[1.02] transition-transform'})
      ),
      h('figcaption', {class:'px-3 py-2 text-xs text-ink-600 dark:text-ink-300 font-medium truncate border-t border-ink-100 dark:border-ink-800'}, it.name)
    ))
  );
}

// ── 视图: 系列包装（片名 / 片头 / 片尾 / 配乐 / 地标Logo，series/packaging/，跨集复用）──
const PKG_CAT_ORDER = ['片名', '片头·开场', '片尾', '配乐', '地标Logo', '字卡', '其他'];
async function viewPackaging(main) {
  const items = (await api('/api/packaging')).packaging || [];
  const cats = PKG_CAT_ORDER.filter(c => items.some(it => it.category === c));
  let activeCat = 'all';      // 'all' | category
  let activeSub = 'all';      // 'all' | subcategory（仅 active 分类有子类时显示）

  main.innerHTML = '';
  const catBar = h('div', {class:'flex flex-wrap gap-2'});
  const subBar = h('div', {class:'flex flex-wrap gap-2'});
  const gallery = h('div', {});

  const chip = (label, on, count, onclick) => h('button', {
    class: 'px-3 py-1 rounded-full text-xs font-medium border transition-colors ' +
      (on ? 'bg-gold-500 text-white border-gold-500'
          : 'bg-white dark:bg-ink-900 text-ink-600 dark:text-ink-300 border-ink-200 dark:border-ink-800 hover:border-gold-500'),
    onclick,
  }, label, count != null ? h('span', {class:'ml-1.5 opacity-60'}, String(count)) : null);

  function render() {
    // 一级：分类
    catBar.innerHTML = '';
    catBar.append(chip('全部', activeCat === 'all', items.length, () => { activeCat = 'all'; activeSub = 'all'; render(); }));
    cats.forEach(c => catBar.append(chip(c, activeCat === c, items.filter(it => it.category === c).length,
      () => { activeCat = c; activeSub = 'all'; render(); })));
    // 二级：子类（仅当前分类有非空 subcategory 时）
    let shown = activeCat === 'all' ? items : items.filter(it => it.category === activeCat);
    const subs = [...new Set(shown.map(it => it.subcategory).filter(Boolean))].sort();
    subBar.innerHTML = '';
    if (subs.length > 1) {
      subBar.append(chip('全部子类', activeSub === 'all', null, () => { activeSub = 'all'; render(); }));
      subs.forEach(s => subBar.append(chip(s, activeSub === s, shown.filter(it => it.subcategory === s).length,
        () => { activeSub = s; render(); })));
    }
    if (activeSub !== 'all') shown = shown.filter(it => it.subcategory === activeSub);
    gallery.innerHTML = '';
    gallery.append(packagingGallery(shown));
  }

  main.append(
    h('div', {class:'space-y-4 max-w-6xl'},
      h('div', {class:'flex items-baseline gap-3'},
        h('h2', {class:'text-xl font-semibold'}, '系列包装'),
        h('span', {class:'text-xs text-ink-400'}, '片名 / 片头 / 片尾 / 配乐 / 地标Logo · 跨集复用'),
        h('span', {class:'text-xs font-mono px-1.5 py-0.5 rounded bg-gold-500/10 text-gold-600 dark:text-gold-400'}, String(items.length)),
      ),
      items.length ? catBar : null,
      items.length ? subBar : null,
      items.length
        ? gallery
        : h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-6 border border-ink-200 dark:border-ink-800 text-sm text-ink-400'},
            '（暂无系列包装物料）放进 ', h('code', {class:'font-mono text-xs'}, 'series/packaging/'), ' 下的图片 / 视频会出现在这里。'),
    )
  );
  if (items.length) render();
}

function isVideoPath(p) { return /\.(mp4|webm|mov)$/i.test(p || ''); }
function isAudioPath(p) { return /\.(mp3|wav|m4a|ogg)$/i.test(p || ''); }

// 系列包装画廊：图片走 lightbox，视频内联播放器；配乐按 cue 合卡（同 cue 全部 A/B·
// 窗口·全曲 变体收进一张卡 + modal，参照声音 tab）。series/packaging/，混排。
function packagingGallery(items) {
  items = items || [];
  const imgs = items.filter(it => it.kind === 'image').map(it => ({src: it.path, caption: it.name}));
  return h('div', {class:'grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4'},
    ...items.map((it) => it.kind === 'audio' ? packagingMusicCard(it) : packagingMediaFigure(it, imgs)));
}

// 配乐 cue 卡：♪ + cue 名 + 变体数；卡上快听代表条（窗口 A），点卡弹 modal 看全变体。
function packagingMusicCard(it) {
  const n = it.variant_count || (it.variants || []).length;
  return h('figure', {
      class:'group bg-white dark:bg-ink-900 rounded-lg border border-ink-200 dark:border-ink-800 overflow-hidden hover:border-gold-500 transition-colors cursor-pointer flex flex-col',
      onclick: () => openPkgMusicModal(it),
      title: `点击：全部 ${n} 个变体（A/B · 窗口 · 全曲）`,
    },
    h('div', {class:'bg-gradient-to-br from-ink-800 to-ink-950 flex flex-col items-center justify-center gap-1.5 p-4', style:'aspect-ratio:16/9'},
      h('div', {class:'text-4xl text-gold-500'}, '♪'),
      h('div', {class:'text-sm text-ink-100 font-medium text-center px-2 line-clamp-2'}, it.cue),
      h('div', {class:'text-[11px] text-ink-400'}, `${n} 个变体`),
    ),
    // 代表条快听（不冒泡到 modal）
    h('div', {class:'px-3 pt-2', onclick: (e)=>e.stopPropagation()},
      h('audio', {src: mediaUrl(it.path), controls:'', preload:'none', class:'w-full h-8'})),
    h('figcaption', {class:'px-3 py-2 text-xs text-ink-600 dark:text-ink-300 font-medium flex items-center gap-1.5', title: it.variant},
      h('span', {class:'truncate flex-1 text-ink-400'}, it.variant),
      it.subcategory ? h('span', {class:'shrink-0 text-[10px] px-1 py-0.5 rounded bg-gold-500/10 text-gold-600 dark:text-gold-400'}, it.subcategory) : null,
    ),
  );
}

// 图片/视频卡（每文件一张）。
function packagingMediaFigure(it, imgs) {
  const frame = it.kind === 'video'
    ? h('div', {class:'bg-black flex items-center justify-center', style:'aspect-ratio:16/9'},
        h('video', {src: mediaUrl(it.path), controls:'', preload:'metadata', playsinline:'',
                    class:'max-w-full max-h-full'}))
    : h('div', {class:'bg-ink-100 dark:bg-ink-950 flex items-center justify-center cursor-zoom-in', style:'aspect-ratio:16/9',
                onclick: () => openLightbox(imgs, Math.max(0, imgs.findIndex(x => x.src === it.path)))},
        h('img', {src: thumbUrl(it.path, 'lg'), alt: it.name, loading:'lazy',
                  class:'max-w-full max-h-full object-contain hover:scale-[1.02] transition-transform'}));
  return h('figure', {class:'group bg-white dark:bg-ink-900 rounded-lg border border-ink-200 dark:border-ink-800 overflow-hidden hover:border-gold-500 transition-colors'},
    frame,
    h('figcaption', {class:'px-3 py-2 text-xs text-ink-600 dark:text-ink-300 font-medium border-t border-ink-100 dark:border-ink-800 flex items-center gap-1.5', title: it.name},
      h('span', {class:'truncate flex-1'}, it.name),
      it.subcategory ? h('span', {class:'shrink-0 text-[10px] px-1 py-0.5 rounded bg-gold-500/10 text-gold-600 dark:text-gold-400'}, it.subcategory) : null,
    )
  );
}

// 配乐 cue modal：列同 cue 全部变体（窗口/全曲分标签），各带播放器。
function openPkgMusicModal(it) {
  $('#modal-root').innerHTML = '';
  const variants = it.variants || [];
  const modal = h('div', {class:'modal-overlay', onclick: closeModal});
  const row = (v) => h('div', {class:'rounded-lg border border-ink-200 dark:border-ink-800 p-3 space-y-1.5'},
    h('div', {class:'flex items-center gap-2 flex-wrap'},
      h('span', {class:'text-sm font-medium'}, v.variant || '母带'),
      h('span', {class:'text-[10px] px-1 py-0.5 rounded ' + (v.full
        ? 'bg-gold-500/10 text-gold-600 dark:text-gold-400'
        : 'bg-ink-100 dark:bg-ink-800 text-ink-500')}, v.full ? '全曲' : '窗口'),
      h('span', {class:'text-[10px] text-ink-400 ml-auto font-mono truncate max-w-[55%]', title: v.name}, v.name),
    ),
    h('audio', {controls:'', preload:'none', class:'w-full h-9', src: mediaUrl(v.path)}),
  );
  const card = h('div', {class:'modal-card p-6 space-y-4', onclick: (e)=>e.stopPropagation()},
    h('div', {class:'flex items-start justify-between gap-3'},
      h('div', {class:'flex items-center gap-2 flex-wrap'},
        h('h3', {class:'text-lg font-semibold tracking-tight'}, it.cue),
        it.subcategory ? h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-gold-500/10 text-gold-600 dark:text-gold-400'}, it.subcategory) : null,
        h('span', {class:'text-xs px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500'}, variants.length + ' 变体'),
      ),
      h('button', {class:'text-ink-400 hover:text-ink-700 dark:hover:text-ink-200 text-2xl leading-none shrink-0', onClick: closeModal}, '×'),
    ),
    h('div', {class:'text-xs text-ink-400'}, 'series/packaging · 同 cue 全部 A/B · 窗口 · 全曲 母带'),
    h('div', {class:'space-y-2 max-h-[60vh] overflow-y-auto pr-1'}, ...variants.map(row)),
  );
  modal.append(card);
  $('#modal-root').append(modal);
  bindModalKeys((e) => { if (e.key === 'Escape') closeModal(); });
}

function md_panel(text) {
  if (!text) return h('div', {class:'text-ink-400 text-sm'}, '（无此文档）');
  const div = h('div', {class:'prose-bodhi'});
  div.innerHTML = md(text);
  return div;
}

function shotListTable(shots, ep) {
  return h('div', {class:'overflow-x-auto'},
    h('table', {class:'w-full text-sm'},
      h('thead', {class:'border-b border-ink-200 dark:border-ink-800 text-xs uppercase text-ink-400'},
        h('tr', {},
          ...['', 'M', '场景', 'shot', '时长', 'state', '台词', '动作', '成本']
            .map(t => h('th', {class:'text-left px-2 py-2 font-medium'}, t))
        )
      ),
      h('tbody', {},
        ...shots.map(s => {
          const prev = shotPreviewSrc(s);
          return h('tr', {class:'border-b border-ink-100 dark:border-ink-800/50 hover:bg-ink-50 dark:hover:bg-ink-800/50 cursor-pointer',
          onclick: () => openShotDetail(ep, s.id, {shot: s, siblings: shots}) },
          h('td', {class:'px-2 py-1.5'},
            prev
              ? h('img', {src: thumbUrl(prev, 'sm'), class:'w-16 h-9 object-cover rounded bg-ink-900', loading:'lazy'})
              : h('div', {class:'w-16 h-9 rounded bg-ink-100 dark:bg-ink-800'})
          ),
          h('td', {class:'px-2 py-1.5 font-mono'}, s.id),
          h('td', {class:'px-2 py-1.5 text-ink-600 dark:text-ink-300'}, s.scene || ''),
          h('td', {class:'px-2 py-1.5 text-xs text-ink-500'}, [s.shot_size, s.movement].filter(Boolean).join(' / ')),
          h('td', {class:'px-2 py-1.5 font-mono text-xs'}, (s.duration_sec||'?')+'s'),
          h('td', {class:'px-2 py-1.5'}, h('span', {class:'state-badge state-'+s.state}, s.state.replace('-', ' '))),
          h('td', {class:'px-2 py-1.5 text-xs max-w-xs truncate'}, s.dialogue || ''),
          h('td', {class:'px-2 py-1.5 text-xs text-ink-500 max-w-xs truncate'}, s.action || ''),
          h('td', {class:'px-2 py-1.5 font-mono text-xs text-right'}, fmtCny(s.cost_cny)),
        );
        })
      )
    )
  );
}

// ── 视图: 角色 ─────────────────────────────────────────────────
// ── 角色页通用小组件 ──────────────────────────────────────────
const COLOR_HEX = [
  [/pure.?white|纯白/, '#f4f3ee'], [/ivory|象牙/, '#efe6d3'], [/silver|冷银|银/, '#b9bec7'],
  [/sandstone|砂石/, '#c9a878'], [/crimson|绯红|深红/, '#8e1f2f'], [/emerald|翠绿/, '#1f7a4d'],
  [/halo|radiant/, '#e3c061'], [/gold|金/, '#c9a23a'], [/ochre|赭/, '#b06a2a'],
  [/saffron|橙/, '#e08a1e'], [/violet|紫/, '#5a2d82'], [/blue|蓝/, '#2b5fa3'],
  [/green|绿/, '#2e7d4f'], [/lamp|烛|amber|琥珀/, '#d99a3d'], [/shadow|影|墨/, '#2a2420'],
  [/grey|gray|灰/, '#8a8a88'], [/brown|褐/, '#6c4a2f'], [/dawn|朝阳/, '#e8c8a0'],
  [/moon|月/, '#9fb4c8'], [/black|黑/, '#1b1b1b'], [/red|红/, '#a82430'], [/white|白/, '#f4f3ee'],
];
function colorSwatches(line, size) {
  if (!line) return null;
  const toks = line.split(/[·,，+、]/).map(t => t.trim()).filter(Boolean);
  if (!toks.length) return null;
  const dim = size === 'lg' ? 'w-5 h-5' : 'w-3.5 h-3.5';
  return h('div', {class:'flex items-center gap-1', title: line},
    ...toks.map(t => {
      const hit = COLOR_HEX.find(([re]) => re.test(t.toLowerCase()));
      return h('span', {class:`inline-block ${dim} rounded-sm border border-black/15 dark:border-white/15 shrink-0`,
                        title: t, style: 'background:' + (hit ? hit[1] : '#999')});
    }));
}
const ROLE_BADGE_CLS = {
  '主角': 'bg-gold-500/15 text-gold-600 dark:text-gold-400',
  '反派': 'bg-red-500/10 text-red-500',
  '跨集': 'bg-sky-500/10 text-sky-600 dark:text-sky-400',
  '配角': 'bg-ink-100 dark:bg-ink-800 text-ink-500 dark:text-ink-400',
  '群像': 'bg-ink-100 dark:bg-ink-800 text-ink-400',
};
const roleBadge = (cls) => cls ? h('span', {class:'text-[10px] px-1.5 py-0.5 rounded ' + (ROLE_BADGE_CLS[cls] || ROLE_BADGE_CLS['配角'])}, cls) : null;
function anchorBadges(a) {
  const defs = [['multiview_facepass','MV','intl face-pass 多视图锚'], ['portrait_3q_left','3Q','3/4 侧脸锚'], ['full_body_front','FB','全身正面锚']];
  return h('div', {class:'flex gap-1'},
    ...defs.map(([k, label, tip]) => {
      const v = a ? a[k] : null;
      return h('span', {
        class: 'text-[10px] px-1 py-0.5 rounded font-mono ' + (v != null
          ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
          : 'bg-red-500/10 text-red-500'),
        title: tip + (v != null ? ` · published v${v}` : ' · 缺（未 publish）'),
      }, v != null ? `${label} v${v}` : `${label} ✗`);
    }));
}
const usageChips = (usage) => h('div', {class:'flex flex-wrap gap-1'},
  ...(usage || []).map(u => h('a', {
    href: '#/shots/' + u.ep + '?scene=' + u.scene_id,
    onclick: (e) => e.stopPropagation(),
    class: 'text-[10px] px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 font-mono hover:text-gold-500 ' +
      (u.done >= u.total ? 'text-emerald-600 dark:text-emerald-400' : 'text-ink-500 dark:text-ink-400'),
    title: (u.scene_name || '') + ` · 选片 ${u.done}/${u.total}`,
  }, `${u.ep}·${u.scene_id} ${u.done}/${u.total}`)));

async function viewCharacters(main, hash) {
  const parts = hash.split('?')[0].split('/');
  if (parts[2]) return viewCharacterDetail(main, decodeURIComponent(parts[2]));
  const d = await api('/api/characters');
  const qIdx = hash.indexOf('?');
  const params = new URLSearchParams(qIdx >= 0 ? hash.slice(qIdx + 1) : '');
  const roleFilter = params.get('role') || '';
  const anchorFilter = params.get('anchor') || '';
  const epFilter = params.get('ep') || '';
  const sceneFilter2 = params.get('scene') || '';
  const mkHash = (over) => {
    const q = Object.assign({role: roleFilter, anchor: anchorFilter, ep: epFilter, scene: sceneFilter2}, over);
    const sp = new URLSearchParams();
    if (q.role) sp.set('role', q.role);
    if (q.anchor) sp.set('anchor', q.anchor);
    if (q.ep) sp.set('ep', q.ep);
    if (q.ep && q.scene) sp.set('scene', q.scene);
    const qs = sp.toString();
    return '#/characters' + (qs ? '?' + qs : '');
  };
  const chip = (active, href, label) => h('a', {
    href,
    class: 'text-xs px-2.5 py-1 rounded ' + (active
      ? 'bg-ink-900 text-white dark:bg-white dark:text-ink-900'
      : 'bg-ink-100 text-ink-600 dark:bg-ink-800 dark:text-ink-300 hover:bg-ink-200 dark:hover:bg-ink-700'),
  }, label);

  const roleOrder = ['主角', '反派', '跨集', '配角', '群像', '其他'];
  const present = roleOrder.filter(r => d.items.some(c => c.role_class === r));
  const epIds = [...new Set(d.items.flatMap(c => (c.usage || []).map(u => u.ep)))].sort();
  const sceneIds = epFilter
    ? [...new Set(d.items.flatMap(c => (c.usage || []).filter(u => u.ep === epFilter).map(u => u.scene_id)))].filter(Boolean).sort()
    : [];
  let items = d.items;
  if (roleFilter) items = items.filter(c => c.role_class === roleFilter);
  if (anchorFilter === 'missing-mv') items = items.filter(c => !c.anchors || c.anchors.multiview_facepass == null);
  if (anchorFilter === 'unused') items = items.filter(c => !(c.usage || []).length);
  if (epFilter) items = items.filter(c => (c.usage || []).some(u => u.ep === epFilter && (!sceneFilter2 || u.scene_id === sceneFilter2)));

  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-4'},
      h('h2', {class:'text-xl font-semibold'}, '角色 (' + items.length + (items.length !== d.items.length ? '/' + d.items.length : '') + ')'),
      h('div', {class:'flex items-center gap-1.5 flex-wrap'},
        chip(!roleFilter, mkHash({role:''}), '全部'),
        ...present.map(r => chip(roleFilter === r, mkHash({role: r}), r + ' (' + d.items.filter(c => c.role_class === r).length + ')')),
        h('span', {class:'w-px h-4 bg-ink-200 dark:bg-ink-700 mx-1'}),
        chip(anchorFilter === 'missing-mv', mkHash({anchor: anchorFilter === 'missing-mv' ? '' : 'missing-mv'}), '缺 MV 锚 (' + d.items.filter(c => !c.anchors || c.anchors.multiview_facepass == null).length + ')'),
        chip(anchorFilter === 'unused', mkHash({anchor: anchorFilter === 'unused' ? '' : 'unused'}), '未出镜 (' + d.items.filter(c => !(c.usage || []).length).length + ')'),
      ),
      // 剧集 / S0X 出镜筛选
      h('div', {class:'flex items-center gap-1.5 flex-wrap'},
        chip(!epFilter, mkHash({ep: '', scene: ''}), '全部集'),
        ...epIds.map(e => chip(epFilter === e, mkHash({ep: e, scene: ''}),
          e + ' (' + d.items.filter(c => (c.usage || []).some(u => u.ep === e)).length + ')')),
        epFilter && sceneIds.length ? h('span', {class:'w-px h-4 bg-ink-200 dark:bg-ink-700 mx-1'}) : null,
        ...(epFilter ? [
          chip(!sceneFilter2, mkHash({scene: ''}), '全场'),
          ...sceneIds.map(sid => chip(sceneFilter2 === sid, mkHash({scene: sid}),
            sid + ' (' + d.items.filter(c => (c.usage || []).some(u => u.ep === epFilter && u.scene_id === sid)).length + ')')),
        ] : []),
      ),
      items.length === 0
        ? h('div', {class:'text-ink-400 text-sm py-8 text-center'}, '此筛选下无角色')
        : h('div', {class:'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3'},
        ...items.map(c => h('a', {
          href: '#/characters/' + encodeURIComponent(c.name),
          class: 'bg-white dark:bg-ink-900 rounded-lg overflow-hidden border border-ink-200 dark:border-ink-800 lift block'
        },
          c.cover ? h('img', {
            src: thumbUrl(c.cover, 'md'),
            class:'w-full aspect-video object-contain bg-ink-100 dark:bg-ink-800 zoomable',
            loading:'lazy',
            onclick: (e) => { e.preventDefault(); openLightbox(c.cover, 0, c.name); },
          })
                  : h('div', {class:'aspect-video bg-ink-100 dark:bg-ink-800'}),
          h('div', {class:'p-3 space-y-1.5'},
            h('div', {class:'flex items-center gap-1.5'},
              h('div', {class:'font-medium'}, c.name),
              roleBadge(c.role_class),
            ),
            h('div', {class:'text-xs text-ink-500 line-clamp-1'}, c.summary || '—'),
            colorSwatches(c.color_identity),
            anchorBadges(c.anchors),
            usageChips(c.usage),
            h('div', {class:'text-xs text-ink-400 font-mono'},
              `${c.asset_counts.base}b · ${c.asset_counts.expressions}e · ${c.asset_counts.costumes}c`
            )
          )
        ))
      )
    )
  );
}

async function viewCharacterDetail(main, name) {
  const [d, usage] = await Promise.all([
    api('/api/character/' + encodeURIComponent(name)),
    api('/api/character-usage/' + encodeURIComponent(name)),
  ]);
  const baseItemPath = (prefix) => {
    const it = (d.base || []).find(x => x.stem === prefix || x.stem.startsWith(prefix));
    if (!it || !it.versions?.length) return null;
    const v = it.versions.find(v => v.version === it.locked_version) || it.versions[it.versions.length - 1];
    return v?.path || null;
  };

  // 出镜时间线（shot-list 计划层）
  const usageTimeline = (d.usage_scenes || []).length ? h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800 space-y-2'},
    h('h3', {class:'font-medium'}, '出镜时间线',
      h('span', {class:'text-xs text-ink-400 font-normal ml-2'}, '（来源：shot-list characters）')),
    ...(d.usage_scenes || []).map(u => h('div', {class:'flex items-center gap-2 flex-wrap'},
      h('a', {href:'#/shots/' + u.ep + '?scene=' + u.scene_id,
              class:'font-mono text-xs font-semibold text-gold-600 dark:text-gold-400 hover:underline w-20 shrink-0'},
        u.ep + '·' + u.scene_id),
      h('span', {class:'text-xs text-ink-500 w-44 shrink-0 line-clamp-1'}, u.scene_name || ''),
      h('div', {class:'h-1.5 rounded bg-ink-100 dark:bg-ink-800 w-28 shrink-0 overflow-hidden'},
        h('div', {class:'h-full bg-emerald-500/70', style:'width:' + (u.total ? Math.round(u.done*100/u.total) : 0) + '%'})),
      h('span', {class:'text-xs text-ink-400 font-mono'}, u.done + '/' + u.total),
      h('div', {class:'flex flex-wrap gap-1'},
        ...(u.shots || []).map(s => h('a', {
          href:'#/shots/' + u.ep + '?scene=' + u.scene_id,
          class:'text-[10px] px-1 py-0.5 rounded font-mono ' + (s.state === 'selected' || s.state === 'cut'
            ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
            : 'bg-ink-100 dark:bg-ink-800 text-ink-400'),
          title: s.state || '',
        }, s.id))),
    ))
  ) : null;

  // 身份核对：锁定锚 vs 最近 selected take strips
  const anchorImgs = [
    ['base/01 锁定', baseItemPath('01')],
    ['multiview 锚', baseItemPath('multiview_facepass')],
    ['3/4 侧脸', baseItemPath('portrait_3q_left')],
  ].filter(([, p]) => p);
  const identitySection = (anchorImgs.length || (d.recent_selected || []).length) ? h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800 space-y-3'},
    h('h3', {class:'font-medium'}, '身份核对',
      h('span', {class:'text-xs text-ink-400 font-normal ml-2'}, '锁定锚 ↔ 最近选定 take（脸漂检查）')),
    h('div', {class:'flex gap-2 flex-wrap'},
      ...anchorImgs.map(([label, p], i) => h('div', {class:'text-center'},
        h('img', {src: thumbUrl(p, 'md'), class:'h-28 rounded zoomable object-cover',
                  onclick: () => openLightbox(anchorImgs.map(([l, x]) => ({src: x, caption: name + ' · ' + l})), i)}),
        h('div', {class:'text-[10px] text-ink-400 mt-1'}, label)))),
    (d.recent_selected || []).length ? h('div', {class:'space-y-1.5'},
      ...(d.recent_selected || []).map((r, i) => h('div', {class:'flex items-center gap-2'},
        h('span', {class:'font-mono text-[11px] text-ink-500 w-24 shrink-0'}, r.ep + '.' + r.shot + ' t' + r.take),
        h('img', {src: thumbUrl(r.strip, 'lg'), class:'h-12 rounded zoomable object-contain',
                  onclick: () => openLightbox((d.recent_selected || []).map(x => ({src: x.strip, caption: x.ep + '.' + x.shot + ' t' + x.take})), i)}),
      ))
    ) : h('div', {class:'text-xs text-ink-400'}, '暂无 selected take'),
  ) : null;

  // 形态映射（character-lock.jsonl 实际引用层）
  const formsSection = (d.forms || []).length ? h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800 space-y-2'},
    h('h3', {class:'font-medium'}, '形态 → 场映射',
      h('span', {class:'text-xs text-ink-400 font-normal ml-2'}, '（来源：character-lock.jsonl，2026-05-14 起记录）')),
    ...(d.forms || []).map(f => h('div', {class:'flex items-center gap-2 flex-wrap'},
      h('span', {class:'font-mono text-xs w-56 shrink-0'}, f.asset + (f.versions.length ? ' v' + f.versions.join('/v') : '')),
      h('span', {class:'text-xs text-ink-400 shrink-0'}, f.shots.length + ' 镜'),
      h('div', {class:'flex flex-wrap gap-1'},
        ...f.scenes.map(sc => {
          const [sep, ssid] = sc.split('·');
          return h('a', {href:'#/shots/' + sep + '?scene=' + ssid,
                         class:'text-[10px] px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-500 dark:text-ink-400 font-mono hover:text-gold-500'}, sc);
        })),
    ))
  ) : null;

  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-6 max-w-6xl'},
      h('div', {class:'flex items-center gap-3 flex-wrap'},
        h('a', {href:'#/characters', class:'text-sm text-ink-500 hover:underline'}, '← 角色'),
        h('h2', {class:'text-2xl font-semibold'}, name),
        roleBadge(d.role_class),
        colorSwatches(d.color_identity, 'lg'),
        anchorBadges(d.anchors),
        h('div', {class:'text-xs text-ink-500'},
          Object.keys(usage.by_asset||{}).length + ' 资产用过 · ' +
          (usage.shots_using_character||[]).length + ' 镜')
      ),
      usageTimeline,
      identitySection,
      ['base', 'expressions', 'costumes'].map(kind => assetMatrix(kind, d[kind] || [])),
      formsSection,
      // 跨镜使用追踪
      Object.keys(usage.by_asset || {}).length > 0 && characterUsageSection(usage),
      d.character_md && h('details', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
        h('summary', {class:'cursor-pointer font-medium'}, 'CHARACTER.md'),
        (() => { const e = h('div', {class:'prose-bodhi mt-3'}); e.innerHTML = md(d.character_md); return e; })()
      )
    )
  );
}

function characterUsageSection(usage) {
  const assets = Object.keys(usage.by_asset || {});
  return h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800 space-y-3'},
    h('h3', {class:'font-medium'},
      '跨镜使用追踪',
      h('span', {class:'text-xs text-ink-400 font-normal ml-2'}, '（来源：runs.jsonl input_refs）')
    ),
    h('div', {class:'space-y-3'},
      ...assets.map(a => {
        const uses = usage.by_asset[a];
        const shotSet = new Set(uses.map(u => `${u.ep}.${u.shot||''}`));
        const stem = a.split('/').slice(-2).join('/');
        return h('div', {class:'border-l-2 border-gold-500/30 pl-3'},
          h('div', {class:'flex items-center gap-3 mb-1'},
            h('span', {class:'font-mono text-xs'}, stem),
            h('span', {class:'text-xs text-ink-400'}, `${uses.length} 次 / ${shotSet.size} 镜`),
          ),
          h('div', {class:'flex flex-wrap gap-1'},
            ...Array.from(shotSet).filter(s => s.endsWith('.') === false).sort().map(s => {
              const [sep, ssid] = s.split('.');
              return h('button', {
                class:'state-badge state-has-prompt font-mono cursor-pointer',
                title: '打开 ' + s + ' 详情',
                onclick: () => openShotDetail(sep, ssid),
              }, s);
            })
          )
        );
      })
    )
  );
}

function assetMatrix(kind, items) {
  if (!items.length) return h('div', {class:'text-sm text-ink-400'}, kind + '（无）');
  return h('div', {class:'space-y-3'},
    h('h3', {class:'font-medium uppercase text-xs tracking-wider text-ink-500'}, kind),
    h('div', {class:'space-y-3'},
      ...items.map(it => h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-4 border border-ink-200 dark:border-ink-800'},
        h('div', {class:'flex items-baseline justify-between mb-2'},
          h('div', {class:'font-medium'}, it.stem),
          h('div', {class:'flex items-center gap-2'},
            it.locked_version != null && h('div', {class:'text-xs text-gold-500 font-mono'}, '🔒 v' + it.locked_version),
            it.published_path && h('button', {
              class:'text-xs text-ink-400 hover:text-gold-500',
              title:'编辑 lock_reason（需 --rw）',
              onclick: () => editLockReason(it.published_path, it.lock_reason, it.stem),
            }, '✎'),
          )
        ),
        it.lock_reason && h('div', {class:'text-xs text-ink-500 mb-2 italic'}, it.lock_reason),
        h('div', {class:'flex gap-2 overflow-x-auto pb-1'},
          ...it.versions.map((v, i) => h('div', {
            class: 'shrink-0 w-32',
            title: 'v' + v.version + ' · ' + v.path,
          },
            h('img', {
              src: thumbUrl(v.path, 'sm'),
              class: 'w-full aspect-square object-cover rounded zoomable ' + (v.version === it.locked_version ? 'locked-border' : ''),
              loading:'lazy',
              onclick: () => openLightbox(
                it.versions.map(vv => ({src: vv.path, caption: `${it.stem} · v${String(vv.version).padStart(3,'0')}${vv.version===it.locked_version?' 🔒':''}`})),
                i
              ),
            }),
            h('div', {class:'text-xs text-center mt-1 font-mono ' + (v.version === it.locked_version ? 'text-gold-500' : 'text-ink-500')},
              v.version ? 'v' + String(v.version).padStart(3,'0') : 'flat'
            )
          ))
        )
      ))
    )
  );
}

// ── 视图: 场景 / 道具（通用） ─────────────────────────────────
function assetCard(it, kind, groupItems) {
  return h('div', {class:'bg-white dark:bg-ink-900 rounded-lg overflow-hidden border border-ink-200 dark:border-ink-800 lift'},
    it.path ? h('img', {
      src: thumbUrl(it.path, 'md'),
      class:'w-full aspect-video object-contain bg-ink-100 dark:bg-ink-800 zoomable',
      onclick: () => openLightbox(
        groupItems.filter(x => x.path).map(x => ({src: x.path, caption: `${x.stem}${x.locked_version!=null?` · v${x.locked_version} 🔒`:''}`})),
        Math.max(0, groupItems.filter(x => x.path).findIndex(x => x.key === it.key))
      ),
    })
            : h('div', {class:'aspect-video bg-ink-100 dark:bg-ink-800'}),
    h('div', {class:'p-3'},
      h('div', {class:'flex items-baseline justify-between'},
        h('div', {class:'font-medium text-sm line-clamp-1', title: it.key}, it.stem),
        it.published_json && h('button', {
          class:'text-xs text-ink-400 hover:text-gold-500 ml-2 shrink-0',
          title:'编辑 lock_reason（需 --rw）',
          onclick: () => editLockReason(it.published_json, it.lock_reason, it.stem),
        }, '✎'),
      ),
      it.locked_version != null && h('div', {class:'text-xs text-gold-500 mt-0.5 font-mono'}, '🔒 v' + it.locked_version),
      it.legacy && h('div', {class:'text-xs text-ink-400 mt-0.5'}, '散装 · 未版本化'),
      (it.used_by||[]).length ? h('div', {class:'flex flex-wrap gap-1 mt-1.5'},
        ...it.used_by.map(u => h('a', {
          href: '#/shots/' + u.ep + '?scene=' + u.scene_id,
          class: 'text-[11px] px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-600 dark:text-ink-300 hover:text-gold-500 hover:bg-gold-500/10 font-mono',
          title: u.scene_name || u.scene_id,
        }, u.ep + '·' + u.scene_id + (u.shot_count ? ' ×' + u.shot_count : '')))
      ) : (kind === 'scenes' ? h('div', {class:'text-[11px] text-ink-300 dark:text-ink-600 mt-1.5'}, '未被任何 S0X 引用') : null),
      it.lock_reason && h('div', {class:'text-xs text-ink-500 mt-1 line-clamp-2 italic'}, it.lock_reason),
    )
  );
}

const assetGrid = (items, kind) => h('div', {class:'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3'},
  ...items.map(it => assetCard(it, kind, items)));

async function viewAssetList(main, hash, kind) {
  const d = await api('/api/' + kind);
  main.innerHTML = '';

  // 道具：平铺；场景：按 realm 大类聚成卡片，点开 modal 看该大类全部素材
  if (kind !== 'scenes') {
    main.append(
      h('div', {class:'space-y-4'},
        h('h2', {class:'text-xl font-semibold'}, '道具 (' + d.items.length + ')'),
        assetGrid(d.items, kind)
      )
    );
    return;
  }

  // ── 场景：按 realm 大类聚成卡片（scenes/realms.json）；点卡片 → modal 全素材 ──
  const realms = d.realms || [];
  // 筛选栏：realm chip（状态进 hash query，刷新不丢）
  const qIdx = hash.indexOf('?');
  const params = new URLSearchParams(qIdx >= 0 ? hash.slice(qIdx + 1) : '');
  const realmFilter = params.get('realm') || '__all';
  const mkHash = (slug) => '#/scenes' + (slug && slug !== '__all' ? '?realm=' + encodeURIComponent(slug) : '');
  const shown = realmFilter === '__all' ? realms : realms.filter(r => r.slug === realmFilter);

  const realmChip = (slug, label, count, current) => h('a', {
    href: mkHash(slug),
    class: 'inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium border transition-colors ' +
      (current === slug
        ? 'bg-gold-500 border-gold-500 text-white'
        : 'bg-white dark:bg-ink-900 border-ink-200 dark:border-ink-700 text-ink-600 dark:text-ink-300 hover:border-gold-400 hover:text-gold-600'),
  }, label, count != null ? h('span', {class:'font-mono ' + (current === slug ? 'text-white/80' : 'text-ink-400')}, count) : null);

  main.append(
    h('div', {class:'space-y-4'},
      h('div', {class:'flex items-baseline gap-3 flex-wrap'},
        h('h2', {class:'text-xl font-semibold'}, '场景 · 大类 (' + realms.length + ')'),
        h('span', {class:'text-xs text-ink-400'},
          realms.reduce((a, r) => a + r.member_count, 0) + ' 子场景 · ' +
          realms.reduce((a, r) => a + r.material_count, 0) + ' 素材 · 点卡片看该大类全部图'),
      ),
      h('div', {class:'flex items-center gap-1.5 flex-wrap'},
        realmChip('__all', '全部', realms.length, realmFilter),
        ...realms.map(r => realmChip(r.slug, r.name, r.material_count, realmFilter)),
      ),
      h('div', {class:'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3'},
        ...shown.map(sceneRealmCard)
      ),
    )
  );
}

function sceneRealmCard(r) {
  return h('div', {
    class:'bg-white dark:bg-ink-900 rounded-lg overflow-hidden border border-ink-200 dark:border-ink-800 lift cursor-pointer',
    onclick: () => openSceneRealmModal(r),
  },
    r.cover ? h('img', {src: thumbUrl(r.cover, 'md'), class:'w-full aspect-video object-contain bg-ink-100 dark:bg-ink-800', loading:'lazy'})
            : h('div', {class:'aspect-video bg-ink-100 dark:bg-ink-800'}),
    h('div', {class:'p-3'},
      h('div', {class:'font-medium text-sm line-clamp-1', title:r.name}, r.name),
      h('div', {class:'text-xs text-ink-400 mt-0.5 font-mono'},
        r.member_count + ' 子场景 · ' + r.material_count + ' 素材'),
    )
  );
}

// ── 场景大类 modal：该 realm 下全部子场景 / 变体 / 多角度 / 各版本 ──
function openSceneRealmModal(r) {
  $('#modal-root').innerHTML = '';
  const modal = h('div', {class:'modal-overlay', onclick: closeModal});
  // 扁平全素材列表（lightbox 用，顺序与下方网格一致）
  const allImgs = r.members.flatMap(m => m.materials.map(mat => ({
    src: mat.path,
    caption: r.name + ' · ' + m.label + (mat.label && mat.label !== m.label ? ' · ' + mat.label : ''),
  })));
  const card = h('div', {class:'modal-card p-6 space-y-5', onclick:(e)=>e.stopPropagation()});
  card.append(
    h('div', {class:'flex items-baseline justify-between gap-3 border-b border-ink-200 dark:border-ink-800 pb-2'},
      h('h3', {class:'text-lg font-semibold'}, r.name),
      h('div', {class:'flex items-center gap-3'},
        h('span', {class:'text-xs text-ink-400 font-mono'}, r.member_count + ' 子场景 · ' + r.material_count + ' 素材'),
        h('button', {class:'text-2xl text-ink-400 hover:text-ink-700 dark:hover:text-ink-200 leading-none', onclick: closeModal}, '×'),
      ),
    ),
  );
  let idxBase = 0;
  for (const m of r.members) {
    const start = idxBase;
    card.append(
      h('div', {class:'space-y-2'},
        h('div', {class:'flex items-center gap-2 flex-wrap'},
          h('div', {class:'font-medium text-sm'}, m.label),
          m.locked_version != null ? h('span', {class:'text-xs text-gold-500 font-mono'}, '🔒 v' + m.locked_version) : null,
          h('span', {class:'text-xs text-ink-400'}, m.materials.length + ' 图'),
          ...(m.used_by || []).map(u => h('a', {
            href:'#/shots/' + u.ep + '?scene=' + u.scene_id,
            class:'text-[11px] px-1.5 py-0.5 rounded bg-ink-100 dark:bg-ink-800 text-ink-600 dark:text-ink-300 hover:text-gold-500 hover:bg-gold-500/10 font-mono',
            title:'打开镜次面板该场', onclick: closeModal,
          }, u.ep + '·' + u.scene_id + (u.shot_count ? ' ×' + u.shot_count : ''))),
        ),
        h('div', {class:'grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5 gap-2'},
          ...m.materials.map((mat, i) => h('div', {class:'space-y-0.5'},
            h('img', {
              src: thumbUrl(mat.path, 'sm'),
              class:'w-full aspect-square object-cover rounded zoomable ' + (mat.published ? 'locked-border' : ''),
              loading:'lazy',
              onclick: () => openLightbox(allImgs, start + i),
            }),
            h('div', {class:'text-[10px] text-center font-mono text-ink-400 line-clamp-1', title:mat.label},
              mat.sub ? (mat.sub + (mat.version ? ' v' + String(mat.version).padStart(3,'0') : ''))
                      : (mat.version ? 'v' + String(mat.version).padStart(3,'0') : (mat.published ? '当前' : (mat.label || '')))
            ),
          ))
        )
      )
    );
    idxBase += m.materials.length;
  }
  modal.append(card);
  $('#modal-root').append(modal);
  bindModalKeys((e) => { if (e.key === 'Escape') closeModal(); });
}

// ── 视图: 预算 ─────────────────────────────────────────────────
async function viewBudget(main) {
  const d = await api('/api/budget');
  const eps = await getSeries();
  const totalCap = eps.reduce((s,e)=>s+(e.budget_cap_cny||0), 0);

  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-6 max-w-5xl'},
      h('h2', {class:'text-xl font-semibold'}, '预算'),
      h('div', {class:'grid grid-cols-3 gap-3'},
        statCard('累计花费', fmtCny(d.total_cny), '占总预算 ' + (totalCap ? Math.round(d.total_cny*100/totalCap) : 0) + '%'),
        statCard('总预算 cap', fmtCny(totalCap), eps.length + ' 集'),
        statCard('剩余', fmtCny(totalCap - d.total_cny)),
      ),
      // by stage
      h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
        h('h3', {class:'font-medium mb-3'}, '按 stage'),
        h('div', {class:'space-y-2'},
          ...(d.by_stage || []).map(s => stageBar(s.stage, s.cost, Math.max(...d.by_stage.map(x=>x.cost), 1)))
        )
      ),
      // by episode
      h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
        h('h3', {class:'font-medium mb-3'}, '按 episode'),
        h('div', {class:'space-y-2'},
          ...(d.by_episode || []).map(e => epBar(e))
        )
      ),
      // top shots
      h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800'},
        h('h3', {class:'font-medium mb-3'}, 'top 15 单镜成本'),
        h('table', {class:'w-full text-sm'},
          h('tbody', {},
            ...(d.top_shots||[]).map(s => h('tr', {class:'border-b border-ink-100 dark:border-ink-800/50'},
              h('td', {class:'py-1.5 font-mono'}, s.shot),
              h('td', {class:'py-1.5 text-right font-mono'}, fmtCny(s.cost)),
            ))
          )
        )
      )
    )
  );
}

function epBar(e) {
  const cap = e.cap || 0;
  const pct = cap ? Math.min(100, Math.round(e.cost * 100 / cap)) : 0;
  const over = cap && e.cost > cap;
  return h('div', {class:'flex items-center gap-3 text-sm'},
    h('div', {class:'w-12 font-mono text-xs'}, e.ep),
    h('div', {class:'flex-1 h-5 bg-ink-100 dark:bg-ink-800 rounded overflow-hidden relative'},
      h('div', {
        class: 'h-full ' + (over ? 'bg-red-500' : 'bg-gold-500'),
        style: {width: pct + '%'},
      }),
      h('div', {class:'absolute inset-0 flex items-center justify-end px-2 text-xs font-mono mix-blend-difference text-white'},
        fmtCny(e.cost) + (cap ? ' / ' + fmtCny(cap) : '')
      )
    ),
  );
}

// ── 视图: 进度 / 健康 ──────────────────────────────────────────
async function viewProgress(main) {
  const eps = await getSeries();
  const lints = {};
  await Promise.all(eps
    .filter(e => e.status !== 'plan')
    .map(e => api('/api/lint/' + e.id).then(r => { lints[e.id] = r; }, () => {})));
  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-6 max-w-5xl'},
      h('h2', {class:'text-xl font-semibold'}, '进度 / 健康'),
      ...eps.map(e => h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800 space-y-3'},
        h('div', {class:'flex items-center justify-between'},
          h('div', {},
            h('div', {class:'font-medium'}, e.id + ' · ' + (e.title || e.slug)),
            h('div', {class:'text-xs text-ink-500 mt-0.5'}, e.logline || '')
          ),
          statusBadge(e.status)
        ),
        lints[e.id] && lintPanel(lints[e.id])
      ))
    )
  );
}

function lintPanel(lint) {
  if (lint.error) return h('div', {class:'text-sm text-red-500'}, 'lint 调用失败：' + lint.error);
  const ok = lint.ok;
  return h('div', {class:'space-y-2 text-sm'},
    h('div', {class:'flex items-center gap-2 text-xs'},
      h('span', {class:'state-badge ' + (ok ? 'state-selected' : (lint.errors.length ? 'state-missing-prompt' : 'state-has-prompt'))},
        ok ? '✓ lint 通过' : ((lint.errors.length||0) + ' err / ' + (lint.warnings.length||0) + ' warn')
      ),
    ),
    lint.warnings.length ? h('div', {class:'space-y-1'},
      ...lint.warnings.map(w => h('div', {class:'text-xs text-amber-700 dark:text-amber-300 font-mono'}, w))
    ) : null,
    lint.errors.length ? h('div', {class:'space-y-1'},
      ...lint.errors.map(w => h('div', {class:'text-xs text-red-700 dark:text-red-300 font-mono'}, w))
    ) : null,
  );
}

// ── 视图: 运行日志 ─────────────────────────────────────────────
async function viewRuns(main, hash) {
  const qIdx = hash.indexOf('?');
  const params = new URLSearchParams(qIdx >= 0 ? hash.slice(qIdx + 1) : '');
  const stage = params.get('stage') || '';
  const ep = params.get('ep') || '';
  const limit = 200;
  let url = '/api/runs?limit=' + limit;
  if (stage) url += '&stage=' + encodeURIComponent(stage);
  if (ep) url += '&ep=' + encodeURIComponent(ep);
  const d = await api(url);

  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-4'},
      h('h2', {class:'text-xl font-semibold'}, '运行日志 ' + d.total + '/' + limit),
      h('div', {class:'flex flex-wrap gap-1.5 text-xs'},
        runFilterBtn('全部', '', stage),
        ...['scene-gen','first-frame','video-gen','tts','character-lock','character-fix','init'].map(s =>
          runFilterBtn(s, s, stage)
        )
      ),
      h('div', {class:'bg-white dark:bg-ink-900 rounded-lg overflow-hidden border border-ink-200 dark:border-ink-800'},
        h('table', {class:'w-full text-sm'},
          h('thead', {class:'border-b border-ink-200 dark:border-ink-800 text-xs uppercase text-ink-400'},
            h('tr', {},
              ...['时间', 'ep', 'shot', 'stage', 'tool', 'out', 'cost', 'exit'].map(t =>
                h('th', {class:'text-left px-2 py-2 font-medium'}, t)
              )
            )
          ),
          h('tbody', {},
            ...(d.items||[]).map(r => h('tr', {class:'border-b border-ink-100 dark:border-ink-800/50 hover:bg-ink-50 dark:hover:bg-ink-800/50'},
              h('td', {class:'px-2 py-1.5 font-mono text-xs text-ink-500'}, fmtDate(r.ts)),
              h('td', {class:'px-2 py-1.5 font-mono'}, r.ep || ''),
              h('td', {class:'px-2 py-1.5 font-mono'}, r.shot || ''),
              h('td', {class:'px-2 py-1.5 text-xs'}, r.stage || ''),
              h('td', {class:'px-2 py-1.5 text-xs text-ink-500'}, r.tool || ''),
              h('td', {class:'px-2 py-1.5 text-xs text-ink-400 max-w-xs truncate', title: r.out_path||''},
                r.out_path ? r.out_path.split('/').pop() : ''),
              h('td', {class:'px-2 py-1.5 font-mono text-xs text-right'}, r.cost_cny ? fmtCny(r.cost_cny) : ''),
              h('td', {class:'px-2 py-1.5 font-mono text-xs ' + (r.exit===0 ? 'text-emerald-600' : 'text-red-500')}, r.exit ?? '—'),
            ))
          )
        )
      )
    )
  );
}

function runFilterBtn(label, value, current) {
  const active = (value === current);
  return h('a', {
    href: '#/runs' + (value ? '?stage=' + value : ''),
    class: 'px-2 py-1 rounded ' + (active ? 'bg-ink-900 text-white dark:bg-white dark:text-ink-900' : 'bg-ink-100 text-ink-600 dark:bg-ink-800 dark:text-ink-300 hover:bg-ink-200')
  }, label);
}

// ── 视图: 场记 / 一致性 ────────────────────────────────────────
async function viewContinuity(main, hash) {
  const parts = hash.split('/');
  const ep = parts[2] || 'E01';
  const eps = await getSeries();
  const d = await api('/api/continuity/' + ep);
  const byScene = d.by_scene || {};
  const scenes = Object.keys(byScene);
  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-4 max-w-6xl'},
      h('div', {class:'flex items-center gap-3'},
        h('h2', {class:'text-xl font-semibold'}, '场记 / 一致性'),
        episodeSelect(eps, ep, (newEp) => location.hash = '#/continuity/'+newEp),
        h('div', {class:'text-xs text-ink-500'}, `${scenes.length} 个 scene · regenerate: ${(d._meta||{}).regenerate_with || '—'}`)
      ),
      ...scenes.map(sk => continuitySceneCard(sk, byScene[sk]))
    )
  );
}

function continuitySceneCard(sceneId, s) {
  const charState = s.character_state || {};
  const costumeState = s.costume_state || {};
  const chars = new Set([...Object.keys(charState), ...Object.keys(costumeState)]);
  return h('div', {class:'bg-white dark:bg-ink-900 rounded-lg p-5 border border-ink-200 dark:border-ink-800 space-y-3'},
    h('div', {class:'flex items-baseline justify-between'},
      h('div', {},
        h('h3', {class:'text-lg font-semibold'}, sceneId + ' · ', h('span', {class:'text-base text-ink-600 dark:text-ink-300'}, s.scene_name || '')),
        h('div', {class:'text-xs text-ink-500 mt-0.5'}, s.time_of_day || '')
      ),
    ),
    s.location_lock && row('📍 location', s.location_lock),
    s.light_motivation && row('💡 light', s.light_motivation),
    chars.size > 0 && h('div', {},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, '🧍 角色服装 / 表情状态'),
      h('div', {class:'space-y-1'},
        ...Array.from(chars).map(c => h('div', {class:'text-sm flex gap-3'},
          h('span', {class:'w-20 shrink-0 text-ink-600 dark:text-ink-300 font-medium'}, c),
          h('div', {class:'flex-1'},
            costumeState[c] && h('div', {class:'text-ink-500'}, costumeState[c]),
            charState[c] && h('div', {class:'text-xs text-gold-500 italic'}, '↳ ' + charState[c]),
          )
        ))
      )
    ),
    s.props && s.props.length > 0 && h('div', {},
      h('div', {class:'text-xs uppercase tracking-wide text-ink-400 mb-1'}, '◇ 道具'),
      h('ul', {class:'text-sm text-ink-600 dark:text-ink-300 list-disc list-inside space-y-0.5'},
        ...s.props.map(p => h('li', {}, p))
      )
    ),
    s.lock_note && h('div', {class:'bg-amber-50 dark:bg-amber-900/20 border-l-4 border-amber-400 p-2 rounded text-sm text-amber-800 dark:text-amber-200'},
      h('div', {class:'text-xs uppercase tracking-wide font-medium mb-0.5'}, 'lock note'),
      s.lock_note
    ),
  );
}

function row(label, content) {
  return h('div', {class:'flex gap-3 text-sm'},
    h('span', {class:'w-24 shrink-0 text-xs uppercase tracking-wide text-ink-400 pt-0.5'}, label),
    h('div', {class:'flex-1 text-ink-700 dark:text-ink-200'}, content),
  );
}

// ── 视图: 活动时间线 ──────────────────────────────────────────
async function viewEvents(main) {
  const d = await api('/api/events?limit=300');
  // 按日分组
  const byDay = {};
  for (const e of d.items) {
    const day = (e.ts || '').slice(0, 10);
    (byDay[day] = byDay[day] || []).push(e);
  }
  const days = Object.keys(byDay).sort().reverse();
  main.innerHTML = '';
  main.append(
    h('div', {class:'space-y-6 max-w-4xl'},
      h('div', {class:'flex items-baseline justify-between'},
        h('h2', {class:'text-xl font-semibold'}, '活动时间线'),
        h('div', {class:'text-xs text-ink-500'}, d.total + ' events · 含 series + ep state-events.jsonl')
      ),
      ...days.map(day => h('div', {},
        h('div', {class:'flex items-center gap-3 mb-2'},
          h('h3', {class:'text-sm font-mono text-ink-500'}, day),
          h('div', {class:'flex-1 border-t border-ink-200 dark:border-ink-800'}),
          h('span', {class:'text-xs text-ink-400'}, byDay[day].length + ' events')
        ),
        h('div', {class:'space-y-1'},
          ...byDay[day].map(eventRow)
        )
      ))
    )
  );
}

function eventRow(e) {
  const time = (e.ts || '').slice(11, 16);
  const kind = e.kind || 'event';
  const kindColor = {
    'asset.publish': 'text-emerald-600',
    'shot.status':   'text-blue-600',
    'handoff':       'text-purple-600',
    'note':          'text-ink-500',
  }[kind] || 'text-ink-600';
  return h('div', {class:'flex items-baseline gap-3 text-sm py-1 hover:bg-ink-50 dark:hover:bg-ink-800/50 px-2 rounded'},
    h('span', {class:'font-mono text-xs text-ink-400 w-12 shrink-0'}, time),
    h('span', {class:'text-xs font-mono ' + kindColor + ' w-28 shrink-0'}, kind),
    h('span', {class:'font-mono text-xs text-ink-400 w-12 shrink-0'}, e.ep || e._source || ''),
    h('div', {class:'flex-1 text-ink-700 dark:text-ink-200'},
      e.asset ? h('span', {class:'font-mono text-xs'}, e.asset, e.version ? ` v${e.version}` : '') : null,
      e.shot ? h('span', {class:'font-mono'}, ' ' + e.shot) : null,
      (e.from || e.to) ? h('span', {class:'text-ink-500'}, ` ${e.from||'?'} → ${e.to||'?'}`) : null,
      e.note ? h('span', {class:'text-ink-500 ml-2'}, '· ' + e.note) : null,
    ),
    h('span', {class:'text-xs text-ink-400'}, e.by || ''),
  );
}

// ── Search box 全局 ────────────────────────────────────────────
let _searchTimer = null;
async function doSearch(q) {
  const box = $('#search-results');
  if (!q || q.length < 1) { box.classList.add('hidden'); box.innerHTML = ''; return; }
  const r = await api('/api/search?q=' + encodeURIComponent(q));
  const groups = [
    ['shots', '镜次 (' + r.shots.length + ')', r.shots.map(s => ({
      label: `${s.ep} · ${s.id}`,
      sub: s.scene + (s.dialogue ? ' · "' + s.dialogue + '"' : ''),
      onclick: () => { box.classList.add('hidden'); $('#search-input').value = ''; openShotDetail(s.ep, s.id); },
    }))],
    ['characters', '角色 (' + r.characters.length + ')', r.characters.map(c => ({
      label: c.name, sub: c.summary,
      onclick: () => { box.classList.add('hidden'); $('#search-input').value = ''; location.hash = '#/characters/' + encodeURIComponent(c.name); },
    }))],
    ['scenes', '场景 (' + r.scenes.length + ')', r.scenes.map(s => ({
      label: s.stem, sub: s.lock_reason || '',
      onclick: () => { box.classList.add('hidden'); $('#search-input').value = ''; location.hash = '#/scenes'; },
    }))],
    ['props', '道具 (' + r.props.length + ')', r.props.map(p => ({
      label: p.stem, sub: p.lock_reason || '',
      onclick: () => { box.classList.add('hidden'); $('#search-input').value = ''; location.hash = '#/props'; },
    }))],
  ];
  box.innerHTML = '';
  const hasResults = groups.some(g => g[2].length > 0);
  if (!hasResults) {
    box.append(h('div', {class:'p-4 text-ink-400 text-sm'}, '无匹配结果'));
  } else {
    for (const [key, label, items] of groups) {
      if (!items.length) continue;
      box.append(h('div', {class:'border-b border-ink-200 dark:border-ink-700 last:border-0'},
        h('div', {class:'px-3 py-1.5 text-xs uppercase tracking-wide text-ink-400 bg-ink-50 dark:bg-ink-800'}, label),
        ...items.slice(0, 12).map(it => h('div', {
          class:'px-3 py-2 cursor-pointer hover:bg-gold-500/10 text-sm',
          onclick: it.onclick,
        },
          h('div', {class:'font-medium'}, it.label),
          it.sub && h('div', {class:'text-xs text-ink-500 line-clamp-1'}, it.sub),
        ))
      ));
    }
  }
  box.classList.remove('hidden');
}

// ── 主题切换 ───────────────────────────────────────────────────
function toggleTheme() {
  const dark = !document.documentElement.classList.contains('dark');
  document.documentElement.classList.toggle('dark', dark);
  localStorage.setItem('theme', dark ? 'dark' : 'light');
}
(function initTheme() {
  const saved = localStorage.getItem('theme');
  const dark = saved === 'dark' || (saved == null && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.classList.toggle('dark', dark);
})();

// ── Auto-refresh ───────────────────────────────────────────────
let _refreshTimer = null;
function setAutoRefresh(on) {
  if (_refreshTimer) { clearInterval(_refreshTimer); _refreshTimer = null; }
  $('#refresh-state').textContent = on ? 'on' : 'off';
  localStorage.setItem('autoRefresh', on ? '1' : '0');
  if (on) _refreshTimer = setInterval(async () => {
    if (_lbState || document.querySelector('.modal-overlay')) return;  // 别打断查看
    await route();  // route() 自身保留滚动位置（同 hash 刷新不跳顶）
  }, 10000);
}

// ── 编辑 lock_reason（modal）──────────────────────────────────
async function editLockReason(publishedPath, currentReason, label='') {
  const rw = await getRw();
  if (!rw) {
    alert('当前是只读模式。重启服务时加 --rw 启用编辑。');
    return;
  }
  const next = window.prompt(`${label || publishedPath}\n\n输入新的 lock_reason（为啥选这版）:`, currentReason || '');
  if (next == null) return;
  const r = await apiPatch('/api/published', { path: publishedPath, lock_reason: next });
  if (r.ok) {
    closeModal();
    route();
  } else {
    alert('修改失败: ' + (r.error || JSON.stringify(r)));
  }
}

// ── 启动 ───────────────────────────────────────────────────────
window.addEventListener('hashchange', route);
window.addEventListener('DOMContentLoaded', async () => {
  $('#theme-toggle').addEventListener('click', toggleTheme);
  $('#manual-refresh').addEventListener('click', route);
  $('#refresh-toggle').addEventListener('click', () => setAutoRefresh(!_refreshTimer));
  // 记忆 #main 滚动位置（debounce），供整页刷新 / 重渲后 restoreScroll 读回
  let _scrollSaveTimer = null;
  $('#main').addEventListener('scroll', () => {
    clearTimeout(_scrollSaveTimer);
    _scrollSaveTimer = setTimeout(saveScroll, 150);
  }, {passive: true});
  $('#search-input').addEventListener('input', (e) => {
    clearTimeout(_searchTimer);
    const q = e.target.value.trim();
    _searchTimer = setTimeout(() => doSearch(q), 200);
  });
  $('#search-input').addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { $('#search-input').value = ''; doSearch(''); $('#search-input').blur(); }
  });
  // 全局 "/" 快捷键聚焦搜索
  window.addEventListener('keydown', (e) => {
    if (e.key === '/' && document.activeElement?.tagName !== 'INPUT' && !_lbState && !document.querySelector('.modal-overlay')) {
      e.preventDefault();
      $('#search-input').focus();
    }
  });
  // 点击外面关闭搜索结果
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#search-input, #search-results')) {
      $('#search-results').classList.add('hidden');
    }
  });
  // 恢复 auto-refresh 状态
  if (localStorage.getItem('autoRefresh') === '1') setAutoRefresh(true);
  else $('#refresh-state').textContent = 'off';
  try {
    const isRw = await getRw();  // 同时填充 _rwCache，后续 modal/编辑复用
    $('#rw-badge').textContent = isRw ? '✎ rw' : '👁 ro';
    $('#rw-badge').className = isRw ? 'text-emerald-600' : '';
  } catch {}
  route();
});
