import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const root = new URL('../../', import.meta.url);
const read = path => readFileSync(new URL(path, root));

describe('locally served typography', () => {
  it('does not load Google Fonts from the document or stylesheet', () => {
    const entry = read('index.html').toString();
    const css = read('src/index.css').toString();
    expect(entry + css).not.toMatch(/fonts\.(?:googleapis|gstatic)\.com/);
    expect(css).toContain("url('/fonts/noto-sans-latin-regular.woff2')");
    expect(css).toContain("url('/fonts/noto-sans-latin-bold.woff2')");
  });

  it('includes both WOFF2 faces and their redistribution notice', () => {
    for (const weight of ['regular', 'bold']) {
      expect(read(`public/fonts/noto-sans-latin-${weight}.woff2`).subarray(0, 4).toString()).toBe('wOF2');
    }
    expect(read('public/fonts/NOTO-LICENSE.txt').toString()).toContain('SIL Open Font License');
  });
});
