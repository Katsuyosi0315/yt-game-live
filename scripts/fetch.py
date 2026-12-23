#!/usr/bin/env python3
"""チャンネルごとの配信状況・タイトルを取得して data/live.json を書き出す。

- まず各チャンネルの RSS（無料）から最近の動画 ID を取得（短いタイムアウト・少ないリトライ）
- YOUTUBE_API_KEY がある場合:
    * RSS が失敗したチャンネルは playlistItems.list（1 ユニット/チャンネル）で最近のアップロードを取得
      （RSS が全滅しているときはクォータ節約のため最短 20 分間隔）
    * アップロード再生リスト ID は channels.list で取得して data/uploads_map.json にキャッシュ
    * videos.list（1 回 1 ユニット、最大 50 ID）で ライブ / 予定 / 終了 と同時視聴者数を判定
- キーがなければ RSS のみモード（live 状態は unknown=不明）
- 取得できなかったチャンネルは前回のデータを引き継ぐ（部分的な失敗でデータが消えない）
- 全体に時間予算（既定 240 秒）を設け、超えたら残りを打ち切って前回データで補う
標準ライブラリのみ使用。API キーはログ・ファイルに出力しない。
"""
import json, os, re, sys, time, random
import urllib.request, urllib.error, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JST = timezone(timedelta(hours=9))
NS = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
      'media': 'http://search.yahoo.com/mrss/'}
UA = 'Mozilla/5.0 (compatible; yt-game-live/1.0)'

RECENT_DAYS = 7                  # 「最近」に載せる期間
BUDGET_SEC = int(os.environ.get('FETCH_BUDGET_SEC', '240'))   # 全体の時間予算
RSS_TIMEOUT = 8                  # RSS 1 リクエストのタイムアウト（秒）
RSS_PHASE_SEC = 75               # RSS 取得に使ってよい時間
API_TIMEOUT = 15
UPLOADS_FALLBACK_MIN = 20        # RSS が全滅のとき、API でアップロード一覧を取り直す最短間隔（分）
UPLOADS_SWEEP_MIN = 60           # RSS が取れているときも、予約枠由来の配信を拾うため定期的に一覧を見る間隔（分）
API_KEY = os.environ.get('YOUTUBE_API_KEY', '').strip()
API_BASE = os.environ.get('YT_API_BASE', 'https://www.googleapis.com/youtube/v3').rstrip('/')  # テスト用に差し替え可
RSS_BASE = os.environ.get('YT_RSS_BASE', 'https://www.youtube.com/feeds/videos.xml').rstrip('?')  # テスト用

T0 = time.monotonic()
quota = {'units': 0, 'calls': {}}

def elapsed():
    return time.monotonic() - T0

def remaining():
    return BUDGET_SEC - elapsed()

def log(*a):
    msg = ' '.join(str(x) for x in a)
    if API_KEY:
        msg = msg.replace(API_KEY, '[KEY]')
    print(f'[{elapsed():6.1f}s] ' + msg, file=sys.stderr, flush=True)

def http_get(url, retries=1, timeout=10, deadline=None):
    """(status, body)。status 0 は通信エラー。deadline は time.monotonic() 基準。"""
    last_status, last_body = 0, b''
    for i in range(retries + 1):
        if deadline is not None and time.monotonic() > deadline:
            break
        if remaining() < 5:
            break
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'ja'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            try:
                body = e.read()
            except Exception:
                body = b''
            last_status, last_body = e.code, body
            if e.code in (400, 401, 403, 404):
                return e.code, body
        except Exception as e:
            last_status, last_body = 0, str(e).encode()
        if i < retries:
            time.sleep(1 + random.random())
    return last_status, last_body

