'use strict';
/* =========================================================================
   Nghe Tài Liệu — ứng dụng web nghe tài liệu bằng giọng AI
   ========================================================================= */

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const CHARS_PER_SEC = 15; // tốc độ đọc trung bình của giọng AI tiếng Việt ở 1.0×

function fmtDur(sec) {
  sec = Math.max(0, Math.round(sec));
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  if (h > 0) return `${h} giờ ${m} phút`;
  if (m > 0) return `${m} phút`;
  return `${sec} giây`;
}
function fmtClock(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}
function fmtDate(ts) {
  const d = new Date(ts), now = new Date();
  const diff = (now - d) / 86400000;
  if (diff < 1 && d.getDate() === now.getDate()) return 'hôm nay';
  if (diff < 2) return 'hôm qua';
  return d.toLocaleDateString('vi-VN');
}

/* ------------------------------------------------------------- tách biệt 2 đường dẫn (/) và (/congcu) */
if (!/^\/cong-?cu(\/|$)/i.test(location.pathname) && (/^#(cong-?cu|tool|dung-rieng)\b/i.test(location.hash) || /[?&]cong-?cu\b/i.test(location.search))) {
  history.replaceState(null, '', '/congcu');
} else if (/^\/cong-?cu\/?$/i.test(location.pathname) && location.pathname !== '/congcu') {
  history.replaceState(null, '', '/congcu' + location.hash);
}
const IS_CONGCU = /^\/cong-?cu(\/|$)/i.test(location.pathname);
const SETTINGS_KEY = IS_CONGCU ? 'nt_cc_settings' : 'nt_settings';
const HOT_KEYS_KEY = IS_CONGCU ? 'nt_cc_hot_keys' : 'nt_hot_keys';

/* ------------------------------------------------------------- settings */
const S = Object.assign(
  {
    voice: '', speed: 1, theme: 'auto', fs: 19, mode: 'cont', preferMS: true,
    karaoke: true, naturalPause: true, readFootnotes: false,
    libShelf: 'all', libSort: 'scientific', libView: 'grouped',
    dualVoice: false, headVoice: '', tone: 'normal', bgSound: 'off', bgVol: 0.14,
  },
  JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}')
);

/** Bỏ dấu tiếng Việt để tìm kiếm nhanh cả có dấu lẫn không dấu. */
function foldVi(s) {
  return String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[đĐ]/g, 'd').toLowerCase();
}
function highlightMatch(text, q) {
  const clean = String(text || '').normalize('NFC');
  const fq = foldVi(q).trim();
  if (!fq) return esc(clean);
  const chars = [...clean];
  const folded = chars.map((c) => foldVi(c)).join('');
  const idx = folded.indexOf(fq);
  if (idx < 0) return esc(clean);
  const len = [...fq].length;
  return esc(chars.slice(0, idx).join(''))
    + '<mark>' + esc(chars.slice(idx, idx + len).join('')) + '</mark>'
    + esc(chars.slice(idx + len).join(''));
}

const VI_COLLATOR = new Intl.Collator('vi', { numeric: true, sensitivity: 'base' });

const CATS = {
  party:   { label: 'Kho Văn kiện · Nghị quyết Đảng', short: 'Văn kiện Đảng', icon: '🚩', order: 1 },
  theory:  { label: 'Kho Lý luận · Kinh điển', short: 'Lý luận · Kinh điển', icon: '🏛️', order: 2 },
  law:     { label: 'Kho Luật · Chính sách Nhà nước', short: 'Luật · Chính sách', icon: '⚖️', order: 3 },
  defense: { label: 'Kho Quân sự · Quốc phòng', short: 'Quân sự · Quốc phòng', icon: '🛡️', order: 4 },
  study:   { label: 'Kho Học tập · Ôn thi', short: 'Học tập · Ôn thi', icon: '🎓', order: 5 },
  book:    { label: 'Kho Sách · Chuyên khảo', short: 'Sách · Chuyên khảo', icon: '📚', order: 6 },
  article: { label: 'Kho Bài viết · Tin tức', short: 'Bài viết · Tin tức', icon: '📄', order: 7 },
};
function guessCat(d) {
  const t = String(d?.title || '');
  const code = String(d?.code || '').toUpperCase();
  const ft = foldVi(t + ' ' + (d?.series || ''));
  const e = String(d?.ext || '').toLowerCase();
  if (d && d.cat && CATS[d.cat]) {
    // Tự nâng cấp các tài liệu cũ ở tủ 'law' sang 'party' hoặc 'defense' nếu chưa được người dùng gán tay
    if (d.cat === 'law' && (!d.cat_manual || d.auto_added)) {
      if (/[-/](BQP|QUTW|BTTM|TCCT|BCA|QDND)\b/i.test(code + ' ' + t)
          || /\b(bo quoc phong|quan doi|quan su|quoc phong|quan uy trung uong|si quan|quan nhan|bo cong an|cong an nhan dan)\b/i.test(ft)) {
        return 'defense';
      }
      if (d.issuer === 'party' || /[-/](TW|TU|BCSD)\b/i.test(code + ' ' + t)
          || /\b(nghi quyet|chi thi|ket luan|quy dinh|quyet dinh|thong bao).{0,65}\b(trung uong|bo chinh tri|ban bi thu|cua dang)\b/i.test(ft)) {
        return 'party';
      }
    }
    return d.cat;
  }
  if (/\b(on thi|on tap|cau hoi|bo \d+ cau|bai thi|nghi luan|de cuong|bai giang|giao trinh|trac nghiem|boi duong)\b/i.test(ft)) return 'study';
  if (ft.includes('ho chi minh toan tap')) return 'theory';
  if (/[-/](BQP|QUTW|BTTM|TCCT|BCA|QDND)\b/i.test(code + ' ' + t)
      || /\b(bo quoc phong|quan doi|quan su|quoc phong|quan uy trung uong|si quan|quan nhan|dan quan tu ve|dieu lenh|bo cong an|cong an nhan dan)\b/i.test(ft)) return 'defense';
  if (d?.issuer === 'party' || /[-/](TW|TU|BCSD)\b/i.test(code + ' ' + t)
      || /\b(van kien dai hoi|dieu le dang)\b/i.test(ft)
      || /\b(nghi quyet|chi thi|ket luan|quy dinh|quyet dinh|thong bao).{0,65}\b(trung uong|bo chinh tri|ban bi thu|cua dang)\b/i.test(ft)) return 'party';
  if (/\b(nghi quyet|nghi dinh|luat|bo luat|thong tu|quyet dinh|chi thi|ket luan|hien phap|phap lenh|quy che|quy dinh|lenh cua chu tich nuoc)\b/i.test(ft)
      || /\b(nq|nd|qd|tt|ct|kl)[-/]/i.test(t)) return 'law';
  if (/\b(mac\s*-\s*lenin|tu tuong ho chi minh|chu nghia xa hoi|cnxh|ly luan chinh tri|xay dung dang|tong bi thu)\b/i.test(ft)) return 'theory';
  if (['epub', 'fb2'].includes(e) || (d?.chars || 0) >= 95000 || /\b(sach|tieu thuyet|truyen|hoi ky|tuyen tap|toan tap|chuyen khao|cam nang|tap \d{1,2})\b/i.test(ft)) return 'book';
  return 'article';
}
function guessDocType(d) {
  if (d?.dtype) return d.dtype;
  const cat = guessCat(d);
  const ft = foldVi(d?.title || '');
  const c = String(d?.code || '').toUpperCase();
  if (ft.includes('ho chi minh toan tap')) return 'Bộ sách kinh điển';
  if (cat === 'party') {
    if (ft.includes('nghi quyet') || c.includes('-NQ/')) return 'Nghị quyết Trung ương';
    if (ft.includes('chi thi') || c.includes('-CT/')) return 'Chỉ thị Trung ương';
    if (ft.includes('ket luan') || c.includes('-KL/')) return 'Kết luận Bộ Chính trị';
    if (ft.includes('quy dinh') || c.includes('-QĐ/') || c.includes('-QD/')) return 'Quy định Trung ương';
    if (ft.includes('thong bao') || c.includes('-TB/')) return 'Thông báo Trung ương';
    return 'Văn kiện của Đảng';
  }
  if (cat === 'defense') return (ft.includes('thong tu') || c.includes('/TT-BQP')) ? 'Thông tư Quốc phòng' : 'Quân sự · Quốc phòng';
  if (cat === 'law') {
    if (ft.includes('luat') || c.includes('/QH')) return 'Luật Quốc hội';
    if (ft.includes('nghi dinh') || c.includes('/NĐ-CP') || c.includes('/ND-CP')) return 'Nghị định Chính phủ';
    if (ft.includes('thong tu') || c.includes('/TT-')) return 'Thông tư Bộ ngành';
    if (ft.includes('quyet dinh') || c.includes('/QĐ-')) return 'Quyết định';
    return 'Văn bản pháp luật';
  }
  if (cat === 'study') return ft.includes('cao cap ly luan') ? 'Đề cương Cao cấp LLCT' : 'Đề cương · Ôn tập';
  if (cat === 'theory') return 'Chuyên khảo Lý luận';
  if (cat === 'book') return 'Sách · Chuyên khảo';
  return 'Bài viết · Tài liệu';
}
function inferSeries(d) {
  if (d?.series) return { series: d.series, vol: +d.vol || 0 };
  const t = String(d?.title || '');
  const ft = foldVi(t).replace('taptap', 'tap tap');
  if (ft.includes('ho chi minh toan tap')) {
    const m = ft.match(/tap\s*(\d{1,2})\b/);
    return { series: 'Hồ Chí Minh Toàn tập', vol: m ? +m[1] : 0 };
  }
  const ms = t.match(/^(.{4,85}?)\s*(?:[-–—:|,]\s*|\s+)(?:tập|quyển|phần)\s+(\d{1,3})\b/i);
  if (ms) return { series: ms[1].trim(), vol: +ms[2] };
  return { series: '', vol: +d?.vol || 0 };
}
function saveSettings() { localStorage.setItem(SETTINGS_KEY, JSON.stringify(S)); }
function applyTheme() {
  let t = S.theme;
  if (t === 'auto') t = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  document.documentElement.dataset.theme = t;
  const meta = document.querySelector('meta[name=theme-color]');
  meta.content = t === 'dark' ? '#0f1117' : t === 'sepia' ? '#f4ecd8' : '#4f46e5';
  document.documentElement.style.setProperty('--fs', S.fs + 'px');
}
matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', applyTheme);
applyTheme();

/* ------------------------------------------------------------- API (cách ly phiên hoàn toàn giữa / và /congcu) */
function _loadInitialAuth() {
  if (IS_CONGCU) {
    let tok = localStorage.getItem('nt_cc_token') || '';
    let uid = localStorage.getItem('nt_cc_uid') || 'congcu';
    let role = localStorage.getItem('nt_cc_role') || 'guest';
    let userName = localStorage.getItem('nt_cc_uname') || '';
    if (!tok) {
      const legacy = localStorage.getItem('nt_token') || '';
      if (legacy.startsWith('guest.') || legacy.startsWith('sp.')) {
        tok = legacy;
        role = legacy.startsWith('sp.') ? 'user' : 'guest';
        uid = role === 'user' ? (localStorage.getItem('nt_uid') || 'congcu') : 'congcu';
        userName = localStorage.getItem('nt_uname') || '';
        localStorage.setItem('nt_cc_token', tok);
        localStorage.setItem('nt_cc_uid', uid);
        localStorage.setItem('nt_cc_role', role);
        localStorage.setItem('nt_cc_uname', userName);
      }
    }
    if (role === 'owner') { tok = ''; uid = 'congcu'; role = 'guest'; userName = ''; }
    return { token: tok, uid, role, userName };
  }
  // Đường dẫn gốc (/): CHỈ dành riêng cho chủ sở hữu, bỏ qua mọi token khách/tài khoản phụ
  let ownerTok = localStorage.getItem('nt_owner_token') || '';
  if (!ownerTok) {
    const legacy = localStorage.getItem('nt_token') || '';
    const legacyRole = localStorage.getItem('nt_role') || 'owner';
    if (legacy && !legacy.startsWith('guest.') && !legacy.startsWith('sp.') && legacyRole === 'owner') {
      ownerTok = legacy;
      localStorage.setItem('nt_owner_token', ownerTok);
    }
  }
  return { token: ownerTok, uid: 'owner', role: 'owner', userName: 'Chủ sở hữu' };
}
const _INIT_AUTH = _loadInitialAuth();
let CONFIG = { voices: [], password_required: false, default_voice: 'vi-VN-HoaiMyNeural' };
const API = {
  token: _INIT_AUTH.token,
  uid: _INIT_AUTH.uid,
  role: _INIT_AUTH.role,
  userName: _INIT_AUTH.userName,
  _lastWarm: Date.now(),
  _wakePromise: null,
  _wakeNotified: 0,
  keepWarm(force = false) {
    if (!navigator.onLine) return;
    const now = Date.now();
    // Giữ máy chủ luôn ấm mỗi 3,5 phút (nhỏ hơn ngưỡng 15 phút ngủ của Render), kể cả khi điện thoại khóa màn hình đang phát âm thanh
    if (!force && now - this._lastWarm < 210000) return;
    this._lastWarm = now;
    fetch('/api/health?t=' + now, { cache: 'no-store', keepalive: true }).catch(() => {});
  },
  waitWake() {
    if (this._wakePromise) return this._wakePromise;
    if (Date.now() - this._wakeNotified > 25000) {
      this._wakeNotified = Date.now();
      toast('⏳ Đang kết nối lại máy chủ giọng đọc (~vài giây), ứng dụng sẽ tự động đọc tiếp...', 5500);
    }
    this._wakePromise = (async () => {
      const deadline = Date.now() + 90000;
      while (Date.now() < deadline) {
        try {
          const r = await fetch('/api/health?wake=' + Date.now(), { cache: 'no-store' });
          if (r.ok && r.headers.get('X-App') === 'nghe-tai-lieu') {
            this._lastWarm = Date.now();
            return true;
          }
        } catch (_) { /* chờ máy chủ thức dậy */ }
        await sleep(2000);
      }
      return false;
    })().finally(() => { this._wakePromise = null; });
    return this._wakePromise;
  },
  async req(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (this.token) headers['X-Token'] = this.token;
    let body = opts.body;
    if (opts.json !== undefined) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(opts.json); }
    const doFetch = () => fetch(path, { method: opts.method || (body ? 'POST' : 'GET'), headers, body, signal: opts.signal });

    let res;
    try {
      res = await doFetch();
    } catch (e) {
      if (e?.name === 'AbortError' || !navigator.onLine) throw e;
      if (await this.waitWake()) res = await doFetch();
      else throw e;
    }

    // Nếu Render đang thức dậy và trả về trang chờ HTML "WELCOME TO RENDER" (không có header X-App) hoặc 502/503/504 -> tự đợi máy chủ sẵn sàng rồi gọi lại!
    if ([502, 503, 504].includes(res.status) || (res.headers.get('X-App') !== 'nghe-tai-lieu' && res.status !== 401)) {
      if (navigator.onLine && await this.waitWake()) {
        res = await doFetch();
      }
    }

    this._lastWarm = Date.now();
    if (res.status === 401 && !opts.noAuthRedirect) {
      if (IS_CONGCU) {
        await ensureCongCuGuest();
        res = await doFetch();
      } else {
        showLogin();
        throw new Error('Cần đăng nhập');
      }
    }
    if (!res.ok) {
      let msg = `Lỗi máy chủ (${res.status})`;
      try { msg = (await res.json()).detail || msg; } catch (_) { /* */ }
      throw new Error(msg);
    }
    if (res.headers.get('X-App') !== 'nghe-tai-lieu') {
      throw new Error('Máy chủ đang khởi động lại, vui lòng thử lại sau vài giây');
    }
    return res;
  },
  async json(path, opts) { return (await this.req(path, opts)).json(); },
};

async function pollJob(id, onProgress) {
  if (!id) throw new Error('Máy chủ đang khởi động lại, vui lòng thử lại sau vài giây');
  let fails = 0;
  for (;;) {
    await sleep(900);
    let j;
    try { j = await API.json(`/api/jobs/${id}`); fails = 0; }
    catch (e) {
      if (/tìm thấy/.test(e.message) || ++fails > 14) throw e;
      await sleep(1200);
      continue;
    }
    onProgress && onProgress(j);
    if (j.status === 'done') return j;
    if (j.status === 'error') throw new Error(j.error || 'Có lỗi xảy ra');
  }
}

/* ------------------------------------------------------------- IndexedDB (cách ly kho dữ liệu theo từng người dùng) */
const DB = {
  db: null,
  name: '',
  close() {
    if (this.db) {
      try { this.db.close(); } catch (_) { /* */ }
      this.db = null;
      this.name = '';
    }
  },
  open(uid = API.uid) {
    // Tách biệt tuyệt đối 2 cơ sở dữ liệu IndexedDB giữa đường dẫn gốc (/) và đường dẫn chia sẻ (/congcu)
    const dbName = IS_CONGCU
      ? ((!uid || uid === 'guest' || uid === 'congcu' || uid === 'owner') ? 'nghe-tai-lieu-congcu' : ('nghe-tai-lieu-cc-' + uid))
      : 'nghe-tai-lieu';
    if (this.db && this.name === dbName) return Promise.resolve();
    this.close();
    return new Promise((res, rej) => {
      const r = indexedDB.open(dbName, 2);
      r.onupgradeneeded = () => {
        const db = r.result;
        if (!db.objectStoreNames.contains('docs')) db.createObjectStore('docs', { keyPath: 'id' });
        if (!db.objectStoreNames.contains('contents')) db.createObjectStore('contents', { keyPath: 'id' });
        if (!db.objectStoreNames.contains('audio')) db.createObjectStore('audio'); // âm thanh tải về nghe không cần mạng
      };
      r.onsuccess = () => { this.db = r.result; this.name = dbName; res(); };
      r.onerror = () => rej(r.error);
    });
  },
  _op(store, mode, fn) {
    return new Promise((res, rej) => {
      const t = this.db.transaction(store, mode);
      const r = fn(t.objectStore(store));
      t.oncomplete = () => res(r ? r.result : undefined);
      t.onerror = () => rej(t.error);
      t.onabort = () => rej(t.error || new Error('Bộ nhớ trình duyệt đầy hoặc bị chặn'));
    });
  },
  all(store) { return this._op(store, 'readonly', (s) => s.getAll()); },
  get(store, id) { return this._op(store, 'readonly', (s) => s.get(id)); },
  put(store, v) { return this._op(store, 'readwrite', (s) => s.put(v)); },
  del(store, id) { return this._op(store, 'readwrite', (s) => s.delete(id)); },
  getKey(store, key) { return this._op(store, 'readonly', (s) => s.get(key)); },
  putKey(store, key, v) { return this._op(store, 'readwrite', (s) => s.put(v, key)); },
  delPrefix(store, prefix) { return this._op(store, 'readwrite', (s) => s.delete(IDBKeyRange.bound(prefix, prefix + '\uffff'))); },
  countPrefix(store, prefix) { return this._op(store, 'readonly', (s) => s.count(IDBKeyRange.bound(prefix, prefix + '\uffff'))); },
};

/** Danh sách câu phẳng từ nội dung tài liệu. */
function flattenSegs(content) {
  const out = [];
  content.paragraphs.forEach((p, pi) => p.s.forEach((t) => out.push({ t, p: pi })));
  return out;
}

/* ------------------------------------------------------------- ảnh bìa tự tạo */
const Cover = {
  cache: new Map(),
  hash(s) { let h = 2166136261; for (const c of s) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return h >>> 0; },
  invalidate(id) {
    for (const k of this.cache.keys()) if (k === id || k.startsWith(id + '|')) this.cache.delete(k);
  },
  get(meta) {
    if (!meta) return '';
    const cat = guessCat(meta);
    const { series, vol } = inferSeries(meta);
    const ckey = `${meta.id}|${meta.title}|${cat}|${vol}|${meta.code || ''}`;
    if (this.cache.has(ckey)) return this.cache.get(ckey);
    const W = 384, H = 512, cv = document.createElement('canvas'); cv.width = W; cv.height = H;
    const g = cv.getContext('2d');
    const h = this.hash(meta.title || meta.id);

    // Bảng màu chuyên ngành cho 7 Kho thông minh
    let c0, c1, accent = '#fcd34d', headTag = (meta.dtype || meta.ext || 'VĂN BẢN').toUpperCase().slice(0, 20);
    if (cat === 'party') {
      c0 = '#b91c1c'; c1 = '#5f0909'; accent = '#fde047';
      headTag = meta.code || 'VĂN KIỆN CỦA ĐẢNG';
    } else if (cat === 'theory') {
      c0 = '#7f1d1d'; c1 = '#3b0712'; accent = '#fbbf24';
      headTag = series ? 'BỘ SÁCH KINH ĐIỂN' : 'LÝ LUẬN · KINH ĐIỂN';
    } else if (cat === 'defense') {
      c0 = '#166534'; c1 = '#052e16'; accent = '#fde047';
      headTag = meta.code || 'QUÂN SỰ · QUỐC PHÒNG';
    } else if (cat === 'law') {
      c0 = '#1e3a8a'; c1 = '#0f172a'; accent = '#fcd34d';
      headTag = meta.code || 'LUẬT · CHÍNH SÁCH';
    } else if (cat === 'study') {
      c0 = '#0f766e'; c1 = '#042f2e'; accent = '#6ee7b7';
      headTag = 'HỌC TẬP · ÔN THI';
    } else if (cat === 'book') {
      const h1 = (h % 260) + 15;
      c0 = `hsl(${h1} 58% 36%)`; c1 = `hsl(${(h1 + 28) % 360} 65% 22%)`; accent = '#fde68a';
      headTag = series ? 'BỘ SÁCH' : 'SÁCH CHUYÊN KHẢO';
    } else {
      const h1 = 195 + (h % 70);
      c0 = `hsl(${h1} 62% 38%)`; c1 = `hsl(${h1 + 20} 68% 24%)`; accent = '#a5f3fc';
    }

    const grad = g.createLinearGradient(0, 0, W, H);
    grad.addColorStop(0, c0); grad.addColorStop(1, c1);
    g.fillStyle = grad; g.fillRect(0, 0, W, H);

    // Gáy sách & khung viền học thuật
    g.fillStyle = 'rgba(0,0,0,.22)'; g.fillRect(0, 0, 18, H);
    g.fillStyle = 'rgba(255,255,255,.12)'; g.fillRect(18, 0, 2, H);
    g.strokeStyle = 'rgba(255,255,255,.22)'; g.lineWidth = 2;
    g.strokeRect(30, 22, W - 46, H - 44);

    // Nhãn đầu trang bìa
    g.fillStyle = accent;
    g.font = '700 18px "Be Vietnam Pro", system-ui, sans-serif';
    g.fillText(headTag.slice(0, 22), 44, 56);
    g.fillStyle = 'rgba(255,255,255,.24)';
    g.fillRect(44, 68, W - 76, 2);

    // Huy hiệu TẬP X nổi bật (cho sách nhiều tập)
    if (vol > 0) {
      g.fillStyle = accent;
      g.beginPath(); g.roundRect?.(44, 84, 108, 36, 8) || g.rect(44, 84, 108, 36); g.fill();
      g.fillStyle = '#111827';
      g.font = '800 20px "Be Vietnam Pro", system-ui, sans-serif';
      g.fillText(`TẬP ${vol}`, 58, 109);
    }

    // Tiêu đề sách
    let displayTitle = String(meta.title || '');
    if (series && vol > 0 && displayTitle.startsWith(series)) {
      const rest = displayTitle.slice(series.length).replace(/^[\s—–\-:|]+/, '').trim();
      displayTitle = series + (rest ? ' · ' + rest : '');
    }
    const words = displayTitle.split(/\s+/);
    let size = 40; const lines = [];
    for (;;) {
      g.font = `700 ${size}px "Be Vietnam Pro", system-ui, sans-serif`;
      lines.length = 0; let line = '';
      for (const w of words) {
        const test = line ? line + ' ' + w : w;
        if (g.measureText(test).width > W - 82 && line) { lines.push(line); line = w; } else line = test;
      }
      if (line) lines.push(line);
      if (lines.length <= 6 || size <= 24) break;
      size -= 3;
    }
    const shown = lines.slice(0, 6);
    let y = H - 56 - (shown.length - 1) * size * 1.22;
    g.fillStyle = '#fff';
    for (const l of shown) { g.fillText(l, 44, y); y += size * 1.22; }

    const url = cv.toDataURL('image/jpeg', 0.87);
    this.cache.set(ckey, url);
    return url;
  },
};

