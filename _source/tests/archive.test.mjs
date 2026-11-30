import test from 'node:test';
import assert from 'node:assert/strict';
import { archiveOrder, versionLabel } from '../src/archive.js';

test('同一游戏优先按年份、数字版本和活动日期排序', () => {
  const entries = [
    ['2025-05-03', '7.1'], ['2026-04-01', '5.9'], ['2026-01-01', '5.10'],
    ['2026-01-09', '5.10'], ['2026-06-01', ''],
  ].map(([eventDate, gameVersion]) => ({ game: '原神', title: '活动', eventDate, gameVersion }));
  assert.deepEqual(entries.toSorted(archiveOrder).map(item => item.eventDate),
    ['2026-01-09', '2026-01-01', '2026-04-01', '2026-06-01', '2025-05-03']);
  assert.equal(versionLabel(entries[4]), '版本未标明');
});
