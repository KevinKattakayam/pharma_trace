import React, { useState, useCallback, useEffect, useRef } from 'react';
import { useScanner } from '../hooks/useScanner';
import { checkOfflineCache, requestPersistentStorage } from '../utils/cache';
import { createLocalOcrWorker } from '../utils/ocrWorker';

export default function Scanner({ onBarcodeScan, onImageCapture, onManualEntry, onCachedResult, requireExpiry = false }) {
  const { videoRef, isScanning, error, startCamera, stopCamera, captureFrame } = useScanner();
  const [manualInput, setManualInput] = useState('');
  const [mode, setMode] = useState('manual'); // Start in manual — safest default
  const [isProcessingAI, setIsProcessingAI] = useState(false);
  const [persistenceFailed, setPersistenceFailed] = useState(false);
  const [isAwaitingExpiry, setIsAwaitingExpiry] = useState(false);
  const [allowExternalVision, setAllowExternalVision] = useState(false);
  const cameraRequested = useRef(false);
  const ocrWorkerRef = useRef(null);

  useEffect(() => {
    return () => {
      if (ocrWorkerRef.current) {
        ocrWorkerRef.current.terminate();
        ocrWorkerRef.current = null;
      }
    };
  }, []);

  // Camera startup — only when user explicitly requests a camera mode
  const switchToCamera = useCallback((targetMode) => {
    setMode(targetMode);
    cameraRequested.current = true;
    startCamera();
  }, [startCamera]);

  // If camera fails after user requested it, auto-fallback to manual
  useEffect(() => {
    if (error && cameraRequested.current) {
      cameraRequested.current = false;
    }
  }, [error]);

  const formatCachedResult = async (cached) => {
    let warningSeverity = 'info';
    let ageStr = 'recently';
    if (cached.cached_at) {
       const hours = (Date.now() - cached.cached_at) / (1000 * 60 * 60);
       if (hours > 48) warningSeverity = 'warning';
       const days = Math.floor(hours / 24);
       ageStr = days > 0 ? `${days} days ago` : `${Math.floor(hours)} hours ago`;
    }
    
    const verdictStr = 'unknown';
    const confidenceVal = 0; // legacy field only; no offline authenticity probability
    let labelText = `Local cached reference for ${cached.name}, saved ${ageStr}. Identity and source freshness need confirmation.`;
    
    if (cached.identification_uncertain) {
       warningSeverity = 'warning';
       labelText = `Medicine identity is uncertain. Confirm the printed strength and dosage form with a pharmacist.`;
    } else if (cached.fuzzy_matched) {
       labelText = `Possible cached name: ${cached.name}. Confirm the exact product and strength before relying on this record.`;
    }

    const payload = {
      verification_id: `offline-${Date.now()}`,
      source: 'offline_cache',
      verdict: verdictStr,
      confidence: confidenceVal,
      assessment: { identity: cached.fuzzy_matched || cached.identification_uncertain ? 'ambiguous' : 'unresolved',
        record_existence: 'unavailable', packaging_consistency: 'insufficient_evidence',
        regulatory_alert: 'unavailable', serialized_identifier: 'not_checked',
        physical_authenticity: 'not_established', chemical_quality: 'not_assessed', requires_human_review: true },
      brand_name: cached.name,
      generic_name: cached.generic_name,
      product_type: 'Offline Cache',
      identification_source: cached.identification_uncertain ? 'Uncertain Identification' : (cached.fuzzy_matched ? 'Fuzzy Match Offline' : 'Exact Match Offline'),
      evidence: [{ check: 'offline_cache', status: warningSeverity === 'warning' ? 'warn' : 'pass', description: labelText }],
      side_effects: [
         { severity: 'mild', description: cached.uses },
         { severity: 'moderate', description: cached.warnings },
         { severity: 'severe', description: cached.interactions }
      ],
      cached_at: cached.cached_at,
      warning_severity: warningSeverity
    };

    return payload;
  };

  // Barcode decode loop
  useEffect(() => {
    let codeReader;
    let isDecoding = true;

    if (mode === 'barcode' && isScanning && videoRef.current && !isAwaitingExpiry) {
      import('@zxing/library').then(({ BrowserMultiFormatReader }) => {
        codeReader = new BrowserMultiFormatReader();
        const decodeLoop = async () => {
          if (!isDecoding || isAwaitingExpiry) return;
          try {
            const result = await codeReader.decodeOnceFromVideoElement(videoRef.current);
            if (result && result.text) {
              const barcode = result.text.trim();
              
              const finishScan = async (frameToPass) => {
                const cached = await checkOfflineCache(barcode);
                if (cached && onCachedResult) {
                  const formatted = await formatCachedResult(cached);
                  onCachedResult(formatted, barcode);
                } else if (onBarcodeScan) {
                  onBarcodeScan(barcode, frameToPass);
                } else if (onManualEntry) {
                  onManualEntry(barcode, frameToPass);
                }
                isDecoding = false;
                stopCamera();
              };

              if (requireExpiry) {
                 setIsAwaitingExpiry(true);
                 setTimeout(() => {
                    const frame = captureFrame();
                    setIsAwaitingExpiry(false);
                    finishScan(frame);
                 }, 1500);
                 return;
              } else {
                 const frame = captureFrame();
                 finishScan(frame);
              }
            }
          } catch {
            // No barcode found in current frame, loop
            if (isDecoding && !isAwaitingExpiry) setTimeout(decodeLoop, 100);
          }
        };
        decodeLoop();
      });
    }

    return () => {
      isDecoding = false;
      if (codeReader) codeReader.reset();
    };
  }, [mode, isScanning, onManualEntry, onCachedResult, stopCamera, videoRef, requireExpiry, isAwaitingExpiry]);

  /** Downsample for bounded upload; release temporary object URLs after use. */
  const compressToWebP = useCallback(async (source) => {
    return new Promise((resolve) => {
      const img = new Image();
      const objectUrl = source instanceof Blob ? URL.createObjectURL(source) : null;
      img.onload = () => {
        const canvas = document.createElement('canvas');
        // Scale down to max 800px on longest side for bandwidth efficiency
        const MAX_DIM = 800;
        let w = img.width, h = img.height;
        if (w > MAX_DIM || h > MAX_DIM) {
          const ratio = Math.min(MAX_DIM / w, MAX_DIM / h);
          w = Math.round(w * ratio);
          h = Math.round(h * ratio);
        }
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0, w, h);
        // WebP at quality 0.6 typically yields ~30-50KB for medicine packaging
        const webpDataUrl = canvas.toDataURL('image/webp', 0.6);
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        resolve(webpDataUrl.replace(/^data:image\/webp;base64,/, ''));
      };
      img.onerror = () => {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        resolve(null);
      };
      if (typeof source === 'string') {
        img.src = source;
      } else if (source instanceof Blob) {
        img.src = objectUrl;
      }
    });
  }, []);

  const processImage = useCallback(async (captured) => {
    if (!captured) return;

    // Hard file size cap of 5MB before upload
    if (captured.blob && captured.blob.size > 5 * 1024 * 1024) {
      alert("Image too large (> 5MB). Please move closer to the label or retake photo in lower resolution.");
      return;
    }

    const ocrInput = captured.blob || captured.dataUrl;
    if (ocrInput && onImageCapture) { 
      stopCamera(); 
      setIsProcessingAI(true);
      
      let extractedText = '';
      const isOnline = navigator.onLine;

      // The same bundled, on-device OCR worker runs online and offline. Its
      // engine confidence is diagnostic only and never an authenticity score.
      try {
        if (!ocrWorkerRef.current) ocrWorkerRef.current = await createLocalOcrWorker();
        const { data: { text, confidence } } = await ocrWorkerRef.current.recognize(ocrInput);
        extractedText = text.trim();
        if (!isOnline && confidence >= 70) {
          const cached = await checkOfflineCache(extractedText);
          if (cached && onCachedResult) {
            const formatted = await formatCachedResult(cached);
            onCachedResult(formatted);
            return;
          }
        }
      } catch (err) {
        console.error("Local OCR unavailable:", err);
      } finally {
        if (ocrWorkerRef.current) {
          try { await ocrWorkerRef.current.terminate(); }
          catch (error) { console.warn('OCR worker cleanup failed', error); }
          ocrWorkerRef.current = null;
        }
        setIsProcessingAI(false);
      }

      // Compress image to WebP for efficient network transfer
      const sourceForB64 = captured.dataUrl || captured.blob;
      let b64 = '';
      if (isOnline && sourceForB64) {
        // WebP compression: ~40KB vs ~2MB raw JPEG
        b64 = await compressToWebP(sourceForB64) || '';
      }
      
      // Fallback to raw base64 if WebP compression failed or offline
      if (!b64) {
        if (captured.dataUrl) {
          b64 = captured.dataUrl.replace(/^data:image\/[a-z]+;base64,/, '');
        } else if (captured.blob) {
          const buf = await captured.blob.arrayBuffer();
          let binary = '';
          const bytes = new Uint8Array(buf);
          for (let i = 0; i < bytes.byteLength; i++) {
            binary += String.fromCharCode(bytes[i]);
          }
          b64 = window.btoa(binary);
        }
      }

      setIsProcessingAI(false);
      onImageCapture({ 
        image: b64, 
        extracted_text: extractedText || undefined,
        allow_external_vision: allowExternalVision,
        compression: isOnline ? 'webp' : 'raw'
      }); 
    }
  }, [onImageCapture, stopCamera, onCachedResult, compressToWebP, allowExternalVision]);

  const handleCapture = useCallback(async () => {
    await processImage(await captureFrame());
  }, [captureFrame, processImage]);

  const handleImageFile = useCallback(async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    event.target.value = '';
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      alert('Use a JPEG, PNG or WebP image.');
      return;
    }
    await processImage({ blob: file });
  }, [processImage]);

  const handleManualSubmit = useCallback(async (e) => {
    e.preventDefault();
    const persisted = await requestPersistentStorage();
    if (!persisted && !persistenceFailed) setPersistenceFailed(true);
    
    const query = manualInput.trim();
    if (query) { 
      const cached = await checkOfflineCache(query);
      if (cached && onCachedResult) {
        const formatted = await formatCachedResult(cached);
        onCachedResult(formatted, query);
      } else if (onManualEntry) {
        onManualEntry(query); 
      }
      setManualInput(''); 
    }
  }, [manualInput, onManualEntry, onCachedResult, persistenceFailed]);

  return (
    <div className="anim">
      {persistenceFailed && (
        <div style={{ background: 'var(--warn-bg)', color: 'var(--warn)', padding: '0.75rem', borderRadius: '8px', marginBottom: '1.5rem', border: '1px solid var(--warn)', fontSize: '0.8125rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
           <span>Your browser may clear offline data under storage pressure. Install the app for guaranteed offline access.</span>
           <button onClick={() => setPersistenceFailed(false)} style={{ background: 'transparent', border: 'none', color: 'var(--warn)', cursor: 'pointer', fontWeight: 'bold' }}>x</button>
        </div>
      )}

      {/* Camera Viewport — only when camera mode is active */}
      {mode !== 'manual' && (
        <div className="scanner-fullscreen">
          <video ref={videoRef} className="scanner-fullscreen__video" autoPlay playsInline muted />
          
          {error ? (
            <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '2rem', textAlign: 'center', zIndex: 201, background: 'rgba(0,0,0,0.9)' }}>
              <div style={{ width: 56, height: 56, borderRadius: '50%', background: 'rgba(239, 68, 68, 0.15)', color: '#ef4444', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: '28px', fontWeight: 800, marginBottom: '1.25rem' }}>!</div>
              <p style={{ color: '#fff', fontSize: '16px', fontWeight: 600, marginBottom: '0.5rem' }}>Camera Unavailable</p>
              <p style={{ color: 'rgba(255,255,255,0.6)', fontSize: '13px', marginBottom: '2rem', maxWidth: 300 }}>{error}</p>
              <button className="btn btn--primary" onClick={() => { setMode('manual'); stopCamera(); }} style={{ width: '100%', maxWidth: 280 }}>
                Use Manual Entry Instead
              </button>
            </div>
          ) : (
            <>
              <div className="scanner-fullscreen__overlay">
                <div className="scanner-fullscreen__crop" />
              </div>

              <div style={{
                position: 'absolute', top: '4rem', left: '0', right: '0', textAlign: 'center',
                color: '#fff', fontSize: '15px', fontWeight: 600, zIndex: 201
              }}>
                {isScanning ? (
                  mode === 'barcode' ? 'Align barcode within the frame' : 'Hold steady — tap circle to capture'
                ) : (
                  <span style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.5rem' }}>
                    <span className="spinner" style={{ width: 14, height: 14, borderColor: 'rgba(255,255,255,0.3)', borderTopColor: '#fff' }} />
                    Starting camera...
                  </span>
                )}
              </div>
              
              {/* Photo capture button */}
              {isScanning && mode === 'photo' && (
                <div style={{ position: 'absolute', bottom: '4rem', left: '0', right: '0', display: 'flex', justifyContent: 'center', zIndex: 201 }}>
                  <button 
                    onClick={handleCapture}
                    aria-label="Capture photo"
                    style={{
                      width: '72px', height: '72px', borderRadius: '50%', background: '#fff',
                      border: '4px solid rgba(255,255,255,0.4)', backgroundClip: 'padding-box',
                      boxShadow: '0 4px 12px rgba(0,0,0,0.3)'
                    }}
                  />
                </div>
              )}

              {/* Mode switcher at bottom — barcode vs photo */}
              {isScanning && (
                <div style={{ position: 'absolute', bottom: mode === 'photo' ? '8rem' : '4rem', left: '0', right: '0', display: 'flex', justifyContent: 'center', gap: '0.75rem', zIndex: 201 }}>
                  <button 
                    onClick={() => setMode('barcode')}
                    style={{
                      padding: '0.5rem 1rem', borderRadius: '20px', fontSize: '13px', fontWeight: 600,
                      background: mode === 'barcode' ? 'var(--primary)' : 'rgba(255,255,255,0.15)',
                      color: '#fff', border: 'none', cursor: 'pointer'
                    }}
                  >
                    Barcode
                  </button>
                  <button 
                    onClick={() => setMode('photo')}
                    style={{
                      padding: '0.5rem 1rem', borderRadius: '20px', fontSize: '13px', fontWeight: 600,
                      background: mode === 'photo' ? 'var(--primary)' : 'rgba(255,255,255,0.15)',
                      color: '#fff', border: 'none', cursor: 'pointer'
                    }}
                  >
                    AI Photo
                  </button>
                </div>
              )}
            </>
          )}

          {/* Close button — always visible */}
          <button className="scanner-fullscreen__close" onClick={() => { setMode('manual'); stopCamera(); }}>
            <svg viewBox="0 0 24 24" width="24" height="24" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
          </button>
          
          {isAwaitingExpiry && !error && (
             <div className="anim" style={{ position: 'absolute', inset: 0, background: 'rgba(0,0,0,0.85)', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', color: '#fff', zIndex: 202, padding: '2rem', textAlign: 'center' }}>
                <svg viewBox="0 0 24 24" width="48" height="48" stroke="var(--primary)" strokeWidth="2" fill="none" style={{marginBottom: '1rem'}}><rect x="3" y="4" width="18" height="18" rx="2" ry="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
                <h3 style={{ fontSize: '24px', fontWeight: 700, marginBottom: '0.5rem', color: 'var(--text-inv)' }}>Barcode Captured!</h3>
                <p style={{ fontSize: '15px', color: 'var(--text-muted)' }}>Now show the expiry date...</p>
             </div>
          )}
        </div>
      )}

      {/* Manual Entry — universal search */}
      {mode === 'manual' && (
        <div className="card anim" style={{ maxWidth: 440, margin: '0 auto', padding: '2rem' }}>
          <form onSubmit={handleManualSubmit}>
            <div className="form-group" style={{ marginBottom: '1.5rem' }}>
              <label className="label-text" htmlFor="manual-input" style={{ display: 'block', marginBottom: '0.5rem' }}>
                Search Medicine
              </label>
              <input 
                id="manual-input" 
                type="text" 
                value={manualInput} 
                onChange={(e) => setManualInput(e.target.value)}
                placeholder="Drug name, barcode, batch number, or NDC" 
                style={{ fontSize: '16px', fontWeight: 500, width: '100%' }}
                autoComplete="off" 
                autoFocus 
              />
              <p style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '0.5rem' }}>
                Accepts any identifier: brand name (Crocin, Dolo), generic name (Paracetamol), barcode, batch number, or US NDC code.
              </p>
            </div>
            <button 
              type="submit" 
              className="btn btn--primary" 
              disabled={!manualInput.trim()} 
              id="btn-manual-verify"
              style={{ marginBottom: '1rem', width: '100%' }}
            >
              Verify Medicine
            </button>
          </form>

          <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1.5rem' }}>
            <button 
              type="button" 
              className="btn btn--secondary" 
              onClick={() => switchToCamera('barcode')} 
              style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.5rem' }}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M3 7V5a2 2 0 012-2h2"/><path d="M17 3h2a2 2 0 012 2v2"/><path d="M21 17v2a2 2 0 01-2 2h-2"/><path d="M7 21H5a2 2 0 01-2-2v-2"/><line x1="7" y1="12" x2="17" y2="12"/></svg>
              Scan Barcode
            </button>
            <button 
              type="button" 
              className="btn btn--secondary" 
              onClick={() => switchToCamera('photo')} 
              style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '0.5rem' }}
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M23 19a2 2 0 01-2 2H3a2 2 0 01-2-2V8a2 2 0 012-2h4l2-3h6l2 3h4a2 2 0 012 2z"/><circle cx="12" cy="13" r="4"/></svg>
              AI Photo
            </button>
          </div>

          <label className="label-text" htmlFor="package-photo-upload">Or choose a package photo</label>
          <input id="package-photo-upload" type="file" accept="image/jpeg,image/png,image/webp" onChange={handleImageFile} />
          <p style={{ fontSize: '12px', color: 'var(--text-muted)', marginBottom: '1.5rem' }}>
            Text extraction runs on this device. Your photo is submitted for verification; external vision analysis is off by default.
          </p>
          <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'flex-start', marginBottom: '1.5rem', fontSize: '12px' }}>
            <input type="checkbox" checked={allowExternalVision} onChange={event => setAllowExternalVision(event.target.checked)} />
            Allow this photo to be sent to the configured external vision provider for additional analysis. This cannot establish physical authenticity.
          </label>

          <div style={{ padding: '0.75rem 1rem', background: 'var(--bg-secondary)', borderRadius: '10px', fontSize: '12px', color: 'var(--text-muted)' }}>
            <strong style={{ color: 'var(--text-main)' }}>Demo:</strong> Try entering <span style={{ fontFamily: 'monospace', color: 'var(--primary)', fontWeight: 600 }}>Paracetamol</span>, <span style={{ fontFamily: 'monospace', color: 'var(--primary)', fontWeight: 600 }}>Amoxicillin</span>, or NDC <span style={{ fontFamily: 'monospace', color: 'var(--primary)', fontWeight: 600 }}>59726-065-30</span>
          </div>
        </div>
      )}

      {/* Processing overlay */}
      {isProcessingAI && (
        <div className="card anim" style={{ maxWidth: 420, margin: '1rem auto 0', textAlign: 'center', padding: '2rem' }}>
          <div className="spinner" style={{ margin: '0 auto 1rem', width: 28, height: 28 }} />
          <p style={{ fontSize: '14px', fontWeight: 600, color: 'var(--text-main)' }}>Running OCR extraction...</p>
        </div>
      )}
    </div>
  );
}