/* ------------------------------------------------------------- UI helpers */
let toastTimer;
function toast(msg, ms = 3200) {
  const t = $('#toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), ms);
}
function show(view) {
  for (const v of ['login', 'library', 'reader']) $(`#view-${v}`).hidden = v !== view;
}
const Sheet = {
  onClose: null,
  open(title, html, onClose) {
    $('#sheet-title').textContent = title;
    const body = $('#sheet-body');
    if (typeof html === 'string') body.innerHTML = html; else { body.innerHTML = ''; body.appendChild(html); }
    $('#sheet').hidden = false; $('#sheet-backdrop').hidden = false;
    this.onClose = onClose || null;
    return body;
  },
  close() {
    if (previewAudio) { try { previewAudio.pause(); } catch (_) { /* */ } }
    if (Device.ok && speechSynthesis.speaking && !P.playing) speechSynthesis.cancel();
    $('#sheet').hidden = true; $('#sheet-backdrop').hidden = true;
    const cb = this.onClose; this.onClose = null; cb && cb();
  },
};
$('#sheet-close').onclick = () => Sheet.close();
$('#sheet-backdrop').onclick = () => Sheet.close();

function syncManifestForRole() {
  const link = document.querySelector('link[rel="manifest"]');
  if (!link) return;
  const href = IS_CONGCU ? '/api/manifest.webmanifest?mode=congcu' : '/manifest.webmanifest';
  if (link.getAttribute('href') !== href) link.setAttribute('href', href);
}

/* ------------------------------------------------------------- login & quản lý phiên tách biệt tuyệt đối giữa / và /congcu */
async function setAuthSession(r) {
  if (typeof Offline !== 'undefined' && Offline.job) Offline.cancel();
  if (typeof P !== 'undefined' && P.reset) P.reset();
  if (typeof Reader !== 'undefined') { Reader.meta = null; Reader.shareSig = ''; }
  Sync.pending.clear();
  clearTimeout(Sync.timer);
  Cover.cache.clear();

  if (IS_CONGCU) {
    const role = r.role === 'user' ? 'user' : 'guest';
    const uid = role === 'user' ? (r.uid || 'congcu') : 'congcu';
    API.token = r.token || '';
    API.uid = uid;
    API.role = role;
    API.userName = r.name || '';
    localStorage.setItem('nt_cc_token', API.token);
    localStorage.setItem('nt_cc_uid', API.uid);
    localStorage.setItem('nt_cc_role', API.role);
    localStorage.setItem('nt_cc_uname', API.userName);
  } else {
    API.token = r.token || '';
    API.uid = 'owner';
    API.role = 'owner';
    API.userName = 'Chủ sở hữu';
    localStorage.setItem('nt_owner_token', API.token);
  }
  syncManifestForRole();

  try { await DB.open(API.uid); } catch (_) { /* */ }
  if (typeof Stats !== 'undefined' && Stats.loadLocal) Stats.loadLocal();
  if (typeof Pronounce !== 'undefined' && Pronounce.loadLocal) Pronounce.loadLocal();
}

function clearAuthSession() {
  if (typeof Offline !== 'undefined' && Offline.job) Offline.cancel();
  if (typeof P !== 'undefined' && P.reset) P.reset();
  if (typeof Reader !== 'undefined') { Reader.meta = null; Reader.shareSig = ''; }
  Sync.pending.clear();
  clearTimeout(Sync.timer);
  Cover.cache.clear();

  API.token = '';
  if (IS_CONGCU) {
    API.uid = 'congcu';
    API.role = 'guest';
    API.userName = '';
    localStorage.removeItem('nt_cc_token');
    localStorage.removeItem('nt_cc_uid');
    localStorage.removeItem('nt_cc_role');
    localStorage.removeItem('nt_cc_uname');
  } else {
    API.uid = 'owner';
    API.role = 'owner';
    API.userName = '';
    localStorage.removeItem('nt_owner_token');
    const legacy = localStorage.getItem('nt_token') || '';
    if (legacy && !legacy.startsWith('guest.') && !legacy.startsWith('sp.')) localStorage.removeItem('nt_token');
  }
  syncManifestForRole();
  if (typeof Pronounce !== 'undefined' && Pronounce.loadLocal) Pronounce.loadLocal();
}

async function ensureCongCuGuest() {
  const r = await API.json('/api/guest', { method: 'POST', noAuthRedirect: true });
  await setAuthSession({ token: r.token, uid: 'congcu', role: 'guest', name: 'Công cụ dùng riêng' });
  return r;
}

function showLogin() {
  if (IS_CONGCU) {
    ensureCongCuGuest().then(() => Library.show()).catch(() => {});
    return;
  }
  P.pauseSilently?.();
  show('login');
  setTimeout(() => $('#login-pw')?.focus(), 50);
}
$('#login-form').onsubmit = async (e) => {
  e.preventDefault();
  const err = $('#login-err'); err.hidden = true;
  const btn = e.target.querySelector('button[type=submit]'); btn.disabled = true;
  try {
    const r = await API.json('/api/login', { json: { password: $('#login-pw').value }, noAuthRedirect: true });
    await setAuthSession(r);
    $('#login-pw').value = '';
    await Library.show();
  } catch (ex) {
    err.textContent = ex.message; err.hidden = false;
  } finally { btn.disabled = false; }
};

/* ============================================================= SYNC */
const SERVER_FIELDS = [
  'id', 'title', 'ext', 'added', 'chars', 'segCount', 'pos', 'finished',
  'updated', 'opened', 'cat', 'cat_manual', 'fav', 'bookmarks',
  'series', 'series_manual', 'vol', 'code', 'sub', 'dtype', 'cver',
  'auto_added', 'issuer', 'src_url',
];
const pick = (o, keys) => Object.fromEntries(keys.filter((k) => k in o).map((k) => [k, o[k]]));
const Sync = {
  online: false,
  pending: new Map(),
  timer: null,
  /** Lấy thư viện từ máy chủ và hợp nhất với bản trên thiết bị (chế độ khách dùng riêng không đồng bộ lên kho chủ). */
  async pull() {
    if (!DB.db || API.role === 'guest') return false;
    let res;
    try { res = await API.json('/api/library', { noAuthRedirect: true }); } catch (_) { this.online = false; return false; }
    this.online = true;
    const serverPersistent = res.persistent !== false;
    const server = new Map(res.docs.map((d) => [d.id, d]));
    for (const l of await DB.all('docs')) {
      const s = server.get(l.id);
      if (!s) {
        if (l.synced && serverPersistent) { // đã bị xoá ở thiết bị khác
          if (Reader.meta?.id === l.id) continue;
          await DB.del('docs', l.id); await DB.del('contents', l.id); await DB.delPrefix('audio', l.id + '|');
        } else { // tài liệu cũ chỉ có trên máy này -> đưa lên máy chủ
          const c = await DB.get('contents', l.id);
          if (!c) continue;
          try {
            await API.json('/api/library/import', { json: { meta: pick(l, SERVER_FIELDS), content: { paragraphs: c.paragraphs, chapters: c.chapters } } });
            l.synced = true; await DB.put('docs', l);
          } catch (_) { /* thử lại lần sau */ }
        }
        continue;
      }
      server.delete(l.id);
      if ((s.cver || 0) > (l.cver || 0) && Reader.meta?.id !== l.id) {
        // máy chủ vừa sửa bảng mã TCVN3/VNI hoặc chuẩn hóa lại mục lục -> xoá bản nội dung cũ trên trình duyệt để nạp bản sạch
        await DB.del('contents', l.id);
        Cover.invalidate(l.id);
      }
      if (Reader.meta?.id === l.id) continue; // đang mở trên máy này -> máy này là mới nhất
      if ((s.updated || 0) > (l.updated || 0)) {
        Cover.invalidate(l.id);
        await DB.put('docs', Object.assign(l, pick(s, SERVER_FIELDS), { synced: true }));
      }
      else if ((l.updated || 0) > (s.updated || 0)) this.push(l);
      else if (!l.synced) { l.synced = true; await DB.put('docs', l); }
    }
    for (const s of server.values()) await DB.put('docs', Object.assign({}, s, { synced: true }));
    return true;
  },
  /** Gửi vị trí đang nghe / đánh dấu lên máy chủ (gom lại, tối đa 1 lần / 4 giây). */
  push(meta, now) {
    if (API.role === 'guest') return;
    this.pending.set(
      meta.id,
      pick(meta, ['pos', 'finished', 'opened', 'title', 'cat', 'cat_manual', 'fav', 'series', 'series_manual', 'vol', 'code', 'sub', 'dtype', 'bookmarks', 'updated'])
    );
    clearTimeout(this.timer);
    if (now) this.flush(true); else this.timer = setTimeout(() => this.flush(), 4000);
  },
  flush(keepalive) {
    if (API.role === 'guest') { this.pending.clear(); return; }
    const items = [...this.pending.entries()]; this.pending.clear();
    for (const [id, body] of items) {
      fetch(`/api/library/${encodeURIComponent(id)}`, {
        method: 'PUT', keepalive: !!keepalive, body: JSON.stringify(body),
        headers: Object.assign({ 'Content-Type': 'application/json' }, API.token ? { 'X-Token': API.token } : {}),
      }).catch(() => { this.pending.set(id, body); });
    }
  },
};

/* ============================================================= LIBRARY (7 KHO THÔNG MINH & QUẢN LÝ XOÁ HÀNG LOẠT) */
const Library = {
  query: '',
  openSeries: new Set(),
  selectMode: false,
  selected: new Set(),
  lastShownDocs: [],
  async show() {
    show('library');
    if (location.hash) history.replaceState(null, '', location.pathname);
    MiniPlayer.update();
    ToolShare.renderSpaceBar();
    Stats.renderBanner();
    await this.render();
    if (await Sync.pull()) { await this.render(); Stats.renderBanner(); }
  },
  toggleSelectMode(force) {
    this.selectMode = force !== undefined ? !!force : !this.selectMode;
    if (!this.selectMode) this.selected.clear();
    this.updateBatchBar();
    this.render();
  },
  toggleSelectId(id) {
    if (!id) return;
    if (this.selected.has(id)) this.selected.delete(id); else this.selected.add(id);
    this.updateBatchBar();
    this.render();
  },
  updateBatchBar() {
    const bar = $('#batch-bar'), mBtn = $('#btn-manage-docs');
    const n = this.selected.size;
    if (mBtn) {
      mBtn.classList.toggle('active', this.selectMode);
      const sp = mBtn.querySelector('span');
      if (sp) sp.textContent = this.selectMode ? 'Xong ✕' : 'Chọn / Xoá';
    }
    if (!bar) return;
    const showBar = this.selectMode && n > 0;
    bar.hidden = !showBar;
    $('#view-library').classList.toggle('has-batch', showBar);
    if (showBar) {
      $('#batch-cnt').textContent = `Đã chọn ${n} tài liệu`;
      $('#batch-del-lbl').textContent = `Xoá (${n})`;
    }
  },
  matchShelf(d, shelf, seriesCounts = null) {
    if (shelf === 'all') return true;
    if (shelf === 'auto') return !!d.auto_added;
    if (shelf === 'series') {
      const s = inferSeries(d).series;
      return !!(s && (!seriesCounts || (seriesCounts.get(s) || 0) >= 2 || d.series_manual));
    }
    if (shelf === 'reading') return !d.finished && (d.pos || 0) > 0;
    if (shelf === 'done') return !!d.finished;
    if (shelf === 'fav') return !!d.fav;
    if (shelf === 'dl') return !!(d.dl && d.dl.done > 0);
    return guessCat(d) === shelf;
  },
  matchQuery(d, fq) {
    if (!fq) return true;
    const { series, vol } = inferSeries(d);
    const hay = foldVi(`${d.title || ''} ${d.sub || ''} ${d.dtype || ''} ${series} ${d.code || ''} ${vol ? 'tap ' + vol : ''}`);
    return hay.includes(fq);
  },
  sortDocs(arr, sortBy, curShelf, fq) {
    return arr.sort((a, b) => {
      if (!!b.fav !== !!a.fav && curShelf === 'all' && !fq && sortBy !== 'title') return b.fav ? 1 : -1;
      if (sortBy === 'scientific') {
        const ca = (CATS[guessCat(a)] || CATS.article).order, cb = (CATS[guessCat(b)] || CATS.article).order;
        if (ca !== cb) return ca - cb;
        const sa = inferSeries(a), sb = inferSeries(b);
        if (sa.series && sa.series === sb.series && sa.vol !== sb.vol) return (sa.vol || 9999) - (sb.vol || 9999);
        if (sa.series !== sb.series && (sa.series || sb.series)) {
          if (sa.series && sb.series) return VI_COLLATOR.compare(sa.series, sb.series);
          return sa.series ? -1 : 1;
        }
        return VI_COLLATOR.compare(String(a.title || ''), String(b.title || ''));
      }
      if (sortBy === 'added') return (b.added || 0) - (a.added || 0);
      if (sortBy === 'title') {
        const sa = inferSeries(a), sb = inferSeries(b);
        if (sa.series && sa.series === sb.series && sa.vol !== sb.vol) return (sa.vol || 9999) - (sb.vol || 9999);
        return VI_COLLATOR.compare(String(a.title || ''), String(b.title || ''));
      }
      if (sortBy === 'len') return (b.chars || 0) - (a.chars || 0);
      return (b.opened || b.added || 0) - (a.opened || a.added || 0);
    });
  },
  renderSpotlight(allDocs, fq, curShelf) {
    const wrap = $('#lib-spotlight');
    if (!wrap) return;
    if (fq || (curShelf !== 'all' && curShelf !== 'reading')) { wrap.hidden = true; return; }
    const active = allDocs
      .filter((d) => !d.finished && ((d.pos || 0) > 0 || Reader.meta?.id === d.id))
      .sort((a, b) => (b.updated || b.opened || 0) - (a.updated || a.opened || 0))
      .slice(0, 2);
    if (!active.length) { wrap.hidden = true; return; }
    wrap.hidden = false;
    wrap.innerHTML = `<div class="spot-head">🎧 Tiếp tục nghiên cứu</div>
      <div class="spot-grid">${active.map((d) => {
        const pct = d.segCount ? Math.round((d.pos || 0) / Math.max(1, d.segCount - 1) * 100) : 0;
        const remSec = Math.max(30, ((d.chars || 0) * (1 - pct / 100)) / CHARS_PER_SEC);
        return `<div class="spot-card" data-spot-open="${esc(d.id)}">
          <img class="spot-cover" alt="" src="${Cover.get(d)}">
          <div class="spot-info">
            <div class="spot-title">${esc(d.title)}</div>
            <div class="spot-sub">${d.sub ? esc(d.sub) + ' · ' : ''}Đã nghe ${pct}% · còn ~${fmtDur(remSec)}</div>
            <div class="doc-bar"><i style="width:${Math.max(3, pct)}%"></i></div>
          </div>
          <button type="button" class="spot-go" data-spot-play="${esc(d.id)}">▶ Tiếp</button>
        </div>`;
      }).join('')}</div>`;
  },
  docCardHTML(d, fq) {
    const pct = d.segCount ? Math.round((d.pos || 0) / Math.max(1, d.segCount - 1) * 100) : 0;
    const status = d.finished ? 'Đã hoàn thành' : pct > 0 ? `Đã nghe ${pct}%` : 'Chưa nghe';
    const playing = Reader.meta?.id === d.id;
    const cat = CATS[guessCat(d)] || CATS.article;
    const dtype = guessDocType(d);
    const bmCnt = Array.isArray(d.bookmarks) ? d.bookmarks.length : 0;
    const { series, vol } = inferSeries(d);
    const isSel = this.selectMode && this.selected.has(d.id);
    return `<div class="doc-card ${playing ? 'now' : ''} ${isSel ? 'is-sel' : ''}" data-id="${esc(d.id)}">
      ${this.selectMode ? `<span class="sel-chk ${isSel ? 'on' : ''}">${isSel ? '✓' : ''}</span>` : ''}
      <img class="doc-cover" alt="" src="${Cover.get(d)}">
      <div class="doc-info">
        <div class="doc-title">${fq ? highlightMatch(d.title, this.query) : esc(d.title)}</div>
        ${d.sub ? `<div class="doc-sub">${fq ? highlightMatch(d.sub, this.query) : esc(d.sub)}</div>` : ''}
        <div class="doc-meta">~${fmtDur((d.chars || 0) / CHARS_PER_SEC)} · ${status} · ${fmtDate(d.opened || d.added)}</div>
        <div class="doc-badges">
          ${d.auto_added ? '<span class="badge auto-new">🆕 Tự động cập nhật</span>' : ''}
          ${d.fav ? '<span class="badge fav">⭐ Trọng tâm</span>' : ''}
          ${d.code ? `<span class="badge code">${esc(d.code)}</span>` : ''}
          ${dtype ? `<span class="badge dtype">${esc(dtype)}</span>` : ''}
          ${vol > 0 ? `<span class="badge vol">Tập ${vol}</span>` : ''}
          ${series && !vol ? `<span class="badge vol">📦 ${esc(series.slice(0, 28))}</span>` : ''}
          <span class="badge">${cat.icon} ${esc(cat.short)}</span>
          ${bmCnt ? `<span class="badge bm">🔖 ${bmCnt} đánh dấu</span>` : ''}
        </div>
        <div class="doc-dl" data-dl="${esc(d.id)}">${Offline.label(d)}</div>
        <div class="doc-bar"><i style="width:${d.finished ? 100 : pct}%"></i></div>
      </div>
      ${this.selectMode ? '' : `<button class="icon-btn doc-more" data-doc-menu="${esc(d.id)}" aria-label="Tuỳ chọn tài liệu"><svg><use href="#i-more"/></svg></button>`}
    </div>`;
  },
  seriesBoxHTML(seriesName, vols, fq) {
    const hasVolNums = vols.some((x) => inferSeries(x).vol > 0);
    const sorted = [...vols].sort((a, b) => {
      if (hasVolNums) {
        const va = inferSeries(a).vol || 9999, vb = inferSeries(b).vol || 9999;
        return va !== vb ? va - vb : VI_COLLATOR.compare(String(a.title || ''), String(b.title || ''));
      }
      return (b.added || 0) - (a.added || 0);
    });
    const isOpen = !!fq || this.openSeries.has(seriesName);
    const totalChars = sorted.reduce((a, x) => a + (x.chars || 0), 0);
    const doneChars = sorted.reduce((a, x) => {
      const r = x.finished ? 1 : (x.segCount ? (x.pos || 0) / Math.max(1, x.segCount - 1) : 0);
      return a + (x.chars || 0) * r;
    }, 0);
    const totalPct = totalChars ? Math.round((doneChars / totalChars) * 100) : 0;
    const finishedCnt = sorted.filter((x) => x.finished).length;
    const activeVol = sorted.find((x) => Reader.meta?.id === x.id)
      || [...sorted].filter((x) => !x.finished && (x.pos || 0) > 0).sort((a, b) => (b.updated || 0) - (a.updated || 0))[0]
      || sorted.find((x) => !x.finished)
      || sorted[0];
    const activeNum = inferSeries(activeVol).vol;
    const nums = sorted.map((x) => inferSeries(x).vol).filter((n) => n > 0);
    const unit = hasVolNums ? 'tập' : 'văn bản';
    const rangeTxt = nums.length >= 2 ? `Tập ${Math.min(...nums)} → Tập ${Math.max(...nums)}` : `${sorted.length} ${unit}`;
    const allInSeriesSel = this.selectMode && sorted.every((v) => this.selected.has(v.id));

    return `<div class="series-box ${isOpen ? 'open' : ''}" data-series-box="${esc(seriesName)}">
      <div class="series-head" data-series-tog="${esc(seriesName)}">
        <div class="series-stack">
          <img alt="" src="${Cover.get(sorted[0])}">
          <span class="series-cnt">${sorted.length} ${hasVolNums ? 'tập' : 'VB'}</span>
        </div>
        <div class="series-info">
          <div class="series-title">📦 ${hasVolNums ? 'Bộ sách' : 'Hồ sơ'}: ${fq ? highlightMatch(seriesName, this.query) : esc(seriesName)}</div>
          <div class="series-sub">${esc(rangeTxt)} · Tổng ~${fmtDur(totalChars / CHARS_PER_SEC)} · ${finishedCnt ? `Hoàn thành ${finishedCnt}/${sorted.length}` : (totalPct > 0 ? `Đã nghe ${totalPct}%` : (hasVolNums ? 'Sắp xếp chuẩn thứ tự tập' : 'Cập nhật mới nhất lên đầu'))}</div>
          <div class="doc-bar"><i style="width:${totalPct}%"></i></div>
        </div>
        <div class="series-acts">
          ${this.selectMode
            ? `<button type="button" class="series-play" data-series-sel="${esc(seriesName)}">${allInSeriesSel ? '✓ Bỏ chọn bộ' : `☑️ Chọn cả (${sorted.length})`}</button>`
            : `<button type="button" class="series-play" data-series-play="${esc(activeVol.id)}">▶ ${activeNum ? `Tập ${activeNum}` : 'Nghe'}</button>`}
          <button type="button" class="series-tog" data-series-tog="${esc(seriesName)}">${isOpen ? '▴ Thu gọn' : `▾ Mở ${sorted.length} ${unit}`}</button>
        </div>
      </div>
      ${isOpen ? `<div class="series-vols">${sorted.map((v, idx) => {
        const vn = inferSeries(v).vol;
        const pct = v.segCount ? Math.round((v.pos || 0) / Math.max(1, v.segCount - 1) * 100) : 0;
        const st = v.finished ? '✔ Đã xong' : pct > 0 ? `Đang nghe ${pct}%` : 'Chưa nghe';
        const now = Reader.meta?.id === v.id;
        const vSel = this.selectMode && this.selected.has(v.id);
        const pill = vn > 0 ? `Tập ${String(vn).padStart(2, '0')}` : (v.code || (v.auto_added ? '🆕 Mới' : `#${idx + 1}`));
        return `<div class="vol-row ${now ? 'now' : ''} ${vSel ? 'is-sel' : ''}" data-id="${esc(v.id)}">
          ${this.selectMode ? `<span class="sel-chk ${vSel ? 'on' : ''}">${vSel ? '✓' : ''}</span>` : ''}
          <span class="vol-num">${esc(pill)}</span>
          <div class="vol-body">
            <div class="vol-title">${fq ? highlightMatch(v.title, this.query) : esc(v.title)}</div>
            <div class="vol-sub">${v.sub ? esc(v.sub) + ' · ' : ''}~${fmtDur((v.chars || 0) / CHARS_PER_SEC)} · ${st}</div>
            ${pct > 0 || v.finished ? `<div class="doc-bar" style="margin-top:5px"><i style="width:${v.finished ? 100 : pct}%"></i></div>` : ''}
          </div>
          ${this.selectMode ? '' : `<button class="icon-btn doc-more" data-doc-menu="${esc(v.id)}" aria-label="Tuỳ chọn tập"><svg><use href="#i-more"/></svg></button>`}
        </div>`;
      }).join('')}</div>` : ''}
    </div>`;
  },
  renderCabinetBlocks(docs, fq, showCabHeaders) {
    // Đếm số tập mỗi Bộ sách trong toàn bộ danh sách đang lọc
    const bySeries = new Map();
    for (const d of docs) {
      const s = inferSeries(d).series;
      if (s) { if (!bySeries.has(s)) bySeries.set(s, []); bySeries.get(s).push(d); }
    }
    const cabs = showCabHeaders
      ? Object.keys(CATS).map((ck) => [ck, docs.filter((d) => guessCat(d) === ck)]).filter(([, arr]) => arr.length > 0)
      : [['_flat', docs]];

    return cabs.map(([ck, arr]) => {
      const seenSeries = new Set();
      const inner = [];
      for (const d of arr) {
        const s = inferSeries(d).series;
        const sGroup = s ? bySeries.get(s) : null;
        if (s && sGroup && (sGroup.length >= 2 || d.series_manual)) {
          if (seenSeries.has(s)) continue;
          seenSeries.add(s);
          // Chỉ lấy các tập thuộc tủ hiện tại (hoặc tất cả nếu không chia tủ)
          const subVols = showCabHeaders ? sGroup.filter((x) => guessCat(x) === ck) : sGroup;
          if (subVols.length >= 2 || (subVols.length === 1 && subVols[0].series_manual)) {
            inner.push(this.seriesBoxHTML(s, subVols, fq));
            continue;
          }
        }
        inner.push(this.docCardHTML(d, fq));
      }
      if (!showCabHeaders) return inner.join('');
      const cat = CATS[ck] || CATS.article;
      const cabSec = arr.reduce((a, x) => a + (x.chars || 0) / CHARS_PER_SEC, 0);
      return `<section class="cab-sec">
        <div class="cab-head">
          <div class="cab-title">${cat.icon} ${esc(cat.label)}</div>
          <div class="cab-meta">${arr.length} tài liệu · ~${fmtDur(cabSec)}</div>
        </div>
        ${inner.join('')}
      </section>`;
    }).join('');
  },
  renderGrid(docs, fq) {
    return `<div class="doc-grid">${docs.map((d) => {
      const pct = d.segCount ? Math.round((d.pos || 0) / Math.max(1, d.segCount - 1) * 100) : 0;
      const playing = Reader.meta?.id === d.id;
      const isSel = this.selectMode && this.selected.has(d.id);
      return `<div class="grid-card ${playing ? 'now' : ''} ${isSel ? 'is-sel' : ''}" data-id="${esc(d.id)}">
        <div class="grid-cover-wrap">
          ${this.selectMode ? `<span class="sel-chk grid-chk ${isSel ? 'on' : ''}">${isSel ? '✓' : ''}</span>` : ''}
          <img alt="" src="${Cover.get(d)}">
          ${this.selectMode ? '' : `<button type="button" class="grid-more" data-doc-menu="${esc(d.id)}" aria-label="Tuỳ chọn"><svg><use href="#i-more"/></svg></button>`}
        </div>
        <div class="grid-title">${fq ? highlightMatch(d.title, this.query) : esc(d.title)}</div>
        <div class="grid-meta">~${fmtDur((d.chars || 0) / CHARS_PER_SEC)}${pct > 0 && !d.finished ? ` · ${pct}%` : (d.finished ? ' · ✔ Xong' : '')}</div>
        <div class="doc-bar" style="margin-top:2px"><i style="width:${d.finished ? 100 : pct}%"></i></div>
      </div>`;
    }).join('')}</div>`;
  },
  renderTable(docs, fq) {
    return `<div class="cat-table">${docs.map((d) => {
      const pct = d.segCount ? Math.round((d.pos || 0) / Math.max(1, d.segCount - 1) * 100) : 0;
      const playing = Reader.meta?.id === d.id;
      const isSel = this.selectMode && this.selected.has(d.id);
      const cat = CATS[guessCat(d)] || CATS.article;
      const { vol } = inferSeries(d);
      const tag = d.code || (vol > 0 ? `Tập ${String(vol).padStart(2, '0')}` : `${cat.icon} ${(d.ext || 'VB').toUpperCase()}`);
      return `<div class="cat-row ${playing ? 'now' : ''} ${isSel ? 'is-sel' : ''}" data-id="${esc(d.id)}">
        <span class="cat-tag" title="${esc(tag)}">${this.selectMode ? (isSel ? '✓ Đã chọn' : '○ Chọn') : esc(tag)}</span>
        <div class="cat-main">
          <div class="cat-t">${fq ? highlightMatch(d.title, this.query) : esc(d.title)}</div>
          <div class="cat-s">${esc(d.sub || guessDocType(d) || cat.label)}</div>
        </div>
        <div class="cat-dur">~${fmtDur((d.chars || 0) / CHARS_PER_SEC)}<br><b>${d.finished ? '100%' : pct + '%'}</b></div>
        ${this.selectMode ? `<span class="sel-chk ${isSel ? 'on' : ''}">${isSel ? '✓' : ''}</span>` : `<button class="icon-btn doc-more" data-doc-menu="${esc(d.id)}" aria-label="Tuỳ chọn"><svg><use href="#i-more"/></svg></button>`}
      </div>`;
    }).join('')}</div>`;
  },
  renderSmartKhos(allDocs, curShelf) {
    const el = $('#smart-khos');
    if (!el) return;
    if (!allDocs.length) { el.hidden = true; el.innerHTML = ''; return; }
    const entries = Object.entries(CATS).map(([k, c]) => {
      const arr = allDocs.filter((d) => guessCat(d) === k);
      const sec = arr.reduce((a, x) => a + (x.chars || 0) / CHARS_PER_SEC, 0);
      return { k, c, cnt: arr.length, sec };
    }).filter((x) => x.cnt > 0);
    if (entries.length <= 1 && !CATS[curShelf]) { el.hidden = true; el.innerHTML = ''; return; }
    el.hidden = false;
    el.innerHTML = entries.map(({ k, c, cnt, sec }) => `
      <button type="button" class="kho-card ${curShelf === k ? 'on' : ''}" data-kho="${k}" title="${esc(c.label)}">
        <span class="kho-ico">${c.icon}</span>
        <span class="kho-body">
          <div class="kho-name">${esc(c.short)}</div>
          <div class="kho-sub">${cnt} tài liệu · ~${fmtDur(sec)}</div>
        </span>
      </button>`).join('');
  },
  renderSelectHelper(allDocs, shownDocs) {
    const box = $('#select-helper');
    if (!box) return;
    if (!this.selectMode || !allDocs.length) { box.hidden = true; box.innerHTML = ''; return; }
    const autoUnread = allDocs.filter((d) => d.auto_added && !d.finished && !(d.pos > 0) && !d.fav);
    const doneDocs = allDocs.filter((d) => d.finished && !d.fav);
    const shortDocs = allDocs.filter((d) => ((d.chars || 0) / CHARS_PER_SEC) < 300 && !d.fav);
    box.hidden = false;
    box.innerHTML = `
      <div style="font-size:13px;font-weight:700">🗑️ Chạm vào các tài liệu cần xoá hoặc chuyển kho (sách ghim ⭐ Trọng tâm được bảo vệ khỏi chọn nhanh):</div>
      <div class="sel-chips">
        <button type="button" class="sel-chip" data-qsel="shown">☑️ Chọn đang hiện (${shownDocs.length})</button>
        ${autoUnread.length ? `<button type="button" class="sel-chip" data-qsel="auto_unread">🆕 Tự động mới về chưa nghe (${autoUnread.length})</button>` : ''}
        ${doneDocs.length ? `<button type="button" class="sel-chip" data-qsel="done">✔ Đã nghe xong (${doneDocs.length})</button>` : ''}
        ${shortDocs.length ? `<button type="button" class="sel-chip" data-qsel="short">📄 Bài ngắn &lt;5 phút (${shortDocs.length})</button>` : ''}
        ${this.selected.size ? '<button type="button" class="sel-chip" data-qsel="none">↺ Bỏ chọn hết</button>' : ''}
      </div>`;
  },
  async render() {
    if (!DB.db) return;
    const allDocs = await DB.all('docs');
    const allIds = new Set(allDocs.map((d) => d.id));
    for (const id of [...this.selected]) if (!allIds.has(id)) this.selected.delete(id);
    if (!allDocs.length && this.selectMode) this.selectMode = false;

    const hasAny = allDocs.length > 0;
    $('#lib-empty').hidden = hasAny;
    $('#lib-shelves').hidden = !hasAny;
    $('#lib-toolbar').hidden = !hasAny;
    const orgBtn = $('#btn-organize'), mngBtn = $('#btn-manage-docs');
    if (orgBtn) orgBtn.hidden = !hasAny;
    if (mngBtn) mngBtn.hidden = !hasAny;
    this.updateBatchBar();

    const seriesCounts = new Map();
    for (const d of allDocs) {
      const s = inferSeries(d).series;
      if (s) seriesCounts.set(s, (seriesCounts.get(s) || 0) + 1);
    }
    const multiSeriesCnt = [...seriesCounts.values()].filter((n) => n >= 2).length;
    const activeKhoCnt = new Set(allDocs.map((d) => guessCat(d))).size;
    const totalSec = allDocs.reduce((a, d) => a + (d.chars || 0) / CHARS_PER_SEC, 0);
    $('#lib-count').textContent = hasAny
      ? `${allDocs.length} đầu tài liệu · ${activeKhoCnt} kho thông minh${multiSeriesCnt ? ` · ${multiSeriesCnt} bộ/hồ sơ` : ''} · ~${fmtDur(totalSec)}`
      : '';
    if (!hasAny) {
      $('#doc-list').innerHTML = '';
      if ($('#smart-khos')) $('#smart-khos').hidden = true;
      if ($('#select-helper')) $('#select-helper').hidden = true;
      if ($('#lib-spotlight')) $('#lib-spotlight').hidden = true;
      return;
    }

    // Hệ thống Kệ lọc nhanh & 7 Kho thông minh
    const shelfDefs = [
      ['all', '🗂️ Toàn bộ kho'],
      ['auto', '🆕 Tự động mới về'],
      ['reading', '▶ Đang nghe dở'],
      ['fav', '⭐ Trọng tâm'],
      ['series', '📦 Bộ sách · Hồ sơ'],
      ['party', '🚩 Văn kiện Đảng'],
      ['theory', '🏛️ Lý luận · Kinh điển'],
      ['law', '⚖️ Luật · Chính sách'],
      ['defense', '🛡️ Quân sự · Quốc phòng'],
      ['study', '🎓 Học tập · Ôn thi'],
      ['book', '📚 Sách · Chuyên khảo'],
      ['article', '📄 Bài viết · Tin tức'],
      ['done', '✔ Đã nghe xong'],
      ['dl', '⬇ Ngoại tuyến'],
    ];
    let curShelf = S.libShelf || 'all';
    if (curShelf !== 'all' && !allDocs.some((d) => this.matchShelf(d, curShelf, seriesCounts))) {
      curShelf = 'all'; S.libShelf = 'all'; saveSettings();
    }
    this.renderSmartKhos(allDocs, curShelf);

    $('#lib-shelves').innerHTML = shelfDefs
      .map(([k, label]) => [k, label, allDocs.filter((d) => this.matchShelf(d, k, seriesCounts)).length])
      .filter(([k, , cnt]) => k === 'all' || cnt > 0 || k === curShelf)
      .map(([k, label, cnt]) => `<button class="shelf-chip ${k === curShelf ? 'on' : ''}" data-shelf="${k}">${label}<span class="cnt">${cnt}</span></button>`)
      .join('');

    const sortBy = S.libSort || 'scientific';
    const sortSel = $('#lib-sort');
    if (sortSel && sortSel.value !== sortBy) sortSel.value = sortBy;

    const lview = S.libView || 'grouped';
    document.querySelectorAll('#lib-views [data-lview]').forEach((b) => b.classList.toggle('on', b.dataset.lview === lview));

    const fq = foldVi(this.query).trim();
    this.renderSpotlight(allDocs, fq, curShelf);

    let docs = allDocs.filter((d) => this.matchShelf(d, curShelf, seriesCounts) && this.matchQuery(d, fq));
    this.sortDocs(docs, sortBy, curShelf, fq);
    this.lastShownDocs = docs;
    this.renderSelectHelper(allDocs, docs);

    const list = $('#doc-list');
    if (!docs.length) {
      list.innerHTML = `<div class="empty"><p>Không tìm thấy tài liệu phù hợp${fq ? ` với "${esc(this.query)}"` : ''}.</p></div>`;
      return;
    }
    if (lview === 'grid') {
      list.innerHTML = this.renderGrid(docs, fq);
    } else if (lview === 'table') {
      list.innerHTML = this.renderTable(docs, fq);
    } else {
      const showCabHeaders = curShelf === 'all' && !fq;
      list.innerHTML = this.renderCabinetBlocks(docs, fq, showCabHeaders);
    }
  },
  async updateMeta(id, patch) {
    const d = (Reader.meta?.id === id ? Reader.meta : await DB.get('docs', id));
    if (!d) return null;
    Object.assign(d, patch, { updated: Date.now() });
    Cover.invalidate(id);
    await DB.put('docs', d);
    if (Reader.meta?.id === id) {
      Reader.meta = d;
      $('#rd-title').textContent = d.title;
      $('#np-title').textContent = d.title;
      $('#np-cover').src = Cover.get(d);
      MiniPlayer.update();
    }
    Sync.push(d, true);
    await this.render();
    return d;
  },
  async openSeriesEditor(id) {
    const d = await DB.get('docs', id);
    if (!d) return;
    const allDocs = await DB.all('docs');
    const existing = [...new Set(allDocs.map((x) => inferSeries(x).series).filter(Boolean))].sort(VI_COLLATOR.compare);
    const cur = inferSeries(d);
    const body = Sheet.open('📁 Xếp vào Bộ sách / Hồ sơ chuyên đề', `
      <p class="note" style="margin-top:0">Gom nhiều tập sách hoặc các văn bản cùng một chuyên đề vào chung một Bộ để kho sách luôn ngăn nắp, thứ tự chuẩn xác.</p>
      ${existing.length ? `<div class="field"><label>Chọn nhanh Bộ sách / Hồ sơ đang có</label>
        <div class="shelves" style="flex-wrap:wrap">${existing.map((s) =>
          `<button type="button" class="shelf-chip ${s === cur.series ? 'on' : ''}" data-pick-ser="${esc(s)}">📦 ${esc(s)}</button>`).join('')}</div></div>` : ''}
      <div class="field"><label>Tên Bộ sách / Hồ sơ chuyên đề</label>
        <input type="text" id="ser-name" value="${esc(cur.series)}" placeholder="Ví dụ: Hồ Chí Minh Toàn tập, Hồ sơ Luật Đấu thầu..."></div>
      <div class="field"><label>Số thứ tự Tập / Phần trong bộ (để 0 nếu không đánh số tập)</label>
        <input type="number" id="ser-vol" min="0" max="999" value="${cur.vol || 0}"></div>
      <div class="field"><label>Phụ đề / Ghi chú biên mục (hiển thị dưới tên sách)</label>
        <input type="text" id="ser-sub" value="${esc(d.sub || '')}" placeholder="Ví dụ: Giai đoạn 1955–1957, Nghị quyết Bộ Chính trị..."></div>
      <div class="row-btns" style="margin-top:12px">
        <button class="btn primary" id="ser-save">Lưu biên mục</button>
        ${cur.series ? '<button class="btn ghost" id="ser-clear">Tách khỏi bộ</button>' : ''}
      </div>`);
    body.addEventListener('click', (e) => {
      const p = e.target.closest('[data-pick-ser]');
      if (!p) return;
      body.querySelector('#ser-name').value = p.dataset.pickSer;
      body.querySelectorAll('[data-pick-ser]').forEach((x) => x.classList.toggle('sel', x === p));
    });
    body.querySelector('#ser-save').onclick = async () => {
      const series = body.querySelector('#ser-name').value.trim().slice(0, 120);
      const vol = clamp(parseInt(body.querySelector('#ser-vol').value || '0', 10) || 0, 0, 999);
      const sub = body.querySelector('#ser-sub').value.trim().slice(0, 180);
      Sheet.close();
      if (series) this.openSeries.add(series);
      await this.updateMeta(id, { series, series_manual: true, vol, sub });
      toast(series ? `📦 Đã xếp vào bộ "${series}"${vol ? ` (Tập ${vol})` : ''}` : 'Đã cập nhật thông tin biên mục');
    };
    const clr = body.querySelector('#ser-clear');
    if (clr) clr.onclick = async () => {
      Sheet.close();
      await this.updateMeta(id, { series: '', series_manual: true, vol: 0 });
      toast('Đã tách tài liệu ra đứng độc lập');
    };
  },
  async organizeSheet() {
    const body = Sheet.open('✨ Chuẩn hóa & Biên mục Kho sách khoa học', `
      <p class="note">Đang phân tích cấu trúc kho sách, kiểm tra bảng mã tiếng Việt cũ (TCVN3/VNI), nhận diện Bộ sách nhiều tập và rà soát bản trùng...</p>`);
    try {
      let res;
      if (API.role === 'guest') {
        const localDocs = await DB.all('docs');
        const seen = new Map();
        let dupCnt = 0;
        for (const d of localDocs) {
          const key = foldVi(d.title || '') + '|' + Math.round((d.chars || 0) / 500);
          if (seen.has(key)) dupCnt++; else seen.set(key, d);
        }
        res = { total: localDocs.length, repaired_encoding: 0, recataloged: localDocs.length, duplicates_found: dupCnt };
      } else {
        res = await API.json('/api/library/organize', { json: { deduplicate: false } });
        await Sync.pull();
      }
      Cover.cache.clear();
      await this.render();

      const allDocs = await DB.all('docs');
      const cabSummary = Object.entries(CATS).map(([k, c]) => {
        const cnt = allDocs.filter((d) => guessCat(d) === k).length;
        return cnt ? `<div class="sum-chip">${c.icon} <b>${esc(c.label)}</b>: ${cnt} tài liệu</div>` : '';
      }).filter(Boolean).join('');

      body.innerHTML = `
        <div class="stat-grid">
          <div class="stat-box"><b>${res.total}</b><span>Đầu tài liệu</span></div>
          <div class="stat-box"><b>${res.repaired_encoding}</b><span>Sửa font cũ</span></div>
          <div class="stat-box"><b>${res.recataloged}</b><span>Chuẩn biên mục</span></div>
        </div>
        <p class="note">✅ Đã tự động nhận diện loại hình tài liệu và phân bổ về <b>7 Kho thông minh chuyên biệt</b> (Văn kiện Đảng, Lý luận · Kinh điển, Luật · Chính sách, Quân sự · Quốc phòng, Học tập · Ôn thi, Sách, Bài viết), gom Bộ sách/Hồ sơ và sửa font cũ sang Unicode.</p>
        <div class="sum-sec"><h4>🗂️ Cấu trúc các Kho thông minh hiện tại</h4>${cabSummary}</div>
        ${res.duplicates_found > 0 ? `<div class="sum-sec">
          <h4>🧹 Phát hiện ${res.duplicates_found} bản tải lên bị trùng lặp</h4>
          <p class="note">Hệ thống phát hiện có tài liệu được tải lên nhiều lần trùng tên và nội dung. Bấm nút bên dưới để gộp gọn lại (tự động giữ bản có tiến độ nghe & đánh dấu cao nhất).</p>
          <button class="btn primary block" id="org-dedup">🧹 Gộp ${res.duplicates_found} bản trùng để kho sách gọn sạch</button>
        </div>` : '<p class="note" style="margin-top:12px">✨ Kho sách không có bản trùng lặp nào.</p>'}`;

      const ddBtn = body.querySelector('#org-dedup');
      if (ddBtn) ddBtn.onclick = async () => {
        ddBtn.disabled = true; ddBtn.textContent = 'Đang gộp bản trùng...';
        try {
          if (API.role === 'guest') {
            const localDocs = await DB.all('docs');
            const groups = new Map();
            for (const d of localDocs) {
              const key = foldVi(d.title || '') + '|' + Math.round((d.chars || 0) / 500);
              if (!groups.has(key)) groups.set(key, []);
              groups.get(key).push(d);
            }
            let merged = 0;
            for (const arr of groups.values()) {
              if (arr.length < 2) continue;
              arr.sort((a, b) => ((b.pos || 0) + (b.bookmarks?.length || 0) * 50) - ((a.pos || 0) + (a.bookmarks?.length || 0) * 50));
              for (const drop of arr.slice(1)) {
                await DB.del('docs', drop.id); await DB.del('contents', drop.id); await DB.delPrefix('audio', drop.id + '|');
                merged++;
              }
            }
            await this.render();
            Sheet.close();
            toast(`✨ Đã gộp ${merged} bản trùng trong kho riêng trên máy này`);
            return;
          }
          const r2 = await API.json('/api/library/organize', { json: { deduplicate: true } });
          await Sync.pull();
          await this.render();
          Sheet.close();
          toast(`✨ Đã gộp ${r2.duplicates_merged} bản trùng — kho sách còn ${r2.total} đầu tài liệu chuẩn`);
        } catch (ex) { toast(ex.message); ddBtn.disabled = false; }
      };
    } catch (ex) {
      body.innerHTML = `<p class="err">Không chuẩn hóa được kho sách: ${esc(ex.message)}</p>`;
    }
  },
  async openMenu(id) {
    const d = await DB.get('docs', id);
    if (!d) return;
    const cat = guessCat(d);
    const { series, vol } = inferSeries(d);
    const bmCnt = Array.isArray(d.bookmarks) ? d.bookmarks.length : 0;
    const isDl = Offline.job?.id === id && !Offline.job?.cancelled;
    const body = Sheet.open(d.title, `
      <div class="field"><label>Kho thông minh chứa tài liệu này</label>
        <div class="shelves" style="flex-wrap:wrap;padding-bottom:2px">${Object.entries(CATS).map(([k, c]) =>
          `<button type="button" class="shelf-chip ${k === cat ? 'on' : ''}" data-cat="${k}">${c.icon} ${c.short}</button>`).join('')}</div></div>
      <button class="menu-item" id="dm-series"><svg><use href="#i-list"/></svg>📁 ${series ? `Bộ sách: ${esc(series)}${vol ? ` (Tập ${vol})` : ''} · Đổi` : 'Xếp vào Bộ sách / Hồ sơ chuyên đề'}</button>
      <button class="menu-item" id="dm-fav"><svg><use href="#i-star"/></svg>${d.fav ? 'Bỏ ghim khỏi Trọng tâm' : '⭐ Ghim vào kệ Trọng tâm'}</button>
      <button class="menu-item" id="dm-share"><svg><use href="#i-share"/></svg>Chia sẻ link chỉ-nghe (gửi Zalo / đồng nghiệp)</button>
      <button class="menu-item" id="dm-cmp"><svg><use href="#i-law"/></svg>So sánh điểm mới với văn bản khác</button>
      <button class="menu-item" id="dm-rename"><svg><use href="#i-paste"/></svg>Đổi tên tài liệu</button>
      ${bmCnt ? `<button class="menu-item" id="dm-bms"><svg><use href="#i-bookmark"/></svg>Xem ${bmCnt} đoạn đã đánh dấu</button>` : ''}
      <button class="menu-item" id="dm-dl"><svg><use href="#i-headphones"/></svg>${isDl ? '⏸ Dừng tải về máy' : (d.dl ? '⬇ Tải tiếp / cập nhật bản ngoại tuyến' : '⬇ Tải về máy (nghe không cần mạng)')}</button>
      <button class="menu-item" id="dm-fin"><svg><use href="#i-repeat"/></svg>${d.finished ? 'Đặt lại trạng thái Đang nghiên cứu' : 'Đánh dấu Đã hoàn thành'}</button>
      <button class="menu-item" id="dm-del" style="color:var(--danger)"><svg><use href="#i-trash"/></svg>Xoá khỏi kho sách</button>`);
    body.addEventListener('click', async (e) => {
      const cb = e.target.closest('[data-cat]');
      if (cb) {
        await this.updateMeta(id, { cat: cb.dataset.cat, cat_manual: true });
        body.querySelectorAll('[data-cat]').forEach((x) => x.classList.toggle('on', x === cb));
        toast(`Đã xếp vào "${CATS[cb.dataset.cat].label}"`);
      }
    });
    body.querySelector('#dm-series').onclick = () => this.openSeriesEditor(id);
    body.querySelector('#dm-fav').onclick = async () => {
      Sheet.close();
      await this.updateMeta(id, { fav: !d.fav });
      toast(!d.fav ? '⭐ Đã ghim vào Trọng tâm' : 'Đã bỏ ghim Trọng tâm');
    };
    body.querySelector('#dm-share').onclick = () => { Sheet.close(); ShareDoc.share(id, d.title); };
    body.querySelector('#dm-cmp').onclick = () => DocCompare.open(id);
    body.querySelector('#dm-rename').onclick = async () => {
      const next = prompt('Tên mới của tài liệu:', d.title);
      if (next && next.trim() && next.trim() !== d.title) {
        Sheet.close();
        await this.updateMeta(id, { title: next.trim().slice(0, 280) });
        toast('Đã đổi tên tài liệu');
      }
    };
    const bmsBtn = body.querySelector('#dm-bms');
    if (bmsBtn) bmsBtn.onclick = async () => {
      Sheet.close();
      if (Reader.meta?.id !== id) await Reader.open(id); else Reader.show();
      setTimeout(() => Bookmarks.open(), 80);
    };
    body.querySelector('#dm-dl').onclick = () => {
      Sheet.close();
      if (isDl) Offline.cancel(); else Offline.start(id);
    };
    body.querySelector('#dm-fin').onclick = async () => {
      Sheet.close();
      await this.updateMeta(id, { finished: !d.finished, pos: !d.finished ? d.pos : 0 });
    };
    body.querySelector('#dm-del').onclick = () => { Sheet.close(); this.remove(id); };
  },
  async remove(id) {
    const d = await DB.get('docs', id);
    const scopeTxt = API.role === 'guest' ? 'khỏi kho riêng trên thiết bị này' : 'khỏi kho sách (trên mọi thiết bị của bạn)';
    if (!d || !confirm(`Xoá "${d.title}" ${scopeTxt}?`)) return false;
    if (Offline.job?.id === id) Offline.cancel();
    if (Reader.meta?.id === id) { P.pause(); P.reset(); Reader.meta = null; MiniPlayer.update(); }
    this.selected.delete(id);
    await DB.del('docs', id); await DB.del('contents', id); await DB.delPrefix('audio', id + '|');
    if (API.role !== 'guest') {
      try { await API.req(`/api/library/${encodeURIComponent(id)}`, { method: 'DELETE' }); } catch (_) { /* */ }
    }
    await this.render();
    toast('🗑️ Đã xoá tài liệu khỏi kho sách');
    return true;
  },
  async batchRemove(ids) {
    if (!ids.length) return;
    const scopeTxt = API.role === 'guest' ? 'khỏi kho riêng trên thiết bị này' : 'khỏi kho sách của bạn (văn bản tự động bị xoá sẽ không tự tải lại nữa)';
    if (!confirm(`Xoá vĩnh viễn ${ids.length} tài liệu đã chọn ${scopeTxt}?`)) return;
    for (const id of ids) {
      if (Offline.job?.id === id) Offline.cancel();
      if (Reader.meta?.id === id) { P.pause(); P.reset(); Reader.meta = null; MiniPlayer.update(); }
      this.selected.delete(id);
      await DB.del('docs', id); await DB.del('contents', id); await DB.delPrefix('audio', id + '|');
    }
    if (API.role !== 'guest') {
      try { await API.json('/api/library/batch-delete', { json: { ids } }); } catch (_) { /* */ }
    }
    this.selectMode = false;
    this.updateBatchBar();
    await this.render();
    toast(`🗑️ Đã xoá gọn ${ids.length} tài liệu khỏi kho sách`);
  },
  async openBatchMoveSheet(ids) {
    if (!ids.length) return;
    const allDocs = await DB.all('docs');
    const existingSeries = [...new Set(allDocs.map((x) => inferSeries(x).series).filter(Boolean))].sort(VI_COLLATOR.compare);
    let pickedCat = '';
    const body = Sheet.open(`📁 Chuyển ${ids.length} tài liệu đã chọn`, `
      <div class="field"><label>1. Chọn Kho thông minh muốn chuyển đến</label>
        <div class="shelves" style="flex-wrap:wrap">${Object.entries(CATS).map(([k, c]) =>
          `<button type="button" class="shelf-chip" data-bcat="${k}">${c.icon} ${esc(c.short)}</button>`).join('')}</div>
      </div>
      <div class="field"><label>2. Hoặc gom vào Bộ sách / Hồ sơ chuyên đề (không bắt buộc)</label>
        ${existingSeries.length ? `<div class="shelves" style="flex-wrap:wrap;margin-bottom:8px">${existingSeries.map((s) =>
          `<button type="button" class="shelf-chip" data-bser="${esc(s)}">📦 ${esc(s)}</button>`).join('')}</div>` : ''}
        <input type="text" id="bmv-series" placeholder="Nhập tên Bộ sách / Hồ sơ (để trống nếu giữ nguyên)">
      </div>
      <div class="row-btns" style="margin-top:12px">
        <button type="button" class="btn primary" id="bmv-apply">Lưu chuyển kho</button>
        <button type="button" class="btn ghost" id="bmv-unseries">Tách rời khỏi Bộ/Hồ sơ</button>
      </div>`);

    body.addEventListener('click', (e) => {
      const cb = e.target.closest('[data-bcat]');
      if (cb) {
        pickedCat = cb.dataset.bcat;
        body.querySelectorAll('[data-bcat]').forEach((x) => x.classList.toggle('on', x === cb));
        return;
      }
      const sb = e.target.closest('[data-bser]');
      if (sb) {
        body.querySelector('#bmv-series').value = sb.dataset.bser;
        body.querySelectorAll('[data-bser]').forEach((x) => x.classList.toggle('on', x === sb));
      }
    });

    const applyMove = async (seriesOverride = undefined) => {
      const serVal = seriesOverride !== undefined ? seriesOverride : body.querySelector('#bmv-series').value.trim();
      const sendSeries = seriesOverride !== undefined ? seriesOverride : (serVal ? serVal : null);
      if (!pickedCat && sendSeries === null) return toast('Hãy chọn một Kho thông minh hoặc nhập tên Bộ sách / Hồ sơ');
      const now = Date.now();
      for (const id of ids) {
        const d = await DB.get('docs', id);
        if (!d) continue;
        if (pickedCat) { d.cat = pickedCat; d.cat_manual = true; d.dtype = ''; d.dtype = guessDocType(d); }
        if (sendSeries !== null) { d.series = sendSeries; d.series_manual = true; if (!sendSeries) d.vol = 0; }
        d.updated = now;
        Cover.invalidate(id);
        await DB.put('docs', d);
      }
      if (API.role !== 'guest') {
        try { await API.json('/api/library/batch-move', { json: { ids, cat: pickedCat || null, series: sendSeries } }); } catch (_) { /* */ }
      }
      Sheet.close();
      this.selectMode = false;
      this.selected.clear();
      this.updateBatchBar();
      await this.render();
      toast(`📁 Đã chuyển ${ids.length} tài liệu sang kho mới`);
    };
    body.querySelector('#bmv-apply').onclick = () => applyMove();
    body.querySelector('#bmv-unseries').onclick = () => applyMove('');
  },
  /** Lưu tài liệu vừa trích xuất vào thiết bị hiện tại. */
  async saveFromServer(meta, doc) {
    await DB.put('contents', { id: meta.id, paragraphs: doc.paragraphs, chapters: doc.chapters });
    await DB.put('docs', Object.assign({}, meta, { synced: API.role !== 'guest' }));
    return meta.id;
  },
};

$('#btn-organize').onclick = () => Library.organizeSheet();
$('#btn-manage-docs').onclick = () => Library.toggleSelectMode();
$('#batch-del').onclick = () => Library.batchRemove([...Library.selected]);
$('#batch-move').onclick = () => Library.openBatchMoveSheet([...Library.selected]);
$('#smart-khos').addEventListener('click', (e) => {
  const b = e.target.closest('[data-kho]'); if (!b) return;
  const next = S.libShelf === b.dataset.kho ? 'all' : b.dataset.kho;
  S.libShelf = next; saveSettings(); Library.render();
});
$('#select-helper').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-qsel]'); if (!b) return;
  const kind = b.dataset.qsel;
  if (kind === 'none') {
    Library.selected.clear();
  } else if (kind === 'shown') {
    for (const d of Library.lastShownDocs) Library.selected.add(d.id);
  } else {
    const allDocs = await DB.all('docs');
    for (const d of allDocs) {
      if (d.fav) continue; // bảo vệ tài liệu ghim Trọng tâm
      if (kind === 'auto_unread' && d.auto_added && !d.finished && !(d.pos > 0)) Library.selected.add(d.id);
      else if (kind === 'done' && d.finished) Library.selected.add(d.id);
      else if (kind === 'short' && ((d.chars || 0) / CHARS_PER_SEC) < 300) Library.selected.add(d.id);
    }
  }
  Library.updateBatchBar();
  Library.render();
});
$('#lib-views').addEventListener('click', (e) => {
  const b = e.target.closest('[data-lview]'); if (!b) return;
  S.libView = b.dataset.lview; saveSettings(); Library.render();
});
$('#lib-spotlight').addEventListener('click', async (e) => {
  const pl = e.target.closest('[data-spot-play]');
  if (pl) {
    e.stopPropagation();
    P.unlock();
    const id = pl.dataset.spotPlay;
    if (Reader.meta?.id === id) Reader.show(); else await Reader.open(id);
    P.play();
    return;
  }
  const card = e.target.closest('[data-spot-open]');
  if (!card) return;
  const id = card.dataset.spotOpen;
  if (Reader.meta?.id === id) Reader.show(); else Reader.open(id);
});

