# Bundled English OCR assets

The browser scanner loads these files from the application's own origin. No
Tesseract CDN or language-data host is required after deployment.

- `worker.min.js`: installed `tesseract.js` 7.0.0 package, Apache-2.0.
- `tesseract-core-lstm.wasm.js` and `.wasm`: installed `tesseract.js-core`
  package, Apache-2.0.
- `eng.traineddata.gz`: deterministic gzip (`gzip -n`) of the locally installed
  Debian `tesseract-ocr-eng` data from `tessdata_fast`, Apache-2.0. See the
  included copyright notice.

The worker is terminated after each capture and component unmount. Browser
OCR output remains client-supplied, unreviewed evidence on the API.
