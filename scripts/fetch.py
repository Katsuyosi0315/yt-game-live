#!/usr/bin/env python3
"""チャンネルごとの配信状況・タイトルを取得して data/live.json を書き出す。

- 各チャンネルの RSS（無料）から最近の動画 ID を取得
- YOUTUBE_API_KEY があれば videos.list（1 回 1 ユニット、最大 50 ID）で
  ライブ / 予定 / 終了 を判定
- キーがなければ RSS のみモード（live 状態は unknown=不明）
標準ライブラリのみ使用。
"""
import json, os, re, sys, time, html, random
import urllib.request, urllib.error, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JST = timezone(timedelta(hours=9))
NS = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
      'media': 'http://search.yahoo.com/mrss/'}
UA = 'Mozilla/5.0 (compatible; yt-game-live/1.0)'

RECENT_DAYS = 7          # 「最近」に載せる期間
UPLOADS_EVERY_MIN = 60   # アップロード一覧（playlistItems）を確認する間隔（分）
API_KEY = os.environ.get('YOUTUBE_API_KEY', '').strip()
API_BASE = os.environ.get('YT_API_BASE', 'https://www.googleapis.com/youtube/v3').rstrip('/')  # テスト用に差し替え可

quota = {'units': 0, 'calls': {}}

def log(*a):
    print(*a, file=sys.stderr, flush=True)

def http_get(url, retries=5, timeout=30):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'ja'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404):
                return e.code, e.read()
        except Exception as e:
            last = e
        time.sleep(min(20, 2 * (i + 1)) + random.random())
    if isinstance(last, urllib.error.HTTPError):
        return last.code, b''
    return 0, str(last).encode()