$('#lib-shelves').addEventListener('click', (e) => {
  const b = e.target.closest('[data-shelf]'); if (!b) return;
  S.libShelf = b.dataset.shelf; saveSettings(); Library.render();
});
let _deepTimer = null;
async function searchLocalGuestLibrary(clean) {
  const fq = foldVi(clean);
  const docs = await DB.all('docs');
  const results = [];
  for (const d of docs) {
    const c = await DB.get('contents', d.id);
    if (!c || !Array.isArray(c.paragraphs)) continue;
    const chapByPara = new Map((c.chapters || []).map((ch) => [ch.p, ch.title]));
    let curChap = d.title;
    let segIdx = 0, totalHits = 0;
    const matches = [];
    for (let pi = 0; pi < c.paragraphs.length; pi++) {
      if (chapByPara.has(pi)) curChap = chapByPara.get(pi);
      const sents = c.paragraphs[pi].s || [];
      for (const s of sents) {
        if (foldVi(s).includes(fq)) {
          totalHits++;
          if (matches.length < 4) matches.push({ seg: segIdx, chapter: curChap, text: s.slice(0, 240) });
        }
        segIdx++;
      }
    }
    if (totalHits > 0) results.push({ doc_id: d.id, title: d.title, cat: guessCat(d), total_hits: totalHits, matches });
  }
  results.sort((a, b) => b.total_hits - a.total_hits);
  return { results };
}

async function runDeepLibrarySearch(q) {
  const box = $('#lib-deep');
  if (!box) return;
  const clean = (q || '').trim();
  if (clean.length < 2) { box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  box.innerHTML = `<p class="note" style="margin:2px 4px">🔎 Đang quét từ khoá "<b>${esc(clean)}</b>" bên trong toàn bộ thư viện...</p>`;
  try {
    const r = API.role === 'guest'
      ? await searchLocalGuestLibrary(clean)
      : await API.json('/api/library/search', { json: { q: clean } });
    if ($('#lib-q').value.trim() !== clean) return;
    const res = r.results || [];
    if (!res.length) { box.hidden = true; box.innerHTML = ''; return; }
    const totalMatches = res.reduce((a, x) => a + x.total_hits, 0);
    box.innerHTML = `<div class="vgroup">🔎 Tìm thấy ${totalMatches} đoạn bên trong ${res.length} tài liệu (bấm để nghe ngay)</div>`
      + res.map((doc) => {
        const cat = CATS[doc.cat] || CATS.article;
        return `<div class="deep-doc">
          <div style="font-weight:700;font-size:14.5px">${cat.icon} ${esc(doc.title)} <span class="muted" style="font-weight:500">(${doc.total_hits} đoạn)</span></div>
          ${doc.matches.slice(0, 4).map((m) => `<button class="deep-hit" data-deep-doc="${esc(doc.doc_id)}" data-deep-seg="${m.seg}">
            <span class="muted" style="font-size:11.5px;font-weight:600">${esc(m.chapter)}</span><br>
            ${highlightMatch(m.text, clean)}
          </button>`).join('')}
        </div>`;
      }).join('');
  } catch (_) { box.hidden = true; }
}

$('#lib-deep').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-deep-doc]'); if (!b) return;
  const docId = b.dataset.deepDoc, seg = +b.dataset.deepSeg;
  P.unlock();
  await Reader.open(docId);
  P.jump(seg, true);
  P.play();
});

$('#lib-q').addEventListener('input', (e) => {
  Library.query = e.target.value;
  $('#lib-q-clear').hidden = !Library.query;
  Library.render();
  clearTimeout(_deepTimer);
  _deepTimer = setTimeout(() => runDeepLibrarySearch(Library.query), 420);
});
$('#lib-q-clear').onclick = () => {
  clearTimeout(_deepTimer);
  $('#lib-q').value = ''; Library.query = ''; $('#lib-q-clear').hidden = true;
  $('#lib-deep').hidden = true; $('#lib-deep').innerHTML = '';
  Library.render();
};
$('#lib-sort').onchange = (e) => {
  S.libSort = e.target.value; saveSettings(); Library.render();
};

$('#doc-list').addEventListener('click', async (e) => {
  const menu = e.target.closest('[data-doc-menu]');
  if (menu) { e.stopPropagation(); Library.openMenu(menu.dataset.docMenu); return; }
  const sSel = e.target.closest('[data-series-sel]');
  if (sSel) {
    e.stopPropagation();
    const name = sSel.dataset.seriesSel;
    const allDocs = await DB.all('docs');
    const vols = allDocs.filter((d) => inferSeries(d).series === name);
    const allChecked = vols.length > 0 && vols.every((v) => Library.selected.has(v.id));
    for (const v of vols) {
      if (allChecked) Library.selected.delete(v.id); else Library.selected.add(v.id);
    }
    Library.updateBatchBar();
    Library.render();
    return;
  }
  const sPlay = e.target.closest('[data-series-play]');
  if (sPlay) {
    e.stopPropagation();
    P.unlock();
    const id = sPlay.dataset.seriesPlay;
    if (Reader.meta?.id === id) Reader.show(); else await Reader.open(id);
    P.play();
    return;
  }
  const sTog = e.target.closest('[data-series-tog]');
  if (sTog) {
    const name = sTog.dataset.seriesTog;
    if (Library.openSeries.has(name)) Library.openSeries.delete(name); else Library.openSeries.add(name);
    Library.render();
    return;
  }
  const card = e.target.closest('[data-id]');
  if (!card) return;
  if (Library.selectMode) {
    Library.toggleSelectId(card.dataset.id);
    return;
  }
  if (Reader.meta?.id === card.dataset.id) Reader.show(); else Reader.open(card.dataset.id);
});

/* ------------------------------------------------------------- upload */
function uploadFile(file) {
  const card = document.createElement('div');
  card.className = 'job-card';
  card.innerHTML = `<div class="row"><div><div class="job-name">${esc(file.name)}</div>
    <div class="job-msg">Đang tải lên...</div></div></div><div class="pbar"><i></i></div>`;
  $('#job-list').prepend(card);
  const msg = card.querySelector('.job-msg'), bar = card.querySelector('.pbar > i');
  const setP = (p, m) => { bar.style.width = Math.round(p * 100) + '%'; if (m) msg.textContent = m; };
  const fail = (m) => {
    card.classList.add('error'); msg.textContent = m; bar.parentElement.hidden = true;
    const x = document.createElement('button'); x.className = 'icon-btn'; x.textContent = '✕'; x.onclick = () => card.remove();
    card.querySelector('.row').appendChild(x);
  };
  const maxMb = CONFIG.max_upload_mb || 100;
  if (file.size > maxMb * 1048576) { fail(`File quá lớn (tối đa ${maxMb} MB)`); return Promise.resolve(); }

  return new Promise((resolve) => {
    let retriedWake = false;
    const sendOnce = () => {
      const fd = new FormData(); fd.append('file', file, file.name);
      const xhr = new XMLHttpRequest();
      xhr.open('POST', '/api/extract');
      if (API.token) xhr.setRequestHeader('X-Token', API.token);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) setP(e.loaded / e.total * 0.3, `Đang tải lên ${Math.round(e.loaded / e.total * 100)}%...`); };
      xhr.onerror = async () => {
        if (!retriedWake && navigator.onLine) {
          retriedWake = true;
          setP(0.05, '⏳ Đang đánh thức máy chủ rồi tự tải lên lại...');
          if (await API.waitWake()) return sendOnce();
        }
        fail('Mất kết nối mạng khi tải lên. Hãy thử lại.');
        resolve();
      };
      xhr.onload = async () => {
        if (xhr.status === 401) { card.remove(); showLogin(); return resolve(); }
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (_) { /* */ }
        const isReal = xhr.getResponseHeader('X-App') === 'nghe-tai-lieu';
        if (!retriedWake && ([502, 503, 504].includes(xhr.status) || !isReal || (xhr.status === 200 && !data.job_id))) {
          retriedWake = true;
          setP(0.08, '⏳ Máy chủ đang thức dậy (~vài giây), sẽ tự động xử lý file ngay...');
          if (await API.waitWake()) return sendOnce();
        }
        if (xhr.status !== 200 || !data.job_id) { fail(data.detail || `Lỗi máy chủ (${xhr.status})`); return resolve(); }
        API._lastWarm = Date.now();
        try {
          setP(0.3, 'Đang phân tích nội dung...');
          const job = await pollJob(data.job_id, (j) => setP(0.3 + j.progress * 0.7, j.message));
          setP(1, 'Đang lưu vào thư viện...');
          const id = await Library.saveFromServer(job.result.meta, job.result.doc);
          card.remove();
          await Library.render();
          toast(`Đã thêm "${job.result.meta.title}"`);
          resolve(id);
        } catch (e) { fail(e.message); resolve(); }
      };
      xhr.send(fd);
    };
    sendOnce();
  });
}
async function handleFiles(files) {
  P.unlock();
  const arr = [...files];
  const ids = [];
  for (const f of arr) ids.push(await uploadFile(f));
  const ok = ids.filter(Boolean);
  if (arr.length === 1 && ok.length === 1) {
    await Reader.open(ok[0]);
    P.play(); // tải lên 1 tài liệu -> mở và đọc ngay lập tức!
  }
}
$('#file-input').onchange = (e) => { const f = e.target.files; if (f && f.length) handleFiles(f); e.target.value = ''; };
const dz = $('#drop-zone');
['dragenter', 'dragover'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add('drag'); }));
['dragleave', 'drop'].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove('drag'); }));
dz.addEventListener('drop', (e) => { if (e.dataTransfer.files.length) handleFiles(e.dataTransfer.files); });
document.addEventListener('dragover', (e) => e.preventDefault());
document.addEventListener('drop', (e) => e.preventDefault());

$('#btn-paste').onclick = () => {
  const body = Sheet.open('Dán link hoặc văn bản', `
    <div class="field"><label>🔗 Đường link bài báo / trang web</label>
      <input type="text" id="paste-url" inputmode="url" placeholder="https://vnexpress.net/..." autocomplete="off">
      <button class="btn primary block" id="url-go" style="margin-top:8px">Lấy bài từ link</button>
      <p class="note">Tự bỏ quảng cáo, menu… chỉ giữ nội dung chính để đọc.</p></div>
    <div class="field" style="margin-top:22px"><label>📝 Hoặc dán nội dung chữ</label>
      <input type="text" id="paste-title" placeholder="Tiêu đề (không bắt buộc)" style="margin-bottom:8px">
      <textarea id="paste-text" placeholder="Dán nội dung vào đây..."></textarea></div>
    <button class="btn block" id="paste-go">Thêm văn bản vào thư viện</button>`);
  body.querySelector('#url-go').onclick = async (e) => {
    let url = $('#paste-url').value.trim();
    if (!url) return toast('Chưa dán đường link');
    if (!/^https?:\/\//i.test(url)) url = 'https://' + url;
    e.target.disabled = true; e.target.textContent = 'Đang lấy bài...';
    try {
      const { job_id } = await API.json('/api/extract-url', { json: { url } });
      const job = await pollJob(job_id, (j) => { e.target.textContent = j.message; });
      const id = await Library.saveFromServer(job.result.meta, job.result.doc);
      Sheet.close(); await Library.render(); Reader.open(id);
    } catch (ex) { toast(ex.message, 5000); e.target.disabled = false; e.target.textContent = 'Lấy bài từ link'; }
  };
  body.querySelector('#paste-go').onclick = async (e) => {
    const text = $('#paste-text').value.trim();
    if (!text) return toast('Chưa có nội dung');
    e.target.disabled = true;
    try {
      const title = $('#paste-title').value.trim() || text.slice(0, 50);
      const r = await API.json('/api/extract-text', { json: { title, text } });
      const id = await Library.saveFromServer(r.meta, r.doc);
      Sheet.close(); await Library.render(); Reader.open(id);
    } catch (ex) { toast(ex.message); e.target.disabled = false; }
  };
};

/* ============================================================= OFFLINE */
const Offline = {
  job: null, // {id, voice, done, total, cancel}
  key(id, voice, i) { return `${id}|${voice}|${String(i).padStart(6, '0')}`; },
  async get(id, voice, i) { try { return await DB.getKey('audio', this.key(id, voice, i)); } catch (_) { return null; } },
  label(meta) {
    if (this.job && this.job.id === meta.id) {
      if (this.job.cancelled) return '⏸ Đang dừng tải...';
      return `⬇ Đang tải về ${Math.floor(this.job.done / Math.max(1, this.job.total) * 100)}% (${this.job.done}/${this.job.total})`;
    }
    const dl = meta.dl;
    if (!dl) return '';
    const v = CONFIG.voices.find((x) => x.id === dl.voice);
    if (dl.done >= dl.total) return `✔ Đã tải về máy · giọng ${v ? v.name.split(' (')[0] : ''}`;
    return `⬇ Đã tải ${Math.floor(dl.done / Math.max(1, dl.total) * 100)}% · chưa xong`;
  },
  refreshLabels(meta) {
    const el = document.querySelector(`[data-dl="${CSS.escape(meta.id)}"]`);
    if (el) el.textContent = this.label(meta);
    const st = document.getElementById('dl-status');
    if (st && st.dataset.id === meta.id) st.textContent = this.label(meta) || 'Chưa tải về máy này';
  },
  async start(id) {
    if (this.job) { toast(this.job.cancelled ? 'Đang dừng lượt tải trước, thử lại sau vài giây' : 'Đang tải một tài liệu khác, vui lòng chờ xong'); return; }
    const meta = await DB.get('docs', id);
    let content = await DB.get('contents', id);
    if (!content) content = await Reader.fetchContent(id);
    if (!meta || !content) return;
    const segs = flattenSegs(content), voice = serverVoice();
    const job = this.job = { id, voice, done: 0, total: segs.length, cancelled: false };
    try { navigator.storage?.persist?.(); } catch (_) { /* */ }
    toast('Bắt đầu tải về. Bạn vẫn có thể nghe trong lúc tải.');
    let fails = 0, cursor = 0;
    const workers = (voice || '').startsWith('vn:') ? 3 : 1;
    try {
      const worker = async () => {
        while (!job.cancelled) {
          const i = cursor++;
          if (i >= segs.length) break;
          if (await this.get(id, voice, i)) { job.done++; continue; }
          let rec = null;
          for (let a = 0; a < 4 && !rec && !job.cancelled; a++) {
            try {
              const res = await API.req('/api/tts', { json: { text: Pronounce.apply(segs[i].t), voice, fallback: a >= 3 } });
              rec = { blob: await res.blob(), words: parseWords(res) };
            } catch (e) {
              if (/đăng nhập/i.test(e.message)) throw e;
              await sleep(1500 * (a + 1));
            }
          }
          if (!rec) { if (++fails > 6) throw new Error('Dịch vụ giọng đọc đang bận'); continue; }
          fails = 0;
          await DB.putKey('audio', this.key(id, voice, i), rec);
          job.done++;
          if (job.done % 3 === 0 || job.done === job.total) {
            meta.dl = { voice, done: job.done, total: job.total };
            this.refreshLabels(meta);
          }
        }
      };
      await Promise.all(Array.from({ length: workers }, () => worker()));
      meta.dl = { voice, done: job.done, total: job.total };
      const m2 = Object.assign((await DB.get('docs', id)) || meta, { dl: meta.dl });
      await DB.put('docs', m2);
      if (Reader.meta?.id === id) Reader.meta.dl = meta.dl;
      if (job.done >= job.total) toast(`Đã tải xong "${meta.title}" — nghe được khi không có mạng 🎉`, 5000);
      else if (job.cancelled) toast('Đã dừng tải về');
    } catch (e) {
      meta.dl = { voice, done: job.done, total: job.total };
      await DB.put('docs', Object.assign((await DB.get('docs', id)) || meta, { dl: meta.dl }));
      toast('Tải về bị dừng: ' + e.message + '. Bấm tải lại để tiếp tục.', 5000);
    } finally {
      this.job = null;
      this.refreshLabels(meta);
    }
  },
  cancel() { if (this.job) { this.job.cancelled = true; this.refreshLabels({ id: this.job.id }); } },
  async remove(id) {
    if (this.job?.id === id) this.cancel();
    await DB.delPrefix('audio', id + '|');
    const meta = await DB.get('docs', id);
    if (meta) { delete meta.dl; await DB.put('docs', meta); this.refreshLabels(meta); }
    if (Reader.meta?.id === id) delete Reader.meta.dl;
  },
};

function parseWords(res) {
  try { return JSON.parse(res.headers.get('X-Words') || '[]'); } catch (_) { return []; }
}

/* ============================================================= GIỌNG TRÊN THIẾT BỊ (Web Speech API) */
// Edge trên máy tính có sẵn giọng "Microsoft HoaiMy/NamMinh Online (Natural)" — tự nhiên, miễn phí.
// Android: giọng tiếng Việt của Google; iPhone: giọng "Linh".
const Device = {
  voices: [],
  ok: 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window,
  load() {
    if (!this.ok) return;
    const vs = speechSynthesis.getVoices() || [];
    const score = (v) => (/natural|online|neural|premium|enhanced/i.test(v.name) ? 0 : 1) + (/^vi/i.test(v.lang) ? 0 : 10);
    const vi = vs.filter((v) => /^vi/i.test(v.lang));
    const en = vs.filter((v) => /^en-(US|GB)/i.test(v.lang) && /natural|online/i.test(v.name)).slice(0, 4);
    this.voices = [...vi, ...en].sort((a, b) => score(a) - score(b));
  },
  pretty(v) {
    let n = v.name.replace(/^Microsoft\s+/i, '').replace(/\s*-\s*(Vietnamese|English).*$/i, '').replace(/\s+Online/i, '');
    return n.trim();
  },
  list() {
    return this.voices.map((v) => ({
      id: 'dev:' + v.voiceURI, name: this.pretty(v), lang: /^vi/i.test(v.lang) ? 'vi' : 'en', group: 'device',
      desc: (/natural|online|neural/i.test(v.name) ? 'Tự nhiên · ' : '') + (/^vi/i.test(v.lang) ? 'Tiếng Việt' : 'Tiếng Anh') + ' · có sẵn trên máy này',
    }));
  },
  get(id) { return this.voices.find((v) => 'dev:' + v.voiceURI === id) || null; },
};
const isDevice = () => (S.voice || '').startsWith('dev:');
const IS_MOBILE = /android|iphone|ipad|ipod/i.test(navigator.userAgent);
function allVoices() { return [...(CONFIG.voices || []), ...Device.list()]; }
/** Giọng máy chủ dùng khi cần tạo file âm thanh (tải về, xuất MP3). */
function serverVoice() { return isDevice() ? CONFIG.default_voice : S.voice; }
if (Device.ok) {
  Device.load();
  speechSynthesis.addEventListener?.('voiceschanged', () => { Device.load(); autoPickDeviceVoice(); UI.voiceLabel?.(); });
}
/** Lần đầu dùng trên máy tính có giọng Natural tiếng Việt (khi máy chủ không có VieNeu) -> tự chọn giọng đó. */
function autoPickDeviceVoice() {
  if (S.voiceChosen || IS_MOBILE || !Device.ok || (CONFIG.default_voice || '').startsWith('vn:')) return;
  const v = Device.voices.find((x) => /^vi/i.test(x.lang) && /natural|online|neural/i.test(x.name));
  if (v && S.voice !== 'dev:' + v.voiceURI) { S.voice = 'dev:' + v.voiceURI; saveSettings(); }
}

/* ============================================================= PLAYER */
const audio = $('#audio');
const bgAudio = $('#bg-audio');

/* ---------- Bộ đệm nóng trên máy (bấm ▶ phát ngay ~0,1s kể cả hôm sau mở lại) ---------- */
const HotCache = {
  max: 48,
  keys: JSON.parse(localStorage.getItem(HOT_KEYS_KEY) || '[]'),
  key(docId, voice, tone, i) { return `~hot|${docId}|${voice}|${tone}|${String(i).padStart(6, '0')}`; },
  async get(docId, voice, tone, i) {
    if (!DB.db || !docId) return null;
    try { return await DB.getKey('audio', this.key(docId, voice, tone, i)); } catch (_) { return null; }
  },
  async put(docId, voice, tone, i, rec) {
    if (!DB.db || !docId) return;
    const k = this.key(docId, voice, tone, i);
    try {
      await DB.putKey('audio', k, rec);
      this.keys = this.keys.filter((x) => x !== k);
      this.keys.push(k);
      while (this.keys.length > this.max) {
        const old = this.keys.shift();
        if (old) DB.del('audio', old).catch(() => {});
      }
      localStorage.setItem(HOT_KEYS_KEY, JSON.stringify(this.keys));
    } catch (_) { /* */ }
  },
};

/* ---------- Âm thanh nền tập trung (tự tạo WAV tại chỗ, 0 KB mạng, không chạm AudioContext giọng đọc) ---------- */
const Ambient = {
  urls: {},
  buildWav(kind) {
    if (this.urls[kind]) return this.urls[kind];
    const sr = 16000, secs = 10, n = sr * secs, fade = sr;
    const pcm = new Float32Array(n + fade);
    let b0 = 0, b1 = 0, b2 = 0, last = 0;
    for (let i = 0; i < n + fade; i++) {
      const w = Math.random() * 2 - 1;
      let sample = 0;
      if (kind === 'focus') {
        // Sóng trầm Brown Noise ấm áp giúp tập trung sâu
        last = (last + 0.035 * w) / 1.035;
        sample = last * 3.1;
      } else if (kind === 'rain') {
        // Mưa rơi nhẹ: tiếng rào rào hồng + hạt mưa lất phất
        b0 = 0.99 * b0 + w * 0.08; b1 = 0.94 * b1 + w * 0.14; b2 = 0.72 * b2 + w * 0.25;
        const drop = Math.random() < 0.0025 ? (Math.random() * 0.65) : 0;
        sample = (b0 + b1 + b2 + drop) * 0.36;
      } else if (kind === 'stream') {
        // Suối chảy êm: dải trung điều biến nhịp nước nhẹ nhàng
        b0 = 0.96 * b0 + w * 0.12;
        const lfo = 0.72 + 0.28 * Math.sin((2 * Math.PI * i) / (sr * 3.33)) * Math.cos((2 * Math.PI * i) / (sr * 5.0));
        sample = (b0 * 1.4 + w * 0.08) * lfo * 0.48;
      }
      pcm[i] = Math.max(-0.95, Math.min(0.95, sample));
    }
    // Trộn mượt 2 đầu vòng lặp để lặp vô tận không có tiếng khấc
    const buf = new ArrayBuffer(44 + n * 2), dv = new DataView(buf);
    const ws = (o, s) => { for (let k = 0; k < s.length; k++) dv.setUint8(o + k, s.charCodeAt(k)); };
    ws(0, 'RIFF'); dv.setUint32(4, 36 + n * 2, true); ws(8, 'WAVE'); ws(12, 'fmt ');
    dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true);
    dv.setUint32(24, sr, true); dv.setUint32(28, sr * 2, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true);
    ws(36, 'data'); dv.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) {
      let val = pcm[i];
      if (i < fade) {
        const a = i / fade;
        val = pcm[i] * a + pcm[n + i] * (1 - a);
      }
      dv.setInt16(44 + i * 2, Math.round(Math.max(-1, Math.min(1, val)) * 28000), true);
    }
    const url = URL.createObjectURL(new Blob([buf], { type: 'audio/wav' }));
    this.urls[kind] = url;
    return url;
  },
  sync() {
    if (!bgAudio) return;
    const kind = S.bgSound || 'off';
    if (!P.playing || kind === 'off') {
      if (!bgAudio.paused) bgAudio.pause();
      return;
    }
    const url = this.buildWav(kind);
    if (bgAudio.src !== url) bgAudio.src = url;
    bgAudio.volume = clamp(S.bgVol ?? 0.14, 0.02, 0.5);
    if (bgAudio.paused) bgAudio.play().catch(() => {});
  },
};

