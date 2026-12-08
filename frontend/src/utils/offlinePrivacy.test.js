import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

describe('offline privacy boundary', () => {
  it('pre-caches only build assets and removes legacy private response caches', () => {
    const worker = readFileSync(new URL('../service-worker.js', import.meta.url), 'utf8');
    expect(worker).toContain('precacheAndRoute(self.__WB_MANIFEST || [])');
    expect(worker).toContain("caches.delete(name)");
    expect(worker).toContain("createHandlerBoundToURL('/index.html')");
    expect(worker).toContain('registerRoute(new NavigationRoute(');
    expect(worker).toContain('denylist: [/^\\/api\\//]');
    expect(worker).not.toContain('NetworkFirst');
    expect(worker).not.toContain('CacheFirst');
    expect(worker).not.toContain("addEventListener('fetch'");
    expect(worker).not.toContain('sync_queue');
  });
});
