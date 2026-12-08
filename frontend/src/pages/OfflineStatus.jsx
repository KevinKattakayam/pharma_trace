import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../utils/api';
import { configuredTrust, installBrowserBundle, installedBundleStatus } from '../utils/offlineBundle';

export default function OfflineStatus() {
  const [manifest, setManifest] = useState(null);
  const [error, setError] = useState('');
  const [online, setOnline] = useState(navigator.onLine);
  const [installed, setInstalled] = useState(null);
  const [installing, setInstalling] = useState(false);
  const [installError, setInstallError] = useState('');
  const [installMessage, setInstallMessage] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    const change = () => setOnline(navigator.onLine);
    window.addEventListener('online', change); window.addEventListener('offline', change);
    api.bundleManifest(controller.signal).then(setManifest).catch(problem => {
      if (!controller.signal.aborted) setError(problem.message);
    });
    installedBundleStatus().then(setInstalled).catch(problem => {
      if (!controller.signal.aborted) setInstallError(problem.message);
    });
    return () => { controller.abort(); window.removeEventListener('online', change); window.removeEventListener('offline', change); };
  }, []);
  const install = async () => {
    setInstalling(true); setInstallError(''); setInstallMessage('');
    try {
      const response = await api.activeBundle();
      const result = await installBrowserBundle(response.bundle);
      setInstalled(await installedBundleStatus());
      setInstallMessage(result.status === 'already_installed' ? 'This verified bundle is already installed.' : 'Verified bundle installed locally. Regulatory conclusions remain limited to its stated coverage.');
    } catch (problem) { setInstallError(problem.message); }
    finally { setInstalling(false); }
  };
  return <div className="workspace-page"><div className="workspace-header"><span className="workspace-kicker">Source availability</span><h1>Offline evidence</h1><p>On-device OCR and a reviewed regulatory bundle are separate capabilities.</p></div>
    <section className="workspace-panel"><h2>Connection</h2><p role="status">Browser network: {online ? 'online' : 'offline'}. A network indicator does not establish source availability.</p></section>
    <section className="workspace-panel"><h2>Regulatory bundle</h2>
      {!manifest && !error && <p role="status">Checking configured bundle…</p>}
      {manifest && <><p className="evidence-state evidence-state--unknown">{manifest.state.replaceAll('_', ' ')}</p>
        {manifest.bundle_id && <dl className="workspace-facts"><div><dt>Bundle</dt><dd>{manifest.bundle_id}</dd></div><div><dt>Sequence</dt><dd>{manifest.sequence}</dd></div><div><dt>Expires</dt><dd>{manifest.expires_at || 'Unknown'}</dd></div><div><dt>Digest</dt><dd className="workspace-mono">{manifest.content_digest}</dd></div></dl>}
        {manifest.coverage && <details><summary>Declared coverage scope</summary><pre className="workspace-pre">{JSON.stringify(manifest.coverage, null, 2)}</pre></details>}</>}
      {error && <p role="alert">Bundle metadata unavailable: {error}</p>}
      <h3>Installed in this browser</h3>
      {installed ? <><p className="evidence-state evidence-state--unknown">{installed.state.replaceAll('_', ' ')}</p>
        {installed.bundle_id && <p>Bundle {installed.bundle_id}, sequence {installed.sequence}; expires {installed.expires_at || 'unknown'}.</p>}
        {installed.coverage && <details><summary>Installed coverage</summary><pre className="workspace-pre">{JSON.stringify(installed.coverage, null, 2)}</pre></details>}</> : <p role="status">Checking browser storage…</p>}
      {Object.keys(configuredTrust()).length === 0 && <p>Browser trust keys are not configured. Local installation is disabled until a trusted signer is configured by the operator.</p>}
      <button className="btn btn--secondary" type="button" onClick={install} disabled={installing || !online || !manifest || !Object.keys(configuredTrust()).length}> {installing ? 'Validating…' : 'Verify and install bundle locally'}</button>
      {installMessage && <p role="status">{installMessage}</p>}
      {installError && <p role="alert">Local installation unavailable: {installError}</p>}
      <p className="workspace-muted">Installation checks the bundle signature, configured signer, content digest, expiry and sequence before replacing a previous valid bundle. This browser does not perform offline regulatory verification.</p>
      <p className="workspace-caution">A missing, stale, invalid or partial bundle cannot establish that no regulatory alert exists. The May 2025 State NSQ drafts are not published regulatory evidence.</p>
    </section><section className="workspace-panel"><h2>Privacy and image handling</h2><p>Browser OCR runs on the device using same-origin assets. External vision is off unless you opt in during a scan. Uploaded image bytes are processed temporarily; saved evidence retains observations and image hashes, not a retrievable photograph. An image hash cannot be visually inspected.</p><p>Verification reports may contain recorded observations. Review a downloaded report before sharing it.</p></section>
    <Link to="/scan" className="btn btn--primary">Start a verification</Link>
  </div>;
}
