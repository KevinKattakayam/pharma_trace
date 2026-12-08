import { describe, expect, it } from 'vitest';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { ocrAssetPaths } from './ocrWorker';

describe('offline browser OCR assets', () => {
  it('uses only bundled same-origin paths and includes worker, core and English data', () => {
    const paths = ocrAssetPaths();
    for (const path of [paths.workerPath, paths.corePath, `${paths.corePath.slice(0, -3)}`, `${paths.langPath}/eng.traineddata.gz`]) {
      expect(path).not.toMatch(/^https?:\/\//);
      expect(existsSync(resolve('public', path.replace(/^\//, '')))).toBe(true);
    }
    expect(paths.gzip).toBe(true);
    expect(paths.workerBlobURL).toBe(false);
  });
});