// WAV im lặng để "mở khoá" âm thanh trên iPhone ngay trong thao tác chạm đầu tiên
const SILENT_URL = (() => {
  const n = 2400, buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, 24000, true); v.setUint32(28, 48000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, 'data'); v.setUint32(40, n * 2, true);
  return URL.createObjectURL(new Blob([buf], { type: 'audio/wav' }));
})();

/* ------------------------------------------------------------- MP3: ghép câu thành đoạn dài */
const MP3 = {
  BR1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
  BR2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
  SR: { 3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000] },
  /** Bỏ ID3 + khung Xing/Info (nếu để lại, trình duyệt sẽ tưởng cả đoạn chỉ dài bằng câu đầu),
   *  trả về {bytes, dur, br}. */
  clean(buf) {
    const b = new Uint8Array(buf);
    let i = 0, end = b.length, samples = 0, sr = 24000, br = 48000, start = -1, first = true, skipFrom = -1, skipTo = -1;
    if (b[0] === 0x49 && b[1] === 0x44 && b[2] === 0x33) i = 10 + ((b[6] << 21) | (b[7] << 14) | (b[8] << 7) | b[9]);
    if (end > 128 && b[end - 128] === 0x54 && b[end - 127] === 0x41 && b[end - 126] === 0x47) end -= 128; // ID3v1 "TAG"
    while (i + 4 <= end) {
      if (b[i] === 0xFF && (b[i + 1] & 0xE0) === 0xE0) {
        const ver = (b[i + 1] >> 3) & 3, lay = (b[i + 1] >> 1) & 3, bri = (b[i + 2] >> 4) & 15, sri = (b[i + 2] >> 2) & 3, pad = (b[i + 2] >> 1) & 1;
        if (ver !== 1 && lay === 1 && bri > 0 && bri < 15 && sri < 3) {
          const fbr = (ver === 3 ? this.BR1 : this.BR2)[bri] * 1000, fsr = this.SR[ver][sri];
          const len = Math.floor((ver === 3 ? 144 : 72) * fbr / fsr) + pad;
          if (len < 4) { i++; continue; }
          if (start < 0) start = i;
          if (first) {
            first = false;
            const mono = ((b[i + 3] >> 6) & 3) === 3;
            const side = ver === 3 ? (mono ? 17 : 32) : (mono ? 9 : 17);
            const tag = String.fromCharCode(...b.slice(i + 4 + side, i + 8 + side));
            if (tag === 'Xing' || tag === 'Info' || tag === 'VBRI' || String.fromCharCode(...b.slice(i + 36, i + 40)) === 'VBRI') {
              skipFrom = i; skipTo = i + len; i += len; continue;
            }
          }
          samples += ver === 3 ? 1152 : 576; sr = fsr; br = fbr;
          i += len; continue;
        }
      }
      i++;
    }
    if (start < 0) return { bytes: b, dur: 0.1, br };
    let bytes = b.subarray(start, Math.min(i, end));
    if (skipFrom >= 0) {
      const out = new Uint8Array(bytes.length - (skipTo - skipFrom));
      out.set(b.subarray(start, skipFrom), 0); out.set(b.subarray(skipTo, Math.min(i, end)), skipFrom - start);
      bytes = out;
    }
    return { bytes, dur: samples / sr, br, frames: samples / (sr >= 32000 ? 1152 : 576) };
  },
  /** Khung "Xing" đầu đoạn ghép: ghi đúng tổng số khung + mục lục tua (TOC) → mọi trình phát (kể cả iPhone)
   *  biết chính xác độ dài, không dừng sớm và tua đúng chỗ dù các câu có bitrate khác nhau. */
  xing(parts) { // parts: [{len, dur, frames}]
    const len = 144; // MPEG-2 L3 48 kbps 24 kHz mono
    const f = new Uint8Array(len);
    f[0] = 0xFF; f[1] = 0xF3; f[2] = (6 << 4) | (1 << 2); f[3] = 0xC0;
    let frames = 0, bytes = len, total = 0;
    for (const p of parts) { frames += p.frames; bytes += p.len; total += p.dur; }
    const o = 4 + 9;
    f.set([0x58, 0x69, 0x6E, 0x67], o);          // "Xing"
    const dv = new DataView(f.buffer);
    dv.setUint32(o + 4, 0x7);                      // có: số khung, số byte, TOC
    dv.setUint32(o + 8, Math.round(frames));
    dv.setUint32(o + 12, bytes);
    let pi = 0, t0 = 0, b0 = len;
    for (let k = 0; k < 100; k++) {
      const t = (k / 100) * total;
      while (pi < parts.length - 1 && t0 + parts[pi].dur <= t) { t0 += parts[pi].dur; b0 += parts[pi].len; pi++; }
      const p = parts[pi] || { dur: 1, len: 0 };
      const pos = b0 + Math.min(1, Math.max(0, (t - t0) / (p.dur || 1))) * p.len;
      f[o + 16 + k] = Math.min(255, Math.floor((pos / bytes) * 256));
    }
    return f;
  },
  /** Khoảng lặng (MPEG-2 Layer III 24 kHz mono, cùng bitrate với câu liền trước). */
  silence(ms, br = 48000) {
    const idx = Math.max(1, this.BR2.indexOf(Math.round(br / 1000)));
    const rate = this.BR2[idx] * 1000, len = Math.floor(72 * rate / 24000);
    const n = Math.max(1, Math.round(ms / 24));
    const f = new Uint8Array(len);
    f[0] = 0xFF; f[1] = 0xF3; f[2] = (idx << 4) | (1 << 2); f[3] = 0xC0;
    const out = new Uint8Array(len * n);
    for (let k = 0; k < n; k++) out.set(f, k * len);
    return { bytes: out, dur: n * 576 / 24000, frames: n };
  },
};

const P = {
  segs: [], cum: [], chapters: [], total: 0, cur: 0,
  playing: false, loadedIdx: -1, token: 0, unlocked: false,
  cache: new Map(), // key -> {promise, url, blob, words, ready}
  chunk: null,      // đoạn âm thanh dài đang phát: {a, b, url, offsets[], durs[], words[], total}
  follow: true,
  sleep: { mode: 'off', until: 0, endSeg: -1 },

  reset() {
    this.pauseSilently();
    this.clearCache();
    UI.unwordify(); UI.activeEl = null;
    this.segs = []; this.cum = []; this.chapters = []; this.cur = 0; this.loadedIdx = -1; this.words = [];
    this.spoken = new Map(); this.paraKinds = [];
    this.prevPos = null; clearTimeout(this._backTimer); clearTimeout(this._warmTimer);
    this.setBmOnly(false);
    const bp = $('#btn-backpos'); if (bp) bp.hidden = true;
  },
  setBmOnly(on, loop = false, color = 'all') {
    this.bmOnly = !!on;
    this.bmLoop = !!loop;
    this.bmColor = color || 'all';
    const btn = $('#btn-exit-bm');
    if (btn) {
      btn.hidden = !this.bmOnly;
      const cnt = Bookmarks.filtered(this.bmColor).length;
      btn.textContent = `🔖 Đang nghe riêng ${cnt} đoạn đánh dấu${this.bmLoop ? ' (lặp)' : ''} · Thoát ✕`;
    }
  },
  headingVoice() {
    const vs = CONFIG.voices || [];
    if (S.headVoice && vs.some((v) => v.id === S.headVoice)) return S.headVoice;
    const curV = vs.find((v) => v.id === S.voice);
    const isFemale = curV ? /nữ|hoaimy|ava|sonia/i.test(curV.name + ' ' + (curV.desc || '')) : true;
    const want = isFemale ? 'vn:Anh Khôi' : 'vn:Mỹ Duyên';
    if (vs.some((v) => v.id === want)) return want;
    return isFemale ? 'vi-VN-NamMinhNeural' : 'vi-VN-HoaiMyNeural';
  },
  voiceFor(i) {
    if (!S.dualVoice || isDevice() || !this.segs[i]) return S.voice;
    return this.paraKinds[this.segs[i].p] === 'h' ? this.headingVoice() : S.voice;
  },
  prewarm(i) {
    clearTimeout(this._warmTimer);
    if (isDevice() || !navigator.onLine || !this.segs.length) return;
    this._warmTimer = setTimeout(() => {
      if (this.playing || !this.segs.length || isDevice()) return;
      const a = clamp(i ?? this.cur, 0, this.segs.length - 1);
      this.fetchAudio(a).catch(() => {});
      const b = this.nextPlayable(a + 1);
      if (b >= 0) this.fetchAudio(b).catch(() => {});
    }, 350);
  },
  isFootnote(i) {
    const s = this.segs[i];
    return !!(s && this.paraKinds[s.p] === 'fn');
  },
  isPlayable(j) {
    if (j < 0 || j >= this.segs.length) return false;
    if (this.bmOnly) return Bookmarks.has(j, this.bmColor);
    return S.readFootnotes || !this.isFootnote(j);
  },
  nextPlayable(from) {
    for (let j = from; j < this.segs.length; j++) {
      if (this.isPlayable(j)) return j;
    }
    return -1;
  },
  prevPlayable(from) {
    for (let j = from; j >= 0; j--) {
      if (this.isPlayable(j)) return j;
    }
    return -1;
  },
  rememberUndo(from, to) {
    if (Math.abs(to - from) < 5 || !this.segs.length) return;
    this.prevPos = from;
    const bp = $('#btn-backpos'), lbl = $('#backpos-label');
    if (bp && lbl) {
      const k = CHARS_PER_SEC * S.speed;
      lbl.textContent = `Về chỗ cũ (${fmtClock((this.cum[from] || 0) / k)})`;
      bp.hidden = false;
      clearTimeout(this._backTimer);
      this._backTimer = setTimeout(() => { bp.hidden = true; }, 24000);
    }
  },
  clearCache() {
    for (const v of this.cache.values()) if (v.url) URL.revokeObjectURL(v.url);
    this.cache.clear();
    this.loadedIdx = -1;
    if (this.chunk) { URL.revokeObjectURL(this.chunk.url); this.chunk = null; }
  },
  key(i) { return `${this.voiceFor(i)}|${S.tone || 'normal'}|${i}`; },

  fetchAudio(i) {
    const k = this.key(i);
    const hit = this.cache.get(k);
    if (hit) return hit.promise;
    const entry = { words: [], parsed: null, ready: false, promise: null };
    const docId = Reader.meta?.id;
    const voice = this.voiceFor(i);
    const tone = S.tone || 'normal';
    entry.promise = (async () => {
      // 1) đã tải về máy hoặc nằm sẵn trong bộ đệm nóng -> phát tức thì ~0,05s, không cần mạng
      const off = docId ? (await Offline.get(docId, voice, i)) || (await HotCache.get(docId, voice, tone, i)) : null;
      if (off && off.blob) {
        entry.parsed = MP3.clean(await off.blob.arrayBuffer());
        entry.words = off.words || []; entry.ready = true;
        return entry;
      }
      let lastErr;
      for (let a = 0; a < 3; a++) {
        try {
          const msDown = Date.now() - (this.msDownAt || 0) < 5 * 60000;
          const fallback = !S.preferMS || msDown || a >= 1;
          const ttsUrl = Reader.shareSig
            ? `/api/share/${encodeURIComponent(docId)}/tts?s=${encodeURIComponent(Reader.shareSig)}`
            : '/api/tts';
          const res = await API.req(ttsUrl, { json: { text: Pronounce.apply(this.segs[i].t), voice, tone, fallback }, noAuthRedirect: !!Reader.shareSig });
          const engine = res.headers.get('X-Engine');
          const nonMs = engine === 'google' || (!voice.startsWith('vn:') && (engine === 'vieneu' || engine === 'vieneu-turbo'));
          if (nonMs) this.msDownAt = Date.now();
          else if (engine === 'edge' || engine === 'azure') this.msDownAt = 0;
          if (engine === 'google' && !this._fbNotified) {
            this._fbNotified = true;
            toast('Giọng Microsoft đang bận, tạm dùng giọng Google dự phòng cho vài câu', 4500);
          }
          const blob = await res.blob();
          const words = parseWords(res);
          entry.parsed = MP3.clean(await blob.arrayBuffer());
          entry.words = words;
          entry.ready = true;
          HotCache.put(docId, voice, tone, i, { blob, words });
          return entry;
        } catch (e) {
          lastErr = e;
          if (/đăng nhập/i.test(e.message)) break;
          if (a === 0) this.msDownAt = Date.now();
          else await sleep(800 * a);
        }
      }
      this.cache.delete(k);
      throw new Error(navigator.onLine ? (lastErr?.message || 'Không tải được giọng đọc') : 'Mất kết nối mạng');
    })();
    this.cache.set(k, entry);
    return entry.promise;
  },
  prefetch(i) {
    // dọn bộ nhớ đệm xa vị trí hiện tại
    for (const [k, v] of this.cache) {
      const idx = +k.split('|').pop();
      if ((idx < i - 3 || idx > i + 90 || k !== this.key(idx)) && v.ready) this.cache.delete(k);
    }
    if (!this.playing || !this.segs.length || isDevice()) return;
    const isVn = (S.voice || '').startsWith('vn:');
    const msDown = !isVn && (Date.now() - (this.msDownAt || 0) < 5 * 60000);
    const maxWorkers = (isVn || msDown) ? 4 : 2;
    // nếu người dùng vừa nhảy sang chương khác xa vị trí cũ -> mở thế hệ tải mới ngay lập tức
    if (this._pfBase === undefined || i < this._pfBase || i > this._pfBase + 14) {
      this._pfGen = (this._pfGen || 0) + 1;
      this._pfGenActive = 0;
    }
    this._pfBase = i;
    this._pfGen = this._pfGen || 1;
    this._pfGenActive = this._pfGenActive || 0;
    this._pfTotal = this._pfTotal || 0;
    const myGen = this._pfGen;
    const pickNext = () => {
      const ahead = this.bmOnly ? this.segs.length : ((isVn || msDown) ? 28 : 30);
      const base = this.cur;
      const lim = Math.min(this.segs.length - 1, base + ahead);
      let picked = 0;
      for (let j = base + 1; j <= lim; j++) {
        if (!this.isPlayable(j)) continue;
        if (++picked > 28) break;
        if (!this.cache.has(this.key(j))) return j;
      }
      return -1;
    };
    const pump = async () => {
      this._pfGenActive++;
      this._pfTotal++;
      let errStreak = 0;
      try {
        while (this.playing && this.segs.length && !isDevice() && myGen === this._pfGen) {
          const next = pickNext();
          if (next < 0) break;
          try {
            await this.fetchAudio(next);
            errStreak = 0;
          } catch (_) {
            if (++errStreak >= 3) break;
            await sleep(750 * errStreak);
          }
        }
      } finally {
        if (myGen === this._pfGen) this._pfGenActive = Math.max(0, this._pfGenActive - 1);
        this._pfTotal = Math.max(0, this._pfTotal - 1);
      }
    };
    while (this._pfGenActive < maxWorkers && this._pfTotal < maxWorkers + 3 && pickNext() >= 0) {
      pump();
    }
  },
  /** Ghép ĐỒNG BỘ câu i và các câu kế tiếp đã tải sẵn thành 1 đoạn âm thanh dài (tối đa ~5 phút).
   *  Không dùng await -> gọi trực tiếp trong sự kiện ended để iPhone khoá màn hình không bao giờ ngắt. */
  buildChunkSync(i) {
    const parts = [], meta = [], offsets = [], durs = [], words = [], segIds = [];
    let t = 0, j = i;
    while (j < this.segs.length && segIds.length < 45) {
      if (segIds.length > 0 && !this.isPlayable(j)) { j++; continue; }
      const e = this.cache.get(this.key(j));
      if (!e || !e.ready || !e.parsed) break;
      const p = e.parsed;
      segIds.push(j);
      offsets.push(t); durs.push(p.dur); words.push(e.words || []);
      parts.push(p.bytes); meta.push({ len: p.bytes.length, dur: p.dur, frames: p.frames }); t += p.dur;
      const nxt = this.nextPlayable(j + 1);
      const gap = nxt >= 0 ? (this.bmOnly ? 850 : this.gapAfter(j, nxt)) : 0;
      if (gap > 0) {
        const s = MP3.silence(gap, p.br);
        parts.push(s.bytes); meta.push({ len: s.bytes.length, dur: s.dur, frames: s.frames }); t += s.dur;
      }
      j++;
      if (t >= 300) break;
    }
    parts.unshift(MP3.xing(meta));
    const idxOf = new Map(segIds.map((s, idx) => [s, idx]));
    return { a: segIds[0] ?? i, b: segIds[segIds.length - 1] ?? i, segs: segIds, idxOf, url: URL.createObjectURL(new Blob(parts, { type: 'audio/mpeg' })), offsets, durs, words, total: t };
  },
  /** Phát ngay một đoạn đã ghép (đồng bộ 100%, không chờ Promise trước audio.play()). */
  playChunkSync(chunk, seekTo = null) {
    const my = this.token;
    const old = this.chunk;
    this.chunk = chunk;
    const i = chunk.a;
    this.cur = i;
    this.loadedIdx = i;
    this.words = chunk.words[0] || [];
    audio.src = chunk.url;
    if (old) setTimeout(() => URL.revokeObjectURL(old.url), 5000);
    audio.defaultPlaybackRate = S.speed;
    audio.playbackRate = S.speed;
    if (seekTo !== null) {
      const d0 = chunk.durs[0];
      const target = seekTo < 0 ? Math.max(0, d0 + seekTo) : Math.min(seekTo, Math.max(0, d0 - 0.3));
      const apply = () => { audio.currentTime = target; };
      if (audio.readyState >= 1) apply(); else audio.addEventListener('loadedmetadata', apply, { once: true });
    }
    const p = audio.play();
    if (p && p.catch) {
      p.catch((e) => {
        if (my !== this.token) return;
        if (e.name === 'NotAllowedError') { this.pause(); toast('Bấm nút ▶ để bắt đầu nghe'); return; }
        if (e.name !== 'AbortError') console.warn(e);
      });
    }
    UI.setLoading(false);
    UI.highlight(i);
    if (!document.hidden) UI.wordify(i);
    Reader.savePos();
    UI.mediaSession();
    this.prefetch(i);
  },
  /** Câu đang phát trong đoạn dài, theo thời gian hiện tại. */
  chunkIndexAt(t) {
    const o = this.chunk.offsets;
    let lo = 0, hi = o.length - 1, k = 0;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (o[m] <= t + 0.01) { k = m; lo = m + 1; } else hi = m - 1; }
    return k;
  },
  chunkActive() { return !isDevice() && this.chunk && audio.src === this.chunk.url; },
  /** Thời gian (giây) đã phát trong câu hiện tại và độ dài câu. */
  segTime() {
    if (!this.chunkActive()) return null;
    const k = this.chunk.idxOf.get(this.cur);
    if (k === undefined) return null;
    return { t: audio.currentTime - this.chunk.offsets[k], dur: this.chunk.durs[k] };
  },
  /** Gọi khi thời gian phát thay đổi: cập nhật câu đang đọc, xử lý chế độ dừng / lặp / hẹn giờ. */
  onTime(skipDone) {
    if (this.playing) API.keepWarm(); // luồng phần cứng âm thanh luôn chạy kể cả khi khóa màn hình iPhone -> giữ máy chủ không bao giờ ngủ khi đang nghe
    if (!this.chunkActive()) return;
    if (this.playing && (this._pfGenActive || 0) === 0 && Date.now() - (this._lastPfKick || 0) > 4000) {
      this._lastPfKick = Date.now();
      this.prefetch(this.cur);
    }
    const c = this.chunk, idx = this.chunkIndexAt(audio.currentTime), seg = c.segs[idx];
    if (seg === undefined || seg === this.cur) return;
    const prev = this.cur, prevIdx = c.idxOf.get(prev);
    if (!skipDone && this.playing && prevIdx !== undefined && idx === prevIdx + 1 && this.onSegmentDone(prev)) return;
    this.cur = seg; this.loadedIdx = seg; this.words = c.words[idx];
    UI.highlight(seg); if (!document.hidden) UI.wordify(seg); Reader.savePos();
    if (this.playing) this.prefetch(seg);
  },
  /** Câu p vừa đọc xong. Trả về true nếu đã dừng / chuyển hướng phát. */
  onSegmentDone(p) {
    if (this.checkSleep(true)) { this.parkAt(this.cur); return true; }
    const mode = S.mode || 'cont';
    if (mode === 'cont') return false;
    const kind = mode.replace(/^r/, '');
    const [a, b] = this.rangeOf(kind, p);
    if (p < b) return false;
    if (mode.startsWith('r')) { this.playAt(a); return true; }
    const label = { para: 'đoạn', sect: 'mục', chap: 'phần' }[kind];
    const nxt = Math.min(b + 1, this.segs.length - 1);
    this.cur = nxt; UI.highlight(nxt);
    this.pause();
    this.parkAt(nxt);
    toast(`Đã nghe hết ${label}. Bấm ▶ để nghe tiếp`);
    return true;
  },
  /** Đặt con trỏ âm thanh về đầu câu i (nếu nằm trong đoạn đang nạp) để lần bấm ▶ sau phát đúng chỗ. */
  parkAt(i) {
    const k = this.chunkActive() ? this.chunk.idxOf.get(i) : undefined;
    if (k !== undefined) {
      audio.currentTime = this.chunk.offsets[k] + 0.001;
      this.loadedIdx = i;
    } else this.loadedIdx = -1;
  },
  unlock() {
    if (this.unlocked) return;
    this.unlocked = true;
    try { audio.src = SILENT_URL; const p = audio.play(); p && p.catch(() => {}); } catch (_) { /* */ }
  },

  async playAt(i, seekTo = null) {
    if (!this.segs.length) return;
    i = clamp(i, 0, this.segs.length - 1);
    this.cur = i;
    const my = ++this.token;
    UI.highlight(i);
    Reader.savePos();
    if (!this.playing) return;
    if (isDevice()) return this.playDevice(i, my);
    if (Device.ok && speechSynthesis.speaking) speechSynthesis.cancel();
    // câu nằm trong đoạn âm thanh đang nạp -> chỉ cần tua tới
    const ck = this.chunkActive() ? this.chunk.idxOf.get(i) : undefined;
    if (ck !== undefined) {
      let t = this.chunk.offsets[ck];
      if (seekTo !== null) t += seekTo < 0 ? Math.max(0, this.chunk.durs[ck] + seekTo) : Math.min(seekTo, Math.max(0, this.chunk.durs[ck] - 0.2));
      audio.currentTime = t + 0.001;
      this.loadedIdx = i; this.words = this.chunk.words[ck];
      UI.wordify(i);
      audio.playbackRate = S.speed;
      if (audio.paused) { try { await audio.play(); } catch (e) { if (e.name === 'NotAllowedError') { this.pause(); toast('Bấm nút ▶ để bắt đầu nghe'); } } }
      UI.setLoading(false);
      this.prefetch(i);
      return;
    }
    UI.setLoading(true);
    try {
      const p0 = this.fetchAudio(i);
      this.prefetch(i); // phát lệnh tạo song song các câu i+1..i+4 ngay từ giây thứ 0
      await p0;
      // Gom sẵn tối thiểu 2 câu (hoặc ~14 giây nghe thực tế theo tốc độ hiện tại) để đoạn mở đầu đủ dài, không bao giờ khựng sau câu 1
      let dur = 0, j = i, cnt = 0;
      const minDur = 14 * Math.max(1, S.speed || 1);
      while (j >= 0 && j < this.segs.length && cnt < 5) {
        if (cnt > 0 && !this.isPlayable(j)) { j++; continue; }
        const e = this.cache.get(this.key(j));
        if (e && e.ready) { dur += e.parsed.dur; cnt++; j++; }
        else if (seekTo === null && ((cnt < 2 && dur < 22) || dur < minDur)) {
          try { const ne = await this.fetchAudio(j); dur += ne.parsed.dur; cnt++; j++; } catch (_) { break; }
        } else break;
      }
    } catch (e) {
      if (my !== this.token) return;
      UI.setLoading(false);
      toast(e.message);
      this.pause();
      return;
    }
    if (my !== this.token || !this.playing) return;
    this.playChunkSync(this.buildChunkSync(i), seekTo);
  },

  /* ---- giọng trên thiết bị ---- */
  spoken: new Map(),
  async spokenText(i) {
    if (this.spoken.has(i)) return this.spoken.get(i);
    const idx = [];
    for (let j = i; j < Math.min(this.segs.length, i + 12); j++) if (!this.spoken.has(j)) idx.push(j);
    try {
      const r = await API.json('/api/speechtext', { json: { texts: idx.map((j) => Pronounce.apply(this.segs[j].t)), voice: Device.get(S.voice)?.lang || 'vi-VN' } });
      idx.forEach((j, k) => this.spoken.set(j, r.texts[k] || Pronounce.apply(this.segs[j].t)));
    } catch (_) { /* không có mạng: đọc nguyên văn */ }
    return this.spoken.get(i) || Pronounce.apply(this.segs[i].t);
  },
  async playDevice(i, my) {
    const v = Device.get(S.voice);
    if (!v) {
      toast('Giọng trên thiết bị không còn, chuyển sang giọng máy chủ');
      S.voice = CONFIG.default_voice; saveSettings(); UI.voiceLabel();
      return this.playAt(i);
    }
    UI.setLoading(true);
    audio.pause();
    const text = await this.spokenText(i);
    if (my !== this.token || !this.playing) return;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.voice = v; u.lang = v.lang; u.rate = clamp(S.speed, 0.5, 2.5);
    this.devFrac = 0; this.devLen = text.length || 1;
    u.onstart = () => { if (my !== this.token) return; UI.setLoading(false); UI.wordify(i); UI.mediaSession(); };
    u.onboundary = (e) => { if (my !== this.token) return; this.devFrac = (e.charIndex || 0) / this.devLen; };
    u.onend = () => { if (my !== this.token) return; clearInterval(this._keep); this.loadedIdx = -1; this.onEnded(); };
    u.onerror = (e) => {
      if (my !== this.token || ['interrupted', 'canceled'].includes(e.error)) return;
      clearInterval(this._keep); UI.setLoading(false);
      toast('Giọng trên thiết bị bị lỗi (' + e.error + '), thử lại hoặc chọn giọng khác');
      this.pause();
    };
    this.utter = u; // giữ tham chiếu (tránh trình duyệt tự huỷ giữa chừng)
    this.loadedIdx = i; this.words = [];
    speechSynthesis.speak(u);
    // Chrome tự ngắt giọng Google sau ~15 giây -> "đánh thức" định kỳ
    clearInterval(this._keep);
    if (/google/i.test(v.name) && !v.localService) {
      this._keep = setInterval(() => { if (speechSynthesis.speaking && !speechSynthesis.paused) { speechSynthesis.pause(); speechSynthesis.resume(); } }, 10000);
    }
    this.spokenText(Math.min(this.segs.length - 1, i + 6)); // chuẩn hoá trước các câu sắp đọc
  },
  /** Nghỉ tự nhiên giữa các câu (ms): sau tiêu đề lâu hơn, cuối đoạn vừa, giữa đoạn ngắn. */
  gapAfter(i, nxtIdx = i + 1) {
    if (!S.naturalPause) return 0;
    const s = this.segs[i], n = this.segs[nxtIdx];
    if (!s || !n) return 0;
    const base = isDevice() ? 1 : 0.7; // file âm thanh máy chủ đã có sẵn khoảng lặng ở cuối
    if (this.paraKinds[s.p] === 'h') return 750 * base;
    if (this.paraKinds[n.p] === 'h') return 900 * base;
    if (n.p !== s.p) return 420 * base;
    return isDevice() ? 120 : 0;
  },
  /** Chuyển sang câu kế tiếp, có nghỉ tự nhiên (khi màn hình đang bật; tắt màn hình thì đọc liền để không bị ngắt). */
  advance(to, gap) {
    if (gap > 0 && document.visibilityState === 'visible') {
      const my = this.token;
      setTimeout(() => { if (my === this.token && this.playing) this.playAt(to); }, gap);
    } else this.playAt(to);
  },

  play() {
    if (!this.segs.length) return;
    this.unlock();
    if (this.cur >= this.segs.length - 1 && Reader.meta?.finished && this.loadedIdx === -1) this.cur = 0;
    this.playing = true;
    UI.setPlaying(true);
    Ambient.sync();
    if (!isDevice() && this.loadedIdx === this.cur && audio.src && audio.currentTime > 0 && !audio.ended) {
      audio.playbackRate = S.speed;
      audio.play().catch(() => this.playAt(this.cur));
    } else {
      this.playAt(this.cur);
    }
    if ('mediaSession' in navigator) navigator.mediaSession.playbackState = 'playing';
  },
  pause() {
    this.playing = false;
    ++this.token;
    audio.pause();
    Ambient.sync();
    Stats.flush();
    if (Device.ok && (speechSynthesis.speaking || speechSynthesis.pending)) speechSynthesis.cancel();
    clearInterval(this._keep);
    if (isDevice()) this.loadedIdx = -1;
    UI.setPlaying(false); UI.setLoading(false);
    if ('mediaSession' in navigator) navigator.mediaSession.playbackState = 'paused';
    Reader.savePos(true);
  },
  pauseSilently() { if (this.playing) this.pause(); },
  toggle() { this.playing ? this.pause() : this.play(); },
  jump(i, keepUndo = false) {
    i = clamp(i, 0, this.segs.length - 1);
    if (!keepUndo) this.rememberUndo(this.cur, i);
    this.follow = true;
    if (this.playing) this.playAt(i);
    else { this.cur = i; this.loadedIdx = -1; UI.highlight(i, true); Reader.savePos(); this.prewarm(i); }
  },
  next() {
    const nxt = this.nextPlayable(this.cur + 1);
    if (nxt >= 0) this.jump(nxt, true);
  },
  /** Tua theo thời gian (giây), tự chuyển sang câu trước/sau khi vượt ranh giới câu. */
  seek(delta) {
    if (!this.segs.length) return;
    const last = this.segs.length - 1;
    this.follow = true;
    if (!this.chunkActive() || this.loadedIdx !== this.cur) { this.jump(this.cur + (delta > 0 ? 1 : -1)); return; }
    const c = this.chunk, t = audio.currentTime + delta;
    if (t < 0) {
      if (c.a === 0) { audio.currentTime = 0; this.onTime(true); return; }
      if (this.playing) this.playAt(c.a - 1, t); else this.jump(c.a - 1);
    } else if (t >= c.total - 0.05) {
      if (c.b >= last) return;
      if (this.playing) this.playAt(c.b + 1, t - c.total); else this.jump(c.b + 1);
    } else {
      audio.currentTime = t;
      this.onTime(true);
      UI.progress();
    }
  },
  /** Khoảng [đầu, cuối] của đoạn / mục / phần lớn chứa câu i. */
  rangeOf(kind, i) {
    const last = this.segs.length - 1;
    if (kind === 'para') {
      const p = this.segs[i].p; let a = i, b = i;
      while (a > 0 && this.segs[a - 1].p === p) a--;
      while (b < last && this.segs[b + 1].p === p) b++;
      return [a, b];
    }
    const ch = this.chapters;
    const c = this.chapterAt(i);
    if (!ch.length || c < 0) return [0, ch.length ? ch[0].seg - 1 : last];
    if (kind === 'sect') return [ch[c].seg, c + 1 < ch.length ? ch[c + 1].seg - 1 : last];
    // 'chap': phần lớn (Câu / Chương) = tiêu đề cấp cao nhất
    const top = Math.min(...ch.map((x) => x.l));
    let s = c; while (s > 0 && ch[s].l > top) s--;
    let e = last;
    for (let k = c + 1; k < ch.length; k++) if (ch[k].l <= top) { e = ch[k].seg - 1; break; }
    return [ch[s].seg, e];
  },
  prev() {
    if (!isDevice() && this.playing && this.loadedIdx === this.cur && this.chunkActive()) {
      const st = this.segTime(), k = this.chunk.idxOf.get(this.cur);
      if (st && st.t > 2.5 && k !== undefined) { audio.currentTime = this.chunk.offsets[k] + 0.001; return; }
    }
    const prv = this.prevPlayable(this.cur - 1);
    if (prv >= 0) this.jump(prv, true);
  },
  onEnded() {
    if (!this.playing) return;
    // giọng máy chủ: hết cả đoạn âm thanh dài -> xử lý câu cuối rồi nạp ĐỒNG BỘ đoạn kế tiếp (không bị iOS chặn)
    if (!isDevice() && this.chunk) {
      const lastSeg = this.chunk.b;
      this.cur = lastSeg;
      if (this.onSegmentDone(lastSeg)) return;
      const next = this.nextPlayable(lastSeg + 1);
      if (next >= 0 && next < this.segs.length) {
        if (this.cache.get(this.key(next))?.ready) {
          ++this.token;
          this.playChunkSync(this.buildChunkSync(next));
        } else {
          this.playAt(next);
        }
        return;
      }
      if (this.bmOnly) {
        const firstBm = Bookmarks.list()[0]?.seg;
        if (this.bmLoop && firstBm !== undefined) { this.playAt(firstBm); return; }
        this.pause();
        toast('Đã nghe hết danh sách các đoạn đánh dấu 🔖');
        return;
      }
      this.pause();
      Reader.markFinished();
      toast('Đã đọc hết tài liệu 🎉');
      return;
    }
    if (this.checkSleep(true)) return;
    const mode = S.mode || 'cont';
    if (mode !== 'cont') {
      const kind = mode.replace(/^r/, '');
      const [a, b] = this.rangeOf(kind, this.cur);
      if (this.cur >= b) {
        if (mode.startsWith('r')) { this.advance(a, S.naturalPause ? 1000 : 0); return; }
        const label = { para: 'đoạn', sect: 'mục', chap: 'phần' }[kind];
        const nxtAfter = this.nextPlayable(b + 1);
        if (nxtAfter >= 0) { this.cur = nxtAfter; this.loadedIdx = -1; UI.highlight(this.cur); }
        this.pause();
        toast(`Đã nghe hết ${label}. Bấm ▶ để nghe tiếp`);
        return;
      }
    }
    const nxtDev = this.nextPlayable(this.cur + 1);
    if (nxtDev >= 0) this.advance(nxtDev, this.gapAfter(this.cur, nxtDev));
    else {
      this.pause();
      Reader.markFinished();
      toast('Đã đọc hết tài liệu 🎉');
    }
  },
  chapterAt(i) {
    let lo = 0, hi = this.chapters.length - 1, ans = -1;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (this.chapters[m].seg <= i) { ans = m; lo = m + 1; } else hi = m - 1; }
    return ans;
  },
  setSleep(mode, minutes) {
    this.sleep = { mode, until: mode === 'min' ? Date.now() + minutes * 60000 : 0, endSeg: -1 };
    if (mode === 'chapter') {
      const c = this.chapterAt(this.cur);
      // kết thúc chương: đoạn ngay trước tiêu đề cùng cấp hoặc cao hơn tiếp theo
      let end = this.segs.length - 1;
      const lvl = c >= 0 ? this.chapters[c].l : 99;
      for (let k = c + 1; k < this.chapters.length; k++) {
        if (this.chapters[k].l <= lvl || c < 0) { end = this.chapters[k].seg - 1; break; }
      }
      this.sleep.endSeg = end;
    }
    UI.sleepLabel();
  },
  checkSleep(atEnd) {
    const s = this.sleep;
    let hit = false;
    if (s.mode === 'min' && Date.now() >= s.until) hit = true;
    if (s.mode === 'chapter' && atEnd && this.cur >= s.endSeg) hit = true;
    if (hit) {
      this.sleep = { mode: 'off', until: 0, endSeg: -1 };
      if (atEnd && this.cur < this.segs.length - 1) { this.cur += 1; this.loadedIdx = -1; UI.highlight(this.cur); }
      this.pause();
      UI.sleepLabel();
      toast('Hẹn giờ: đã tạm dừng. Chúc ngủ ngon 🌙', 5000);
    }
    return hit;
  },
};