def parse_time(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00'))
    except Exception:
        return None

def iso(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if dt else None

def load_json(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default

def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write('\n')
    os.replace(tmp, path)

# ---------------- RSS ----------------
def fetch_rss(ch, deadline):
    url = RSS_BASE + '?channel_id=' + ch['id']
    status, body = http_get(url, retries=1, timeout=RSS_TIMEOUT, deadline=deadline)
    if status != 200:
        return ch['id'], status, []
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return ch['id'], 'parse', []
    items = []
    for e in root.findall('a:entry', NS):
        vid = e.find('yt:videoId', NS)
        if vid is None:
            continue
        thumb = e.find('media:group/media:thumbnail', NS)
        desc = e.find('media:group/media:description', NS)
        stats = e.find('media:group/media:community/media:statistics', NS)
        t = e.find('a:title', NS)
        p = e.find('a:published', NS)
        items.append({
            'videoId': vid.text,
            'channelId': ch['id'],
            'title': (t.text or '') if t is not None else '',
            'publishedAt': p.text if p is not None else None,
            'thumbnail': thumb.get('url') if thumb is not None else f'https://i.ytimg.com/vi/{vid.text}/hqdefault.jpg',
            'description': (desc.text or '') if desc is not None else '',
            'views': int(stats.get('views')) if stats is not None and stats.get('views') else None,
        })
    return ch['id'], 200, items

# ---------------- YouTube Data API ----------------
def api_get(endpoint, params, cost=1):
    params = dict(params, key=API_KEY)
    url = API_BASE + '/' + endpoint + '?' + urllib.parse.urlencode(params)
    quota['units'] += cost
    quota['calls'][endpoint] = quota['calls'].get(endpoint, 0) + 1
    status, body = http_get(url, retries=1, timeout=API_TIMEOUT)
    try:
        data = json.loads(body.decode('utf-8', 'replace'))
    except Exception:
        data = {}
    if status != 200:
        err = data.get('error', {}) if isinstance(data, dict) else {}
        log(f'API {endpoint} HTTP {status}: {err.get("message", "")}')
        return None
    return data

def videos_list(ids):
    out = {}
    ids = list(dict.fromkeys(ids))
    ok_any = False
    for i in range(0, len(ids), 50):
        if remaining() < 20:
            log('時間予算が少ないため videos.list を打ち切り')
            return out if ok_any else None
        chunk = ids[i:i + 50]
        data = api_get('videos', {'part': 'snippet,liveStreamingDetails,statistics', 'id': ','.join(chunk), 'maxResults': 50})
        if data is None:
            if not ok_any:
                return None
            continue
        ok_any = True
        for it in data.get('items', []):
            out[it['id']] = it
    return out

def resolve_uploads(channel_ids, umap):
    """uploads 再生リスト ID を channels.list で取得してキャッシュ。失敗時は慣例の 'UU'+id[2:] を使う。"""
    missing = [c for c in channel_ids if c not in umap]
    for i in range(0, len(missing), 50):
        chunk = missing[i:i + 50]
        data = api_get('channels', {'part': 'contentDetails', 'id': ','.join(chunk), 'maxResults': 50})
        if not data:
            break
        for it in data.get('items', []):
            up = it.get('contentDetails', {}).get('relatedPlaylists', {}).get('uploads')
            if up:
                umap[it['id']] = up
    for c in channel_ids:
        umap.setdefault(c, 'UU' + c[2:])
    return umap

def playlist_items(playlist_id):
    data = api_get('playlistItems', {'part': 'contentDetails', 'playlistId': playlist_id, 'maxResults': 15})
    if data is None:
        return None
    return [it['contentDetails']['videoId'] for it in data.get('items', []) if it.get('contentDetails', {}).get('videoId')]

# ---------------- games ----------------
def norm(s):
    import unicodedata
    return unicodedata.normalize('NFKC', s or '').lower()

def load_games():
    g = load_json(os.path.join(ROOT, 'games.json'), {'games': []})
    return [(game['name'], [norm(a) for a in game['aliases']]) for game in g['games']]

def detect_games(games, title, tags, desc):
    text = ' ' + norm(title) + ' ' + ' '.join(norm(t) for t in (tags or [])) + ' ' + norm((desc or '')[:300]) + ' '
    found = []
    for name, aliases in games:
        for a in aliases:
            if not a.strip():
                continue
            if a.isascii() and a.strip().replace(' ', '').replace('.', '').isalnum() and len(a.strip()) <= 5:
                if re.search(r'(?<![a-z0-9])' + re.escape(a.strip()) + r'(?![a-z0-9])', text):
                    found.append(name); break
            elif a in text:
                found.append(name); break
    return found

def excerpt(s, n=140):
    s = re.sub(r'\s+', ' ', s or '').strip()
    return s[:n] + ('…' if len(s) > n else '')

def prev_base(vid, it):
    return {'videoId': vid, 'channelId': it['channelId'], 'title': it.get('title', ''),
            'publishedAt': it.get('publishedAt'), 'thumbnail': it.get('thumbnail'),
            'description': it.get('description', ''), 'views': it.get('views'), '_prev': it}

# ---------------- main ----------------
def main():
    now = datetime.now(timezone.utc)
    channels = load_json(os.path.join(ROOT, 'channels.json'), {})['channels']
    ch_ids = [c['id'] for c in channels]
    ch_names = {c['id']: c['name'] for c in channels}
    games = load_games()
    data_dir = os.path.join(ROOT, 'data')
    prev_path = os.path.join(data_dir, 'live.json')
    umap_path = os.path.join(data_dir, 'uploads_map.json')
    prev = load_json(prev_path, {})
    prev_items = {it['videoId']: it for it in prev.get('items', []) if it.get('channelId') in ch_names}

    # ---- 1. RSS ----
    rss_deadline = time.monotonic() + RSS_PHASE_SEC
    with ThreadPoolExecutor(max_workers=6) as ex:
        rss_results = list(ex.map(lambda c: fetch_rss(c, rss_deadline), channels))
    rss_ok_ids, rss_fail = [], []
    candidates = {}   # videoId -> base info
    for cid, status, items in rss_results:
        if status == 200:
            rss_ok_ids.append(cid)
            for it in items:
                candidates[it['videoId']] = it
        else:
            rss_fail.append(cid)
    log(f'RSS ok={len(rss_ok_ids)}/{len(channels)} failed={len(rss_fail)}')

    mode = 'api' if API_KEY else 'rss'
    api_ok = False
    details = {}
    api_discovered = set()      # API のアップロード一覧で今回確認できたチャンネル
    uploads_fallback_at = prev.get('uploadsFallbackAt')
    uploads_sweep_at = prev.get('uploadsSweepAt')
    uploads_fallback_channels = []

    if API_KEY:
        umap = load_json(umap_path, {})
        umap = {k: v for k, v in umap.items() if k in ch_names}
        before = dict(umap)
        umap = resolve_uploads(ch_ids, umap)
        if umap != before:
            save_json(umap_path, umap)

        # ---- 2. アップロード一覧（API）----
        targets = []
        last_fb = parse_time(uploads_fallback_at)
        last_sweep = parse_time(uploads_sweep_at)
        sweep_due = last_sweep is None or now - last_sweep >= timedelta(minutes=UPLOADS_SWEEP_MIN - 1)
        if rss_fail:
            all_failed = len(rss_fail) == len(channels)
            fb_due = (not all_failed) or last_fb is None or now - last_fb >= timedelta(minutes=UPLOADS_FALLBACK_MIN - 1)
            if fb_due:
                targets = list(rss_fail)
        if sweep_due:
            targets = list(ch_ids)   # 定期スイープ: 全チャンネル
        targets = [c for c in dict.fromkeys(targets)]
        if targets and remaining() > 40:
            log(f'playlistItems 対象 {len(targets)} チャンネル (sweep={sweep_due})')
            with ThreadPoolExecutor(max_workers=6) as ex:
                results = list(ex.map(lambda c: playlist_items(umap[c]), targets))
            fb_any = False
            for cid, vids in zip(targets, results):
                if vids is None:
                    continue
                api_discovered.add(cid)
                if cid in rss_fail:
                    fb_any = True
                for v in vids:
                    if v not in candidates:
                        candidates[v] = {'videoId': v, 'channelId': cid}
            if fb_any:
                uploads_fallback_at = iso(now)
            if sweep_due and api_discovered:
                uploads_sweep_at = iso(now)
        elif targets:
            log('時間予算が少ないためアップロード一覧の取得を省略')

        # ---- 3. 前回データの引き継ぎ ----
        # 今回 RSS でも API でも新着を確認できなかったチャンネル、および前回ライブ中/予定だった動画は再確認する
        for vid, it in prev_items.items():
            cid = it['channelId']
            fresh = cid in rss_ok_ids or cid in api_discovered
            if vid not in candidates and (not fresh or it.get('status') in ('live', 'upcoming', 'ended')):
                candidates[vid] = prev_base(vid, it)

        # ---- 4. videos.list ----
        details = videos_list(list(candidates.keys()))
        if details is None:
            log('videos.list に失敗')
            details = {}
        else:
            api_ok = True
    else:
        for vid, it in prev_items.items():
            if it['channelId'] in rss_fail and vid not in candidates:
                candidates[vid] = prev_base(vid, it)

    items_out = []
    if api_ok:
        checked_ok = set(details.keys())
        for vid, base in candidates.items():
            d = details.get(vid)
            if not d:
                # videos.list の一部が失敗した場合は前回データを残す
                if vid in prev_items and len(checked_ok) < len(candidates) * 0.5:
                    items_out.append(prev_items[vid])
                continue  # それ以外は削除・非公開とみなす
            sn = d.get('snippet', {})
            lsd = d.get('liveStreamingDetails')
            cid = sn.get('channelId') or base['channelId']
            if cid not in ch_names:
                continue
            lbc = sn.get('liveBroadcastContent', 'none')
            if lbc == 'live':
                status = 'live'
            elif lbc == 'upcoming':
                status = 'upcoming'
            elif lsd and lsd.get('actualEndTime'):
                status = 'ended'
            elif lsd:
                # 予定だったが開始されないまま終わった配信など
                status = 'ended' if lsd.get('actualStartTime') else 'video'
            else:
                status = 'video'
            thumbs = sn.get('thumbnails', {})
            th = (thumbs.get('medium') or thumbs.get('high') or thumbs.get('default') or {}).get('url') or base.get('thumbnail')
            title = sn.get('title', base.get('title', ''))
            desc = sn.get('description', '')
            viewers = lsd.get('concurrentViewers') if lsd else None
            vc = d.get('statistics', {}).get('viewCount')
            items_out.append({
                'videoId': vid, 'channelId': cid, 'channelName': ch_names[cid],
                'title': title, 'status': status,
                'thumbnail': th,
                'publishedAt': sn.get('publishedAt') or base.get('publishedAt'),
                'scheduledStart': lsd.get('scheduledStartTime') if lsd else None,
                'startTime': lsd.get('actualStartTime') if lsd else None,
                'endTime': lsd.get('actualEndTime') if lsd else None,
                'viewers': int(viewers) if viewers is not None else None,
                'views': int(vc) if vc else base.get('views'),
                'games': detect_games(games, title, sn.get('tags', []), desc),
                'description': excerpt(desc),
            })
    elif prev.get('mode') == 'api' and prev_items and API_KEY:
        # API が一時的に失敗: 前回の API データをそのまま維持（時刻だけ更新しない）
        log('API 失敗のため前回のデータを維持します')
        sys.exit(0)
    elif prev.get('mode') == 'api' and prev_items and not API_KEY:
        # キーがない実行で、既存の API データを RSS のみデータで上書きしない
        log('API キーがないため、既存の API モードのデータを維持します')
        sys.exit(0)
    else:
        mode = 'rss'
        for vid, base in candidates.items():
            p = base.get('_prev')
            title = base.get('title', '')
            desc = base.get('description', '')
            items_out.append({
                'videoId': vid, 'channelId': base['channelId'], 'channelName': ch_names[base['channelId']],
                'title': title, 'status': 'unknown',
                'thumbnail': base.get('thumbnail'),
                'publishedAt': base.get('publishedAt'),
                'scheduledStart': None, 'startTime': None, 'endTime': None,
                'viewers': None, 'views': base.get('views'),
                'games': detect_games(games, title, [], desc),
                'description': excerpt(desc),
            })

    # RSS のみモードで RSS が全滅し、前回データもない場合は失敗扱い
    if not items_out and not prev_items:
        sys.exit('データを 1 件も取得できませんでした')
    if not items_out and prev_items:
        log('今回は 1 件も取得できなかったため前回のデータを維持します')
        sys.exit(0)

    kept = []
    for it in items_out:
        if it['status'] == 'upcoming':
            sched = parse_time(it.get('scheduledStart'))
            # 開始予定時刻を 6 時間以上過ぎても始まっていない予定は表示しない
            if sched and now - sched > timedelta(hours=6):
                continue
        if it['status'] in ('live', 'upcoming'):
            kept.append(it); continue
        t = parse_time(it.get('endTime')) or parse_time(it.get('publishedAt'))
        if t is None or now - t <= timedelta(days=RECENT_DAYS):
            kept.append(it)
    # 重複除去
    uniq = {}
    for it in kept:
        uniq[it['videoId']] = it
    kept = sorted(uniq.values(), key=lambda x: x.get('publishedAt') or '', reverse=True)

    out = {
        'updatedAt': iso(now),
        'updatedAtJst': now.astimezone(JST).strftime('%Y-%m-%d %H:%M'),
        'mode': mode,
        'apiKeyPresent': bool(API_KEY),
        'channelCount': len(channels),
        'rssOk': len(rss_ok_ids),
        'rssFailed': rss_fail,
        'apiUploadsChannels': len(api_discovered),
        'quotaUsedThisRun': quota['units'],
        'apiCalls': quota['calls'],
        'uploadsFallbackAt': uploads_fallback_at,
        'uploadsSweepAt': uploads_sweep_at,
        'elapsedSec': round(elapsed(), 1),
        'items': kept,
    }
    save_json(prev_path, out)
    from collections import Counter
    log(f'mode={mode} rss_ok={len(rss_ok_ids)}/{len(channels)} api_uploads={len(api_discovered)} items={len(kept)} '
        f'status={dict(Counter(i["status"] for i in kept))} quota={quota["units"]} calls={quota["calls"]}')

if __name__ == '__main__':
    main()
