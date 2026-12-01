import { archiveOrder, versionLabel } from './archive.js';
import { node } from './ui.js';

const labels = { indexed: '可预览', empty: '静态扫描未发现', unmatched: '素材待适配', unresolved: '入口待核实', appOnly: '需在应用内参与', announcement: '仅找到公告', excerpt: '仅找到检索摘要', title: '仅核实公告标题', external: '外部入口', pending: '待扫描' };

export function renderAudit(host, report, projectUrl) {
  const info = node('p', 'field-note', `截至 ${report.through}，米游社国服来源有 ${report.announcements} 篇当年公告，已对 ${report.posters || 0} 张活动图片扫描二维码。下方列出该年度的公开活动与入口。`);
  const filter = node('select');
  filter.setAttribute('aria-label', '识别结果');
  filter.append(new Option('全部结果', ''));
  for (const [key, label] of Object.entries(labels)) filter.append(new Option(label, key));
  const game = node('select');
  game.setAttribute('aria-label', '游戏');
  game.append(new Option('全部游戏', ''));
  for (const name of report.games) game.append(new Option(name, name));
  const kind = node('select');
  kind.setAttribute('aria-label', '活动类型');
  kind.append(new Option('全部活动类型', ''));
  for (const name of new Set(report.events.map(row => row.activityType))) kind.append(new Option(name, name));
  const list = node('div', 'audit-list');
  const status = node('p', 'field-note');
  status.setAttribute('role', 'status');
  const sourceNote = node('p', 'field-note', `来源为国服官网、米游社公开栏目及官方账号。米游社详情接口读取失败 ${report.detailFailures} 篇。已下线、仅在客户端加载或未出现在公开渠道的活动可能遗漏。`);
  host.replaceChildren(info, game, kind, filter, status, list, sourceNote);
  if (report.hoyoNews) {
    const evidence = node('details', 'audit-coverage');
    evidence.append(node('summary', '', '逐游戏来源与核查缺口'));
    const data = report.hoyoNews;
    evidence.append(node('p', 'field-note', `HoyoNews 的 ${data.channels} 个国内栏目按游戏和原文地址去重，与米游社有重叠。《崩坏学园2》另读取了官网 ${data.gakuenNotices} 篇当年公告。可播放项目按本站归档年份计数，包含常设页面快照。`));
    const table = node('table');
    const header = table.createTHead().insertRow();
    for (const label of ['游戏', '米游社公告', 'HoyoNews 原文', '正文未核实', '当年可播放项目']) header.append(node('th', '', label));
    const body = table.createTBody();
    for (const row of data.coverage) {
      const tr = body.insertRow();
      for (const value of [row.game, row.community, row.listed, row.unread, row.projects]) tr.insertCell().textContent = value;
    }
    evidence.append(table);
    if (data.search) evidence.append(node('p', 'field-note', `对未读原文进行了 ${data.search.queries} 次关键词检索，其中 ${data.search.successful} 次返回结果，找到 ${data.search.matched} 篇相关摘要。单次检索最多返回 50 条；摘要和标题线索仍计入正文未核实。`));
    const gaps = node('a', '', `查看 ${data.unread} 条待核原文（JSON）`);
    gaps.href = new URL(report.year === 2026 ? 'annual-source-gaps.json' : `history/${report.year}-gaps.json`, document.baseURI).href;
    evidence.append(gaps);
    info.after(evidence);
  }
  function render() {
    const rows = report.events.filter(item => (!filter.value || filter.value === item.status) && (!game.value || game.value === item.game) && (!kind.value || kind.value === item.activityType)).sort(archiveOrder);
    status.textContent = `${rows.length} 个入口`;
    list.replaceChildren();
    for (const item of rows) {
      const row = node('article', 'sync-row');
      const title = node('strong', '', item.title);
      const scan = item.attempts ? `扫描 ${item.attempts} 次` : item.projectId ? '已有索引' : '';
      const meta = node('p', 'field-note', [item.game, item.date || '常设页面', versionLabel(item), item.activityType, item.partial ? '部分素材可预览' : labels[item.status], scan].filter(Boolean).join(' · '));
      row.append(title, meta);
      for (const [text, href] of [['原网页', item.url !== item.article && item.url], ['来源', item.article], ['预览', item.projectId && projectUrl(item.projectId)]]) {
        if (!href) continue;
        const link = node('a', '', text);
        link.href = href;
        if (text !== '预览') { link.target = '_blank'; link.rel = 'noopener noreferrer'; }
        row.append(link, document.createTextNode('　'));
      }
      if (item.note && item.status !== 'indexed') row.append(node('p', 'field-note', item.note));
      list.append(row);
    }
  }
  filter.onchange = game.onchange = kind.onchange = render;
  render();
}
