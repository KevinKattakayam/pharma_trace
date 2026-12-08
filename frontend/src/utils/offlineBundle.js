// Browser validation of pt-offline-bundle-1. The public-key trust map is supplied
// by the application build, never by the downloaded bundle.
export const BUNDLE_FORMAT = 'pt-offline-bundle-1';
const MAX_BYTES = 2_100_000;
const TRUSTED_HOSTS = new Set(['cdsco.gov.in', 'www.cdsco.gov.in', 'who.int', 'www.who.int', 'fda.gov', 'www.fda.gov']);
const DB_NAME = 'PharmaTraceOfflineBundle';

export function canonicalJson(value) {
  const string = item => {
    if (/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(item)) throw new Error('Invalid Unicode');
    return item.normalize('NFC');
  };
  const compare = (left, right) => {
    const a = Array.from(left, char => char.codePointAt(0)), b = Array.from(right, char => char.codePointAt(0));
    for (let i = 0; i < Math.min(a.length, b.length); i += 1) if (a[i] !== b[i]) return a[i] - b[i];
    return a.length - b.length;
  };
  const serialize = item => {
    if (item === null || typeof item === 'boolean') return JSON.stringify(item);
    if (typeof item === 'string') {
      return JSON.stringify(string(item));
    }
    if (typeof item === 'number' && Number.isSafeInteger(item)) return JSON.stringify(item);
    if (Array.isArray(item)) return `[${item.map(serialize).join(',')}]`;
    if (item && typeof item === 'object' && Object.getPrototypeOf(item) === Object.prototype) {
      const keys = Object.keys(item).map(key => [string(key), key]).sort((a, b) => compare(a[0], b[0]));
      if (keys.some((entry, index) => index && entry[0] === keys[index - 1][0])) throw new Error('Canonical key collision');
      return `{${keys.map(([clean, original]) => `${JSON.stringify(clean)}:${serialize(item[original])}`).join(',')}}`;
    }
    throw new Error('Unsupported canonical value');
  };
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Canonical root must be an object');
  return serialize(value);
}

const bytes = value => new TextEncoder().encode(canonicalJson(value));
const hex = data => Array.from(new Uint8Array(data), byte => byte.toString(16).padStart(2, '0')).join('');
const decoded = value => {
  if (typeof value !== 'string' || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value)) throw new Error('Invalid base64');
  return Uint8Array.from(atob(value), char => char.charCodeAt(0));
};
const officialUrl = value => {
  try { const url = new URL(value); return url.protocol === 'https:' && TRUSTED_HOSTS.has(url.hostname) && !url.username && !url.password && !url.port; }
  catch { return false; }
};
const eligible = row => row && !/^(sample:|synthetic:)/i.test(row.source_id || '') && row.source_id &&
  officialUrl(row.source_url) && row.review_status === 'reviewed' && row.publication_status === 'published' &&
  row.dataset === 'regulator' && !row.superseded && row.source_revision;
const eligiblePolicy = row => row && !/^(sample:|synthetic:)/i.test(row.source_id || '') && row.source_id &&
  officialUrl(row.official_url) && row.review_status === 'reviewed' && row.publication_status === 'published' &&
  row.dataset === 'regulator' && row.source_revision && row.version;
const reviewedScope = row => row?.reviewed === true && row.complete === true && row.current === true &&
  row.dataset === 'regulator' && row.source_id && row.source_revision && row.jurisdiction && row.scope &&
  row.source_as_of && row.reviewed_coverage === true;

export function configuredTrust() {
  try {
    const parsed = JSON.parse(import.meta.env.VITE_OFFLINE_TRUSTED_KEYS_JSON || '{}');
    return parsed && !Array.isArray(parsed) && typeof parsed === 'object' ? parsed : {};
  } catch { return {}; }
}

