import test from 'node:test';
import assert from 'node:assert/strict';
import {Surface} from '../src/renderer.js';

function makeSurface(version) {
  const calls = [];
  const skeleton = {
    [version === '4.3' ? 'physics' : 'physicsConstraints']: [{}],
    physicsTranslate: (x, y) => calls.push(['move', x, y]),
    update: dt => calls.push(['time', dt]),
    updateWorldTransform: mode => calls.push(['world', mode]),
  };
  const state = {playing: false, speed: 1};
  const surface = new Surface({runtime: {Physics: {update: 2}}}, {}, {width: 200, height: 100, getContext: () => ({})}, state, {});
  surface.skeleton = skeleton;
  surface.animationState = {update: dt => calls.push(['animation', dt]), apply: () => {}};
  surface.bounds = {width: 200, height: 100};
  surface.ready = true;
  surface.dirty = false;
  return {surface, calls, state, skeleton};
}

for (const version of ['4.2', '4.3']) {
  test(`drag advances native Spine ${version} physics while animation is paused`, () => {
    const {surface, calls} = makeSurface(version);
    surface.pan(10, 5);
    assert.deepEqual(calls.shift(), ['move', 12, -6]);
    surface.update(1 / 60);
    assert.deepEqual(calls, [['animation', 0], ['time', 1 / 60], ['world', 2]]);
    calls.length = 0;
    surface.update(1 / 60);
    assert.deepEqual(calls, [['animation', 0], ['time', 1 / 60], ['world', 2]]);
  });
}

test('zoom changes drag conversion and models without native physics still pan', () => {
  const {surface, calls, skeleton} = makeSurface('4.2');
  surface.view.zoom = 2;
  surface.pan(10, 5);
  assert.deepEqual(calls[0], ['move', 6, -3]);
  assert.deepEqual(surface.view, {zoom: 2, x: -6, y: 3});
  calls.length = 0;
  skeleton.physicsConstraints = [];
  surface.physicsActive = false;
  surface.pan(2, 4);
  surface.update(1 / 60);
  assert.deepEqual(calls, []);
});
