const versions = new Intl.Collator('zh-CN', { numeric: true });
export const versionLabel = item => item.gameVersion ? `版本 ${item.gameVersion}` : '版本未标明';

function sortVersion(item) {
  const lunar = /^月之([一二三四五六七八])$/.exec(item.gameVersion || '');
  return lunar ? `6.${'一二三四五六七八'.indexOf(lunar[1])}` : item.gameVersion || '';
}

export function archiveOrder(a, b) {
  const dayA = a.eventDate || a.date || '';
  const dayB = b.eventDate || b.date || '';
  return a.game.localeCompare(b.game, 'zh-CN')
    || dayB.slice(0, 4).localeCompare(dayA.slice(0, 4))
    || versions.compare(sortVersion(b), sortVersion(a))
    || dayB.localeCompare(dayA)
    || a.title.localeCompare(b.title, 'zh-CN');
}