audio.addEventListener('ended', () => { if (audio.src !== SILENT_URL) P.onEnded(); });
audio.addEventListener('error', () => {
  if (!P.playing || audio.src === SILENT_URL || !audio.src) return;
  // tệp âm thanh hỏng -> xoá khỏi bộ đệm, thử lại
  const k = P.key(P.cur); const v = P.cache.get(k);
  if (v) { if (v.url) URL.revokeObjectURL(v.url); P.cache.delete(k); }
  P.loadedIdx = -1;
  if (P.chunk) { URL.revokeObjectURL(P.chunk.url); P.chunk = null; }
  setTimeout(() => P.playing && P.playAt(P.cur), 600);
});
// Khi hệ thống (cuộc gọi, tai nghe rút ra) tạm dừng âm thanh
audio.addEventListener('pause', () => {
  if (P.playing && !audio.ended && audio.src !== SILENT_URL && audio.currentTime > 0 && P.loadedIdx === P.cur
      && audio.currentTime < (P.chunkActive() ? P.chunk.total : (audio.duration || Infinity)) - 0.3) {
    P.playing = false; ++P.token; UI.setPlaying(false); Ambient.sync(); Stats.flush(); Reader.savePos(true);
    if ('mediaSession' in navigator) navigator.mediaSession.playbackState = 'paused';
  }
});
audio.addEventListener('play', () => {
  if (!P.playing && audio.src !== SILENT_URL && P.loadedIdx === P.cur) { P.playing = true; UI.setPlaying(true); Ambient.sync(); }
});

setInterval(() => {
  if (P.sleep.mode === 'min') { if (P.playing) P.checkSleep(false); UI.sleepLabel(); }
  Stats.tick();
}, 1000);

if ('mediaSession' in navigator) {
  const ms = navigator.mediaSession;
  const h = (a, f) => { try { ms.setActionHandler(a, f); } catch (_) { /* */ } };
  h('play', () => P.play());
  h('pause', () => P.pause());
  h('stop', () => P.pause());
  h('previoustrack', () => P.prev());
  h('nexttrack', () => P.next());
  h('seekbackward', () => P.seek(-10));
  h('seekforward', () => P.seek(10));
  // kéo thanh thời gian trên màn hình khoá
  h('seekto', (d) => {
    if (!P.segs.length || d.seekTime == null) return;
    const target = d.seekTime * CHARS_PER_SEC;
    let lo = 0, hi = P.cum.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (P.cum[m] <= target) lo = m; else hi = m - 1; }
    P.jump(lo);
  });
}

// cập nhật đồng hồ thời gian khi đang phát (tối đa ~3 lần/giây)
let _lastTU = 0;
audio.addEventListener('timeupdate', () => {
  if (audio.src === SILENT_URL) return;
  P.onTime(); // theo dõi câu đang đọc trong đoạn âm thanh dài (kể cả khi tắt màn hình)
  const now = Date.now();
  if (now - _lastTU < 300 || document.hidden) return;
  _lastTU = now;
  UI.progress();
});

/* ============================================================= READER UI */
const UI = {
  activeEl: null,
  wordEls: null, wordPos: null, wordOn: null, _raf: 0,
  setPlaying(on) {
    $('#btn-play').classList.toggle('playing', on); $('#btn-play').setAttribute('aria-label', on ? 'Tạm dừng' : 'Phát');
    $('#mini-play').classList.toggle('playing', on);
    if (on) this.startKaraoke();
  },
  setLoading(on) { $('#btn-play').classList.toggle('loading', on); $('#mini-play').classList.toggle('loading', on); },
  highlight(i, forceScroll) {
    this.unwordify();
    if (this.activeEl) this.activeEl.classList.remove('active');
    const el = document.querySelector(`.seg[data-i="${i}"]`);
    this.activeEl = el;
    if (el) {
      el.classList.add('active');
      if ((P.follow || forceScroll) && !document.hidden && !$('#view-reader').hidden) this.scrollTo(el);
    }
    const np = $('#np-text'); if (np && P.segs[i]) np.textContent = P.segs[i].t;
    DriveMode.sync();
    Bookmarks.refreshBtn();
    this.progress();
  },
  /* ---- tô sáng từng chữ ---- */
  wordify(i) {
    if (!S.karaoke || i !== P.cur || !this.activeEl) return;
    const el = this.activeEl, text = P.segs[i].t;
    let html = '', last = 0; const pos = [];
    for (const m of text.matchAll(/\S+/g)) {
      html += esc(text.slice(last, m.index)) + `<span class="w">${esc(m[0])}</span>`;
      pos.push(m.index); last = m.index + m[0].length;
    }
    html += esc(text.slice(last));
    el.innerHTML = html;
    this.wordEls = el.querySelectorAll('.w'); this.wordPos = pos; this.wordOn = null; this.wordSeg = i;
    this.startKaraoke();
  },
  unwordify() {
    if (this.wordEls && this.activeEl && this.wordSeg != null && P.segs[this.wordSeg]) this.activeEl.textContent = P.segs[this.wordSeg].t;
    this.wordEls = null; this.wordPos = null; this.wordOn = null; this.wordSeg = null;
  },
  startKaraoke() {
    if (this._raf) return;
    const tick = () => {
      this._raf = 0;
      if (!P.playing || !this.wordEls || document.hidden) return;
      this.karaokeStep();
      this._raf = requestAnimationFrame(tick);
    };
    this._raf = requestAnimationFrame(tick);
  },
  karaokeStep() {
    if (isDevice()) {
      if (this.wordSeg !== P.cur || !P.segs[P.cur]) return;
      this.markWord((P.devFrac || 0) * P.segs[P.cur].t.length);
      return;
    }
    const st = P.segTime();
    if (!st || P.loadedIdx !== P.cur || this.wordSeg !== P.cur || !(st.dur > 0)) return;
    const t = st.t * 1000, W = P.words;
    let frac;
    if (W && W.length) {
      let lo = 0, hi = W.length - 1, k = -1;
      while (lo <= hi) { const m = (lo + hi) >> 1; if (W[m][0] <= t) { k = m; lo = m + 1; } else hi = m - 1; }
      if (k < 0) frac = 0;
      else { const w = W[k]; frac = t <= w[1] ? w[2] + (w[3] - w[2]) * (t - w[0]) / Math.max(1, w[1] - w[0]) : w[3]; }
    } else frac = clamp(st.t / st.dur, 0, 1);
    this.markWord(frac * P.segs[P.cur].t.length);
  },
  markWord(p) {
    const pos = this.wordPos;
    if (!pos || !pos.length) return;
    let lo = 0, hi = pos.length - 1, j = 0;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (pos[m] <= p) { j = m; lo = m + 1; } else hi = m - 1; }
    const el = this.wordEls[j];
    if (el !== this.wordOn) { if (this.wordOn) this.wordOn.classList.remove('on'); el && el.classList.add('on'); this.wordOn = el; }
  },
  scrollTo(el) {
    this._prog = Date.now();
    el.scrollIntoView({ block: 'center', behavior: Math.abs(el.getBoundingClientRect().top) > 3000 ? 'auto' : 'smooth' });
    $('#btn-locate').hidden = true;
  },
  progress() {
    const n = P.segs.length;
    if (!n) return;
    const seek = $('#seek');
    seek.max = String(n - 1);
    if (!this._dragging) seek.value = String(P.cur);
    const pct = n > 1 ? (P.cur / (n - 1)) * 100 : 0;
    seek.style.setProperty('--p', pct + '%');
    // thời gian ước tính theo số ký tự, cộng phần đã phát của câu hiện tại
    let frac = 0;
    if (isDevice()) frac = P.loadedIdx === P.cur ? clamp(P.devFrac || 0, 0, 1) : 0;
    else if (P.loadedIdx === P.cur) {
      const st = P.segTime();
      if (st && st.dur > 0) frac = clamp(st.t / st.dur, 0, 1);
    }
    const doneChars = (P.cum[P.cur] || 0) + frac * (P.segs[P.cur]?.t.length || 0);
    const k = CHARS_PER_SEC * S.speed;
    $('#pos-label').textContent = `${fmtClock(doneChars / k)} / ${fmtClock(P.total / k)}`;
    $('#remain-label').textContent = `-${fmtClock((P.total - doneChars) / k)}`;
    const c = P.chapterAt(P.cur);
    const ct = c >= 0 ? P.chapters[c].title : '';
    if ($('#rd-chapter').textContent !== ct) {
      $('#rd-chapter').textContent = ct; $('#np-chapter').textContent = ct; this.mediaSession();
    }
    MiniPlayer.progress(pct, ct);
    // thanh thời gian trên màn hình khoá (tính theo tốc độ 1×, hệ thống tự nhân tốc độ)
    if ('mediaSession' in navigator && navigator.mediaSession.setPositionState && Reader.meta) {
      const dur = P.total / CHARS_PER_SEC;
      try { navigator.mediaSession.setPositionState({ duration: dur, playbackRate: S.speed, position: clamp(doneChars / CHARS_PER_SEC, 0, dur) }); } catch (_) { /* */ }
    }
  },
  mediaSession() {
    if (!('mediaSession' in navigator) || !Reader.meta) return;
    const c = P.chapterAt(P.cur);
    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: c >= 0 ? P.chapters[c].title : Reader.meta.title,
        artist: Reader.meta.title,
        album: 'Nghe Tài Liệu',
        artwork: [
          { src: Cover.get(Reader.meta), sizes: '512x512', type: 'image/jpeg' },
          { src: 'icons/icon-512.png', sizes: '512x512', type: 'image/png' },
        ],
      });
    } catch (_) { /* */ }
  },
  speedLabel() { $('#btn-speed').textContent = `${S.speed}×`; },
  voiceLabel() {
    const v = allVoices().find((x) => x.id === S.voice);
    const main = v ? v.name.split(' (')[0] : 'Giọng đọc';
    $('#voice-label').textContent = (S.dualVoice && !isDevice()) ? `${main} · 2 giọng` : main;
  },
  modeLabel() {
    const m = MODES.find((x) => x.k === (S.mode || 'cont')) || MODES[0];
    $('#mode-label').textContent = m.short;
    $('#btn-mode').classList.toggle('on', m.k !== 'cont');
  },
  sleepLabel() {
    const s = P.sleep, b = $('#btn-sleep'), l = $('#sleep-label');
    b.classList.toggle('on', s.mode !== 'off');
    if (s.mode === 'min') { const r = Math.max(0, s.until - Date.now()); l.textContent = ` ${Math.ceil(r / 60000)}′`; }
    else if (s.mode === 'chapter') l.textContent = ' chương';
    else l.textContent = '';
  },
};

const MiniPlayer = {
  update() {
    const m = Reader.meta, el = $('#mini');
    el.hidden = !m || !P.segs.length;
    $('#view-library').classList.toggle('has-mini', !el.hidden);
    if (!m) return;
    $('#mini-cover').src = Cover.get(m);
    $('#mini-title').textContent = m.title;
    const c = P.chapterAt(P.cur);
    $('#mini-sub').textContent = c >= 0 ? P.chapters[c].title : '';
    $('#mini-play').classList.toggle('playing', P.playing);
  },
  progress(pct, chapter) {
    const el = $('#mini'); if (el.hidden) return;
    $('#mini-prog').style.width = pct + '%';
    if ($('#mini-sub').textContent !== chapter) $('#mini-sub').textContent = chapter;
  },
};
$('#mini').addEventListener('click', (e) => {
  if (e.target.closest('#mini-play')) { e.stopPropagation(); P.toggle(); return; }
  Reader.show();
});

const Reader = {
  meta: null, saveTimer: null,
  async fetchContent(id) {
    try {
      const r = await API.json(`/api/library/${encodeURIComponent(id)}`);
      const content = { id, paragraphs: r.content.paragraphs, chapters: r.content.chapters || [] };
      await DB.put('contents', content);
      return content;
    } catch (e) { toast(navigator.onLine ? e.message : 'Cần có mạng để mở tài liệu này lần đầu'); return null; }
  },
  async open(id, sharedPayload = null) {
    let meta, content;
    if (sharedPayload) {
      this.shareSig = sharedPayload.sig;
      meta = Object.assign({ pos: 0, bookmarks: [] }, sharedPayload.meta);
      content = { id: meta.id, paragraphs: sharedPayload.content.paragraphs, chapters: sharedPayload.content.chapters || [] };
    } else {
      this.shareSig = null;
      [meta, content] = await Promise.all([DB.get('docs', id), DB.get('contents', id)]);
      if (meta && !content) { toast('Đang tải nội dung từ máy chủ...', 1500); content = await this.fetchContent(id); }
    }
    if (!meta || !content) { if (!meta) toast('Không tìm thấy tài liệu'); return Library.show(); }
    P.reset();
    this.meta = meta;
    if (!this.shareSig) {
      meta.opened = Date.now();
      meta.updated = Date.now();
      DB.put('docs', meta);
      Sync.push(meta);
    }

    // dựng danh sách đoạn đọc
    const segs = [], cum = [], paraStart = [];
    let acc = 0;
    content.paragraphs.forEach((p, pi) => {
      paraStart[pi] = segs.length;
      p.s.forEach((t) => { cum.push(acc); acc += t.length + 1; segs.push({ t, p: pi }); });
    });
    P.segs = segs; P.cum = cum; P.total = acc;
    P.paraKinds = content.paragraphs.map((p) => p.k);

    // Tự động bổ sung mục lục (Điều, Mục, I. QUAN ĐIỂM...) & chú thích cuối trang cho cả tài liệu đã tải lên từ trước
    const rawChapters = (content.chapters || []).map((c) => ({ title: c.title, seg: paraStart[c.p] ?? 0, l: c.l || 1 }));
    const knownSegs = new Set(rawChapters.map((c) => c.seg));
    const h1Re = /^(?:(?:câu|chương|phần|bài|chuyên đề|chủ đề|quyển|tập)\s+(?:[0-9]{1,3}|[ivxlc]{1,6}|thứ\s+\S+)\b|[IVX]{1,5}\s*[.:\-–—)]\s+[A-ZÀÁẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬĐÈÉẺẼẸÊẾỀỂỄỆÌÍỈĨỊÒÓỎÕỌÔỐỒỔỖỘƠỚỜỞỠỢÙÚỦŨỤƯỨỪỬỮỰỲÝỶỸỴ][A-ZÀÁẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬĐÈÉẺẼẸÊẾỀỂỄỆÌÍỈĨỊÒÓỎÕỌÔỐỒỔỖỘƠỚỜỞỠỢÙÚỦŨỤƯỨỪỬỮỰỲÝỶỸỴ0-9\s,;/\-–—()]{2,}$)/i;
    const h2Re = /^(?:mục|tiểu mục)\s+(?:[0-9]{1,3}|[ivxlc]{1,6})\b/i;
    const dieuRe = /^điều\s+[0-9]{1,4}[a-z]?\s*[.:\-–—]\s*\S/i;
    const fnRe = /^(?:[¹²³⁴⁵⁶⁷⁸⁹⁰]{1,3}\s*\S|\(\d{1,2}\)\s*(?:Xem|Sđd|Tlđd|Dẫn theo|Nguồn)\b|\d{1,2}\.\s*(?:Xem|Sđd|Tlđd|Văn kiện Đại hội|Hồ Chí Minh:\s*Toàn tập)\b)/i;
    let hasMajor = rawChapters.some((c) => c.l === 1);
    content.paragraphs.forEach((p, pi) => {
      if (p.k !== 'p') return;
      const full = p.s.join(' ').trim();
      if (full.length < 380 && fnRe.test(full)) { P.paraKinds[pi] = 'fn'; return; }
      if (full.length > 220 || p.s.length > 2) return;
      const s0 = paraStart[pi] ?? 0;
      if (knownSegs.has(s0)) return;
      const isRomanCaps = /^[IVX]{1,5}\s*[.:\-–—)]\s+[A-ZÀÁẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬĐÈÉẺẼẸÊẾỀỂỄỆÌÍỈĨỊÒÓỎÕỌÔỐỒỔỖỘƠỚỜỞỠỢÙÚỦŨỤƯỨỪỬỮỰỲÝỶỸỴ0-9\s,;/\-–—()]{3,}$/.test(full);
      const isMajor = /^(?:câu|chương|phần|bài|chuyên đề|chủ đề|quyển|tập)\s+(?:[0-9]{1,3}|[ivxlc]{1,6}|thứ\s+\S+)\b/i.test(full) || isRomanCaps;
      if (isMajor && h1Re.test(full)) {
        hasMajor = true; P.paraKinds[pi] = 'h'; knownSegs.add(s0);
        rawChapters.push({ title: full.slice(0, 120), seg: s0, l: 1 });
      } else if (h2Re.test(full)) {
        P.paraKinds[pi] = 'h'; knownSegs.add(s0);
        rawChapters.push({ title: full.slice(0, 120), seg: s0, l: hasMajor ? 2 : 1 });
      } else if (dieuRe.test(full)) {
        P.paraKinds[pi] = 'h'; knownSegs.add(s0);
        rawChapters.push({ title: full.slice(0, 120), seg: s0, l: hasMajor ? 2 : 1 });
      }
    });
    rawChapters.sort((a, b) => a.seg - b.seg);
    P.chapters = rawChapters.filter((c, i, arr) => i === 0 || c.seg !== arr[i - 1].seg);

    // dựng HTML
    let gi = 0;
    const html = content.paragraphs.map((p, pi) => {
      const spans = p.s.map((t) => `<span class="seg" data-i="${gi++}">${esc(t)}</span>`).join(' ');
      const pk = P.paraKinds[pi] || p.k;
      if (pk === 'h') return `<h2 class="hd l${Math.min(6, p.l || 2)}">${spans}</h2>`;
      if (pk === 'fn') return `<p class="fn" title="Chú thích cuối trang">${spans}</p>`;
      return `<p>${spans}</p>`;
    }).join('');
    $('#rd-content').innerHTML = html;
    $('#rd-scroll').scrollTop = 0;
    $('#rd-title').textContent = meta.title;
    $('#rd-toc').hidden = P.chapters.length === 0 && !inferSeries(meta).series;
    $('#np-cover').src = Cover.get(meta);
    $('#np-title').textContent = meta.title;
    document.title = meta.title + ' — Nghe Tài Liệu';

    toggleNowPlaying(false);
    show('reader');
    if (!this.shareSig && location.hash !== '#doc=' + id) history.pushState({ doc: id }, '', '#doc=' + id);
    UI.speedLabel(); UI.voiceLabel(); UI.sleepLabel(); UI.modeLabel(); UI.setPlaying(false);
    Bookmarks.applyMarks();
    P.cur = clamp(meta.pos || 0, 0, segs.length - 1);
    P.follow = true;
    requestAnimationFrame(() => UI.highlight(P.cur, true));
    UI.mediaSession();
    P.prewarm(P.cur); // nạp sẵn 2 câu ở vị trí đang đọc để người dùng bấm ▶ phát ngay ~0,1s
  },
  /** Mở lại màn hình đọc của tài liệu đang phát (từ trình phát thu nhỏ). */
  show() {
    if (!this.meta) return;
    show('reader');
    if (location.hash !== '#doc=' + this.meta.id) history.pushState({ doc: this.meta.id }, '', '#doc=' + this.meta.id);
    document.title = this.meta.title + ' — Nghe Tài Liệu';
    P.follow = true;
    requestAnimationFrame(() => { if (UI.activeEl) UI.scrollTo(UI.activeEl); });
  },
  savePos(now) {
    if (!this.meta || this.shareSig) return;
    const changed = this.meta.pos !== P.cur;
    this.meta.pos = P.cur;
    if (changed || now) this.meta.updated = Date.now();
    clearTimeout(this.saveTimer);
    const doSave = () => { DB.put('docs', this.meta).catch(() => {}); Sync.push(this.meta, now); };
    if (now) doSave(); else this.saveTimer = setTimeout(doSave, 1200);
  },
  markFinished() { if (this.meta) { this.meta.finished = true; this.savePos(true); } },
  /** Quay ra thư viện: vẫn tiếp tục phát (như Spotify), hiện trình phát thu nhỏ. */
  close() {
    document.title = 'Nghe Tài Liệu';
    if (this.shareSig && !IS_CONGCU && CONFIG.password_required && !API.token) {
      location.href = '/congcu';
      return;
    }
    Library.show();
  },
};

/* ---------- reader events ---------- */
$('#btn-play').onclick = () => P.toggle();
$('#btn-next').onclick = () => P.next();
$('#btn-prev').onclick = () => P.prev();
$('#btn-rew').onclick = () => P.seek(-10);
$('#btn-fwd').onclick = () => P.seek(10);

function toggleNowPlaying(force) {
  const np = $('#rd-np'); const on = force ?? np.hidden;
  np.hidden = !on; $('#rd-scroll').hidden = on;
  const rv = $('#rd-view'); if (rv) rv.classList.toggle('on', on);
  if (on) { $('#btn-locate').hidden = true; if (P.segs[P.cur]) $('#np-text').textContent = P.segs[P.cur].t; }
  else if (UI.activeEl) requestAnimationFrame(() => UI.scrollTo(UI.activeEl));
}
$('#np-cover').onclick = () => toggleNowPlaying(false);
$('#rd-back').onclick = () => { if (history.state && history.state.doc) history.back(); else Reader.close(); };
window.addEventListener('popstate', () => { if (!$('#view-reader').hidden && !location.hash.startsWith('#doc=')) Reader.close(); });

$('#btn-backpos').onclick = () => {
  if (P.prevPos == null) return;
  const target = P.prevPos;
  P.prevPos = null;
  clearTimeout(P._backTimer);
  $('#btn-backpos').hidden = true;
  P.jump(target, true);
};
$('#btn-exit-bm').onclick = () => {
  P.setBmOnly(false);
  toast('Đã quay về chế độ đọc toàn bài');
};

$('#rd-content').addEventListener('click', (e) => {
  const s = e.target.closest('.seg');
  if (!s || window.getSelection().toString()) return;
  const i = +s.dataset.i;
  P.rememberUndo(P.cur, i);
  P.follow = true;
  if (P.playing) P.playAt(i);
  else { P.cur = i; P.loadedIdx = -1; UI.highlight(i); P.play(); }
});

const scroller = $('#rd-scroll');
const userScroll = () => { P.follow = false; };
scroller.addEventListener('touchmove', userScroll, { passive: true });
scroller.addEventListener('wheel', userScroll, { passive: true });
scroller.addEventListener('scroll', () => {
  if (P.follow || !UI.activeEl) return;
  const r = UI.activeEl.getBoundingClientRect(), sr = scroller.getBoundingClientRect();
  $('#btn-locate').hidden = r.bottom > sr.top && r.top < sr.bottom;
}, { passive: true });
$('#btn-locate').onclick = () => { P.follow = true; if (UI.activeEl) UI.scrollTo(UI.activeEl); };

const seek = $('#seek');
seek.addEventListener('input', () => {
  UI._dragging = true;
  const i = +seek.value, c = P.chapterAt(i);
  const n = P.segs.length;
  seek.style.setProperty('--p', (n > 1 ? i / (n - 1) * 100 : 0) + '%');
  const k = CHARS_PER_SEC * S.speed;
  $('#seek-tip').textContent = `${fmtClock((P.cum[i] || 0) / k)}${c >= 0 ? ' · ' + P.chapters[c].title : ''}`;
});
seek.addEventListener('change', () => {
  UI._dragging = false; $('#seek-tip').textContent = '';
  P.jump(+seek.value);
});

document.addEventListener('visibilitychange', () => {
  if (document.hidden) { Reader.savePos(true); Stats.flush(); Sync.flush(true); return; }
  API.keepWarm(true); // mở khóa màn hình -> đánh thức / giữ ấm máy chủ ngay lập tức
  if (P.follow && UI.activeEl && !$('#view-reader').hidden) UI.scrollTo(UI.activeEl);
  if (P.playing) { UI.wordify(P.cur); UI.startKaraoke(); P.prefetch(P.cur); }
  if (!$('#view-library').hidden) Sync.pull().then((ok) => ok && Library.render());
});
document.addEventListener('keydown', (e) => {
  if ($('#view-reader').hidden || /input|textarea|select/i.test(e.target.tagName)) return;
  if (e.code === 'Space') { e.preventDefault(); P.toggle(); }
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); ReaderSearch.open(); }
  else if (e.key === '/' && !e.ctrlKey && !e.metaKey) { e.preventDefault(); ReaderSearch.open(); }
  else if (e.key.toLowerCase() === 'b' && !e.ctrlKey && !e.metaKey) { e.preventDefault(); Bookmarks.quickToggle(); }
  else if (e.code === 'ArrowRight') P.seek(10);
  else if (e.code === 'ArrowLeft') P.seek(-10);
  else if (e.code === 'ArrowDown') { e.preventDefault(); P.next(); }
  else if (e.code === 'ArrowUp') { e.preventDefault(); P.prev(); }
});

/* ---------- tìm kiếm trong bài & đánh dấu đoạn ---------- */
const ReaderSearch = {
  lastQ: '',
  open() {
    if (!P.segs.length) return;
    const body = Sheet.open('Tìm trong tài liệu', `
      <div class="search-box">
        <svg><use href="#i-search"/></svg>
        <input id="rs-q" type="text" placeholder="Gõ từ khoá (có dấu hoặc không dấu)..." value="${esc(this.lastQ)}" autocomplete="off">
        <button id="rs-clear" class="q-clear" type="button" ${this.lastQ ? '' : 'hidden'}>✕</button>
      </div>
      <div id="rs-info" class="note" style="margin-top:8px"></div>
      <div id="rs-list" class="search-list"></div>`);
    const inp = body.querySelector('#rs-q'), clr = body.querySelector('#rs-clear');
    const info = body.querySelector('#rs-info'), list = body.querySelector('#rs-list');
    let timer = null;
    const run = () => {
      const q = inp.value.trim();
      this.lastQ = q;
      clr.hidden = !q;
      const fq = foldVi(q);
      if (fq.length < 2) {
        info.textContent = 'Nhập từ 2 ký tự trở lên để tìm nhanh toàn bộ tài liệu.';
        list.innerHTML = '';
        return;
      }
      const hits = [];
      for (let i = 0; i < P.segs.length; i++) {
        if (foldVi(P.segs[i].t).includes(fq)) hits.push(i);
      }
      const shown = hits.slice(0, 80);
      info.textContent = hits.length
        ? `Tìm thấy ${hits.length} đoạn${hits.length > 80 ? ' (hiển thị 80 kết quả đầu)' : ''} — bấm để nghe ngay`
        : `Không tìm thấy "${q}" trong tài liệu này.`;
      const k = CHARS_PER_SEC * S.speed;
      list.innerHTML = shown.map((seg) => {
        const c = P.chapterAt(seg);
        const chap = c >= 0 ? P.chapters[c].title : 'Đầu tài liệu';
        return `<button class="search-item" data-seg="${seg}">
          <div class="s-meta"><span>${esc(chap.slice(0, 62))}</span><span>${fmtClock((P.cum[seg] || 0) / k)}</span></div>
          <div>${highlightMatch(P.segs[seg].t, q)}</div>
        </button>`;
      }).join('');
    };
    inp.oninput = () => { clearTimeout(timer); timer = setTimeout(run, 100); };
    clr.onclick = () => { inp.value = ''; inp.focus(); run(); };
    list.onclick = (e) => {
      const b = e.target.closest('[data-seg]'); if (!b) return;
      const seg = +b.dataset.seg;
      Sheet.close();
      toggleNowPlaying(false);
      P.jump(seg);
      const el = document.querySelector(`.seg[data-i="${seg}"]`);
      if (el) { el.classList.remove('hit'); void el.offsetWidth; el.classList.add('hit'); }
    };
    run();
    setTimeout(() => inp.focus(), 60);
  },
};
$('#rd-search').onclick = () => ReaderSearch.open();

const BM_COLORS = {
  yellow: { label: '🟨 Luận điểm', short: '🟨', name: 'Luận điểm trọng tâm' },
  blue: { label: '🟦 Số liệu · Mốc', short: '🟦', name: 'Số liệu & Mốc thời gian' },
  green: { label: '🟩 Quy định mới', short: '🟩', name: 'Quy định / Chính sách mới' },
  red: { label: '🟥 Cần lưu ý', short: '🟥', name: 'Trọng tâm cần nhớ' },
};

