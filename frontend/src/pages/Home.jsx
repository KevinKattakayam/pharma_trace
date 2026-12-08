import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../utils/api';
import { getToken } from '../utils/session';
import { readableState } from '../components/AssessmentSummary';

export default function Home() {
  const [signedIn, setSignedIn] = useState(false);
  const [runs, setRuns] = useState(null);
  const [bundle, setBundle] = useState(null);
  const [message, setMessage] = useState('');
  useEffect(() => {
    let active = true;
    getToken().then(async token => {
      if (!active || !token) return;
      setSignedIn(true);
      const [history, manifest] = await Promise.allSettled([api.investigationHistory(5), api.bundleManifest()]);
      if (!active) return;
      if (history.status === 'fulfilled') setRuns(history.value.runs || []);
      else setMessage('Saved verification history is unavailable right now.');
      if (manifest.status === 'fulfilled') setBundle(manifest.value);
    }).catch(() => {});
    return () => { active = false; };
  }, []);
  return <main className="workspace-page"><div className="workspace-header"><span className="workspace-kicker">PharmaTrace workspace</span><h1>Follow the evidence for every medicine.</h1><p>Capture package information, inspect source records and understand what remains uncertain. A result does not establish physical authenticity or chemical quality.</p></div>
    <div className="workspace-hero-actions"><Link to="/scan" className="btn btn--primary">Start verification</Link><Link to="/batch" className="btn btn--secondary">Check a batch list</Link></div>
    <div className="workspace-overview-grid"><section className="workspace-panel"><div className="workspace-section-heading"><h2>Recent decisions</h2>{signedIn && <Link to="/investigation">Open history →</Link>}</div>
      {!signedIn && <p>Authenticated accounts can retain evidence decisions and inspect their history. <Link to="/clinic">Clinic sign in</Link> is available; you can also scan as a guest.</p>}
      {signedIn && !runs && !message && <p role="status">Loading your saved decisions…</p>}
      {message && <p role="status">{message}</p>}
      {runs?.length === 0 && <p>No saved decisions yet. A signed-in verification with successful persistence will appear here.</p>}
      {runs?.map(run => <Link key={run.id} to={`/investigation/${encodeURIComponent(run.id)}`} className="workspace-list-row"><span><strong>{run.parent_run_id ? 'Continuation' : 'Verification'}</strong><small>{run.created_at ? new Date(run.created_at).toLocaleString() : 'Time unavailable'}</small></span><span>{readableState(run.assessment?.identity)}</span></Link>)}
    </section><section className="workspace-panel"><div className="workspace-section-heading"><h2>Source availability</h2>{signedIn && <Link to="/offline">View details →</Link>}</div>
      {bundle ? <p>Offline regulatory bundle: <strong>{readableState(bundle.state)}</strong>. Its scope and freshness limit any conclusion.</p> : <p>{signedIn ? 'Bundle information is unavailable or not configured.' : 'Sign in to inspect configured bundle availability.'}</p>}
      <p className="workspace-muted">On-device OCR can work separately from regulatory data. The supplied May 2025 State NSQ records remain unreviewed drafts and are excluded from published alerts.</p>
    </section></div>
    <section className="workspace-panel"><h2>How a verification works</h2><ol className="workspace-steps"><li>Capture a barcode or package image.</li><li>Compare observations with available reference and regulatory sources.</li><li>Inspect evidence, uncertainty and contradictions.</li><li>Collect another targeted observation only when it can help.</li></ol><p className="workspace-caution">Human review remains required. No scan certifies that the physical pack is genuine or chemically acceptable.</p></section>
  </main>;
}
