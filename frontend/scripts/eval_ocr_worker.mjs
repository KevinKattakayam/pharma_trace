// Installed Tesseract.js Node worker with the same bundled English/core bytes.
// This is not a browser UI test; no network or user photographs are used.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import Tesseract from 'tesseract.js';

const manifest = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const ocrDir = resolve('public/ocr');
const worker = await Tesseract.createWorker('eng', 1, {
  langPath: ocrDir,
  corePath: resolve(ocrDir, 'tesseract-core-lstm.wasm.js'),
  gzip: true,
  cacheMethod: 'none',
});
const rows = [];
try {
  for (const entry of manifest.cases) {
    for (const variant of ['raw', 'processed']) {
      const start = performance.now();
      const { data } = await worker.recognize(entry[variant]);
      rows.push({ id: entry.id, partition: entry.partition, kind: entry.kind, variant,
        text: data.text.trim(), engine_confidence: data.confidence,
        latency_ms: Math.round((performance.now() - start) * 10) / 10 });
    }
  }
} finally {
  await worker.terminate();
}
console.log(JSON.stringify({ version: manifest.version, engine: 'Tesseract.js 7 Node worker, bundled English/core bytes',
  browser_ui_executed: false,
  language_sha256: createHash('sha256').update(readFileSync(resolve(ocrDir, 'eng.traineddata.gz'))).digest('hex'), rows }, null, 2));
