import { archiveOrder, versionLabel } from './archive.js';
import { node } from './ui.js';

async function showPosterAudit(anchor, year) {
  const root = new URL(document.documentElement.dataset.root || './', document.baseURI);
  const href = new URL('history/cn-poster-audit.json', root);
  const details = node('details', 'audit-coverage');
  const summary = node('summary', '', '未定事件簿与崩坏学园2海报核验');
  const source = node('a', '', '查看七年海报核验明细（JSON）');
  source.href = href.href;
  details.append(summary, source);
  anchor.after(details);
  try {
    const response = await fetch(href, { signal: AbortSignal.timeout(15000) });
    if (!response.ok) throw new Error();
    const audit = await response.json();
    const result = audit.years[year];
    if (!result) { details.remove(); return; }
    summary.textContent += ` · 已读 ${result.read} 项，待核 ${result.unread} 项`;
    const coverage = node('p', 'field-note', `${year} 年两款游戏的 ${result.articles} 篇国服公告提供了海报线索。按地址去重后有 ${result.candidates} 项，其中 ${result.read} 项已读取并扫描，${result.postersWithLinks} 张图片解出了网址或小程序链接。此处与全游戏统计有重叠。`);
    source.before(coverage);
    for (const example of result.examples) {
      const line = node('p', 'field-note');
      const link = node('a', '', example.title);
      link.href = example.article;
      line.append(link, document.createTextNode(`。 ${example.finding}`));
      source.before(line);
    }
    if (result.unread) {
      const failures = node('details');
      failures.append(node('summary', '', `查看 ${result.unread} 条未读海报线索`));
      const list = node('ul');
      for (const failure of result.failures) {
        const row = node('li');
        const article = node('a', '', failure.title);
        article.href = failure.article;
        row.append(article, document.createTextNode(` · ${failure.date} · HTTP ${failure.httpStatus}`));
        if (failure.url !== failure.article) {
          const image = node('a', '', '原图');
          image.href = failure.url;
          row.append(document.createTextNode(' · '), image);
        } else {
          row.append(document.createTextNode(' · 来源仅提供了动态地址'));
        }
        list.append(row);
      }
      failures.append(list);
      source.before(failures);
    }
  } catch {
    source.before(node('p', 'field-note', '海报核验数据暂时未能读取。'));
  }
}

const labels = { indexed: '可预览', snapshotOnly: '仅检测到常设页素材', empty: '静态扫描未发现', unmatched: '素材待适配', unresolved: '入口待核实', appOnly: '需在应用内参与', announcement: '仅找到公告', excerpt: '仅找到检索摘要', title: '仅核实公告标题', external: '外部入口', pending: '待扫描' };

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
  showPosterAudit(info, report.year);
  function render() {
    const rows = report.events.filter(item => (!filter.value || filter.value === item.status) && (!game.value || game.value === item.game) && (!kind.value || kind.value === item.activityType)).sort(archiveOrder);
    status.textContent = `${rows.length} 个入口`;
    list.replaceChildren();
    for (const item of rows) {
      const row = node('article', 'sync-row');
      const title = node('strong', '', item.title);
      const scan = item.attempts ? `扫描 ${item.attempts} 次` : item.projectId ? '已有索引' : '';
      const snapshot = item.activityType === '常设页快照';
      const day = snapshot ? `核验于 ${item.date}` : item.date || '常设页面';
      const meta = node('p', 'field-note', [item.game, day, versionLabel(item), item.activityType, item.partial ? '部分素材可预览' : labels[item.status], scan].filter(Boolean).join(' · '));
      row.append(title, meta);
      const links = [
        ['公告活动入口', item.entryUrl && item.entryUrl !== item.url && item.entryUrl, true],
        ['原网页', item.url !== item.article && item.url, true],
        [snapshot ? '官方原址' : '来源', item.article, true],
        ['关联公告', item.referringArticle, true],
        ['常设页原址', item.snapshotUrl && item.snapshotUrl !== item.url && item.snapshotUrl, true],
        ['预览', item.projectId && projectUrl(item.projectId)],
        ['预览常设页素材', item.snapshotId && projectUrl(item.snapshotId)],
        [item.relatedLabel, item.relatedProjectId && projectUrl(item.relatedProjectId)],
      ];
      for (const [text, href, external] of links) {
        if (!href) continue;
        const link = node('a', '', text);
        link.href = href;
        if (external) { link.target = '_blank'; link.rel = 'noopener noreferrer'; }
        row.append(link, document.createTextNode('　'));
      }
      if (item.note && item.status !== 'indexed') row.append(node('p', 'field-note', item.note));
      if (item.occurrences?.length) {
        const rounds = node('details');
        rounds.append(node('summary', '', `祈愿盒换奖公告（${item.occurrences.length} 轮）`));
        const notices = node('ul');
        for (const occurrence of item.occurrences) {
          const notice = node('li');
          const original = node('a', '', occurrence.title);
          original.href = occurrence.article;
          original.target = '_blank';
          original.rel = 'noopener noreferrer';
          notice.append(document.createTextNode(`${occurrence.date} · `), original);
          notices.append(notice);
        }
        rounds.append(notices);
        row.append(rounds);
      }
      list.append(row);
    }
  }
  filter.onchange = game.onchange = kind.onchange = render;
  render();
}