export async function validateBrowserBundle(bundle, trustedKeys = configuredTrust(), now = new Date()) {
  if (!bundle || bundle.format !== BUNDLE_FORMAT || !bundle.content || bundle.content.schema_version !== BUNDLE_FORMAT) return { state: 'incompatible' };
  try {
    const content = bundle.content;
    if (bytes(content).length > 2_000_000 || bytes(bundle).length > MAX_BYTES) return { state: 'invalid', reason: 'oversized' };
    if (!Number.isSafeInteger(content.sequence) || content.sequence < 1 || !content.bundle_id ||
        !Array.isArray(content.coverage) || content.coverage.length > 50 ||
        !Array.isArray(content.records) || content.records.length > 1000 ||
        !Array.isArray(content.candidate_references) || content.candidate_references.length > 1000 ||
        !Array.isArray(content.policies) || content.policies.length > 100) return { state: 'invalid' };
    if (content.records.some(row => !eligible(row)) || content.policies.some(row => !eligiblePolicy(row)) ||
        content.candidate_references.some(row => row.authority !== 'candidate_only')) return { state: 'invalid', reason: 'ineligible content' };
    const actualDigest = hex(await crypto.subtle.digest('SHA-256', bytes(content)));
    if (actualDigest !== bundle.content_digest) return { state: 'invalid', reason: 'digest mismatch' };
    const signature = bundle.signature;
    if (!signature) return { state: 'unsigned' };
    if (signature.algorithm !== 'Ed25519') return { state: 'incompatible', reason: 'signature algorithm' };
    const configured = trustedKeys?.[signature.key_id];
    if (!configured || configured !== signature.public_key_b64) return { state: 'untrusted_signer' };
    const key = await crypto.subtle.importKey('raw', decoded(configured), { name: 'Ed25519' }, false, ['verify']);
    const signed = { domain: BUNDLE_FORMAT, bundle_id: content.bundle_id, sequence: content.sequence,
      content_digest: bundle.content_digest, key_id: signature.key_id };
    if (!await crypto.subtle.verify('Ed25519', key, decoded(signature.value_b64), bytes(signed))) return { state: 'invalid', reason: 'signature mismatch' };
    const created = Date.parse(content.created_at), expiry = Date.parse(content.expires_at);
    if (!Number.isFinite(created) || !Number.isFinite(expiry) || !/[zZ]|[+-]\d\d:\d\d$/.test(content.created_at) ||
        !/[zZ]|[+-]\d\d:\d\d$/.test(content.expires_at) || expiry <= created) return { state: 'invalid', reason: 'time window' };
    if (!(now instanceof Date) || !Number.isFinite(now.getTime()) || now.getTime() < created) return { state: 'clock_uncertain', coverage: content.coverage };
    if (now.getTime() >= expiry) return { state: 'expired', coverage: content.coverage };
    return { state: content.coverage.length && content.coverage.every(reviewedScope) ? 'valid_scoped' : 'partially_covered',
      coverage: content.coverage, signer: signature.key_id };
  } catch { return { state: 'invalid' }; }
}

const requestResult = request => new Promise((resolve, reject) => {
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error || new Error('Browser storage failed'));
});
const openDb = async () => {
  const request = indexedDB.open(DB_NAME, 1);
  request.onupgradeneeded = () => request.result.createObjectStore('bundles');
  return new Promise((resolve, reject) => {
    let blocked = false;
    request.onsuccess = () => { if (blocked) request.result.close(); else resolve(request.result); };
    request.onerror = () => reject(request.error || new Error('Browser storage failed'));
    request.onblocked = () => { blocked = true; reject(new Error('Browser storage blocked by another tab')); };
  });
};
const complete = transaction => new Promise((resolve, reject) => {
  transaction.oncomplete = resolve;
  transaction.onerror = () => reject(transaction.error || new Error('Browser storage failed'));
  transaction.onabort = () => reject(transaction.error || new Error('Browser storage aborted'));
});

export async function installedBundleStatus(trustedKeys = configuredTrust(), now = new Date()) {
  const db = await openDb();
  try {
    const tx = db.transaction('bundles', 'readonly');
    const active = await requestResult(tx.objectStore('bundles').get('active'));
    if (!active) return { state: 'missing' };
    const checked = await validateBrowserBundle(active, trustedKeys, now);
    return { ...checked, bundle_id: active.content?.bundle_id, sequence: active.content?.sequence,
      expires_at: active.content?.expires_at, content_digest: active.content_digest };
  } finally { db.close(); }
}

export function replacementState(active, incoming) {
  if (!active) return 'install';
  const old = active.content, next = incoming.content;
  if (next.sequence < old.sequence || next.sequence === old.sequence &&
      (next.bundle_id !== old.bundle_id || incoming.content_digest !== active.content_digest)) return 'reject';
  return next.sequence === old.sequence ? 'already_installed' : 'replace';
}

export async function installBrowserBundle(bundle, trustedKeys = configuredTrust(), now = new Date()) {
  const checked = await validateBrowserBundle(bundle, trustedKeys, now);
  if (!['valid_scoped', 'partially_covered'].includes(checked.state)) throw new Error(`Bundle installation rejected: ${checked.state}`);
  const db = await openDb();
  try {
    // Read and write in one transaction so concurrent tabs cannot bypass rollback checks.
    const tx = db.transaction('bundles', 'readwrite');
    const done = complete(tx);
    const store = tx.objectStore('bundles');
    const active = await requestResult(store.get('active'));
    const replacement = replacementState(active, bundle);
    if (active) {
      if (replacement === 'reject') {
        tx.abort(); await done.catch(() => {});
        throw new Error('Older or conflicting bundle cannot replace the installed bundle');
      }
      if (replacement === 'already_installed') { await done; return { status: 'already_installed', ...checked }; }
      store.put(active, 'previous');
    }
    store.put(bundle, 'active');
    await done;
    return { status: 'installed', ...checked };
  } finally { db.close(); }
}

export async function clearBrowserBundles() {
  await new Promise((resolve, reject) => {
    const request = indexedDB.deleteDatabase(DB_NAME);
    request.onsuccess = resolve; request.onerror = () => reject(request.error || new Error('Bundle cleanup failed'));
    request.onblocked = () => reject(new Error('Bundle cleanup blocked by another tab'));
  });
}
