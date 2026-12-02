import { appendFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { timingSafeEqual } from 'node:crypto';

export const LIFECYCLE_PROTOCOL = 'director-service-lifecycle-v1';
export const ADMIN_HEADER = 'x-director-maintenance-token';

export function isLoopbackAddress(value) {
  const address = String(value || '').toLowerCase().replace(/^::ffff:/, '');
  return address === '127.0.0.1' || address === '::1';
}

export function authorizeMaintenance(peerAddress, supplied, configured) {
  if (!isLoopbackAddress(peerAddress) || typeof configured !== 'string' || configured.length < 43) return false;
  const left = Buffer.from(String(supplied || ''), 'utf8');
  const right = Buffer.from(configured, 'utf8');
  return left.length === right.length && timingSafeEqual(left, right);
}

export class ServiceLifecycle {
  constructor(service, identity, auditPath = '') {
    this.service = service;
    this.identity = Object.freeze({ ...identity });
    this.auditPath = auditPath;
    this.state = 'READY';
    this.activeRequests = 0;
    this.activeGenerationOperations = 0;
    this.pendingGenerationOperations = 0;
    this.activeJobIds = new Set();
    this.unknownJobIds = new Set();
    this.drainReason = '';
    this.shutdownRequested = false;
  }

  beginRequest() { this.activeRequests += 1; }
  endRequest() { this.activeRequests = Math.max(0, this.activeRequests - 1); }
  isDraining() { return ['DRAINING', 'SAFE_TO_STOP', 'STOPPED'].includes(this.state); }

  setJobSnapshot(activeIds = [], unknownIds = []) {
    this.activeJobIds = new Set(activeIds.map(String));
    this.unknownJobIds = new Set(unknownIds.map(String));
  }

  async beginMaintenance(operator, reason) {
    if (!String(operator || '').trim() || !String(reason || '').trim()) throw new Error('operator and reason are required');
    if (this.state !== 'READY') throw new Error('maintenance drain has already started');
    this.state = 'DRAINING';
    this.drainReason = String(reason).trim();
    await this.audit('MAINTENANCE_DRAINING', operator, reason, this.snapshot());
    return this.snapshot();
  }

  async markSafeToStop(operator, reason, { acknowledgedUnknownIds = [], currentAdminRequests = 1 } = {}) {
    if (!String(operator || '').trim() || !String(reason || '').trim()) throw new Error('operator and reason are required');
    if (this.state !== 'DRAINING') throw new Error('maintenance mode must be active before SAFE_TO_STOP');
    const otherRequests = Math.max(0, this.activeRequests - currentAdminRequests);
    if (otherRequests) throw new Error(`${otherRequests} active HTTP request(s) remain`);
    if (this.activeGenerationOperations || this.pendingGenerationOperations) throw new Error('generation operations remain active or queued');
    if (this.activeJobIds.size) throw new Error(`active jobs remain: ${[...this.activeJobIds].sort().join(', ')}`);
    const acknowledged = new Set(acknowledgedUnknownIds.map(String));
    const unexpected = [...acknowledged].filter((id) => !this.unknownJobIds.has(id));
    if (unexpected.length) throw new Error(`acknowledgement contains unobserved job IDs: ${unexpected.sort().join(', ')}`);
    const missing = [...this.unknownJobIds].filter((id) => !acknowledged.has(id));
    if (missing.length) throw new Error(`unknown jobs must be explicitly acknowledged and preserved: ${missing.sort().join(', ')}`);
    this.state = 'SAFE_TO_STOP';
    await this.audit('SAFE_TO_STOP', operator, reason, { ...this.snapshot(), preserved_unknown_job_ids: [...acknowledged].sort() });
    return this.snapshot();
  }

  async requestShutdown(operator, reason) {
    if (!String(operator || '').trim() || !String(reason || '').trim()) throw new Error('operator and reason are required');
    if (this.state !== 'SAFE_TO_STOP') throw new Error('shutdown requires SAFE_TO_STOP');
    this.shutdownRequested = true;
    await this.audit('SHUTDOWN_REQUESTED', operator, reason, this.snapshot());
    return this.snapshot();
  }

  async markStopped() {
    this.state = 'STOPPED';
    await this.audit('STOPPED', 'service', 'server close', { ...this.snapshot(), safe_to_stop_before_exit: this.shutdownRequested });
  }

  snapshot() {
    return {
      health: 'HEALTHY', readiness: this.state === 'READY' ? 'READY' : 'NOT_READY',
      lifecycle_state: this.state, safe_to_stop: this.state === 'SAFE_TO_STOP',
      active_requests: this.activeRequests,
      active_generation_operations: this.activeGenerationOperations,
      pending_generation_operations: this.pendingGenerationOperations,
      active_job_ids: [...this.activeJobIds].sort(), active_job_count: this.activeJobIds.size,
      unknown_job_ids: [...this.unknownJobIds].sort(), unknown_job_count: this.unknownJobIds.size,
      auto_resume: false, auto_resubmit: false,
      drain_reason: this.drainReason, shutdown_requested: this.shutdownRequested,
    };
  }

  async audit(event, operator, reason, detail) {
    if (!this.auditPath) return;
    await mkdir(path.dirname(this.auditPath), { recursive: true });
    const entry = { event, service: this.service, time: new Date().toISOString(), operator, reason, detail };
    await appendFile(this.auditPath, JSON.stringify(entry) + '\n', { encoding: 'utf8', flag: 'a' });
  }
}

