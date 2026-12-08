/** Real browser -> Vite proxy -> FastAPI -> disposable SQLite acceptance.
 * External pharmaceutical providers are unavailable stand-ins in the test server.
 * The browser OCR worker is real; no API request is mocked in Playwright.
 */
import { createHmac } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { chromium } from 'playwright';

const base = process.env.PT_FULLSTACK_FRONTEND || 'http://127.0.0.1:5178';
const fixture = process.env.PT_FULLSTACK_FIXTURE || '/tmp/pharmatrace-browser-fixtures/serif_clean-raw.png';
const secret = process.env.PT_FULLSTACK_JWT_SECRET;
if (!secret) throw new Error('Set PT_FULLSTACK_JWT_SECRET to the disposable backend JWT secret');
const output = resolve(process.env.PT_FULLSTACK_BROWSER_OUT || '/tmp/pharmatrace-v21-fullstack-browser.json');
const b64 = value => Buffer.from(JSON.stringify(value)).toString('base64url');
const data = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: 'synthetic-browser-owner', role: 'user',
  clinic_id: 'synthetic-browser-clinic', exp: Math.floor(Date.now() / 1000) + 600 })}`;
const token = `${data}.${createHmac('sha256', secret).update(data).digest('base64url')}`;
const report = { kind: 'real Chromium + browser OCR + real FastAPI HTTP + disposable SQLite', checks: [],
  backendResponses: [], externalRequests: [], errors: [] };
const mandatoryChecks = [
  'real barcode verification persisted', 'neutral assessment', 'real browser OCR sent to real backend',
  'external vision unconsented', 'real image evidence persisted', 'real owner history visible',
  'real historical replay displayed', 'real signed report exported', 'no external browser requests',
];
const check = (name, condition, detail = '') => {
  report.checks.push({ name, passed: Boolean(condition), detail });
  if (!condition) throw new Error(`${name}: ${detail}`);
};
let browser;
try {
  browser = await chromium.launch({ executablePath: process.env.PT_ACCEPT_CHROME || '/usr/bin/google-chrome', headless: true });
  report.browser = browser.version();
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  context.on('request', request => {
    const url = new URL(request.url());
    if (!['127.0.0.1', 'localhost'].includes(url.hostname) && !['data:', 'blob:'].includes(url.protocol))
      report.externalRequests.push(url.href);
  });
  const page = await context.newPage();
  page.on('pageerror', error => report.errors.push(`Page error: ${error.message}`));
  await page.addInitScript(value => localStorage.setItem('pharmatrace_token', value), token);
  await page.goto(`${base}/scan`, { waitUntil: 'domcontentloaded' });
  const barcodeResponse = page.waitForResponse(response => response.url().endsWith('/api/v1/verify/barcode'));
  await page.locator('#manual-input').fill(`SYNTHETIC-BROWSER-${Date.now()}`);
  await page.locator('#btn-manual-verify').click();
  const barcode = await (await barcodeResponse).json();
  report.backendResponses.push({ route: 'barcode', status: barcode.evidence_persistence, id: barcode.evidence_reference });
  check('real barcode verification persisted', barcode.evidence_persistence === 'recorded' && Boolean(barcode.evidence_reference));
  await page.getByText('Physical authenticity not established').first().waitFor();
  check('neutral assessment', barcode.assessment.physical_authenticity === 'not_established' &&
    barcode.assessment.chemical_quality === 'not_assessed');
  await page.locator('#btn-scan-another').click();
  const imageResponse = page.waitForResponse(response => response.url().endsWith('/api/v1/verify/image'), { timeout: 60000 });
  const imageRequest = page.waitForRequest(request => request.url().endsWith('/api/v1/verify/image'), { timeout: 60000 });
  const ocrStarted = performance.now();
  await page.locator('#package-photo-upload').setInputFiles(fixture);
  await imageRequest;
  report.browserOcrToSubmissionMs = Math.round(performance.now() - ocrStarted);
  const response = await imageResponse;
  const image = await response.json();
  const payload = response.request().postDataJSON();
  report.backendResponses.push({ route: 'image', status: image.evidence_persistence, id: image.evidence_reference,
    ocrText: payload.extracted_text });
  check('real browser OCR sent to real backend', response.ok() && /BRAND|BATCH|STRENGTH/i.test(payload.extracted_text || ''),
    payload.extracted_text || 'missing');
  check('external vision unconsented', payload.allow_external_vision !== true);
  check('real image evidence persisted', image.evidence_persistence === 'recorded' && Boolean(image.evidence_reference));
  await page.goto(`${base}/investigation`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { name: 'Verification history' }).waitFor();
  check('real owner history visible', (await page.getByText(image.evidence_reference).count()) > 0);
  await page.goto(`${base}/investigation/${encodeURIComponent(image.evidence_reference)}`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { name: 'Decision investigation' }).waitFor();
  const replayResponse = page.waitForResponse(response => response.url().endsWith(`/api/v1/investigation/runs/${image.evidence_reference}/replay`));
  await page.getByRole('button', { name: 'Replay recorded context' }).click();
  const replay = await (await replayResponse).json();
  check('real historical replay displayed', replay.mode === 'historical' && Boolean(replay.stages) &&
    (await page.getByText('Replay', { exact: false }).count()) > 0);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download JSON report' }).click();
  const downloaded = await download;
  const exported = JSON.parse(readFileSync(await downloaded.path(), 'utf8'));
  check('real signed report exported', downloaded.suggestedFilename().endsWith('.json') &&
    Boolean(exported.signature?.value_b64) && Boolean(exported.content_digest));
  check('no external browser requests', report.externalRequests.length === 0, report.externalRequests.join(', '));
  await context.close();
} catch (error) {
  report.errors.push(String(error.stack || error));
} finally {
  if (browser) await browser.close();
  for (const name of mandatoryChecks) {
    if (!report.checks.some(item => item.name === name)) {
      report.checks.push({ name, passed: false, detail: 'Not executed after an earlier failure' });
    }
  }
  mkdirSync(resolve(output, '..'), { recursive: true });
  writeFileSync(output, JSON.stringify(report, null, 2) + '\n');
  console.log(`Full-stack browser result: ${output}`);
}
if (report.errors.length || report.checks.some(item => !item.passed)) process.exitCode = 1;
