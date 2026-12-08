import Tesseract from 'tesseract.js';

// All OCR worker, WASM and English language bytes are served with this build.
// No default Tesseract CDN or language-data endpoint is contacted.
export const ocrAssetPaths = () => {
  const base = import.meta.env.BASE_URL || '/';
  return {
    workerPath: `${base}ocr/worker.min.js`,
    corePath: `${base}ocr/tesseract-core-lstm.wasm.js`,
    langPath: `${base}ocr`,
    gzip: true,
    workerBlobURL: false,
  };
};

export const createLocalOcrWorker = () => Tesseract.createWorker('eng', 1, ocrAssetPaths());
