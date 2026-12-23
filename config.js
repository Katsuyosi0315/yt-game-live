// サイト設定ファイル。値を書き換えるだけで有効になります。
// GA_MEASUREMENT_ID: Google Analytics 4 の測定 ID（例: 'G-XXXXXXXXXX'）。空欄なら GA は読み込まれません。
// AMAZON_TAG: Amazon アソシエイトのトラッキング ID（例: 'xxxxxx-22'）。空欄ならタグなしの Amazon リンクになります。
window.SITE_CONFIG = {
  GA_MEASUREMENT_ID: 'G-126SJ3NGH0',
  AMAZON_TAG: 'kkok0d-22',
  // 広告を配信カード何枚ごとに 1 枚はさむか（5 と 6 を交互にして、およそ 5〜6 枚に 1 枚）
  AD_INTERVALS: [5, 6],
  // 表示中の配信カードがこの枚数未満なら広告を出さない
  AD_MIN_CARDS: 3,
};
