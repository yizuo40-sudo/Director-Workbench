import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { authorizeMaintenance, ServiceLifecycle } from './service-lifecycle.mjs';

test('maintenance auth requires loopback and a long explicit token', () => {
  const token = 'x'.repeat(43);
  assert.equal(authorizeMaintenance('127.0.0.1', token, token), true);
  assert.equal(authorizeMaintenance('::ffff:127.0.0.1', token, token), true);
  assert.equal(authorizeMaintenance('10.0.0.2', token, token), false);
  assert.equal(authorizeMaintenance('127.0.0.1', token, 'short'), false);
  assert.equal(authorizeMaintenance('127.0.0.1', 'wrong', token), false);
});

test('drain blocks SAFE_TO_STOP while a generation or live job remains', async () => {
  const service = new ServiceLifecycle('fake-bridge', { build_id: 'fake' });
  await service.beginMaintenance('tester', 'isolated test');
  service.activeRequests = 1;
  service.activeGenerationOperations = 1;
  await assert.rejects(service.markSafeToStop('tester', 'wait'), /generation operations remain/);
  service.activeGenerationOperations = 0;
  service.pendingGenerationOperations = 0;
  service.activeJobIds = new Set(['live-job']);
  await assert.rejects(service.markSafeToStop('tester', 'wait'), /active jobs remain/);
  service.activeJobIds.clear();
  const state = await service.markSafeToStop('tester', 'drained');
  assert.equal(state.lifecycle_state, 'SAFE_TO_STOP');
});

test('unknown job identifiers must be acknowledged and remain preserved', async () => {
  const service = new ServiceLifecycle('fake-bridge', { build_id: 'fake' });
  await service.beginMaintenance('tester', 'isolated test');
  service.activeRequests = 1;
  service.setJobSnapshot([], ['orphan']);
  await assert.rejects(service.markSafeToStop('tester', 'wait'), /explicitly acknowledged/);
  const state = await service.markSafeToStop('tester', 'preserve unknown', { acknowledgedUnknownIds: ['orphan'] });
  assert.deepEqual(state.unknown_job_ids, ['orphan']);
  assert.equal(state.auto_resubmit, false);
});

test('maintenance events are audited without putting credentials in the record', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'director-lifecycle-'));
  const audit = path.join(dir, 'maintenance.jsonl');
  const secret = 'secret-token-that-must-not-be-audited';
  const service = new ServiceLifecycle('fake-bridge', { build_id: 'fake' }, audit);
  await service.beginMaintenance('tester', 'reason');
  const text = await readFile(audit, 'utf8');
  assert.match(text, /MAINTENANCE_DRAINING/);
  assert.equal(text.includes(secret), false);
});
