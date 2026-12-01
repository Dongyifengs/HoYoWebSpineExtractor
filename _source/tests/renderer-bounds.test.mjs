import assert from 'node:assert/strict';
import test from 'node:test';
import {measurePreviewBounds} from '../src/renderer.js';

class Vector2 {}

const authored = {x: 1299.49, y: -327.93, width: 232, height: 191};
const fallback = {x: -100, y: -100, width: 200, height: 200};

function skeletonWithBounds(data, x, y, width, height) {
  return {
    data,
    getBounds(offset, size) {
      Object.assign(offset, {x, y});
      Object.assign(size, {x: width, y: height});
    },
  };
}

test('an explicitly configured camera takes precedence', () => {
  const configured = {width: 164, height: 120};
  assert.deepEqual(measurePreviewBounds(configured, null, Vector2), {x: 0, y: 0, ...configured});
});

test('visible attachments retain their existing framing', () => {
  const skeleton = skeletonWithBounds(authored, 33, -4, 220, 100);
  assert.deepEqual(measurePreviewBounds(null, skeleton, Vector2), {x: 33, y: -4, width: 220, height: 100});
});

test('an empty first frame uses the exported bounds of the off-center skeleton', () => {
  const skeleton = skeletonWithBounds(authored, Infinity, Infinity, -Infinity, -Infinity);
  assert.deepEqual(measurePreviewBounds(null, skeleton, Vector2), authored);
});

test('missing or unusable exported bounds retain the default camera', () => {
  for (const data of [{}, {...authored, width: 0}, {...authored, x: Infinity}]) {
    const skeleton = skeletonWithBounds(data, 0, 0, 0, 0);
    assert.deepEqual(measurePreviewBounds(null, skeleton, Vector2), fallback);
  }
});
