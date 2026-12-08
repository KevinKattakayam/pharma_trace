import { afterEach, describe, expect, it, vi } from 'vitest';
vi.mock('./session', () => ({ getToken: async () => 'test-session', setToken: async () => {} }));
import api from './api';

afterEach(() => { vi.unstubAllGlobals(); });

describe('investigation API contract', () => {
  it('sends bearer credentials only to owner-scoped routes and bounds history', async () => {
    vi.stubGlobal('window', globalThis);
    const calls = [];
    vi.stubGlobal('fetch', async (url, options) => {
      calls.push({ url, options });
      return { ok: true, json: async () => ({ runs: [] }), headers: { get: () => null } };
    });
    await api.investigationHistory(500);
    await api.investigationHistory(20, undefined, 'opaque-cursor');
    await api.evidenceRun('run-id');
    await api.replayRun('run-id');
    await api.reassessRun('run-id', '2026-12-08', true);
    expect(calls.map(call => call.url)).toEqual([
      '/api/v1/investigation/history?limit=50',
      '/api/v1/investigation/history?limit=20&cursor=opaque-cursor',
      '/api/v1/verify/evidence/run-id',
      '/api/v1/investigation/runs/run-id/replay',
      '/api/v1/investigation/runs/run-id/reassess?as_of=2026-12-08&include_sources=true',
    ]);
    expect(calls.every(call => call.options.headers.Authorization === 'Bearer test-session')).toBe(true);
  });

  it('retrieves the signed bundle and reviewer inventory through their actual routes', async () => {
    vi.stubGlobal('window', globalThis);
    const urls = [];
    vi.stubGlobal('fetch', async (url, options) => {
      urls.push({ url, auth: options.headers.Authorization });
      return { ok: true, json: async () => ({}), headers: { get: () => null } };
    });
    await api.activeBundle();
    await api.regulatorySources(20, 40, 'cdsco-state');
    expect(urls).toEqual([
      { url: '/api/v1/investigation/bundles/active', auth: 'Bearer test-session' },
      { url: '/api/v1/regulatory/admin/sources?limit=20&offset=40&source_id=cdsco-state', auth: 'Bearer test-session' },
    ]);
  });

  it('marks counterfactual edits as isolated request data and uses the actual report verifier', async () => {
    vi.stubGlobal('window', globalThis);
    const calls = [];
    vi.stubGlobal('fetch', async (url, options) => {
      calls.push({ url, options });
      return { ok: true, json: async () => ({ status: 'unsigned' }), headers: { get: () => null } };
    });
    await api.counterfactualRun('run-id', [{ evidence_id: 'e1', normalized_value: '1000 mg' }], '2026-12-08');
    await api.verifyEvidenceReport({ format: 'test', payload: {} });
    expect(JSON.parse(calls[0].options.body)).toEqual({ edits: [{ evidence_id: 'e1', normalized_value: '1000 mg' }], as_of: '2026-12-08' });
    expect(calls[0].url).toBe('/api/v1/investigation/runs/run-id/counterfactual');
    expect(calls[1].url).toBe('/api/v1/investigation/reports/verify');
  });
});