const Bookmarks = {
  list() { return Array.isArray(Reader.meta?.bookmarks) ? Reader.meta.bookmarks : []; },
  filtered(color = 'all') {
    const all = this.list();
    return (!color || color === 'all') ? all : all.filter((b) => (b.color || 'yellow') === color);
  },
  has(seg, color = 'all') {
    return this.filtered(color).some((b) => b.seg === seg);
  },
  applyMarks() {
    document.querySelectorAll('.seg.bm,.seg.bm-yellow,.seg.bm-blue,.seg.bm-green,.seg.bm-red')
      .forEach((el) => el.classList.remove('bm', 'bm-yellow', 'bm-blue', 'bm-green', 'bm-red'));
    for (const b of this.list()) {
      const el = document.querySelector(`.seg[data-i="${b.seg}"]`);
      if (el) el.classList.add('bm', `bm-${b.color || 'yellow'}`);
    }
    this.refreshBtn();
  },
  refreshBtn() {
    const btn = $('#rd-bm'), badge = $('#rd-bm-badge');
    if (!btn || !badge) return;
    const cnt = this.list().length;
    btn.classList.toggle('on', this.has(P.cur));
    badge.hidden = cnt === 0;
    badge.textContent = cnt > 99 ? '99+' : String(cnt);
  },
  async save(bms) {
    if (!Reader.meta || Reader.shareSig) return;
    bms.sort((a, b) => a.seg - b.seg);
    Reader.meta.bookmarks = bms;
    Reader.meta.updated = Date.now();
    await DB.put('docs', Reader.meta);
    Sync.push(Reader.meta, true);
    this.applyMarks();
  },
  async quickToggle(color = 'yellow') {
    if (!Reader.meta || !P.segs.length) return;
    if (Reader.shareSig) return toast('Chế độ chia sẻ chỉ-nghe không lưu đánh dấu');
    const bms = [...this.list()];
    const idx = bms.findIndex((b) => b.seg === P.cur);
    if (idx >= 0) {
      bms.splice(idx, 1);
      await this.save(bms);
      toast('Đã bỏ đánh dấu đoạn này');
    } else {
      bms.push({ seg: P.cur, color, note: '', t: (P.segs[P.cur]?.t || '').slice(0, 220), at: Date.now() });
      await this.save(bms);
      toast('🔖 Đã đánh dấu đoạn đang nghe');
    }
  },
  open() {
    if (!Reader.meta || !P.segs.length) return;
    const curBm = this.list().find((b) => b.seg === P.cur);
    let pickCol = curBm?.color || 'yellow';
    let filterCol = 'all';
    const curText = (P.segs[P.cur]?.t || '').slice(0, 180);
    const k = CHARS_PER_SEC * S.speed;
    const renderItems = () => {
      const bms = this.filtered(filterCol);
      if (!bms.length) return '<div class="empty"><p>Chưa có đoạn đánh dấu nào trong nhóm này.</p></div>';
      return bms.map((b) => {
        const c = P.chapterAt(b.seg);
        const chap = c >= 0 ? P.chapters[c].title : 'Đầu tài liệu';
        const ci = BM_COLORS[b.color || 'yellow'] || BM_COLORS.yellow;
        return `<div class="search-item" data-bm-go="${b.seg}" style="cursor:pointer">
          <div class="s-meta"><span>${ci.short} ${esc(chap.slice(0, 52))}</span>
            <span>${fmtClock((P.cum[b.seg] || 0) / k)} · <button class="q-clear" data-bm-del="${b.seg}" title="Xoá đánh dấu" style="display:inline-grid">✕</button></span></div>
          ${b.note ? `<div class="bm-note">📌 ${esc(b.note)}</div>` : ''}
          <div>${esc(b.t || P.segs[b.seg]?.t || '')}</div>
        </div>`;
      }).join('');
    };
    const body = Sheet.open('Đánh dấu 4 màu & Ghi chú', `
      <div class="field" style="margin-top:4px">
        <label>Câu đang chọn (${fmtClock((P.cum[P.cur] || 0) / k)})</label>
        <p class="note" style="margin:0 0 6px">"${esc(curText)}"</p>
        <div class="color-picks">${Object.entries(BM_COLORS).map(([ck, cv]) =>
          `<button type="button" class="color-pill ${ck === pickCol ? 'sel' : ''}" data-pick-col="${ck}">${cv.label}</button>`).join('')}</div>
        <input type="text" id="bm-note-in" placeholder="Ghi chú ngắn (ví dụ: Ý chính câu 3, Số liệu cần nhớ...)" value="${esc(curBm?.note || '')}" maxlength="200">
        <div class="row-btns" style="margin-top:8px">
          <button class="btn primary" id="bm-save">${curBm ? '✓ Cập nhật đánh dấu' : '🔖 Đánh dấu câu này'}</button>
          ${curBm ? '<button class="btn ghost danger" id="bm-unmark">Bỏ đánh dấu</button>' : ''}
        </div>
      </div>
      <div class="vgroup">Danh sách đã đánh dấu (${this.list().length})</div>
      ${this.list().length ? `
        <div class="shelves" id="bm-filters" style="padding-bottom:8px">
          <button class="shelf-chip on" data-fcol="all">Tất cả <span class="cnt">${this.list().length}</span></button>
          ${Object.entries(BM_COLORS).map(([ck, cv]) => {
            const n = this.filtered(ck).length;
            return n ? `<button class="shelf-chip" data-fcol="${ck}">${cv.label} <span class="cnt">${n}</span></button>` : '';
          }).join('')}
        </div>
        <div class="row-btns" style="margin-bottom:8px">
          <button class="btn primary" id="bm-play-all">▶ Nghe nhóm này</button>
          <button class="btn ghost" id="bm-loop-all">🔁 Lặp ôn</button>
          <button class="btn ghost" id="bm-docx">📝 Word (.docx)</button>
        </div>` : ''}
      <div id="bm-list" class="search-list">${renderItems()}</div>`);

    body.addEventListener('click', (e) => {
      const pc = e.target.closest('[data-pick-col]');
      if (pc) {
        pickCol = pc.dataset.pickCol;
        body.querySelectorAll('[data-pick-col]').forEach((x) => x.classList.toggle('sel', x === pc));
        return;
      }
      const fc = e.target.closest('[data-fcol]');
      if (fc) {
        filterCol = fc.dataset.fcol;
        body.querySelectorAll('[data-fcol]').forEach((x) => x.classList.toggle('sel', x === fc));
        body.querySelector('#bm-list').innerHTML = renderItems();
      }
    });
    const playAll = body.querySelector('#bm-play-all');
    if (playAll) playAll.onclick = () => {
      const first = this.filtered(filterCol)[0]?.seg;
      if (first === undefined) return toast('Nhóm này chưa có đoạn đánh dấu nào');
      Sheet.close();
      P.setBmOnly(true, false, filterCol);
      P.cur = first; P.loadedIdx = -1; P.clearCache();
      P.play();
    };
    const loopAll = body.querySelector('#bm-loop-all');
    if (loopAll) loopAll.onclick = () => {
      const first = this.filtered(filterCol)[0]?.seg;
      if (first === undefined) return toast('Nhóm này chưa có đoạn đánh dấu nào');
      Sheet.close();
      P.setBmOnly(true, true, filterCol);
      P.cur = first; P.loadedIdx = -1; P.clearCache();
      P.play();
    };
    const docxBtn = body.querySelector('#bm-docx');
    if (docxBtn) docxBtn.onclick = () => this.exportDocx(filterCol);
    body.querySelector('#bm-save').onclick = async () => {
      const note = body.querySelector('#bm-note-in').value.trim();
      const bms = this.list().filter((b) => b.seg !== P.cur);
      bms.push({ seg: P.cur, color: pickCol, note, t: (P.segs[P.cur]?.t || '').slice(0, 220), at: Date.now() });
      await this.save(bms);
      toast('🔖 Đã lưu đánh dấu');
      Sheet.close();
    };
    const un = body.querySelector('#bm-unmark');
    if (un) un.onclick = async () => {
      await this.save(this.list().filter((b) => b.seg !== P.cur));
      toast('Đã bỏ đánh dấu');
      Sheet.close();
    };
    body.querySelector('#bm-list').onclick = async (e) => {
      const del = e.target.closest('[data-bm-del]');
      if (del) {
        e.stopPropagation();
        const seg = +del.dataset.bmDel;
        await this.save(this.list().filter((b) => b.seg !== seg));
        body.querySelector('#bm-list').innerHTML = renderItems();
        return;
      }
      const go = e.target.closest('[data-bm-go]');
      if (go) {
        const seg = +go.dataset.bmGo;
        Sheet.close();
        toggleNowPlaying(false);
        P.jump(seg);
      }
    };
  },
  async exportDocx(color = 'all', extraSummary = null) {
    if (!Reader.meta) return;
    const bms = this.filtered(color).map((b) => {
      const c = P.chapterAt(b.seg);
      return {
        color: b.color || 'yellow',
        chapter: c >= 0 ? P.chapters[c].title : 'Đầu tài liệu',
        clock: fmtClock((P.cum[b.seg] || 0) / CHARS_PER_SEC),
        note: b.note || '',
        text: b.t || P.segs[b.seg]?.t || '',
      };
    });
    if (!bms.length && !extraSummary) return toast('Chưa có nội dung để xuất Word');
    toast('📝 Đang tạo file Word (.docx)...', 2500);
    try {
      const res = await API.req('/api/export-docx', {
        json: {
          title: Reader.meta.title,
          points: extraSummary?.points || [],
          metrics: extraSummary?.metrics || [],
          bookmarks: bms,
        },
      });
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `De-cuong-${Reader.meta.title.slice(0, 60).replace(/[\\/:*?"<>|]+/g, '-')}.docx`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      toast('📝 Đã tải file Word (.docx) chuẩn đề cương!');
    } catch (e) { toast(e.message); }
  },
};
$('#rd-bm').onclick = () => Bookmarks.open();

/* ---------- từ điển viết tắt & phát âm riêng (cách ly theo từng kho người dùng) ---------- */
const Pronounce = {
  items: {},
  _re: null,
  storageKey() { return IS_CONGCU ? ('nt_cc_pronounce_' + (API.uid || 'congcu')) : 'nt_pronounce'; },
  _rebuild() {
    const keys = Object.keys(this.items || {}).filter(Boolean).sort((a, b) => b.length - a.length);
    if (!keys.length) { this._re = null; return; }
    const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    this._re = new RegExp(`(?<![\\p{L}\\p{N}])(?:${keys.map(escRe).join('|')})(?![\\p{L}\\p{N}])`, 'gu');
  },
  loadLocal() {
    try { this.items = JSON.parse(localStorage.getItem(this.storageKey()) || '{}') || {}; }
    catch (_) { this.items = {}; }
    this._rebuild();
  },
  saveLocal() {
    localStorage.setItem(this.storageKey(), JSON.stringify(this.items || {}));
    this._rebuild();
  },
  apply(text) {
    if (!this._re || !text) return text;
    return String(text).replace(this._re, (m) => this.items[m] ?? m);
  },
  async pull() {
    this.loadLocal();
    if (API.role === 'guest') return;
    try {
      const r = await API.json('/api/pronounce', { noAuthRedirect: true });
      if (r && r.items && typeof r.items === 'object') {
        this.items = Object.assign({}, this.items, r.items);
        this.saveLocal();
      }
    } catch (_) { /* */ }
  },
  async open() {
    await this.pull();
    const renderRows = () => {
      const entries = Object.entries(this.items);
      if (!entries.length) return '<p class="note">Chưa có mục riêng nào (hệ thống đã tích hợp sẵn hơn 145 chữ viết tắt pháp luật, kinh tế, quân sự phổ biến).</p>';
      return entries.map(([k, v]) => `<div class="dict-row"><b>${esc(k)}</b><span>→ ${esc(v)}</span>
        <button class="q-clear" data-dict-del="${esc(k)}" title="Xoá">✕</button></div>`).join('');
    };
    const body = Sheet.open('Từ điển phát âm riêng', `
      <p class="note">Thêm chữ viết tắt, tên đơn vị hoặc thuật ngữ riêng để AI luôn đọc đúng ý bạn.</p>
      <div class="field">
        <div class="row-btns">
          <input type="text" id="dc-k" placeholder="Viết tắt (VD: BĐS)" maxlength="60" style="flex:1">
          <input type="text" id="dc-v" placeholder="Đọc là (VD: bất động sản)" maxlength="160" style="flex:2">
        </div>
        <button class="btn primary block" id="dc-add" style="margin-top:8px">+ Lưu vào từ điển</button>
      </div>
      <div class="vgroup">Các mục bạn đã thêm</div>
      <div id="dc-list">${renderRows()}</div>`);
    const persist = async () => {
      this.saveLocal();
      if (API.role !== 'guest') {
        try {
          const r = await API.json('/api/pronounce', { method: 'PUT', json: { items: this.items } });
          this.items = r.items || this.items;
          this.saveLocal();
        } catch (_) { /* giữ bản lưu trên máy */ }
      }
      P.clearCache(); P.spoken = new Map();
      body.querySelector('#dc-list').innerHTML = renderRows();
    };
    body.querySelector('#dc-add').onclick = async () => {
      const k = body.querySelector('#dc-k').value.trim(), v = body.querySelector('#dc-v').value.trim();
      if (!k || !v) return toast('Hãy nhập cả chữ viết tắt và cách đọc');
      this.items[k] = v;
      try {
        await persist();
        body.querySelector('#dc-k').value = ''; body.querySelector('#dc-v').value = '';
        toast(`Đã lưu: ${k} → ${v}`);
      } catch (e) { toast(e.message); }
    };
    body.querySelector('#dc-list').onclick = async (e) => {
      const d = e.target.closest('[data-dict-del]'); if (!d) return;
      delete this.items[d.dataset.dictDel];
      try { await persist(); toast('Đã xoá khỏi từ điển'); } catch (ex) { toast(ex.message); }
    };
  },
};

/* ---------- sheets: tốc độ, giọng, hẹn giờ, mục lục, menu ---------- */
const SPEEDS = [0.75, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2];
const MODES = [
  { k: 'cont', short: 'Liên tục', l: 'Đọc liên tục', d: 'Đọc hết tài liệu, không dừng' },
  { k: 'para', short: 'Từng đoạn', l: 'Dừng sau mỗi đoạn', d: 'Nghe xong 1 đoạn văn thì tự dừng' },
  { k: 'sect', short: 'Từng mục', l: 'Dừng sau mỗi mục', d: 'Ví dụ: I. Mở đầu, a. Kết quả đạt được...' },
  { k: 'chap', short: 'Từng phần', l: 'Dừng sau mỗi phần lớn', d: 'Ví dụ: hết Câu 1, hết Chương 1' },
  { k: 'rpara', short: 'Lặp đoạn', l: 'Lặp lại đoạn đang nghe', d: 'Nghe đi nghe lại để học thuộc' },
  { k: 'rsect', short: 'Lặp mục', l: 'Lặp lại mục đang nghe', d: '' },
  { k: 'rchap', short: 'Lặp phần', l: 'Lặp lại phần lớn đang nghe', d: 'Ví dụ: lặp cả Câu 3' },
];
$('#btn-mode').onclick = () => {
  const cur = S.mode || 'cont';
  const body = Sheet.open('Chế độ nghe', `<div class="opt-list">${MODES.map((m) =>
    `<button class="opt ${m.k === cur ? 'sel' : ''}" data-mode="${m.k}"><span>${m.l}${m.d ? `<span class="opt-sub">${m.d}</span>` : ''}</span></button>`).join('')}</div>
    <p class="note" style="margin-top:12px">Mẹo ôn thi: mở <b>Mục lục ☰</b> chọn câu cần học, rồi chọn <b>Lặp lại phần lớn</b>.</p>`);
  body.onclick = (e) => {
    const b = e.target.closest('[data-mode]'); if (!b) return;
    S.mode = b.dataset.mode; saveSettings(); UI.modeLabel(); Sheet.close();
  };
};
$('#btn-speed').onclick = () => {
  const body = Sheet.open('Tốc độ đọc', `<div class="speed-grid">${SPEEDS.map((s) =>
    `<button class="opt ${s === S.speed ? 'sel' : ''}" data-s="${s}">${s}×</button>`).join('')}</div>
    <p class="note" style="margin-top:14px">Mẹo: nghe sách nên để 1.0× – 1.25×; ôn tài liệu quen có thể tăng 1.5× trở lên.</p>`);
  body.onclick = (e) => {
    const b = e.target.closest('[data-s]'); if (!b) return;
    S.speed = +b.dataset.s; saveSettings();
    audio.playbackRate = S.speed; audio.defaultPlaybackRate = S.speed;
    UI.speedLabel(); UI.progress(); Sheet.close();
  };
};

const VOICE_GROUPS = {
  vieneu: '⭐ Giọng Việt truyền cảm (đọc truyện, kể chuyện, tin tức)',
  ms: 'Microsoft — dự phòng & tải nhanh',
  en: 'Dành cho tài liệu tiếng Anh',
  device: 'Giọng có sẵn trên thiết bị này (chỉ nghe khi mở màn hình)',
};
function voiceOptionsHTML() {
  let html = '', group = null;
  for (const v of allVoices()) {
    const g = v.group || (v.lang === 'vi' ? 'ms' : 'en');
    if (g !== group) { if (group !== null) html += '</div>'; html += `<div class="vgroup">${esc(VOICE_GROUPS[g] || '')}</div><div class="opt-list">`; group = g; }
    html += `<button class="opt ${v.id === S.voice ? 'sel' : ''}" data-v="${esc(v.id)}">
      <span>${esc(v.name.split(' (')[0])}<span class="opt-sub">${esc(v.desc || v.name.replace(/^[^(]*\(|\)$/g, ''))}</span></span>
      <span class="chip" data-preview="${esc(v.id)}" style="flex:none">▶ Nghe thử</span>
    </button>`;
  }
  return html + (group !== null ? '</div>' : '');
}
let previewAudio;
async function previewVoice(id) {
  try {
    const v = allVoices().find((x) => x.id === id);
    const text = v.lang === 'vi'
      ? 'Xin chào, đây là giọng đọc truyền cảm dành cho sách và tài liệu của bạn.'
      : 'Hello, I will read your documents aloud with this voice.';
    if (id.startsWith('dev:')) {
      const dv = Device.get(id); if (!dv) return;
      if (previewAudio) previewAudio.pause();
      speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text); u.voice = dv; u.lang = dv.lang;
      speechSynthesis.speak(u);
      return;
    }
    if (Device.ok && speechSynthesis.speaking) speechSynthesis.cancel();
    // Mở khoá phần tử Audio ngay trong thao tác chạm để iPhone Safari cho phép phát sau khi tải xong
    if (!previewAudio) { previewAudio = new Audio(); previewAudio.playsInline = true; }
    else previewAudio.pause();
    try { previewAudio.src = SILENT_URL; const p = previewAudio.play(); p && p.catch(() => {}); } catch (_) { /* */ }
    toast(`Đang tạo giọng mẫu ${v.name.split(' (')[0]}...`, 2500);
    const res = await API.req('/api/tts', { json: { text, voice: id, fallback: true } });
    const url = URL.createObjectURL(await res.blob());
    previewAudio.src = url;
    await previewAudio.play();
  } catch (e) { toast(e.message); }
}
function bindVoicePicker(body, after) {
  body.addEventListener('click', (e) => {
    const pv = e.target.closest('[data-preview]');
    if (pv) { e.stopPropagation(); P.pauseSilently(); previewVoice(pv.dataset.preview); return; }
    const b = e.target.closest('[data-v]'); if (!b) return;
    if (S.voice !== b.dataset.v) {
      const wasPlaying = P.playing;
      if (wasPlaying) P.pause();
      S.voice = b.dataset.v; S.voiceChosen = true; S.vnMigrated = true; saveSettings();
      P.clearCache(); P.spoken = new Map();
      UI.voiceLabel();
      const picked = allVoices().find((x) => x.id === S.voice);
      toast(`Đã chọn giọng: ${picked ? picked.name.split(' (')[0] : S.voice}`);
      if (wasPlaying) P.play();
      if (isDevice() && IS_MOBILE) toast('Lưu ý: giọng trên thiết bị có thể dừng khi tắt màn hình điện thoại', 5000);
    }
    body.querySelectorAll('[data-v]').forEach((x) => x.classList.toggle('sel', x.dataset.v === S.voice));
    after && after();
  });
}
function studioVoiceControlsHTML() {
  const srvVoices = (CONFIG.voices || []).filter((v) => v.lang === 'vi');
  const hv = P.headingVoice();
  return `
    <div class="field"><label>🎙️ Đọc phân vai 2 phát thanh viên (Đề mục & Nội dung)</label>
      <div class="seg-ctl">
        <button data-dual="0" class="${S.dualVoice ? '' : 'sel'}">1 giọng chuẩn</button>
        <button data-dual="1" class="${S.dualVoice ? 'sel' : ''}">2 giọng phân vai</button>
      </div>
      <div id="dual-hv-wrap" style="margin-top:8px" ${S.dualVoice ? '' : 'hidden'}>
        <select id="dual-hv-sel">
          ${srvVoices.map((v) => `<option value="${esc(v.id)}" ${v.id === hv ? 'selected' : ''}>Giọng xướng đề mục: ${esc(v.name)}</option>`).join('')}
        </select>
      </div>
      <p class="note">Khi bật: một giọng riêng xướng Tên Chương / Câu hỏi / Điều luật, giọng chính đọc nội dung — nhắm mắt vẫn phân biệt rõ từng phần.</p>
    </div>
    <div class="field"><label>🎚️ Âm sắc hậu kỳ giọng đọc</label>
      <div class="seg-ctl">
        <button data-tone="normal" class="${(S.tone || 'normal') === 'normal' ? 'sel' : ''}">Chuẩn</button>
        <button data-tone="clear" class="${S.tone === 'clear' ? 'sel' : ''}">Rõ lời (Loa/Ô tô)</button>
        <button data-tone="warm" class="${S.tone === 'warm' ? 'sel' : ''}">Giọng ấm (Đêm)</button>
      </div>
    </div>`;
}
function bindStudioVoiceControls(body) {
  body.addEventListener('click', (e) => {
    const db = e.target.closest('[data-dual]');
    if (db) {
      const on = db.dataset.dual === '1';
      if (S.dualVoice !== on) {
        const was = P.playing; if (was) P.pause();
        S.dualVoice = on; saveSettings(); P.clearCache(); UI.voiceLabel();
        if (was) P.play(); else P.prewarm(P.cur);
      }
      body.querySelectorAll('[data-dual]').forEach((x) => x.classList.toggle('sel', x === db));
      const wrap = body.querySelector('#dual-hv-wrap'); if (wrap) wrap.hidden = !on;
      return;
    }
    const tb = e.target.closest('[data-tone]');
    if (tb) {
      const tone = tb.dataset.tone;
      if ((S.tone || 'normal') !== tone) {
        const was = P.playing; if (was) P.pause();
        S.tone = tone; saveSettings(); P.clearCache();
        if (was) P.play(); else P.prewarm(P.cur);
      }
      body.querySelectorAll('[data-tone]').forEach((x) => x.classList.toggle('sel', x === tb));
    }
  });
  const sel = body.querySelector('#dual-hv-sel');
  if (sel) sel.onchange = () => {
    const was = P.playing; if (was) P.pause();
    S.headVoice = sel.value; saveSettings(); P.clearCache();
    if (was) P.play(); else P.prewarm(P.cur);
  };
}

$('#btn-voice').onclick = () => {
  const body = Sheet.open('Giọng đọc & Phòng thu', studioVoiceControlsHTML() + voiceOptionsHTML());
  bindStudioVoiceControls(body);
  bindVoicePicker(body, () => Sheet.close());
};

$('#btn-sleep').onclick = () => {
  const opts = [['off', 0, 'Tắt hẹn giờ'], ['min', 10, '10 phút'], ['min', 15, '15 phút'], ['min', 30, '30 phút'],
    ['min', 45, '45 phút'], ['min', 60, '1 giờ'], ['min', 90, '1 giờ 30 phút']];
  if (P.chapters.length) opts.push(['chapter', 0, 'Hết chương đang nghe']);
  const cur = P.sleep;
  const body = Sheet.open('Hẹn giờ tắt', `<div class="opt-list">${opts.map(([m, v, l]) => {
    const sel = (m === 'off' && cur.mode === 'off') || (m === 'chapter' && cur.mode === 'chapter');
    return `<button class="opt ${sel ? 'sel' : ''}" data-m="${m}" data-v="${v}"><span>${l}</span></button>`;
  }).join('')}</div>`);
  body.onclick = (e) => {
    const b = e.target.closest('[data-m]'); if (!b) return;
    P.setSleep(b.dataset.m, +b.dataset.v); Sheet.close();
    if (b.dataset.m !== 'off') toast('Đã đặt hẹn giờ tắt');
  };
};

$('#rd-toc').onclick = async () => {
  const c = P.chapterAt(P.cur);
  const last = P.segs.length - 1;
  const dur = (a, b) => ((P.cum[b] || 0) + (P.segs[b]?.t.length || 0) - (P.cum[a] || 0)) / CHARS_PER_SEC / S.speed;
  const top = P.chapters.length ? Math.min(...P.chapters.map((x) => x.l)) : 1;

  // Thanh chuyển Tập nhanh nếu tài liệu thuộc Bộ sách nhiều tập
  let seriesHtml = '';
  let siblings = [];
  const curSer = Reader.meta && !Reader.shareSig ? inferSeries(Reader.meta).series : '';
  if (curSer && DB.db) {
    const allDocs = await DB.all('docs');
    siblings = allDocs.filter((x) => inferSeries(x).series === curSer).sort((a, b) => {
      const va = inferSeries(a).vol || 9999, vb = inferSeries(b).vol || 9999;
      return va !== vb ? va - vb : VI_COLLATOR.compare(String(a.title || ''), String(b.title || ''));
    });
    if (siblings.length >= 2) {
      const idx = siblings.findIndex((x) => x.id === Reader.meta.id);
      const prevV = idx > 0 ? siblings[idx - 1] : null;
      const nextV = idx >= 0 && idx < siblings.length - 1 ? siblings[idx + 1] : null;
      seriesHtml = `<div class="series-nav-bar">
        <div style="font-size:12.5px;font-weight:700;color:var(--primary)">📦 Bộ: ${esc(curSer)} (${siblings.length} tập)</div>
        <select id="toc-vol-sel">
          ${siblings.map((v, k) => {
            const vn = inferSeries(v).vol || (k + 1);
            return `<option value="${esc(v.id)}" ${v.id === Reader.meta.id ? 'selected' : ''}>Tập ${vn}: ${esc(v.title.slice(0, 65))}</option>`;
          }).join('')}
        </select>
        <div class="row-btns">
          <button type="button" class="btn ghost" id="toc-prev-vol" ${prevV ? '' : 'disabled'}>← ${prevV ? `Tập ${inferSeries(prevV).vol || idx}` : 'Đầu bộ'}</button>
          <button type="button" class="btn primary" id="toc-next-vol" ${nextV ? '' : 'disabled'}>${nextV ? `Tập ${inferSeries(nextV).vol || (idx + 2)} →` : 'Cuối bộ'}</button>
        </div>
      </div>`;
    }
  }

  const filterHtml = P.chapters.length >= 12 ? `<div class="search-box" style="margin-bottom:8px">
    <svg><use href="#i-search"/></svg>
    <input id="toc-q" type="text" placeholder="Lọc nhanh ${P.chapters.length} mục lục / tác phẩm / điều khoản..." autocomplete="off">
  </div>` : '';

  const renderChaps = (fq = '') => P.chapters.map((ch, i) => {
    if (fq && !foldVi(ch.title).includes(fq)) return '';
    let end = last;
    for (let k = i + 1; k < P.chapters.length; k++) if (P.chapters[k].l <= ch.l) { end = P.chapters[k].seg - 1; break; }
    const lv = ch.l - top + 1;
    return `<button class="toc-item l${Math.min(6, lv)} ${i === c ? 'cur' : ''}" data-seg="${ch.seg}">
      <span class="toc-t">${esc(ch.title)}</span><span class="toc-d">${fmtClock(dur(ch.seg, end))}</span></button>`;
  }).join('') || '<p class="note">Không có đề mục nào khớp từ khoá.</p>';

  const body = Sheet.open('Mục lục & Bộ sách', `${seriesHtml}${filterHtml}<div id="toc-list">${renderChaps()}</div>`);
  const listEl = body.querySelector('#toc-list');
  listEl.onclick = (e) => { const b = e.target.closest('[data-seg]'); if (!b) return; Sheet.close(); P.jump(+b.dataset.seg); };
  const tq = body.querySelector('#toc-q');
  if (tq) tq.oninput = () => { listEl.innerHTML = renderChaps(foldVi(tq.value).trim()); };
  const vsel = body.querySelector('#toc-vol-sel');
  const openVol = async (vid) => {
    if (!vid || vid === Reader.meta?.id) return;
    const wasPlaying = P.playing;
    Sheet.close();
    await Reader.open(vid);
    if (wasPlaying) P.play();
  };
  if (vsel) vsel.onchange = () => openVol(vsel.value);
  const pv = body.querySelector('#toc-prev-vol'), nv = body.querySelector('#toc-next-vol');
  if (pv && siblings.length >= 2) {
    const idx = siblings.findIndex((x) => x.id === Reader.meta.id);
    if (idx > 0) pv.onclick = () => openVol(siblings[idx - 1].id);
  }
  if (nv && siblings.length >= 2) {
    const idx = siblings.findIndex((x) => x.id === Reader.meta.id);
    if (idx >= 0 && idx < siblings.length - 1) nv.onclick = () => openVol(siblings[idx + 1].id);
  }
  const curEl = listEl.querySelector('.cur'); if (curEl) curEl.scrollIntoView({ block: 'center' });
};

$('#rd-more').onclick = () => {
  const body = Sheet.open('Tuỳ chọn', `
    <div class="field"><label>Cỡ chữ</label><div class="row-btns">
      <button class="btn" data-fs="-1">A−</button><button class="btn" data-fs="1">A+</button></div></div>
    <div class="field"><label>Giao diện</label>${themeCtl()}</div>
    <button class="menu-item" id="m-drive"><svg><use href="#i-headphones"/></svg>🚗 Chế độ Lái xe / Đi đường (Nút cực lớn)</button>
    <button class="menu-item" id="m-view"><svg><use href="#i-disc"/></svg>${$('#rd-np').hidden ? 'Xem ảnh bìa (chế độ đang nghe)' : 'Xem văn bản'}</button>
    ${Reader.shareSig ? '' : '<button class="menu-item" id="m-share"><svg><use href="#i-share"/></svg>Chia sẻ link chỉ-nghe cho đồng nghiệp</button><button class="menu-item" id="m-cmp"><svg><use href="#i-law"/></svg>So sánh điểm mới với văn bản khác</button>'}
    <div class="field"><label>🌿 Tiếng nền tập trung / thư giãn (không tốn mạng)</label>
      <div class="seg-ctl">
        <button data-bg="off" class="${(S.bgSound || 'off') === 'off' ? 'sel' : ''}">Tắt</button>
        <button data-bg="rain" class="${S.bgSound === 'rain' ? 'sel' : ''}">🌧 Mưa</button>
        <button data-bg="stream" class="${S.bgSound === 'stream' ? 'sel' : ''}">🏞 Suối</button>
        <button data-bg="focus" class="${S.bgSound === 'focus' ? 'sel' : ''}">🎧 Trầm</button>
      </div>
      <div id="bg-vol-wrap" style="margin-top:8px" ${(S.bgSound || 'off') === 'off' ? 'hidden' : ''}>
        <input id="bg-vol" type="range" min="3" max="45" step="1" value="${Math.round((S.bgVol ?? 0.14) * 100)}" style="--p:${Math.round(((S.bgVol ?? 0.14) * 100 - 3) / 42 * 100)}%">
      </div>
    </div>
    ${studioVoiceControlsHTML()}
    <div class="field"><label>Ngắt nghỉ tự nhiên (sau tiêu đề, cuối đoạn)</label>
      <div class="seg-ctl"><button data-np="1" class="${S.naturalPause ? 'sel' : ''}">Bật</button><button data-np="0" class="${S.naturalPause ? '' : 'sel'}">Tắt</button></div></div>
    <div class="field"><label>Tô sáng từng chữ khi đọc</label>
      <div class="seg-ctl"><button data-kar="1" class="${S.karaoke ? 'sel' : ''}">Bật</button><button data-kar="0" class="${S.karaoke ? '' : 'sel'}">Tắt</button></div></div>
    <div class="field"><label>Đọc chú thích cuối trang (sách nghiên cứu)</label>
      <div class="seg-ctl"><button data-fn="0" class="${S.readFootnotes ? '' : 'sel'}">Bỏ qua cho liền mạch</button><button data-fn="1" class="${S.readFootnotes ? 'sel' : ''}">Đọc tất cả</button></div></div>
    <button class="menu-item" id="m-dict"><svg><use href="#i-paste"/></svg>Từ điển viết tắt & phát âm riêng</button>
    <div class="field"><label>Nghe không cần mạng</label>
      <p class="note" id="dl-status" data-id="${esc(Reader.meta?.id || '')}">${Offline.label(Reader.meta || {}) || 'Chưa tải về máy này'}</p>
      <div class="row-btns">
        <button class="btn primary" id="m-dl">${Offline.job?.id === Reader.meta?.id && !Offline.job?.cancelled ? 'Dừng tải' : (Reader.meta?.dl ? 'Tải tiếp / cập nhật' : 'Tải về máy')}</button>
        ${Reader.meta?.dl ? '<button class="btn ghost" id="m-dl-del">Xoá bản tải</button>' : ''}
      </div>
      <p class="note">Lưu giọng đọc vào máy để nghe khi không có mạng. 1 giờ nghe ≈ 22 MB.</p></div>
    <button class="menu-item" id="m-export"><svg><use href="#i-upload"/></svg>Xuất file MP3 (gửi cho người khác)</button>
    <button class="menu-item" id="m-restart"><svg><use href="#i-prev"/></svg>Nghe lại từ đầu</button>
    ${Reader.shareSig ? '' : '<button class="menu-item" id="m-del-doc" style="color:var(--danger)"><svg><use href="#i-trash"/></svg>Xoá tài liệu này khỏi kho sách</button>'}`);
  body.addEventListener('click', (e) => {
    const f = e.target.closest('[data-fs]');
    if (f) { S.fs = clamp(S.fs + +f.dataset.fs, 14, 30); saveSettings(); applyTheme(); }
  });
  bindThemeCtl(body);
  bindStudioVoiceControls(body);
  body.addEventListener('click', (e) => {
    const bg = e.target.closest('[data-bg]');
    if (!bg) return;
    S.bgSound = bg.dataset.bg; saveSettings();
    body.querySelectorAll('[data-bg]').forEach((x) => x.classList.toggle('sel', x === bg));
    const vw = body.querySelector('#bg-vol-wrap'); if (vw) vw.hidden = S.bgSound === 'off';
    Ambient.sync();
  });
  const bv = body.querySelector('#bg-vol');
  if (bv) bv.oninput = () => {
    S.bgVol = +bv.value / 100; saveSettings();
    bv.style.setProperty('--p', Math.round((+bv.value - 3) / 42 * 100) + '%');
    if (bgAudio) bgAudio.volume = S.bgVol;
  };
  body.querySelector('#m-export').onclick = () => Exporter.open();
  body.querySelector('#m-dict').onclick = () => Pronounce.open();
  body.querySelector('#m-view').onclick = () => { Sheet.close(); toggleNowPlaying(); };
  body.querySelector('#m-drive').onclick = () => { Sheet.close(); DriveMode.open(); };
  const shB = body.querySelector('#m-share');
  if (shB) shB.onclick = () => { Sheet.close(); if (Reader.meta) ShareDoc.share(Reader.meta.id, Reader.meta.title); };
  const cmB = body.querySelector('#m-cmp');
  if (cmB) cmB.onclick = () => { if (Reader.meta) DocCompare.open(Reader.meta.id); };
  body.addEventListener('click', (e) => {
    const fn = e.target.closest('[data-fn]');
    if (fn) {
      S.readFootnotes = fn.dataset.fn === '1'; saveSettings();
      body.querySelectorAll('[data-fn]').forEach((x) => x.classList.toggle('sel', x === fn));
      return;
    }
    const np = e.target.closest('[data-np]');
    if (np) {
      S.naturalPause = np.dataset.np === '1'; saveSettings();
      body.querySelectorAll('[data-np]').forEach((x) => x.classList.toggle('sel', x === np));
      return;
    }
    const k = e.target.closest('[data-kar]'); if (!k) return;
    S.karaoke = k.dataset.kar === '1'; saveSettings();
    body.querySelectorAll('[data-kar]').forEach((x) => x.classList.toggle('sel', x === k));
    if (S.karaoke) UI.wordify(P.cur); else UI.unwordify();
  });
  body.querySelector('#m-dl').onclick = () => {
    if (!Reader.meta) return;
    if (Offline.job?.id === Reader.meta.id) { if (!Offline.job.cancelled) Offline.cancel(); } else Offline.start(Reader.meta.id);
    Sheet.close();
  };
  const dd = body.querySelector('#m-dl-del');
  if (dd) dd.onclick = async () => { if (confirm('Xoá bản tải về của tài liệu này?')) { await Offline.remove(Reader.meta.id); Sheet.close(); toast('Đã xoá bản tải về'); } };
  body.querySelector('#m-restart').onclick = () => { Sheet.close(); if (Reader.meta) Reader.meta.finished = false; P.jump(0); };
  const delDocBtn = body.querySelector('#m-del-doc');
  if (delDocBtn) delDocBtn.onclick = async () => {
    const id = Reader.meta?.id;
    if (!id) return;
    Sheet.close();
    if (await Library.remove(id)) Library.show();
  };
};