def parse_time(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00'))
    except Exception:
        return None

def iso(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if dt else None

# ---------------- RSS ----------------
def fetch_rss(ch):
    url = 'https://www.youtube.com/feeds/videos.xml?channel_id=' + ch['id']
    status, body = http_get(url, retries=6)
    if status != 200:
        return ch['id'], status, None, []
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return ch['id'], 'parse', None, []
    author = root.find('a:author/a:name', NS)
    items = []
    for e in root.findall('a:entry', NS):
        vid = e.find('yt:videoId', NS)
        if vid is None:
            continue
        thumb = e.find('media:group/media:thumbnail', NS)
        desc = e.find('media:group/media:description', NS)
        stats = e.find('media:group/media:community/media:statistics', NS)
        items.append({
            'videoId': vid.text,
            'channelId': ch['id'],
            'title': (e.find('a:title', NS).text or '') if e.find('a:title', NS) is not None else '',
            'publishedAt': e.find('a:published', NS).text if e.find('a:published', NS) is not None else None,
            'thumbnail': thumb.get('url') if thumb is not None else f'https://i.ytimg.com/vi/{vid.text}/hqdefault.jpg',
            'description': (desc.text or '') if desc is not None else '',
            'views': int(stats.get('views')) if stats is not None and stats.get('views') else None,
        })
    return ch['id'], 200, (author.text if author is not None else None), items

# ---------------- YouTube Data API ----------------
def api_get(endpoint, params, cost=1):
    params = dict(params, key=API_KEY)
    url = API_BASE + '/' + endpoint + '?' + urllib.parse.urlencode(params)
    quota['units'] += cost
    quota['calls'][endpoint] = quota['calls'].get(endpoint, 0) + 1
    status, body = http_get(url, retries=3)
    try:
        data = json.loads(body.decode('utf-8', 'replace'))
    except Exception:
        data = {}
    if status != 200:
        err = data.get('error', {})
        log(f'API {endpoint} HTTP {status}: {err.get("message", body[:200])}')
        return None
    return data

def videos_list(ids):
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        data = api_get('videos', {'part': 'snippet,liveStreamingDetails,statistics', 'id': ','.join(chunk), 'maxResults': 50})
        if data is None:
            return None
        for it in data.get('items', []):
            out[it['id']] = it
    return out

def uploads_playlist(channel_id):
    return 'UU' + channel_id[2:]

def playlist_items(channel_id):
    data = api_get('playlistItems', {'part': 'contentDetails', 'playlistId': uploads_playlist(channel_id), 'maxResults': 10})
    if not data:
        return []
    return [it['contentDetails']['videoId'] for it in data.get('items', []) if it.get('contentDetails', {}).get('videoId')]

# ---------------- games ----------------
def norm(s):
    import unicodedata
    return unicodedata.normalize('NFKC', s or '').lower()

def load_games():
    g = json.load(open(os.path.join(ROOT, 'games.json'), encoding='utf-8'))
    res = []
    for game in g['games']:
        al = [norm(a) for a in game['aliases']]
        res.append((game['name'], al))
    return res

def detect_games(games, title, tags, desc):
    # タイトル・タグを優先し、説明文は先頭部分のみ（概要欄のリンク集などの誤検出を減らす）
    text = ' ' + norm(title) + ' ' + ' '.join(norm(t) for t in (tags or [])) + ' ' + norm((desc or '')[:300]) + ' '
    found = []
    for name, aliases in games:
        for a in aliases:
            if not a.strip():
                continue
            if a.isascii() and a.strip().replace(' ', '').replace('.', '').isalnum() and len(a.strip()) <= 5:
                # 短い英字略称は単語境界で判定
                if re.search(r'(?<![a-z0-9])' + re.escape(a.strip()) + r'(?![a-z0-9])', text):
                    found.append(name); break
            elif a in text:
                found.append(name); break
    return found

def excerpt(s, n=140):
    s = re.sub(r'\s+', ' ', s or '').strip()
    return s[:n] + ('…' if len(s) > n else '')

# ---------------- main ----------------
def main():
    now = datetime.now(timezone.utc)
    ch_data = json.load(open(os.path.join(ROOT, 'channels.json'), encoding='utf-8'))
    channels = ch_data['channels']
    games = load_games()
    prev = {}
    prev_path = os.path.join(ROOT, 'data', 'live.json')
    if os.path.exists(prev_path):
        try:
            prev = json.load(open(prev_path, encoding='utf-8'))
        except Exception:
            prev = {}

    with ThreadPoolExecutor(max_workers=3) as ex:
        rss_results = list(ex.map(fetch_rss, channels))
    # 失敗したものは少し待ってから順番に再取得（GitHub Actions では 503 が比較的多い）
    by_id = {c['id']: c for c in channels}
    for attempt in range(2):
        failed_idx = [i for i, r in enumerate(rss_results) if r[1] != 200 and r[1] != 404]
        if not failed_idx:
            break
        time.sleep(10 + attempt * 10)
        for i in failed_idx:
            rss_results[i] = fetch_rss(by_id[rss_results[i][0]])
            time.sleep(1)

    rss_ok = 0
    rss_fail = []
    candidates = {}   # videoId -> base info
    ch_rss_ids = {}
    ch_names = {c['id']: c['name'] for c in channels}
    for cid, status, author, items in rss_results:
        if status == 200:
            rss_ok += 1
        else:
            rss_fail.append(cid)
            log('RSS failed', cid, status)
        ch_rss_ids[cid] = [it['videoId'] for it in items]
        for it in items:
            candidates[it['videoId']] = it

    # 前回のデータのうち、ライブ中・予定だったもの、最近のものは再確認対象に含める
    prev_items = {it['videoId']: it for it in prev.get('items', [])}
    tracked = []
    for vid, it in prev_items.items():
        if it.get('channelId') not in ch_names:
            continue
        if it.get('status') in ('live', 'upcoming'):
            tracked.append(vid)
        elif it.get('status') in ('ended',):
            t = parse_time(it.get('endTime') or it.get('publishedAt'))
            if t and now - t < timedelta(days=RECENT_DAYS):
                tracked.append(vid)

    # RSS の取得に失敗したチャンネルは、前回のデータを引き継ぐ（一時的な 503 で一覧から消えないように）
    for vid, it in prev_items.items():
        if it.get('channelId') in rss_fail and vid not in candidates:
            candidates[vid] = {'videoId': vid, 'channelId': it['channelId'], 'title': it.get('title', ''),
                               'publishedAt': it.get('publishedAt'), 'thumbnail': it.get('thumbnail'),
                               'description': it.get('description', ''), 'views': it.get('views'), '_prev': it}

    mode = 'api' if API_KEY else 'rss'
    api_ok = False
    details = {}
    uploads_checked = False

    if API_KEY:
        # 予約枠から始まった配信は RSS に載らないことがあるので、定期的にアップロード一覧も見る
        last_up = parse_time(prev.get('uploadsCheckedAt')) if prev.get('mode') == 'api' else None
        if last_up is None or now - last_up >= timedelta(minutes=UPLOADS_EVERY_MIN - 1):
            uploads_checked = True
            with ThreadPoolExecutor(max_workers=6) as ex:
                for cid, vids in zip([c['id'] for c in channels], ex.map(playlist_items, [c['id'] for c in channels])):
                    for v in vids:
                        if v not in candidates:
                            candidates[v] = {'videoId': v, 'channelId': cid}
        for vid in tracked:
            if vid not in candidates:
                p = prev_items[vid]
                candidates[vid] = {'videoId': vid, 'channelId': p['channelId']}
        # 前回 uploads で見つけた ID も引き継ぐ
        for vid in prev.get('extraIds', []):
            if vid not in candidates and vid in prev_items:
                candidates[vid] = {'videoId': vid, 'channelId': prev_items[vid]['channelId']}
        details = videos_list(list(candidates.keys()))
        if details is None:
            log('videos.list failed -> RSS のみモードにフォールバック')
            details = {}
        else:
            api_ok = True

    items_out = []
    if api_ok:
        for vid, base in candidates.items():
            d = details.get(vid)
            if not d:
                continue  # 削除・非公開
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
                status = 'ended'
            else:
                status = 'video'
            sched = lsd.get('scheduledStartTime') if lsd else None
            start = lsd.get('actualStartTime') if lsd else None
            end = lsd.get('actualEndTime') if lsd else None
            viewers = lsd.get('concurrentViewers') if lsd else None
            thumbs = sn.get('thumbnails', {})
            th = (thumbs.get('medium') or thumbs.get('high') or thumbs.get('default') or {}).get('url') or base.get('thumbnail')
            tags = sn.get('tags', [])
            title = sn.get('title', base.get('title', ''))
            desc = sn.get('description', '')
            items_out.append({
                'videoId': vid, 'channelId': cid, 'channelName': ch_names[cid],
                'title': title, 'status': status,
                'thumbnail': th,
                'publishedAt': sn.get('publishedAt') or base.get('publishedAt'),
                'scheduledStart': sched, 'startTime': start, 'endTime': end,
                'viewers': int(viewers) if viewers is not None else None,
                'views': int(d.get('statistics', {}).get('viewCount')) if d.get('statistics', {}).get('viewCount') else base.get('views'),
                'games': detect_games(games, title, tags, desc),
                'description': excerpt(desc),
            })
    else:
        mode = 'rss'
        for vid, base in candidates.items():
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

    # 出力を絞る: ライブ中・予定は全部、それ以外は RECENT_DAYS 以内
    kept = []
    for it in items_out:
        if it['status'] in ('live', 'upcoming'):
            kept.append(it); continue
        t = parse_time(it.get('endTime')) or parse_time(it.get('publishedAt'))
        if it['status'] == 'unknown':
            t = parse_time(it.get('publishedAt'))
        if t is None or now - t <= timedelta(days=RECENT_DAYS):
            kept.append(it)
    kept.sort(key=lambda x: x.get('publishedAt') or '', reverse=True)

    extra_ids = []
    if api_ok:
        rss_all = {v for ids in ch_rss_ids.values() for v in ids}
        extra_ids = [it['videoId'] for it in kept if it['videoId'] not in rss_all]

    uploads_at = iso(now) if uploads_checked else (prev.get('uploadsCheckedAt') if prev.get('mode') == 'api' else None)

    out = {
        'updatedAt': iso(now),
        'updatedAtJst': now.astimezone(JST).strftime('%Y-%m-%d %H:%M'),
        'mode': mode,
        'apiKeyPresent': bool(API_KEY),
        'channelCount': len(channels),
        'rssOk': rss_ok,
        'rssFailed': rss_fail,
        'quotaUsedThisRun': quota['units'],
        'apiCalls': quota['calls'],
        'uploadsCheckedAt': uploads_at,
        'extraIds': extra_ids,
        'items': kept,
    }
    os.makedirs(os.path.join(ROOT, 'data'), exist_ok=True)
    with open(prev_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write('\n')
    from collections import Counter
    log(f'mode={mode} rss_ok={rss_ok}/{len(channels)} items={len(kept)} status={dict(Counter(i["status"] for i in kept))} quota={quota["units"]}')
    if rss_ok == 0:
        sys.exit('RSS を 1 件も取得できませんでした')

if __name__ == '__main__':
    main()
