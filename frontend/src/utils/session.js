/** In-memory session token backed by encrypted IndexedDB (see cryptoStorage.js). */
import { clearStoredToken, getDecryptedTokenFromIndexedDB, storeEncryptedTokenInIndexedDB } from './cryptoStorage';

const LEGACY_KEY = 'pharmatrace_token';
let cached;
let loading;

/** Returns the bearer token or null. Migrates and deletes any legacy plaintext copy. */
export async function getToken() {
  if (cached !== undefined) return cached;
  if (!loading) loading = (async () => {
    const legacy = typeof localStorage !== 'undefined' ? localStorage.getItem(LEGACY_KEY) : null;
    if (legacy) {
      await storeEncryptedTokenInIndexedDB(legacy);
      localStorage.removeItem(LEGACY_KEY);
      cached = legacy;
    } else {
      cached = await getDecryptedTokenFromIndexedDB();
    }
    return cached;
  })().finally(() => { loading = undefined; });
  return loading;
}

export async function setToken(token) {
  // A sign-in or sign-out must win over an in-flight legacy migration.
  if (loading) await loading.catch(() => {});
  cached = token || null;
  if (typeof localStorage !== 'undefined') localStorage.removeItem(LEGACY_KEY);
  await (token ? storeEncryptedTokenInIndexedDB(token) : clearStoredToken());
}

export async function clearToken() {
  return setToken(null);
}