function themeCtl() {
  const t = [['auto', 'Tự động'], ['light', 'Sáng'], ['dark', 'Tối'], ['sepia', 'Giấy']];
  return `<div class="seg-ctl">${t.map(([k, l]) => `<button data-theme-k="${k}" class="${S.theme === k ? 'sel' : ''}">${l}</button>`).join('')}</div>`;
}
function bindThemeCtl(body) {
  body.addEventListener('click', (e) => {
    const b = e.target.closest('[data-theme-k]'); if (!b) return;
    S.theme = b.dataset.themeK; saveSettings(); applyTheme();
    body.querySelectorAll('[data-theme-k]').forEach((x) => x.classList.toggle('sel', x === b));
  });
}

/* ---------- xuất MP3 ---------- */
const Exporter = {
  open() {
    if (!Reader.meta) return;
    const n = P.segs.length;
    const c = P.chapterAt(P.cur);
    const opts = [];
    if (c >= 0) {
      const lvl = P.chapters[c].l; let end = n - 1;
      for (let k = c + 1; k < P.chapters.length; k++) if (P.chapters[k].l <= lvl) { end = P.chapters[k].seg - 1; break; }
      opts.push({ k: 'chap', l: `Chương hiện tại: ${P.chapters[c].title}`, a: P.chapters[c].seg, b: end });
    }
    opts.push({ k: 'rest', l: 'Từ vị trí đang nghe đến hết', a: P.cur, b: n - 1 });
    opts.push({ k: 'all', l: 'Toàn bộ tài liệu', a: 0, b: n - 1 });
    const chars = (o) => (P.cum[o.b] || 0) + (P.segs[o.b]?.t.length || 0) - (P.cum[o.a] || 0);
    const body = Sheet.open('Tải về file MP3', `
      <p class="note">Tạo file MP3 để nghe khi không có mạng hoặc gửi cho người khác. Dùng giọng & tốc độ đang chọn.</p>
      <div class="opt-list">${opts.map((o, i) => {
        const sec = chars(o) / CHARS_PER_SEC / S.speed;
        return `<button class="opt ${i === 0 ? 'sel' : ''}" data-o="${i}"><span>${esc(o.l)}
          <span class="opt-sub">~${fmtDur(sec)} âm thanh · khoảng ${Math.max(1, Math.round(sec * 6 / 1024))} MB</span></span></button>`;
      }).join('')}</div>
      <div id="ex-status" class="job-card" hidden><div class="job-msg"></div><div class="pbar"><i></i></div></div>
      <div style="margin-top:14px"><button class="btn primary block" id="ex-go">Bắt đầu tạo MP3</button></div>`);
    let sel = 0;
    body.querySelectorAll('[data-o]').forEach((b) => b.onclick = () => {
      sel = +b.dataset.o; body.querySelectorAll('[data-o]').forEach((x) => x.classList.toggle('sel', x === b));
    });
    body.querySelector('#ex-go').onclick = async (e) => {
      const o = opts[sel];
      const btn = e.target; btn.disabled = true;
      const st = body.querySelector('#ex-status'), msg = st.querySelector('.job-msg'), bar = st.querySelector('i');
      st.hidden = false; msg.textContent = 'Đang chuẩn bị...';
      // gộp các đoạn thành khối ~1500 ký tự để tạo nhanh hơn (giữ riêng giọng đề mục nếu bật đọc phân vai 2 giọng)
      const texts = [], voices = []; let buf = '', curV = '';
      for (let i = o.a; i <= o.b; i++) {
        if (!S.readFootnotes && P.isFootnote(i)) continue;
        const t = Pronounce.apply(P.segs[i].t);
        const v = (S.dualVoice && P.paraKinds[P.segs[i].p] === 'h') ? P.headingVoice() : serverVoice();
        if (buf && (v !== curV || buf.length + t.length > 1500)) { texts.push(buf); voices.push(curV); buf = ''; }
        curV = v;
        buf += (buf ? (P.segs[i].p !== P.segs[i - 1]?.p ? '\n' : ' ') : '') + t;
      }
      if (buf) { texts.push(buf); voices.push(curV); }
      const title = o.k === 'chap' ? `${Reader.meta.title} - ${P.chapters[P.chapterAt(o.a)].title}` : Reader.meta.title;
      try {
        const { job_id } = await API.json('/api/export', {
          json: { title, texts, voices, voice: serverVoice(), tone: S.tone || 'normal', rate: Math.round((S.speed - 1) * 100) },
        });
        await pollJob(job_id, (j) => { bar.style.width = Math.round(j.progress * 100) + '%'; msg.textContent = j.message; });
        bar.style.width = '100%';
        const url = `/api/export/${job_id}/download?t=${encodeURIComponent(API.token)}`;
        msg.innerHTML = `✅ Đã tạo xong. <a class="btn primary" style="margin-top:10px;display:flex" href="${url}" download>Tải file MP3 về máy</a>
          <span class="note" style="display:block;margin-top:8px">File được giữ trên máy chủ khoảng 3 giờ.</span>`;
        btn.hidden = true;
      } catch (ex) { msg.textContent = '❌ ' + ex.message; btn.disabled = false; }
    };
  },
};

/* ---------- ✨ AI Tóm tắt chương / toàn bài, Quét nhiều trang sách & Thống kê mục tiêu ---------- */
const Summarizer = {
  async open() {
    if (!Reader.meta || !P.segs.length) return;
    const c = P.chapterAt(P.cur);
    let chapStart = 0, chapEnd = P.segs.length - 1, chapTitle = Reader.meta.title;
    if (c >= 0) {
      chapStart = P.chapters[c].seg;
      chapTitle = P.chapters[c].title;
      const lvl = P.chapters[c].l;
      for (let k = c + 1; k < P.chapters.length; k++) {
        if (P.chapters[k].l <= lvl) { chapEnd = P.chapters[k].seg - 1; break; }
      }
    }
    let scope = c >= 0 ? 'chap' : 'all';
    let lastData = null;

    const body = Sheet.open('✨ Tóm tắt trọng tâm & Ôn tập', `
      ${c >= 0 ? `<div class="seg-ctl" style="margin-bottom:10px">
        <button data-sum-sc="chap" class="sel">Phần đang nghe</button>
        <button data-sum-sc="all">Toàn bộ tài liệu</button>
      </div>` : ''}
      <div id="sum-body"><p class="note">Đang phân tích luận điểm và số liệu trọng tâm...</p></div>`);

    const load = async () => {
      const box = body.querySelector('#sum-body');
      box.innerHTML = '<p class="note">Đang rút trích luận điểm, số liệu & khung dàn ý...</p>';
      const a = scope === 'chap' ? chapStart : 0;
      const b = scope === 'chap' ? chapEnd : P.segs.length - 1;
      const title = scope === 'chap' ? chapTitle : Reader.meta.title;
      const segments = [];
      for (let i = a; i <= b; i++) if (!P.isFootnote(i)) segments.push(P.segs[i].t);
      const headings = P.chapters.filter((ch) => ch.seg >= a && ch.seg <= b).map((ch) => ch.title);
      try {
        lastData = await API.json('/api/summarize', { json: { title, segments: segments.slice(0, 12000), headings: headings.slice(0, 300), max_points: scope === 'chap' ? 6 : 8 } });
        const d = lastData;
        box.innerHTML = `
          <div class="row-btns" style="margin-bottom:8px">
            <button class="btn primary" id="sum-speak">▶ Nghe tóm tắt (~1′)</button>
            <button class="btn primary" id="sum-pod" style="background:#0f766e">🎙️ Tọa đàm 2 người</button>
          </div>
          <div class="row-btns" style="margin-bottom:10px">
            <button class="btn ghost" id="sum-quiz">🧠 Vấn đáp tự nhẩm</button>
            <button class="btn ghost" id="sum-docx">📝 Xuất Word</button>
            <button class="btn ghost" id="sum-save">➕ Lưu bài</button>
            <button class="btn ghost" id="sum-copy" style="flex:0 0 auto">📋</button>
          </div>
          <p class="note" style="margin:0 0 8px"><b>${esc(d.title)}</b> · Thời lượng bản gốc ~${d.est_read_min} phút</p>
          ${d.points?.length ? `<div class="sum-sec"><h4>📌 Luận điểm cốt lõi</h4>
            <ol class="sum-list">${d.points.map((p) => `<li>${esc(p)}</li>`).join('')}</ol></div>` : ''}
          ${d.metrics?.length ? `<div class="sum-sec"><h4>📊 Con số, chỉ tiêu & mốc thời gian</h4>
            ${d.metrics.map((m) => `<div class="sum-chip">${esc(m)}</div>`).join('')}</div>` : ''}
          ${d.outline?.length ? `<div class="sum-sec"><h4>🗂️ Khung dàn ý</h4>
            <ul class="sum-list">${d.outline.map((h) => `<li>${esc(h)}</li>`).join('')}</ul></div>` : ''}
          ${d.questions?.length ? `<div class="sum-sec"><h4>🎯 Câu hỏi tự kiểm tra</h4>
            <ul class="sum-list">${d.questions.map((q) => `<li>${esc(q)}</li>`).join('')}</ul></div>` : ''}`;

        const playCustomSegments = async (btn, idleLabel, items) => {
          // items: [{text, voice, pauseMs}]
          P.pauseSilently();
          if (!previewAudio) { previewAudio = new Audio(); previewAudio.playsInline = true; }
          if (!previewAudio.paused && previewAudio._activeBtn === btn) {
            previewAudio.pause(); previewAudio._activeBtn = null;
            btn.textContent = idleLabel;
            return;
          }
          try { previewAudio.src = SILENT_URL; const p = previewAudio.play(); p && p.catch(() => {}); } catch (_) { /* */ }
          btn.disabled = true; const orig = idleLabel; btn.textContent = 'Đang tạo âm thanh...';
          try {
            const sem = 4;
            const bufs = new Array(items.length);
            let cur = 0;
            const worker = async () => {
              while (cur < items.length) {
                const idx = cur++;
                const it = items[idx];
                const r = await API.req('/api/tts', { json: { text: it.text, voice: it.voice, tone: S.tone || 'normal', fallback: true } });
                bufs[idx] = await r.arrayBuffer();
              }
            };
            await Promise.all(Array.from({ length: Math.min(sem, items.length) }, () => worker()));
            const parts = [], meta = [];
            for (let idx = 0; idx < bufs.length; idx++) {
              const p = MP3.clean(bufs[idx]);
              parts.push(p.bytes); meta.push({ len: p.bytes.length, dur: p.dur, frames: p.frames });
              const gap = items[idx].pauseMs || 450;
              if (gap > 0 && idx < bufs.length - 1) {
                const s = MP3.silence(gap, p.br);
                parts.push(s.bytes); meta.push({ len: s.bytes.length, dur: s.dur, frames: s.frames });
              }
            }
            parts.unshift(MP3.xing(meta));
            previewAudio.src = URL.createObjectURL(new Blob(parts, { type: 'audio/mpeg' }));
            previewAudio.playbackRate = S.speed;
            previewAudio._activeBtn = btn;
            previewAudio.onended = () => { previewAudio._activeBtn = null; btn.textContent = orig; };
            await previewAudio.play();
            btn.textContent = '⏸ Tạm dừng';
          } catch (ex) {
            toast(ex.message);
            btn.textContent = orig;
          } finally { btn.disabled = false; }
        };

        const spBtn = box.querySelector('#sum-speak');
        if (spBtn) spBtn.onclick = () => {
          const chunks = (d.spoken_text || '').match(/.{1,520}(?:[.!?…]|$)/g) || [d.spoken_text];
          playCustomSegments(spBtn, '▶ Nghe tóm tắt (~1′)', chunks.slice(0, 7).map((t) => ({ text: t.trim(), voice: serverVoice(), pauseMs: 350 })));
        };

        const podBtn = box.querySelector('#sum-pod');
        if (podBtn) podBtn.onclick = () => {
          const vs = CONFIG.voices || [];
          const male = vs.some((v) => v.id === 'vn:Anh Khôi') ? 'vn:Anh Khôi' : serverVoice();
          const fem = vs.some((v) => v.id === 'vn:Mỹ Duyên') ? 'vn:Mỹ Duyên' : serverVoice();
          const turns = (d.dialogue || []).map((t) => ({
            text: t.text,
            voice: t.role === 'host' ? male : fem,
            pauseMs: 650,
          }));
          if (!turns.length) return toast('Phần này quá ngắn để tạo tọa đàm');
          playCustomSegments(podBtn, '🎙️ Tọa đàm 2 người', turns);
        };

        const qzBtn = box.querySelector('#sum-quiz');
        if (qzBtn) qzBtn.onclick = () => {
          const vs = CONFIG.voices || [];
          const male = vs.some((v) => v.id === 'vn:Anh Khôi') ? 'vn:Anh Khôi' : serverVoice();
          const fem = vs.some((v) => v.id === 'vn:Mỹ Duyên') ? 'vn:Mỹ Duyên' : serverVoice();
          const seq = [];
          for (const cItem of (d.quiz_cards || [])) {
            seq.push({ text: cItem.q + ' Bạn có 5 giây để tự nhẩm câu trả lời.', voice: male, pauseMs: 5000 });
            seq.push({ text: 'Đáp án trọng tâm là: ' + cItem.a, voice: fem, pauseMs: 1100 });
          }
          if (!seq.length) return toast('Chưa có câu hỏi vấn đáp cho phần này');
          playCustomSegments(qzBtn, '🧠 Vấn đáp tự nhẩm', seq);
        };

        const dxBtn = box.querySelector('#sum-docx');
        if (dxBtn) dxBtn.onclick = () => Bookmarks.exportDocx('all', d);

        const svBtn = box.querySelector('#sum-save');
        if (svBtn) svBtn.onclick = async () => {
          svBtn.disabled = true;
          const lines = [
            d.title,
            ...(d.points || []).map((p, idx) => `${idx + 1}. ${p}`),
            ...(d.metrics?.length ? ['Các số liệu và mốc quan trọng:', ...d.metrics] : []),
          ].join('\n\n');
          try {
            const r = await API.json('/api/extract-text', { json: { title: `Tóm tắt: ${d.title}`.slice(0, 200), text: lines } });
            await Library.saveFromServer(r.meta, r.doc);
            toast('➕ Đã lưu bản tóm tắt thành 1 bài riêng trong thư viện');
          } catch (ex) { toast(ex.message); svBtn.disabled = false; }
        };

        const cpBtn = box.querySelector('#sum-copy');
        if (cpBtn) cpBtn.onclick = async () => {
          const txt = [
            `TÓM TẮT: ${d.title}`,
            ...(d.points || []).map((p, i) => `${i + 1}. ${p}`),
            ...(d.metrics?.length ? ['\nSỐ LIỆU & MỐC QUAN TRỌNG:', ...d.metrics.map((m) => `- ${m}`)] : []),
          ].join('\n');
          try { await navigator.clipboard.writeText(txt); toast('📋 Đã sao chép bản tóm tắt'); } catch (_) { toast('Không sao chép được'); }
        };
      } catch (ex) {
        box.innerHTML = `<p class="err">Không tạo được tóm tắt: ${esc(ex.message)}</p>`;
      }
    };

    body.addEventListener('click', (e) => {
      const sc = e.target.closest('[data-sum-sc]'); if (!sc) return;
      scope = sc.dataset.sumSc;
      body.querySelectorAll('[data-sum-sc]').forEach((x) => x.classList.toggle('sel', x === sc));
      if (previewAudio) { previewAudio.pause(); previewAudio._sumPlaying = false; }
      load();
    });
    load();
  },
};
$('#rd-sum').onclick = () => Summarizer.open();

const Scanner = {
  pages: [], // [{blob, url}]
  async compressImage(file) {
    // Đổi HEIC/ảnh lớn 48 MP của điện thoại thành JPEG gọn nét <= 2000px (tự xoay đúng chiều EXIF)
    return new Promise((resolve) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        URL.revokeObjectURL(url);
        let w = img.naturalWidth || 1200, h = img.naturalHeight || 1600;
        const maxSide = 2000;
        if (Math.max(w, h) > maxSide) { const f = maxSide / Math.max(w, h); w = Math.round(w * f); h = Math.round(h * f); }
        const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
        const g = cv.getContext('2d');
        g.drawImage(img, 0, 0, w, h);
        cv.toBlob((blob) => resolve(blob || file), 'image/jpeg', 0.86);
      };
      img.onerror = () => { URL.revokeObjectURL(url); resolve(file); };
      img.src = url;
    });
  },
  clear() {
    for (const p of this.pages) URL.revokeObjectURL(p.url);
    this.pages = [];
  },
  open() {
    this.clear();
    const today = new Date().toLocaleDateString('vi-VN');
    const body = Sheet.open('📷 Chụp nhiều trang sách giấy', `
      <p class="note" style="margin-top:2px">Chụp liên tiếp từng trang sách/văn bản giấy. Ứng dụng tự làm nét nền giấy và ghép thành 1 cuốn sách có mục lục từng trang.</p>
      <div class="field">
        <label>Tên tài liệu</label>
        <input type="text" id="sc-title" placeholder="Ví dụ: Tài liệu họp ngày ${today}">
      </div>
      <div class="row-btns">
        <label class="btn primary">
          <svg><use href="#i-camera"/></svg> Chụp trang tiếp
          <input type="file" id="sc-cam" accept="image/*" capture="environment" hidden>
        </label>
        <label class="btn ghost">
          🖼 Chọn nhiều ảnh
          <input type="file" id="sc-gal" accept="image/*" multiple hidden>
        </label>
      </div>
      <div id="sc-grid" class="scan-grid"></div>
      <div id="sc-status" class="job-card" hidden><div class="job-msg"></div><div class="pbar"><i></i></div></div>
      <button class="btn primary block" id="sc-go" style="margin-top:10px" disabled>✨ Nhận dạng & Ghép thành sách</button>`,
      () => this.clear());

    const grid = body.querySelector('#sc-grid'), goBtn = body.querySelector('#sc-go');
    const render = () => {
      goBtn.disabled = this.pages.length === 0;
      goBtn.textContent = this.pages.length
        ? `✨ Nhận dạng & Ghép ${this.pages.length} trang thành sách`
        : '✨ Nhận dạng & Ghép thành sách';
      grid.innerHTML = this.pages.map((p, idx) => `
        <div class="scan-card">
          <img src="${p.url}" alt="Trang ${idx + 1}">
          <span class="scan-num">Trang ${idx + 1}</span>
          <div class="scan-acts">
            <button type="button" data-sc-mv="${idx}:-1" ${idx === 0 ? 'disabled' : ''}>←</button>
            <button type="button" data-sc-mv="${idx}:1" ${idx === this.pages.length - 1 ? 'disabled' : ''}>→</button>
            <button type="button" data-sc-rm="${idx}">✕</button>
          </div>
        </div>`).join('');
    };
    const addFiles = async (files) => {
      for (const f of [...files].slice(0, 50 - this.pages.length)) {
        const blob = await this.compressImage(f);
        this.pages.push({ blob, url: URL.createObjectURL(blob) });
        render();
      }
    };
    body.querySelector('#sc-cam').onchange = (e) => { if (e.target.files?.length) addFiles(e.target.files); e.target.value = ''; };
    body.querySelector('#sc-gal').onchange = (e) => { if (e.target.files?.length) addFiles(e.target.files); e.target.value = ''; };
    grid.onclick = (e) => {
      const rm = e.target.closest('[data-sc-rm]');
      if (rm) {
        const idx = +rm.dataset.scRm;
        URL.revokeObjectURL(this.pages[idx].url);
        this.pages.splice(idx, 1);
        render();
        return;
      }
      const mv = e.target.closest('[data-sc-mv]');
      if (mv) {
        const [idx, dir] = mv.dataset.scMv.split(':').map(Number);
        const to = idx + dir;
        if (to >= 0 && to < this.pages.length) {
          [this.pages[idx], this.pages[to]] = [this.pages[to], this.pages[idx]];
          render();
        }
      }
    };
    goBtn.onclick = async () => {
      if (!this.pages.length) return;
      goBtn.disabled = true;
      const st = body.querySelector('#sc-status'), msg = st.querySelector('.job-msg'), bar = st.querySelector('i');
      st.hidden = false; msg.textContent = 'Đang gửi ảnh trang sách lên máy chủ...';
      const fd = new FormData();
      const title = body.querySelector('#sc-title').value.trim() || `Sách chụp (${this.pages.length} trang)`;
      fd.append('title', title);
      this.pages.forEach((p, idx) => fd.append('files', p.blob, `page-${idx + 1}.jpg`));
      try {
        const { job_id } = await API.json('/api/extract-images', { body: fd });
        const job = await pollJob(job_id, (j) => { bar.style.width = Math.round(j.progress * 100) + '%'; msg.textContent = j.message; });
        const id = await Library.saveFromServer(job.result.meta, job.result.doc);
        Sheet.close();
        await Library.render();
        Reader.open(id);
      } catch (ex) {
        msg.textContent = '❌ ' + ex.message;
        goBtn.disabled = false;
      }
    };
  },
};
$('#btn-scan').onclick = () => Scanner.open();

const Stats = {
  data: { goal_min: 30, days: {} },
  unsentSec: 0,
  storageKey() { return IS_CONGCU ? ('nt_cc_stats_' + (API.uid || 'congcu')) : 'nt_stats'; },
  loadLocal() {
    this.data = Object.assign({ goal_min: 30, days: {} }, JSON.parse(localStorage.getItem(this.storageKey()) || '{}'));
    this.unsentSec = 0;
  },
  todayKey(d = new Date()) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  },
  saveLocal() { localStorage.setItem(this.storageKey(), JSON.stringify(this.data)); },
  async pull() {
    if (API.role === 'guest') { this.renderBanner(); return; }
    try {
      const r = await API.json('/api/stats', { noAuthRedirect: true });
      if (r && r.days) {
        this.data.goal_min = r.goal_min || this.data.goal_min || 30;
        for (const [k, v] of Object.entries(r.days)) {
          this.data.days[k] = Math.max(this.data.days[k] || 0, v || 0);
        }
        this.saveLocal();
        this.renderBanner();
      }
    } catch (_) { /* */ }
  },
  tick() {
    const active = P.playing && (isDevice() ? (Device.ok && speechSynthesis.speaking) : (!audio.paused && audio.readyState >= 2 && audio.src !== SILENT_URL));
    if (!active) return;
    const day = this.todayKey();
    this.data.days[day] = (this.data.days[day] || 0) + 1;
    this.unsentSec++;
    if (this.unsentSec % 10 === 0) {
      this.saveLocal();
      if (!$('#view-library').hidden) this.renderBanner();
    }
    if (this.unsentSec >= 30) this.flush();
  },
  flush() {
    if (this.unsentSec <= 0) return;
    const add = this.unsentSec;
    this.unsentSec = 0;
    this.saveLocal();
    if (API.role === 'guest') return;
    const day = this.todayKey();
    API.json('/api/stats', { json: { day, add_sec: add }, noAuthRedirect: true }).then((r) => {
      if (r?.days) {
        for (const [k, v] of Object.entries(r.days)) this.data.days[k] = Math.max(this.data.days[k] || 0, v || 0);
        this.saveLocal();
      }
    }).catch(() => { this.unsentSec += add; });
  },
  streak() {
    let cnt = 0;
    const d = new Date();
    // Tính chuỗi ngày liên tiếp có nghe (>= 1 phút); nếu hôm nay chưa nghe thì vẫn giữ chuỗi từ hôm qua
    if ((this.data.days[this.todayKey(d)] || 0) < 60) d.setDate(d.getDate() - 1);
    for (let i = 0; i < 365; i++) {
      if ((this.data.days[this.todayKey(d)] || 0) >= 60) { cnt++; d.setDate(d.getDate() - 1); }
      else break;
    }
    return cnt;
  },
  renderBanner() {
    const el = $('#goal-bar');
    if (!el) return;
    const todaySec = this.data.days[this.todayKey()] || 0;
    const goalMin = this.data.goal_min || 30;
    const todayMin = Math.floor(todaySec / 60);
    const pct = Math.min(100, Math.round((todaySec / (goalMin * 60)) * 100));
    const st = this.streak();
    const totalSec = Object.values(this.data.days).reduce((a, b) => a + (b || 0), 0);
    el.hidden = totalSec === 0 && !DB.db;
    el.innerHTML = `
      <div class="goal-top">
        <span>🎯 Mục tiêu hôm nay: <b>${todayMin} / ${goalMin} phút</b> ${pct >= 100 ? '🎉' : ''}</span>
        <span class="goal-streak">${st > 0 ? `🔥 ${st} ngày liên tiếp` : '📊 Xem thống kê'}</span>
      </div>
      <div class="pbar"><i style="width:${pct}%"></i></div>`;
  },
  async open() {
    await this.pull();
    const goalMin = this.data.goal_min || 30;
    const todaySec = this.data.days[this.todayKey()] || 0;
    const totalSec = Object.values(this.data.days).reduce((a, b) => a + (b || 0), 0);
    const st = this.streak();
    const days7 = [];
    const dow = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
    for (let i = 6; i >= 0; i--) {
      const d = new Date(); d.setDate(d.getDate() - i);
      const k = this.todayKey(d), sec = this.data.days[k] || 0;
      days7.push({ lbl: i === 0 ? 'Nay' : dow[d.getDay()], min: Math.round(sec / 60), sec });
    }
    const maxMin = Math.max(goalMin, ...days7.map((x) => x.min), 10);

    // Dự báo số ngày hoàn thành các sách đang nghe dở
    const docs = DB.db ? await DB.all('docs') : [];
    const inProg = docs.filter((d) => !d.finished && (d.chars || 0) > 5000).slice(0, 4);
    const forecastHtml = inProg.length ? `<div class="sum-sec"><h4>📚 Dự báo hoàn thành (với ${goalMin} phút/ngày)</h4>
      ${inProg.map((d) => {
        const doneRatio = d.segCount ? (d.pos || 0) / Math.max(1, d.segCount) : 0;
        const remMin = Math.max(1, Math.round(((d.chars || 0) * (1 - doneRatio)) / CHARS_PER_SEC / S.speed / 60));
        const remDays = Math.max(1, Math.ceil(remMin / goalMin));
        return `<div class="sum-chip"><b>${esc(d.title.slice(0, 70))}</b><br>Còn ~${fmtDur(remMin * 60)} → khoảng <b>${remDays} ngày</b> nữa nghe xong</div>`;
      }).join('')}</div>` : '';

    const goals = [15, 30, 45, 60, 90];
    const body = Sheet.open('📊 Thống kê & Mục tiêu đọc sách', `
      <div class="stat-grid">
        <div class="stat-box"><b>${Math.floor(todaySec / 60)}′</b><span>Hôm nay</span></div>
        <div class="stat-box"><b>🔥 ${st}</b><span>Ngày liên tiếp</span></div>
        <div class="stat-box"><b>${(totalSec / 3600).toFixed(1)}h</b><span>Tổng đã nghe</span></div>
      </div>
      <div class="field"><label>7 ngày gần đây (phút)</label>
        <div class="week-bars">${days7.map((x) => {
          const h = Math.max(6, Math.round((x.min / maxMin) * 74));
          return `<div class="w-col"><span class="w-val">${x.min || ''}</span>
            <div class="w-bar ${x.min >= goalMin ? 'done' : ''}" style="height:${h}px"></div>
            <span class="w-lbl">${x.lbl}</span></div>`;
        }).join('')}</div>
      </div>
      <div class="field"><label>Đặt mục tiêu nghe mỗi ngày</label>
        <div class="seg-ctl">${goals.map((g) => `<button data-goal="${g}" class="${g === goalMin ? 'sel' : ''}">${g}′</button>`).join('')}</div>
      </div>
      ${forecastHtml}`);

    body.addEventListener('click', async (e) => {
      const gb = e.target.closest('[data-goal]'); if (!gb) return;
      const g = +gb.dataset.goal;
      this.data.goal_min = g; this.saveLocal(); this.renderBanner();
      body.querySelectorAll('[data-goal]').forEach((x) => x.classList.toggle('sel', x === gb));
      try { await API.json('/api/stats', { json: { goal_min: g } }); } catch (_) { /* */ }
      toast(`🎯 Đã đặt mục tiêu ${g} phút/ngày`);
    });
  },
};
    $('#lib-stats').onclick = () => Stats.open();
$('#goal-bar').onclick = () => Stats.open();
Stats.loadLocal();

/* ---------- ⚖️ Cổng Chính sách, Luật & Văn bản Đảng + Tự động cập nhật ---------- */
const PolicyHub = {
  kind: 'new',
  cfg: null,
  cfgOpen: false,
  open() {
    const tabs = [
      ['new', '🔥 Mới nhất'],
      ['party', '🚩 Văn bản Đảng'],
      ['na', '🏛️ Quốc hội · Luật'],
      ['gov', '🏢 Chính phủ · NĐ'],
      ['newpoints', '✨ Điểm mới hiệu lực'],
    ];
    const body = Sheet.open('⚖️ Văn bản Đảng · Quốc hội · Chính phủ', `
      <div id="pol-auto" class="autosync-box">
        <div class="note">Đang kiểm tra chế độ tự động cập nhật văn bản mới...</div>
      </div>
      <form id="pol-form" class="lib-toolbar" style="margin-bottom:8px">
        <div class="search-box">
          <svg><use href="#i-search"/></svg>
          <input id="pol-q" type="text" placeholder="Tìm Nghị quyết TW, Luật, Nghị định, đất đai, thuế..." autocomplete="off">
        </div>
        <button class="btn primary" type="submit" style="padding:10px 14px">Tìm</button>
      </form>
      <div class="shelves" id="pol-tabs">
        ${tabs.map(([k, l]) => `<button type="button" class="shelf-chip ${k === this.kind ? 'on' : ''}" data-pkind="${k}">${l}</button>`).join('')}
      </div>
      <div id="pol-list" class="search-list"><p class="note">Đang lấy văn bản mới nhất...</p></div>`);

    const autoBox = body.querySelector('#pol-auto');
    const listEl = body.querySelector('#pol-list'), qIn = body.querySelector('#pol-q');
    let curItems = [];

    const srcLabels = { party: '🚩 Đảng', na: '🏛️ Quốc hội', gov: '🏢 Chính phủ' };
    const renderAutoBox = () => {
      const c = this.cfg;
      if (!c) return;
      if (c.guest_or_space || API.role !== 'owner') {
        autoBox.innerHTML = `<div class="note" style="margin:0;font-size:12.8px">💡 Chọn bất kỳ văn bản mới của <b>🚩 Đảng · 🏛️ Quốc hội · 🏢 Chính phủ</b> bên dưới để tải thẳng vào <b>kho sách riêng của bạn</b> và nghe ngay.</div>`;
        return;
      }
      const srcs = (c.sources || []).map((s) => srcLabels[s] || s);
      const lastTxt = c.last_check
        ? `Kiểm tra gần nhất: ${fmtDate(c.last_check)} (${new Date(c.last_check).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })})`
        : 'Chưa chạy đợt tự động nào';
      autoBox.innerHTML = `
        <div class="autosync-top">
          <div class="autosync-status">
            <span class="autosync-dot ${c.enabled ? '' : 'off'}"></span>
            <span>Tự động cập nhật: <b>${c.enabled ? 'ĐANG BẬT' : 'ĐANG TẮT'}</b></span>
          </div>
          <div style="display:flex;gap:6px">
            <button type="button" class="series-play" id="pol-sync-now" ${c.running ? 'disabled' : ''}>${c.running ? '⏳ Đang quét...' : '🔄 Cập nhật ngay'}</button>
            <button type="button" class="series-tog" id="pol-cfg-tog">⚙️ ${this.cfgOpen ? 'Đóng' : 'Cài đặt'}</button>
          </div>
        </div>
        <div class="note" style="margin:0;font-size:12.4px">
          Nguồn theo dõi: <b>${srcs.length ? srcs.join(' · ') : 'Chưa chọn nguồn'}</b> · Chu kỳ: <b>${c.interval_hours} giờ/lần</b> · ${lastTxt}${c.auto_doc_count ? ` · Đã nạp tự động <b>${c.auto_doc_count}</b> văn bản` : ''}
        </div>
        ${this.cfgOpen ? `<div class="autosync-cfg">
          <div>
            <div style="font-size:12.8px;font-weight:700;margin-bottom:6px">Chế độ tự động nạp về Kho sách</div>
            <div class="seg-ctl">
              <button type="button" data-ap-en="1" class="${c.enabled ? 'sel' : ''}">Bật tự động</button>
              <button type="button" data-ap-en="0" class="${!c.enabled ? 'sel' : ''}">Tắt</button>
            </div>
          </div>
          <div>
            <div style="font-size:12.8px;font-weight:700;margin-bottom:6px">Chọn cơ quan ban hành cần tự động lấy văn bản mới</div>
            <div class="src-checks">
              ${[['party', '🚩 Đảng (BCT · BBT · TW)'], ['na', '🏛️ Quốc hội (Luật · NQ)'], ['gov', '🏢 Chính phủ (NĐ · QĐ)']].map(([k, lbl]) =>
                `<button type="button" class="src-pill ${(c.sources || []).includes(k) ? 'on' : ''}" data-ap-src="${k}">${lbl}</button>`).join('')}
            </div>
          </div>
          <div>
            <div style="font-size:12.8px;font-weight:700;margin-bottom:6px">Phạm vi lọc văn bản</div>
            <div class="seg-ctl">
              <button type="button" data-ap-sc="official" class="${c.scope === 'official' ? 'sel' : ''}">Văn bản số hiệu & Toàn văn</button>
              <button type="button" data-ap-sc="full" class="${c.scope === 'full' ? 'sel' : ''}">Chỉ bản TOÀN VĂN</button>
              <button type="button" data-ap-sc="all" class="${c.scope === 'all' ? 'sel' : ''}">Mọi chính sách</button>
            </div>
          </div>
          <div>
            <div style="font-size:12.8px;font-weight:700;margin-bottom:6px">Chu kỳ tự kiểm tra ngầm</div>
            <div class="seg-ctl">
              ${[3, 6, 12, 24].map((h) => `<button type="button" data-ap-hr="${h}" class="${c.interval_hours === h ? 'sel' : ''}">${h === 24 ? 'Mỗi ngày' : h + ' giờ'}</button>`).join('')}
            </div>
          </div>
          <div>
            <div style="font-size:12.8px;font-weight:700;margin-bottom:6px">Tổ chức trong Tủ Nghị quyết · Pháp luật</div>
            <div class="seg-ctl">
              <button type="button" data-ap-grp="1" class="${c.auto_group_series ? 'sel' : ''}">Gom gọn 3 Hồ sơ (Đảng / QH / CP)</button>
              <button type="button" data-ap-grp="0" class="${!c.auto_group_series ? 'sel' : ''}">Để rời từng bài</button>
            </div>
          </div>
        </div>` : ''}`;
    };

    const loadAutoCfg = async () => {
      try {
        this.cfg = await API.json('/api/auto-policy');
        renderAutoBox();
      } catch (_) {
        autoBox.hidden = true;
      }
    };

    const saveAutoPatch = async (patch) => {
      try {
        this.cfg = await API.json('/api/auto-policy', { method: 'PUT', json: patch });
        renderAutoBox();
        toast('✅ Đã lưu cài đặt tự động cập nhật văn bản');
      } catch (ex) { toast(ex.message); }
    };

    autoBox.onclick = async (e) => {
      if (e.target.closest('#pol-cfg-tog')) {
        this.cfgOpen = !this.cfgOpen;
        renderAutoBox();
        return;
      }
      const syncBtn = e.target.closest('#pol-sync-now');
      if (syncBtn) {
        syncBtn.disabled = true; syncBtn.textContent = '⏳ Đang quét 3 nguồn...';
        try {
          const r = await API.json('/api/auto-policy/sync', { json: { max_items: 4 } });
          this.cfg = r.config;
          await Sync.pull();
          await Library.render();
          renderAutoBox();
          const n = (r.added || []).length;
          toast(n > 0 ? `🆕 Đã tự động nạp ${n} văn bản mới của Đảng / Quốc hội / Chính phủ vào kho!` : '✔ Kho sách đã có đầy đủ các văn bản mới nhất', 4800);
        } catch (ex) {
          toast(ex.message);
          syncBtn.disabled = false; syncBtn.textContent = '🔄 Cập nhật ngay';
        }
        return;
      }
      const en = e.target.closest('[data-ap-en]');
      if (en) return saveAutoPatch({ enabled: en.dataset.apEn === '1' });
      const src = e.target.closest('[data-ap-src]');
      if (src) {
        const k = src.dataset.apSrc;
        const cur = new Set(this.cfg?.sources || []);
        if (cur.has(k)) cur.delete(k); else cur.add(k);
        return saveAutoPatch({ sources: [...cur] });
      }
      const sc = e.target.closest('[data-ap-sc]');
      if (sc) return saveAutoPatch({ scope: sc.dataset.apSc });
      const hr = e.target.closest('[data-ap-hr]');
      if (hr) return saveAutoPatch({ interval_hours: +hr.dataset.apHr });
      const grp = e.target.closest('[data-ap-grp]');
      if (grp) return saveAutoPatch({ auto_group_series: grp.dataset.apGrp === '1' });
    };

    const load = async (q = '') => {
      listEl.innerHTML = '<p class="note">Đang tải danh sách văn bản chính thống...</p>';
      try {
        const url = q ? `/api/policies?q=${encodeURIComponent(q)}` : `/api/policies?kind=${encodeURIComponent(this.kind)}`;
        const r = await API.json(url);
        curItems = r.items || [];
        if (!curItems.length) {
          listEl.innerHTML = '<div class="empty"><p>Không tìm thấy văn bản phù hợp. Hãy thử từ khoá ngắn hơn (ví dụ: Luật Đấu thầu, Nghị quyết 80, Bộ Chính trị).</p></div>';
          return;
        }
        listEl.innerHTML = curItems.map((it, idx) => {
          const issIcon = it.issuer === 'party' ? '🚩' : (it.issuer === 'na' ? '🏛️' : '🏢');
          return `<div class="policy-card">
            <div class="policy-head">
              <span class="p-badge ${it.full ? 'full' : ''}">${issIcon} ${esc(it.badge || 'VĂN BẢN')}</span>
              <span>${esc([it.code, it.date].filter(Boolean).join(' · '))}</span>
            </div>
            <div class="policy-title">${esc(it.title)}</div>
            ${it.desc ? `<div class="policy-desc">${esc(it.desc)}</div>` : ''}
            <div class="row-btns" style="margin-top:4px">
              <button type="button" class="btn primary" data-pol-listen="${idx}" style="padding:9px 12px;font-size:14px">🎧 Tải về kho sách & Nghe ngay</button>
            </div>
          </div>`;
        }).join('');
      } catch (e) {
        listEl.innerHTML = `<p class="err">Không kết nối được nguồn văn bản: ${esc(e.message)}</p>`;
      }
    };

    body.querySelector('#pol-form').onsubmit = (e) => {
      e.preventDefault();
      const q = qIn.value.trim();
      if (q) body.querySelectorAll('[data-pkind]').forEach((x) => x.classList.remove('sel', 'on'));
      load(q);
    };
    body.querySelector('#pol-tabs').onclick = (e) => {
      const b = e.target.closest('[data-pkind]'); if (!b) return;
      this.kind = b.dataset.pkind;
      qIn.value = '';
      body.querySelectorAll('[data-pkind]').forEach((x) => x.classList.toggle('on', x === b));
      load('');
    };
    listEl.onclick = async (e) => {
      const b = e.target.closest('[data-pol-listen]'); if (!b) return;
      const it = curItems[+b.dataset.polListen];
      if (!it) return;
      P.unlock();
      b.disabled = true; b.textContent = '⏳ Đang lấy toàn văn...';
      try {
        const { job_id } = await API.json('/api/extract-url', { json: { url: it.url } });
        const job = await pollJob(job_id, (j) => { b.textContent = '⏳ ' + j.message; });
        const id = await Library.saveFromServer(job.result.meta, job.result.doc);
        Sheet.close();
        await Library.render();
        await Reader.open(id);
        P.play();
      } catch (ex) {
        toast(ex.message, 5000);
        b.disabled = false;
        b.textContent = '🎧 Tải về kho sách & Nghe ngay';
      }
    };
    loadAutoCfg();
    load('');
  },
};
$('#btn-policies').onclick = () => PolicyHub.open();

