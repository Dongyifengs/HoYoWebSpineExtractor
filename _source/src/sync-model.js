export function syncStatus(item) {
  if (item.status === 'needs-adapter' && item.message?.includes('文章内没有官方活动超链接')) return 'no-link';
  if (item.status === 'needs-adapter' && item.message?.includes('尚未识别到可验证的 Spine')) return 'empty';
  return item.status;
}
export const isSyncError = item => ['needs-adapter', 'unavailable'].includes(syncStatus(item));
export const syncCommand = force => `python scripts/sync-news.py${force ? ' --force' : ''}`;
export function officialArticleUrl(item) {
  const match = /^genshin\.(web_cn|mys)-(\d+)$/.exec(item.key);
  if (!match) return null;
  return match[1] === 'mys'
    ? `https://www.miyoushe.com/ys/article/${match[2]}`
    : `https://ys.mihoyo.com/main/news/detail/${match[2]}`;
}
