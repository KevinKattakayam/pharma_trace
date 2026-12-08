import { createHash, webcrypto } from 'node:crypto';
import { Buffer } from 'node:buffer';
import { describe, expect, it, vi } from 'vitest';
import { BUNDLE_FORMAT, canonicalJson, replacementState, validateBrowserBundle } from './offlineBundle';

vi.stubGlobal('crypto', webcrypto);
vi.stubGlobal('atob', value => Buffer.from(value, 'base64').toString('binary'));

async function signedBundle(coverage = []) {
  const pair = await webcrypto.subtle.generateKey('Ed25519', true, ['sign', 'verify']);
  const publicKey = Buffer.from(await webcrypto.subtle.exportKey('raw', pair.publicKey)).toString('base64');
  const content = { schema_version: BUNDLE_FORMAT, bundle_id: 'test-bundle', sequence: 1,
    created_at: '2026-12-01T00:00:00+00:00', expires_at: '2027-01-01T00:00:00+00:00',
    jurisdiction: 'IN', coverage, records: [], candidate_references: [], policies: [] };
  const content_digest = createHash('sha256').update(canonicalJson(content)).digest('hex');
  const signed = { domain: BUNDLE_FORMAT, bundle_id: content.bundle_id, sequence: 1,
    content_digest, key_id: 'test-key' };
  const value_b64 = Buffer.from(await webcrypto.subtle.sign('Ed25519', pair.privateKey,
    new TextEncoder().encode(canonicalJson(signed)))).toString('base64');
  return { bundle: { format: BUNDLE_FORMAT, content, content_digest,
    signature: { algorithm: 'Ed25519', key_id: 'test-key', public_key_b64: publicKey, value_b64 } },
    trust: { 'test-key': publicKey } };
}

describe('offline bundle browser validation', () => {
  it('matches the documented canonical representation and rejects floats', () => {
    expect(canonicalJson({ b: 'e\u0301', a: [1, null] })).toBe('{"a":[1,null],"b":"é"}');
    expect(() => canonicalJson({ value: 1.2 })).toThrow();
  });
  it('verifies a configured signer and keeps empty coverage partial', async () => {
    const { bundle, trust } = await signedBundle();
    expect((await validateBrowserBundle(bundle, trust, new Date('2026-12-08'))).state).toBe('partially_covered');
    expect((await validateBrowserBundle(bundle, {}, new Date('2026-12-08'))).state).toBe('untrusted_signer');
    expect((await validateBrowserBundle(bundle, trust, new Date('2027-02-01'))).state).toBe('expired');
  });
  it('accepts only signed, reviewed coverage and detects changed content', async () => {
    const coverage = [{ reviewed: true, complete: true, current: true, dataset: 'regulator',
      source_id: 'official', source_revision: 'rev-1', jurisdiction: 'IN', scope: 'test',
      source_as_of: '2026-12-01', reviewed_coverage: true }];
    const { bundle, trust } = await signedBundle(coverage);
    expect((await validateBrowserBundle(bundle, trust, new Date('2026-12-08'))).state).toBe('valid_scoped');
    bundle.content.coverage[0].complete = false;
    expect((await validateBrowserBundle(bundle, trust, new Date('2026-12-08'))).state).toBe('invalid');
  });
  it('rejects drafts, unsigned content and clock rollback', async () => {
    const { bundle, trust } = await signedBundle();
    bundle.content.records.push({ source_id: 'sample:bad', review_status: 'draft' });
    expect((await validateBrowserBundle(bundle, trust, new Date('2026-12-08'))).state).toBe('invalid');
    const fresh = await signedBundle();
    expect((await validateBrowserBundle(fresh.bundle, fresh.trust, new Date('2026-11-30'))).state).toBe('clock_uncertain');
    fresh.bundle.signature = null;
    expect((await validateBrowserBundle(fresh.bundle, fresh.trust, new Date('2026-12-08'))).state).toBe('unsigned');
  });
  it('rejects older or conflicting local replacements without losing the predecessor', async () => {
    const { bundle } = await signedBundle();
    expect(replacementState(null, bundle)).toBe('install');
    expect(replacementState(bundle, bundle)).toBe('already_installed');
    expect(replacementState(bundle, { ...bundle, content: { ...bundle.content, sequence: 0 } })).toBe('reject');
    expect(replacementState(bundle, { ...bundle, content_digest: 'different' })).toBe('reject');
    expect(replacementState(bundle, { ...bundle, content: { ...bundle.content, sequence: 2 } })).toBe('replace');
  });
  it('detects a signature changed without changing signed content', async () => {
    const { bundle, trust } = await signedBundle();
    bundle.signature.value_b64 = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==';
    expect((await validateBrowserBundle(bundle, trust, new Date('2026-12-08'))).state).toBe('invalid');
  });
});