/* ---------- ⚖️ So sánh điểm mới giữa 2 văn bản & 🔗 Chia sẻ chỉ-nghe & 🚗 Chế độ Lái xe ---------- */
const DocCompare = {
  async open(targetId) {
    const docs = DB.db ? await DB.all('docs') : [];
    const target = docs.find((d) => d.id === targetId);
    const others = docs.filter((d) => d.id !== targetId);
    if (!target || !others.length) return toast('Cần có ít nhất 2 tài liệu trong thư viện để đối chiếu điểm mới');
    const body = Sheet.open('⚖️ Đối chiếu điểm mới / sửa đổi', `
      <p class="note" style="margin-top:0">So sánh <b>"${esc(target.title)}"</b> với một văn bản gốc/cũ để tìm nhanh những nội dung, điều khoản mới được bổ sung hoặc thay đổi.</p>
      <div class="field">
        <label>Chọn văn bản gốc (hoặc bản cũ) để đối chiếu</label>
        <select id="cmp-base">${others.map((d) => `<option value="${esc(d.id)}">${esc(d.title)}</option>`).join('')}</select>
      </div>
      <button class="btn primary block" id="cmp-go">🔎 Phân tích điểm mới</button>
      <div id="cmp-res" style="margin-top:12px"></div>`);
    body.querySelector('#cmp-go').onclick = async (e) => {
      const btn = e.target; btn.disabled = true; btn.textContent = 'Đang đối chiếu...';
      const resBox = body.querySelector('#cmp-res');
      try {
        const baseId = body.querySelector('#cmp-base').value;
        let r;
        if (API.role === 'guest') {
          const bc = await DB.get('contents', baseId), tc = await DB.get('contents', targetId);
          const td = await DB.get('docs', targetId);
          if (!bc || !tc) throw new Error('Không tìm thấy nội dung tài liệu trên thiết bị này');
          const tokSet = (s) => new Set(foldVi(s).split(/[^a-z0-9]+/).filter((w) => w.length >= 2));
          const baseSets = (bc.paragraphs || []).map((p) => tokSet((p.s || []).join(' '))).filter((s) => s.size >= 4);
          const chapMap = new Map((tc.chapters || []).map((c) => [c.p, c.title]));
          let curChap = td?.title || 'Văn bản', segIdx = 0, sameCnt = 0;
          const newItems = [];
          for (let pi = 0; pi < (tc.paragraphs || []).length; pi++) {
            if (chapMap.has(pi)) curChap = chapMap.get(pi);
            const sents = tc.paragraphs[pi].s || [];
            const txt = sents.join(' ').trim();
            const ts = tokSet(txt);
            if (ts.size >= 5) {
              let best = 0;
              for (const bs of baseSets) {
                let inter = 0;
                for (const w of ts) if (bs.has(w)) inter++;
                const sim = inter / Math.max(ts.size, bs.size);
                if (sim > best) best = sim;
                if (best >= 0.72) break;
              }
              if (best >= 0.58) sameCnt++;
              else newItems.push({ seg: segIdx, chapter: curChap, novelty: Math.round((1 - best) * 100), text: txt.slice(0, 320) });
            }
            segIdx += sents.length;
          }
          newItems.sort((a, b) => b.novelty - a.novelty);
          const top = newItems.slice(0, 25);
          r = {
            new_count: newItems.length,
            same_count: sameCnt,
            new_items: top,
            spoken_text: `Phát hiện ${newItems.length} đoạn mới hoặc sửa đổi. ` + top.slice(0, 8).map((x, idx) => `Điểm mới ${idx + 1}, tại ${x.chapter}: ${x.text}`).join('. '),
          };
        } else {
          r = await API.json('/api/library/compare', { json: { base_id: baseId, target_id: targetId } });
        }
        resBox.innerHTML = `
          <div class="sum-chip">Phát hiện <b>${r.new_count} đoạn có nội dung mới / sửa đổi</b> (và ${r.same_count} đoạn tương đồng).</div>
          ${r.new_items?.length ? `<button class="btn primary block" id="cmp-listen" style="margin:8px 0">▶ Nghe AI đọc tổng hợp các điểm mới</button>
          <div class="search-list">${r.new_items.map((it) => `
            <button class="search-item" data-cmp-seg="${it.seg}">
              <div class="s-meta"><span>${esc(it.chapter)}</span><span>Mới ~${it.novelty}%</span></div>
              <div>${esc(it.text)}</div>
            </button>`).join('')}</div>` : '<p class="note">Hai văn bản có nội dung gần như trùng khớp.</p>'}`;
        const lBtn = resBox.querySelector('#cmp-listen');
        if (lBtn) lBtn.onclick = async () => {
          P.pauseSilently();
          if (!previewAudio) { previewAudio = new Audio(); previewAudio.playsInline = true; }
          try { previewAudio.src = SILENT_URL; const p = previewAudio.play(); p && p.catch(() => {}); } catch (_) { /* */ }
          lBtn.disabled = true; lBtn.textContent = 'Đang tạo giọng đọc điểm mới...';
          try {
            const chunks = (r.spoken_text || '').match(/.{1,520}(?:[.!?…]|$)/g) || [r.spoken_text.slice(0, 2600)];
            const abArr = await Promise.all(chunks.slice(0, 6).map((txt) =>
              API.req('/api/tts', { json: { text: txt.trim(), voice: serverVoice(), tone: S.tone || 'normal', fallback: true } }).then((x) => x.arrayBuffer())
            ));
            const parts = [], meta = [];
            for (const ab of abArr) { const p = MP3.clean(ab); parts.push(p.bytes); meta.push({ len: p.bytes.length, dur: p.dur, frames: p.frames }); }
            parts.unshift(MP3.xing(meta));
            previewAudio.src = URL.createObjectURL(new Blob(parts, { type: 'audio/mpeg' }));
            await previewAudio.play();
            lBtn.textContent = '🔊 Đang đọc tổng hợp điểm mới';
          } catch (ex) { toast(ex.message); lBtn.textContent = '▶ Nghe AI đọc tổng hợp các điểm mới'; }
          finally { lBtn.disabled = false; }
        };
        resBox.onclick = async (ev) => {
          const sb = ev.target.closest('[data-cmp-seg]'); if (!sb) return;
          const seg = +sb.dataset.cmpSeg;
          P.unlock();
          Sheet.close();
          if (Reader.meta?.id !== targetId) await Reader.open(targetId);
          P.jump(seg, true);
          P.play();
        };
      } catch (ex) { resBox.innerHTML = `<p class="err">${esc(ex.message)}</p>`; }
      finally { btn.disabled = false; btn.textContent = '🔎 Phân tích điểm mới'; }
    };
  },
};

const ShareDoc = {
  async share(docId, title) {
    try {
      const r = await API.json(`/api/share/${encodeURIComponent(docId)}`, { method: 'POST' });
      const url = `${location.origin}${location.pathname}#share=${encodeURIComponent(r.doc_id)}.${encodeURIComponent(r.sig)}`;
      if (navigator.share) {
        try { await navigator.share({ title: `Nghe tài liệu: ${title}`, text: `Mời bạn nghe văn bản "${title}":`, url }); return; }
        catch (_) { /* người dùng đóng bảng chia sẻ -> chép link */ }
      }
      await navigator.clipboard.writeText(url);
      toast('🔗 Đã sao chép link chia sẻ chỉ-nghe (gửi qua Zalo không lộ mật khẩu)', 5000);
    } catch (e) { toast('Không tạo được link chia sẻ: ' + e.message); }
  },
};

const DriveMode = {
  open() {
    $('#drive-view').hidden = false;
    this.sync();
  },
  close() { $('#drive-view').hidden = true; },
  sync() {
    const dv = $('#drive-view');
    if (!dv || dv.hidden) return;
    const c = P.chapterAt(P.cur);
    $('#drive-chap').textContent = c >= 0 ? P.chapters[c].title : (Reader.meta?.title || '');
    $('#drive-text').textContent = P.segs[P.cur]?.t || 'Chạm để bắt đầu nghe';
    $('#drive-play').textContent = P.playing ? '⏸ Tạm dừng' : '▶ Phát tiếp';
  },
};
$('#drive-close').onclick = () => DriveMode.close();
$('#drive-tap').onclick = () => { P.toggle(); DriveMode.sync(); };
$('#drive-play').onclick = () => { P.toggle(); DriveMode.sync(); };
$('#drive-rew').onclick = () => P.seek(-15);
$('#drive-fwd').onclick = () => P.seek(15);
$('#drive-prev').onclick = () => P.prev();
$('#drive-next').onclick = () => P.next();
$('#drive-bm').onclick = () => Bookmarks.quickToggle('yellow');

/* ---------- 🎁 Gửi riêng công cụ cho người khác & Kho tài khoản độc lập ---------- */
const ToolShare = {
  toolUrl() {
    const isLocal = /^(localhost|127\.0\.0\.1)$/i.test(location.hostname);
    const base = isLocal ? 'https://nghe-tai-lieu.onrender.com' : location.origin;
    return `${base}/congcu`;
  },
  renderSpaceBar() {
    const bar = $('#space-bar');
    if (!bar) return;
    if (!IS_CONGCU) {
      bar.hidden = true;
      bar.innerHTML = '';
      return;
    }
    bar.hidden = false;
    if (API.role === 'guest') {
      bar.innerHTML = `
        <div><b>👋 Công cụ dùng riêng (/congcu)</b> <span class="muted">· Kho tài liệu độc lập 100% trên thiết bị của bạn</span></div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button type="button" class="series-play" id="sp-bar-sync">🔐 Đồng bộ ĐT ↔ Máy tính</button>
          <button type="button" class="series-tog" id="sp-bar-login">Đăng nhập TK riêng</button>
        </div>`;
      bar.querySelector('#sp-bar-sync').onclick = () => this.openAccountSheet('reg');
      bar.querySelector('#sp-bar-login').onclick = () => this.openAccountSheet('login');
    } else {
      bar.innerHTML = `
        <div><b>👤 Kho riêng (/congcu): ${esc(API.userName || API.uid)}</b> <span class="muted">· Đang đồng bộ độc lập giữa các máy của bạn</span></div>
        <button type="button" class="series-tog" id="sp-bar-out">Đăng xuất TK riêng</button>`;
      bar.querySelector('#sp-bar-out').onclick = async () => {
        clearAuthSession();
        await ensureCongCuGuest();
        await Library.show();
        toast('Đã chuyển về kho riêng trên thiết bị này');
      };
    }
  },
  open() {
    const url = this.toolUrl();
    const body = Sheet.open('🎁 Gửi công cụ cho người khác dùng riêng', `
      <p class="note" style="margin-top:0">
        Hai đường link nay đã được <b>tách biệt hoàn toàn 100%</b>. Gửi đường link có chữ <b>/congcu</b> bên dưới cho người khác để họ dùng riêng:
      </p>
      <div class="share-url-box" id="tool-share-url">${esc(url)}</div>
      <div class="row-btns" style="margin-top:10px">
        <button type="button" class="btn primary" id="tool-copy-btn">📋 Sao chép link /congcu</button>
        <button type="button" class="btn ghost" id="tool-native-share">📲 Gửi qua Zalo / Tin nhắn</button>
      </div>
      ${!IS_CONGCU ? `<button type="button" class="btn primary-soft block" id="tool-test-tab" style="margin-top:8px">↗ Mở xem thử trang /congcu ở tab riêng (kho trống)</button>` : ''}
      <div class="sum-sec" style="margin-top:14px">
        <h4>🔒 Tách biệt 2 đường link tuyệt đối</h4>
        <div class="sum-chip">1️⃣ <b>Link của bạn (<code>/</code>):</b> Chỉ mở đúng kho tài liệu riêng của bạn (bảo vệ bằng mật khẩu của bạn).</div>
        <div class="sum-chip">2️⃣ <b>Link chia sẻ (<code>/congcu</code>):</b> Mở thẳng vào công cụ trống cho người nhận dùng ngay không cần mật khẩu — kể cả bạn mở cả 2 link cùng lúc trên 1 máy cũng tách rời hoàn toàn, không bao giờ vào chung!</div>
        <div class="sum-chip">3️⃣ <b>Không đụng chạm dữ liệu:</b> Người khác thêm hay xoá tài liệu bên <code>/congcu</code> tuyệt đối không liên quan đến kho của bạn.</div>
      </div>
      ${IS_CONGCU ? `<div class="field" style="margin-top:14px">
        <label>Đồng bộ trên trang /congcu</label>
        <button type="button" class="btn primary-soft block" id="tool-open-acc">
          ${API.role === 'guest' ? '🔐 Tạo tài khoản riêng để đồng bộ Điện thoại ↔ Máy tính' : `👤 Đang dùng tài khoản riêng: ${esc(API.userName)} · Đổi tài khoản`}
        </button>
      </div>` : ''}`);

    body.querySelector('#tool-copy-btn').onclick = async () => {
      try {
        await navigator.clipboard.writeText(url);
        toast('✅ Đã sao chép link /congcu! Bạn dán gửi qua Zalo cho người khác được ngay.', 4800);
      } catch (_) {
        toast('Hãy chạm giữ vào ô đường link để sao chép');
      }
    };
    body.querySelector('#tool-native-share').onclick = async () => {
      if (navigator.share) {
        try {
          await navigator.share({
            title: 'Công cụ Nghe Tài Liệu bằng giọng AI',
            text: 'Gửi bạn công cụ nghe đọc tài liệu Word, PDF, sách & văn bản pháp luật bằng giọng AI (kho riêng độc lập):',
            url,
          });
          return;
        } catch (_) { /* */ }
      }
      try {
        await navigator.clipboard.writeText(url);
        toast('✅ Đã sao chép link /congcu để bạn dán vào Zalo / Tin nhắn!', 4800);
      } catch (_) { /* */ }
    };
    const testTab = body.querySelector('#tool-test-tab');
    if (testTab) testTab.onclick = () => window.open('/congcu', '_blank');
    const accBtn = body.querySelector('#tool-open-acc');
    if (accBtn) accBtn.onclick = () => this.openAccountSheet(API.role === 'guest' ? 'reg' : 'login');
  },
  async migrateGuestDocsToAccount(guestDocsWithContent) {
    let moved = 0;
    for (const item of guestDocsWithContent) {
      try {
        await API.json('/api/library/import', {
          json: { meta: pick(item.meta, SERVER_FIELDS), content: { paragraphs: item.content.paragraphs, chapters: item.content.chapters || [] } },
        });
        moved++;
      } catch (_) { /* */ }
    }
    return moved;
  },
  openAccountSheet(defaultTab = 'reg') {
    let tab = defaultTab;
    const body = Sheet.open('🔐 Tài khoản kho sách riêng độc lập', `
      <p class="note" style="margin-top:0">Tạo một tài khoản miễn phí của riêng bạn để đồng bộ tài liệu và vị trí đang nghe giữa <b>điện thoại & máy tính của bạn</b> (tách biệt 100% với mọi người khác).</p>
      <div class="seg-ctl" id="sp-tabs">
        <button type="button" data-sptab="reg" class="${tab === 'reg' ? 'sel' : ''}">✨ Tạo tài khoản mới</button>
        <button type="button" data-sptab="login" class="${tab === 'login' ? 'sel' : ''}">🔑 Đã có tài khoản</button>
      </div>
      <form id="sp-form" style="display:grid;gap:10px;margin-top:12px">
        <input type="text" id="sp-user" placeholder="Tên tài khoản riêng (ví dụ: minhanh88)" minlength="2" maxlength="40" required autocomplete="username">
        <input type="password" id="sp-pw" placeholder="Mật khẩu riêng (từ 4 ký tự)" minlength="4" maxlength="120" required autocomplete="new-password">
        <button type="submit" class="btn primary block" id="sp-submit">${tab === 'reg' ? 'Tạo kho riêng & Đồng bộ ngay' : 'Đăng nhập kho riêng'}</button>
        <p id="sp-err" class="err" hidden style="margin:0"></p>
      </form>`);

    const subBtn = body.querySelector('#sp-submit'), errEl = body.querySelector('#sp-err');
    body.querySelector('#sp-tabs').onclick = (e) => {
      const b = e.target.closest('[data-sptab]'); if (!b) return;
      tab = b.dataset.sptab;
      body.querySelectorAll('[data-sptab]').forEach((x) => x.classList.toggle('sel', x === b));
      subBtn.textContent = tab === 'reg' ? 'Tạo kho riêng & Đồng bộ ngay' : 'Đăng nhập kho riêng';
      errEl.hidden = true;
    };
    body.querySelector('#sp-form').onsubmit = async (e) => {
      e.preventDefault();
      errEl.hidden = true;
      subBtn.disabled = true;
      const username = body.querySelector('#sp-user').value.trim();
      const password = body.querySelector('#sp-pw').value;

      // Nếu đang ở chế độ khách và đã lỡ tải sách lên máy này -> gom sẵn để chuyển sang tài khoản riêng mới!
      const guestItems = [];
      if (API.role === 'guest' && DB.db) {
        try {
          for (const m of await DB.all('docs')) {
            const c = await DB.get('contents', m.id);
            if (c?.paragraphs) guestItems.push({ meta: m, content: c });
          }
        } catch (_) { /* */ }
      }

      try {
        const ep = tab === 'reg' ? '/api/space/register' : '/api/space/login';
        const r = await API.json(ep, { json: { username, password }, noAuthRedirect: true });
        await setAuthSession(r);
        let moved = 0;
        if (guestItems.length) moved = await this.migrateGuestDocsToAccount(guestItems);
        Sheet.close();
        await Library.show();
        toast(moved > 0
          ? `🎉 Đã mở kho riêng "${r.name}" và chuyển ${moved} tài liệu vừa thêm vào tài khoản của bạn!`
          : `🎉 Đã vào kho sách riêng của "${r.name}"!`, 5000);
      } catch (ex) {
        errEl.textContent = ex.message;
        errEl.hidden = false;
      } finally {
        subBtn.disabled = false;
      }
    };
  },
};
$('#lib-share-tool').onclick = () => ToolShare.open();

/* ---------- cài đặt chung ---------- */
let installEvt = null;
window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); installEvt = e; });
$('#lib-settings').onclick = async () => {
  let storage = '';
  try {
    const est = await navigator.storage.estimate();
    storage = `Bộ nhớ đã dùng: ${(est.usage / 1048576).toFixed(1)} MB`;
  } catch (_) { /* */ }
  const isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent);
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  const modeDesc = API.role === 'guest'
    ? '🔒 <b>Kho riêng trên thiết bị này:</b> tài liệu bạn tải lên chỉ lưu trên máy của bạn, hoàn toàn độc lập với mọi người khác.'
    : API.role === 'user'
      ? `🔄 <b>Kho tài khoản riêng (${esc(API.userName)}):</b> đồng bộ độc lập giữa điện thoại và máy tính của riêng bạn.`
      : '🔄 <b>Đồng bộ kho chính:</b> tài liệu tải lên ở máy nào cũng hiện trên mọi máy của bạn và nghe tiếp đúng chỗ đang dở.';
  const body = Sheet.open('Cài đặt', `
    <div class="field"><label>Giọng đọc mặc định</label>${voiceOptionsHTML()}</div>
    <div class="field"><label>Khi giọng Microsoft đang bận</label>
      <div class="seg-ctl"><button data-pms="1" class="${S.preferMS ? 'sel' : ''}">Chờ giọng chuẩn</button>
      <button data-pms="0" class="${S.preferMS ? '' : 'sel'}">Dùng tạm Google</button></div>
      <p class="note">"Chờ giọng chuẩn": kiên nhẫn thử lại giọng Microsoft tự nhiên hơn, chỉ dùng Google khi thật sự cần.</p></div>
    <div class="field"><label>Giao diện</label>${themeCtl()}</div>
    <button class="btn primary-soft block" id="open-share-tool" style="margin:10px 0">🎁 Gửi công cụ cho người khác dùng riêng (không kèm tài liệu)</button>
    ${API.role === 'guest' ? '<button class="btn ghost block" id="open-space-acc" style="margin:8px 0">🔐 Tạo tài khoản riêng để đồng bộ ĐT ↔ Máy tính</button>' : ''}
    <button class="btn ghost block" id="open-dict" style="margin:10px 0">📖 Từ điển viết tắt & phát âm riêng</button>
    ${standalone ? '' : `<div class="field"><label>Cài như ứng dụng trên điện thoại</label>
      ${installEvt ? '<button class="btn primary block" id="do-install">Cài đặt ứng dụng</button>' :
        `<p class="note">${isIOS ? 'Trên iPhone: mở bằng <b>Safari</b> → bấm nút <b>Chia sẻ</b> (ô vuông có mũi tên) → <b>Thêm vào MH chính</b>.'
          : 'Trên Android: mở menu ⋮ của Chrome → <b>Thêm vào màn hình chính</b> / <b>Cài đặt ứng dụng</b>.'}</p>`}</div>`}
    <p class="note">${modeDesc}
      ${API.role !== 'guest' && CONFIG.persistent === false ? '<br>⚠️ Máy chủ chưa có nơi lưu bền vững: thư viện trên máy chủ có thể mất khi máy chủ khởi động lại (bản trên thiết bị vẫn còn).' : ''}</p>
    <p class="note">Bản sao tài liệu và âm thanh tải về được lưu trên thiết bị này. ${storage}</p>
    ${(IS_CONGCU ? API.role === 'user' : (CONFIG.password_required || API.token)) ? `<button class="btn ghost block" id="do-logout">${IS_CONGCU ? 'Đăng xuất tài khoản riêng' : 'Đăng xuất'}</button>` : ''}
    <p class="note" style="text-align:center;margin-top:16px">Nghe Tài Liệu v${esc(CONFIG.version || '')}</p>`);
  bindVoicePicker(body);
  bindThemeCtl(body);
  body.querySelector('#open-share-tool').onclick = () => ToolShare.open();
  const spAcc = body.querySelector('#open-space-acc');
  if (spAcc) spAcc.onclick = () => ToolShare.openAccountSheet('reg');
  body.querySelector('#open-dict').onclick = () => Pronounce.open();
  body.addEventListener('click', (e) => {
    const b = e.target.closest('[data-pms]'); if (!b) return;
    S.preferMS = b.dataset.pms === '1'; saveSettings();
    body.querySelectorAll('[data-pms]').forEach((x) => x.classList.toggle('sel', x === b));
  });
  const ib = body.querySelector('#do-install');
  if (ib) ib.onclick = async () => { installEvt.prompt(); await installEvt.userChoice; installEvt = null; Sheet.close(); };
  const lo = body.querySelector('#do-logout');
  if (lo) lo.onclick = async () => {
    clearAuthSession();
    Sheet.close();
    if (IS_CONGCU) { await ensureCongCuGuest(); await Library.show(); }
    else showLogin();
  };
};

/* ============================================================= BOOT */
(async function boot() {
  if (IS_CONGCU) {
    const brand = $('.brand');
    if (brand) brand.innerHTML = '<span class="brand-ico"><svg><use href="#i-headphones"/></svg></span>Nghe Tài Liệu <span class="badge dtype" style="margin-left:4px;font-size:11px">Dùng riêng</span>';
  }
  syncManifestForRole();
  Pronounce.loadLocal();
  try { await DB.open(API.uid); } catch (e) { toast('Trình duyệt không cho lưu dữ liệu (chế độ ẩn danh?)', 6000); }
  try { navigator.storage && navigator.storage.persist && navigator.storage.persist(); } catch (_) { /* */ }
  const cachedCfg = JSON.parse(localStorage.getItem('nt_config') || 'null');
  if (cachedCfg && Array.isArray(cachedCfg.voices) && cachedCfg.voices.length) CONFIG = cachedCfg;

  const applyVoiceConfig = () => {
    if (!S.vnMigrated && (CONFIG.default_voice || '').startsWith('vn:')) {
      S.voice = CONFIG.default_voice; S.vnMigrated = true; saveSettings();
    }
    if (!S.voice || (!S.voice.startsWith('dev:') && CONFIG.voices.length && !CONFIG.voices.some((v) => v.id === S.voice))) {
      S.voice = CONFIG.default_voice; saveSettings();
    }
    autoPickDeviceVoice();
    UI.voiceLabel?.();
  };

  // Nếu máy chủ Cloud đang thức dậy chậm (>4s) nhưng máy đã có dữ liệu lưu trước đó -> mở thư viện ngay, đồng bộ ngầm khi máy chủ thức dậy
  const cfgPromise = API.json('/api/config').then((c) => {
    CONFIG = c;
    localStorage.setItem('nt_config', JSON.stringify(c));
    applyVoiceConfig();
    return c;
  });
  let gotFreshCfg = false;
  try {
    const res = await Promise.race([
      cfgPromise.then(() => 'ok'),
      cachedCfg ? sleep(4000).then(() => 'slow') : new Promise(() => {}),
    ]);
    gotFreshCfg = res === 'ok';
  } catch (e) {
    if (!cachedCfg) toast('Không kết nối được máy chủ. Kiểm tra mạng rồi tải lại trang.', 8000);
  }
  if (!gotFreshCfg && cachedCfg) {
    toast('Đang đánh thức máy chủ giọng đọc ở chế độ nền...', 3500);
    cfgPromise.then(async () => {
      if (IS_CONGCU) {
        if (!API.token) await ensureCongCuGuest().catch(() => {});
        if (API.role === 'user' && await Sync.pull()) Library.render();
        return;
      }
      if (CONFIG.password_required && !API.token) return showLogin();
      if (await Sync.pull()) Library.render();
    }).catch(() => {});
  }
  applyVoiceConfig();

  // Nếu mở từ đường link chia sẻ chỉ-nghe 1 bài (#share=docId.sig) -> vào thẳng bài đọc
  const sh = location.hash.match(/^#share=([^.]+)\.([A-Za-z0-9_~-]+)$/);
  if (sh) {
    try {
      const r = await API.json(`/api/share/${encodeURIComponent(sh[1])}?s=${encodeURIComponent(sh[2])}`, { noAuthRedirect: true });
      return Reader.open(sh[1], { sig: sh[2], meta: r.meta, content: r.content });
    } catch (e) {
      toast(e.message || 'Link chia sẻ không hợp lệ', 6000);
    }
  }

  // NHÁNH 1: ĐƯỜNG DẪN CHIA SẺ (/congcu) — Tách rời tuyệt đối 100% khỏi kho chủ sở hữu, kể cả trên cùng trình duyệt!
  if (IS_CONGCU) {
    if (!API.token) {
      try {
        if (!gotFreshCfg) {
          toast('⏳ Đang mở công cụ nghe tài liệu riêng cho bạn (~vài giây)...', 6000);
          await cfgPromise;
        }
        await ensureCongCuGuest();
      } catch (e) {
        toast('Đang kết nối công cụ: ' + (e.message || ''), 5000);
      }
    } else if (gotFreshCfg) {
      try {
        const me = await API.json('/api/me', { noAuthRedirect: true });
        if (!me || me.role === 'owner') {
          await ensureCongCuGuest();
        } else if (me.role === 'user' && me.uid !== API.uid) {
          await setAuthSession({ token: API.token, uid: me.uid, role: 'user', name: me.name });
        }
      } catch (_) {
        await ensureCongCuGuest().catch(() => {});
      }
    }
    const mCc = location.hash.match(/^#doc=(.+)$/);
    if (mCc && DB.db) {
      if (gotFreshCfg && API.role === 'user') { await Sync.pull(); Stats.pull(); await Library.render(); }
      history.replaceState(null, '', '/congcu');
      history.pushState({ doc: mCc[1] }, '', '/congcu#doc=' + mCc[1]);
      return Reader.open(mCc[1]);
    }
    Stats.pull();
    Pronounce.pull();
    await Library.show();
    return;
  }

  // NHÁNH 2: ĐƯỜNG DẪN CHỦ KHO (/) — CHỈ mở kho tài liệu riêng của chủ sở hữu!
  if (CONFIG.password_required && !API.token) return showLogin();
  if (CONFIG.password_required && gotFreshCfg) {
    try {
      const me = await API.json('/api/me', { noAuthRedirect: true });
      if (!me || me.role !== 'owner') {
        clearAuthSession();
        return showLogin();
      }
    } catch (e) {
      if (/đăng nhập/i.test(e.message)) { clearAuthSession(); return showLogin(); }
    }
  }
  const m = location.hash.match(/^#doc=(.+)$/);
  if (m && DB.db) {
    if (gotFreshCfg) { await Sync.pull(); Stats.pull(); await Library.render(); }
    history.replaceState(null, '', location.pathname); history.pushState({ doc: m[1] }, '', '#doc=' + m[1]);
    return Reader.open(m[1]);
  }
  Stats.pull();
  Pronounce.pull();
  await Library.show();
})();

// Giữ kết nối máy chủ Cloud luôn ấm mỗi 3,5 phút khi ứng dụng đang mở hoặc đang phát âm thanh nền (kể cả khi khóa màn hình iPhone)
setInterval(() => {
  if ((!document.hidden || P.playing) && navigator.onLine) API.keepWarm();
}, 210000);

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
