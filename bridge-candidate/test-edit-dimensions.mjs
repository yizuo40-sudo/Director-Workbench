import test from 'node:test';
import assert from 'node:assert/strict';
import { editDimensions } from './edit-dimensions.mjs';

test('custom width preserves 16:9, portrait, and square aspect ratios', () => {
  assert.deepEqual(editDimensions({ aspect: '16:9', targetWidth: 640 }), { width: 640, height: 360 });
  assert.deepEqual(editDimensions({ aspect: '9:16', targetWidth: 640 }), { width: 640, height: 1138 });
  assert.deepEqual(editDimensions({ aspect: '1:1', targetWidth: 640 }), { width: 640, height: 640 });
});

test('default 720p and 1080p dimensions retain the selected aspect', () => {
  assert.deepEqual(editDimensions({ aspect: '16:9', targetResolution: '720p' }), { width: 1280, height: 720 });
  assert.deepEqual(editDimensions({ aspect: '9:16', targetResolution: '720p' }), { width: 1280, height: 2276 });
  assert.deepEqual(editDimensions({ aspect: '1:1', targetResolution: '1080p' }), { width: 1080, height: 1080 });
});

test('oversized portrait output is rejected rather than silently cropped or distorted', () => {
  assert.throws(() => editDimensions({ aspect: '9:16', targetWidth: 7680 }), /exceeds the 4320-pixel height limit/);
});
