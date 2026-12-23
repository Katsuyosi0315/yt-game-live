(() => {
  const $ = (s) => document.querySelector(s);
  const state = { tab: 'recent', q: '', game: null, sort: 'new', data: null, channels: {}, gamesDict: [], ads: [] };
  const CFG = Object.assign({ GA_MEASUREMENT_ID: '', AMAZON_TAG: '', AD_INTERVALS: [5, 6], AD_MIN_CARDS: 3 }, window.SITE_CONFIG || {});
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const norm = (s) => String(s ?? '').normalize('NFKC').toLowerCase();

  function fmtJst(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d)) return '';
    return d.toLocaleString('ja-JP', { timeZone: 'Asia/Tokyo', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }
  function elapsed(iso) {
    if (!iso) return '';
    const ms = Date.now() - new Date(iso).getTime();
    if (isNaN(ms) || ms < 0) return '';
    const m = Math.floor(ms / 60000);
    if (m < 60) return `${m}分`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}時間${m % 60}分`;
    return `${Math.floor(h / 24)}日${h % 24}時間`;
  }
  function until(iso) {
    if (!iso) return '';
    const ms = new Date(iso).getTime() - Date.now();
    if (isNaN(ms)) return '';
    if (ms < 0) return '開始予定時刻を過ぎています';
    const m = Math.floor(ms / 60000);
    if (m < 60) return `あと${m}分`;
    const h = Math.floor(m / 60);
    if (h < 24) return `あと${h}時間${m % 60}分`;
    return `あと${Math.floor(h / 24)}日`;
  }
  const fmtNum = (n) => (n == null ? '' : Number(n).toLocaleString('ja-JP'));

  const STATUS_LABEL = { live: '● 配信中', upcoming: '予定', ended: '配信終了', video: '動画', unknown: '状況不明' };

  function tabOf(it) {
    if (it.status === 'live') return 'live';
    if (it.status === 'upcoming') return 'upcoming';
    return 'recent';
  }

  // 検索語がゲームの別名（例: マイクラ）なら、そのゲームとして検出された項目にも一致させる
  function gamesForWord(w) {
    const res = [];
    for (const g of state.gamesDict) {
      if (norm(g.name).includes(w) || g.aliases.some((a) => { const na = norm(a).trim(); return na && (na.includes(w) || (w.length >= 3 && w.includes(na))); })) res.push(g.name);
    }
    return res;
  }
  function matchesQuery(it, q) {
    if (!q) return true;
    const words = norm(q).split(/\s+/).filter(Boolean);
    const hay = norm([it.title, it.channelName, (it.games || []).join(' '), it.description].join(' '));
    return words.every((w) => hay.includes(w) || gamesForWord(w).some((g) => (it.games || []).includes(g)));
  }

  function sortKeyTime(it) {
    const t = it.status === 'upcoming' ? it.scheduledStart : (it.startTime || it.publishedAt);
    return t ? new Date(t).getTime() : 0;
  }

  function viewersOf(it) {
    if (it.status === 'live' && it.viewers != null) return it.viewers;
    return null;
  }

  function sortItems(arr) {
    const a = arr.slice();
    if (state.sort === 'viewers_desc' || state.sort === 'viewers_asc') {
      const dir = state.sort === 'viewers_desc' ? -1 : 1;
      a.sort((x, y) => {
        const vx = viewersOf(x), vy = viewersOf(y);
        if (vx == null && vy == null) return sortKeyTime(y) - sortKeyTime(x);
        if (vx == null) return 1;
        if (vy == null) return -1;
        return (vx - vy) * dir || sortKeyTime(y) - sortKeyTime(x);
      });
    } else if (state.tab === 'upcoming') {
      a.sort((x, y) => sortKeyTime(x) - sortKeyTime(y)); // 予定は近い順
    } else {
      a.sort((x, y) => sortKeyTime(y) - sortKeyTime(x));
    }
    return a;
  }

  function card(it) {
    const ch = state.channels[it.channelId] || {};
    const sizeLabel = { large: '大手', mid: '中堅', small: '小規模' }[ch.size] || '';
    let info = '';
    if (it.status === 'live') {
      info = it.startTime ? `開始 ${fmtJst(it.startTime)}（${elapsed(it.startTime)}経過）` : '';
    } else if (it.status === 'upcoming') {
      info = it.scheduledStart ? `開始予定 ${fmtJst(it.scheduledStart)}（${until(it.scheduledStart)}）` : '開始予定時刻 未定';
    } else if (it.status === 'ended') {
      info = `配信終了 ${fmtJst(it.endTime || it.publishedAt)}` + (it.views ? ` ・ 再生 ${fmtNum(it.views)}` : '');
    } else {
      info = `${it.status === 'unknown' ? '投稿' : '投稿'} ${fmtJst(it.publishedAt)}` + (it.views ? ` ・ 再生 ${fmtNum(it.views)}` : '');
    }
    const viewers = it.status === 'live' && it.viewers != null ? `<span class="viewers">${fmtNum(it.viewers)} 人視聴中</span>` : '';
    const games = (it.games || []).map((g) => `<span data-game="${esc(g)}">${esc(g)}</span>`).join('');
    return `<div class="card">
      <a class="thumb" href="https://www.youtube.com/watch?v=${esc(it.videoId)}" target="_blank" rel="noopener">
        <img loading="lazy" src="${esc(it.thumbnail || `https://i.ytimg.com/vi/${it.videoId}/hqdefault.jpg`)}" alt="">
        <span class="badge ${esc(it.status)}">${STATUS_LABEL[it.status] || esc(it.status)}</span>${viewers}
      </a>
      <div class="body">
        <a class="title" href="https://www.youtube.com/watch?v=${esc(it.videoId)}" target="_blank" rel="noopener">${esc(it.title)}</a>
        <div class="ch"><a href="https://www.youtube.com/channel/${esc(it.channelId)}" target="_blank" rel="noopener">${esc(it.channelName)}</a>${sizeLabel ? `<span class="size">${sizeLabel}</span>` : ''}</div>
        <div class="info2">${esc(info)}</div>
        ${games ? `<div class="games">${games}</div>` : ''}
      </div>
    </div>`;
  }


  // ---------------- Google Analytics ----------------
  function initGA() {
    const id = String(CFG.GA_MEASUREMENT_ID || '').trim();
    if (!id) return;
    window.dataLayer = window.dataLayer || [];
    window.gtag = function () { window.dataLayer.push(arguments); };
    window.gtag('js', new Date());
    window.gtag('config', id);
    const s = document.createElement('script');
    s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(id);
    document.head.appendChild(s);
  }
  function track(name, params) {
    try { if (typeof window.gtag === 'function') window.gtag('event', name, params || {}); } catch (e) { /* ignore */ }
  }

  // ---------------- Amazon 広告 ----------------
  function amazonUrl(ad) {
    const tag = String(CFG.AMAZON_TAG || '').trim();
    let url = ad.asin
      ? `https://www.amazon.co.jp/dp/${encodeURIComponent(ad.asin)}`
      : `https://www.amazon.co.jp/s?k=${encodeURIComponent(ad.query || ad.title)}`;
    if (tag) url += (url.includes('?') ? '&' : '?') + 'tag=' + encodeURIComponent(tag);
    return url;
  }

  function hashStr(s) {
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  function seededShuffle(arr, seed) {
    const a = arr.slice();
    let x = seed || 1;
    const rnd = () => { x ^= x << 13; x ^= x >>> 17; x ^= x << 5; return ((x >>> 0) / 4294967296); };
    for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
    return a;
  }

  // 表示条件（タブ・検索・ゲーム・並び順）ごとに順番を固定した広告リスト。ゲーム絞り込み中は関連商品を優先。
  function adSequence() {
    const ads = state.ads || [];
    if (!ads.length) return [];
    const seed = hashStr([state.tab, state.q, state.game || '', state.sort].join('|'));
    let related = [], others = ads;
    if (state.game) {
      related = ads.filter((a) => (a.games || []).includes(state.game));
      others = ads.filter((a) => !(a.games || []).includes(state.game));
    }
    if (related.length) return seededShuffle(related, seed); // 関連商品があればそれだけを回す
    return seededShuffle(others, seed ^ 0x9e3779b9);
  }

  function shortName(ad) {
    let t = String(ad.title || '').replace(/【[^】]*】/g, '').replace(/[（(][^）)]*[）)]/g, ' ').trim();
    t = t.replace(/\s+/g, ' ').trim();
    return t.length > 26 ? t.slice(0, 25) + '…' : t;
  }
  const CART_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="20" r="1.4"/><circle cx="18" cy="20" r="1.4"/><path d="M2 3h3l2.6 12.2a1.5 1.5 0 0 0 1.5 1.2h8.6a1.5 1.5 0 0 0 1.5-1.2L21 7H6"/></svg>';

  // 配信カードと同じ構造: 16:9 サムネイル（生成ビジュアル）＋タイトル＋チャンネル名の位置に「Amazon ・ カテゴリ」＋補足行に CTA
  // Amazon の商品画像 URL を ASIN から組み立てる（ホットリンク。画像は取得・保存・加工しない）
  // ads.json の各項目に任意の "image" を書くと、その URL を優先して使う
  const AD_IMAGE_SIZE = 'LZZZZZZZ';
  function adImageUrl(ad) {
    if (ad.image) return String(ad.image);
    if (!ad.asin) return '';
    return `https://m.media-amazon.com/images/P/${encodeURIComponent(ad.asin)}.09.${AD_IMAGE_SIZE}.jpg`;
  }
  // 画像が取れない（エラー、または Amazon が返す 1x1 の GIF）ときは画像を外し、下に描いてある CSS グラデーションのサムネイルを見せる
  window.__adImgOk = function (img) {
    if (img.naturalWidth < 50 || img.naturalHeight < 50) { img.remove(); return; }
    img.classList.add('ok');
  };
  window.__adImgFail = function (img) { img.remove(); };

  function adCard(ad, pos) {
    const tone = hashStr(ad.id || ad.title || '') % 6;
    const cat = ad.category || 'ゲーム用品';
    return `<a class="card ad" href="${esc(amazonUrl(ad))}" target="_blank" rel="sponsored noopener" data-ad-id="${esc(ad.id)}" data-ad-pos="${pos}" aria-label="広告: ${esc(ad.title)}">
      <div class="thumb adthumb t${tone}">
        <span class="prbadge">PR<span class="prsub">広告</span></span>
        <div class="adart" aria-hidden="true"><div class="adicon">${esc(ad.icon || '🛒')}</div><div class="adcat">${esc(cat)}</div><div class="adshort">${esc(shortName(ad))}</div></div>
        ${adImageUrl(ad) ? `<img class="adimg" src="${esc(adImageUrl(ad))}" alt="${esc(ad.title)}" loading="lazy" referrerpolicy="no-referrer" onload="__adImgOk(this)" onerror="__adImgFail(this)">` : ''}
      </div>
      <div class="body">
        <div class="title">${esc(ad.title)}</div>
        <div class="ch"><span class="adsrc">${CART_SVG}Amazon ・ ${esc(cat)}</span><span class="adtag">広告</span></div>
        <div class="info2 adcta">Amazonで見る ›</div>
      </div>
    </a>`;
  }

  // 配信カードの HTML 配列に、5 枚→6 枚→5 枚…ごとに広告を 1 枚はさむ
  function interleaveAds(cardHtmls) {
    const total = cardHtmls.length;
    if (total < (CFG.AD_MIN_CARDS || 3)) return { html: cardHtmls.slice(), ads: 0 };
    const seq = adSequence();
    if (!seq.length) return { html: cardHtmls.slice(), ads: 0 };
    const intervals = (CFG.AD_INTERVALS && CFG.AD_INTERVALS.length) ? CFG.AD_INTERVALS : [6];
    const out = [];
    let since = 0, slot = 0, ads = 0;
    cardHtmls.forEach((h) => {
      out.push(h);
      since++;
      if (since >= intervals[slot % intervals.length]) {
        out.push({ ad: adCard(seq[ads % seq.length], ads + 1) });
        ads++; slot++; since = 0;
      }
    });
    return { html: out, ads };
  }
  const piece = (x) => (typeof x === 'string' ? x : x.ad);

  function render() {
    const d = state.data;
    if (!d) return;
    const items = d.items || [];
    const base = items.filter((it) => matchesQuery(it, state.q));
    const counts = { live: 0, upcoming: 0, recent: 0 };
    base.forEach((it) => counts[tabOf(it)]++);
    for (const k of Object.keys(counts)) $('#n-' + k).textContent = counts[k];

    let list = base.filter((it) => tabOf(it) === state.tab);

    // ゲームチップ（現在のタブ＋検索に該当するものから集計。選択中のゲームは常に表示）
    const gc = {};
    list.forEach((it) => (it.games || []).forEach((g) => (gc[g] = (gc[g] || 0) + 1)));
    const names = Object.keys(gc).sort((a, b) => gc[b] - gc[a] || a.localeCompare(b, 'ja'));
    if (state.game && !names.includes(state.game)) names.unshift(state.game);
    $('#chips').innerHTML = `<button class="chip ${state.game ? '' : 'on'}" data-game="">すべて</button>` +
      names.map((g) => `<button class="chip ${state.game === g ? 'on' : ''}" data-game="${esc(g)}">${esc(g)}<span class="n">${gc[g] || 0}</span></button>`).join('');

    if (state.game) list = list.filter((it) => (it.games || []).includes(state.game));
    list = sortItems(list);

    const tabName = { live: '配信中', upcoming: '予定', recent: '最近の動画・配信' }[state.tab];
    const noViewers = (state.sort !== 'new') && !list.some((it) => viewersOf(it) != null);
    $('#summary').textContent = `${tabName}: ${list.length} 件` + (state.game ? `（ゲーム: ${state.game}）` : '') + (state.q ? `（検索: ${state.q}）` : '') + (noViewers ? '　※同時視聴者数のデータがないため、既定の順序で表示しています' : '');

    const el = $('#list');
    if (!list.length) {
      let msg = '該当する配信はありません。';
      if (state.tab === 'live' && d.mode !== 'api') msg = '配信中かどうかは API キーがないため判定できません。「最近」タブで最新の動画・配信タイトルを確認できます。';
      else if (state.tab === 'upcoming' && d.mode !== 'api') msg = '配信予定は API キーがないため取得できません。';
      el.innerHTML = `<div class="empty">${msg}</div>`;
      return;
    }

    if (state.game) {
      // 同じゲームの配信者をまとめて表示（チャンネルごとにグループ化）
      const groups = new Map();
      list.forEach((it) => {
        if (!groups.has(it.channelId)) groups.set(it.channelId, []);
        groups.get(it.channelId).push(it);
      });
      // 広告はグループをまたいで、配信カードの通し番号で数える
      const flat = [];
      for (const [cid, arr] of groups) arr.forEach((it) => flat.push(it));
      const mixed = interleaveAds(flat.map(card)).html;
      let html = `<div class="summary">「${esc(state.game)}」の配信者 ${groups.size} チャンネル</div>`;
      let k = 0;
      for (const [cid, arr] of groups) {
        html += `<div class="group">${esc(arr[0].channelName)} <span class="n">(${arr.length})</span></div><div class="grid">`;
        let count = 0;
        while (k < mixed.length && count < arr.length) {
          const x = mixed[k++];
          html += piece(x);
          if (typeof x === 'string') count++;
        }
        // グループ末尾の直後に入る広告は同じグリッドに含める
        while (k < mixed.length && typeof mixed[k] !== 'string') html += piece(mixed[k++]);
        html += `</div>`;
      }
      el.innerHTML = html;
    } else {
      el.innerHTML = `<div class="grid">${interleaveAds(list.map(card)).html.map(piece).join('')}</div>`;
    }
  }

  function banners(d) {
    let h = '';
    if (d.mode !== 'api') {
      h += `<div class="banner">⚠ YouTube API キー（YOUTUBE_API_KEY）が未設定のため、<b>配信中・予定の判定はできません</b>（状態は「不明」）。現在は RSS から取得した各チャンネルの最新動画・配信タイトルを表示しています。API キーを登録すると、配信中／予定／終了、同時視聴者数、開始時刻が表示されます。</div>`;
    }
    if (d.rssFailed && d.rssFailed.length) {
      h += `<div class="banner info">一部チャンネル（${d.rssFailed.length} 件）の取得に失敗しました。</div>`;
    }
    $('#banners').innerHTML = h;
  }

  async function load() {
    try {
      const [d, c, g, ad] = await Promise.all([
        fetch('data/live.json?t=' + Date.now()).then((r) => { if (!r.ok) throw new Error('live.json ' + r.status); return r.json(); }),
        fetch('channels.json').then((r) => r.json()).catch(() => ({ channels: [] })),
        fetch('games.json').then((r) => r.json()).catch(() => ({ games: [] })),
        fetch('ads.json').then((r) => r.json()).catch(() => ({ ads: [] })),
      ]);
      state.data = d;
      state.gamesDict = g.games || [];
      state.ads = (ad && ad.ads) || [];
      (c.channels || []).forEach((ch) => (state.channels[ch.id] = ch));
      $('#updated').textContent = `最終更新: ${d.updatedAtJst || fmtJst(d.updatedAt)} (JST)`;
      $('#chcount').textContent = `対象チャンネル: ${d.channelCount} 件`;
      $('#modemode').textContent = d.mode === 'api' ? 'モード: API' : 'モード: RSSのみ';
      banners(d);
      if (d.mode === 'api') { state.tab = 'live'; }
      document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('on', b.dataset.tab === state.tab));
      render();
    } catch (e) {
      $('#updated').textContent = 'データを読み込めませんでした';
      $('#banners').innerHTML = `<div class="banner err">data/live.json を読み込めませんでした: ${esc(e.message)}</div>`;
    }
  }

  document.querySelectorAll('.tab').forEach((b) => b.addEventListener('click', () => {
    state.tab = b.dataset.tab;
    track('tab_change', { tab_name: state.tab });
    document.querySelectorAll('.tab').forEach((x) => x.classList.toggle('on', x === b));
    render();
  }));
  $('#q').addEventListener('input', (e) => { state.q = e.target.value; render(); });
  $('#sort').addEventListener('change', (e) => { state.sort = e.target.value; track('sort_change', { sort: state.sort }); render(); });
  $('#chips').addEventListener('click', (e) => {
    const b = e.target.closest('.chip'); if (!b) return;
    state.game = b.dataset.game || null;
    if (state.game) track('game_chip_click', { game: state.game });
    render();
  });
  $('#list').addEventListener('click', (e) => {
    const g = e.target.closest('[data-game]'); if (!g) return;
    state.game = g.dataset.game; track('game_chip_click', { game: state.game }); render(); window.scrollTo({ top: 0, behavior: 'smooth' });
  });
  // 検索は入力が止まってから 1.5 秒後に 1 回だけ送る
  let searchTimer = null;
  $('#q').addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { const q = state.q.trim(); if (q) track('search', { search_term: q.slice(0, 50) }); }, 1500);
  });
  $('#list').addEventListener('click', (e) => {
    const a = e.target.closest('a.card.ad'); if (!a) return;
    track('ad_click', { ad_id: a.dataset.adId, ad_position: Number(a.dataset.adPos), game: state.game || '', tab_name: state.tab });
  });
  setInterval(() => { if (state.data) render(); }, 60000);
  initGA();

  window.__app = { state, reload: load };
  load();
})();
