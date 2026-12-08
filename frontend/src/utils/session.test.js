import { beforeEach, describe, expect, it, vi } from 'vitest';

const storage = vi.hoisted(() => ({
  clear: vi.fn(async () => {}),
  read: vi.fn(async () => null),
  write: vi.fn(async () => {}),
}));
vi.mock('./cryptoStorage', () => ({
  clearStoredToken: storage.clear,
  getDecryptedTokenFromIndexedDB: storage.read,
  storeEncryptedTokenInIndexedDB: storage.write,
}));

beforeEach(() => {
  vi.resetModules();
  storage.clear.mockClear(); storage.read.mockClear(); storage.write.mockClear();
  const values = new Map([['pharmatrace_token', 'legacy-test-token']]);
  vi.stubGlobal('localStorage', {
    getItem: key => values.get(key) ?? null,
    removeItem: key => values.delete(key),
  });
});

describe('session migration', () => {
  it('does not resurrect a legacy token when sign-out races its encrypted write', async () => {
    let release;
    storage.write.mockImplementationOnce(() => new Promise(resolve => { release = resolve; }));
    const session = await import('./session');
    const migration = session.getToken();
    const signOut = session.clearToken();
    release();
    await Promise.all([migration, signOut]);
    expect(await session.getToken()).toBeNull();
    expect(localStorage.getItem('pharmatrace_token')).toBeNull();
    expect(storage.clear).toHaveBeenCalledOnce();
  });
});
