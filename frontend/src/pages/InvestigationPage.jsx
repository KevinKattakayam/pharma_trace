import React, { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import api from '../utils/api';
import AssessmentSummary, { readableState } from '../components/AssessmentSummary';
import CandidateComparison from '../components/CandidateComparison';

const today = () => new Date().toISOString().slice(0, 10);
const dateLabel = value => value ? new Date(value).toLocaleString() : 'Time unavailable';

function LoadingState() { return <p role="status" className="workspace-panel">Loading saved evidence…</p>; }
function ErrorState({ error }) { return <p role="alert" className="workspace-panel workspace-error">{error}</p>; }

function HistoryList() {
  const [runs, setRuns] = useState(null);
  const [error, setError] = useState('');
  const [nextCursor, setNextCursor] = useState(null);
  const [loadingMore, setLoadingMore] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api.investigationHistory(20, controller.signal).then(data => { setRuns(data.runs || []); setNextCursor(data.next_cursor || null); }).catch(problem => {
      if (!controller.signal.aborted) setError(problem.message);
    });
    return () => controller.abort();
  }, []);
  const more = async () => {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true); setError('');
    try {
      const data = await api.investigationHistory(20, null, nextCursor);
      setRuns(previous => {
        const seen = new Set(previous.map(run => run.id));
        return [...previous, ...(data.runs || []).filter(run => !seen.has(run.id))];
      });
      setNextCursor(data.next_cursor || null);
    } catch (problem) { setError(problem.message); }
    finally { setLoadingMore(false); }
  };
  return <div className="workspace-page">
    <div className="workspace-header"><span className="workspace-kicker">Investigation</span><h1>Verification history</h1><p>Saved decisions are kept as separate evidence runs. Open a run to inspect observations, lineage and replay limits.</p></div>
    <div className="workspace-actions"><Link className="btn btn--primary" to="/scan">New verification</Link><Link className="btn btn--secondary" to="/offline">Offline evidence status</Link></div>
    {error && <ErrorState error={error} />}
    {!runs && !error && <LoadingState />}
    {runs?.length === 0 && <div className="workspace-panel workspace-empty"><h2>No saved verifications yet</h2><p>Signed-in verifications with successful evidence persistence will appear here.</p></div>}
    {runs?.length > 0 && <div className="workspace-list" aria-label="Saved verification runs">{runs.map(run => <Link className="workspace-list-row" key={run.id} to={`/investigation/${encodeURIComponent(run.id)}`}>
      <span><strong>{run.parent_run_id ? 'Evidence continuation' : 'Initial verification'}</strong><small>{dateLabel(run.created_at)} · {run.id}</small></span>
      <span className="evidence-state evidence-state--unknown">{readableState(run.assessment?.identity)}</span>
    </Link>)}</div>}
    {nextCursor && <button className="btn btn--secondary" onClick={more} disabled={loadingMore}>{loadingMore ? 'Loading older runs…' : 'Load older runs'}</button>}
  </div>;
}

function EvidenceInspector({ run }) {
  const observations = run.observations || [];
  const findings = run.decision?.findings || [];
  return <section className="workspace-panel" aria-label="Evidence observations">
    <div className="workspace-section-heading"><h2>Evidence observations</h2><span>{observations.length} recorded</span></div>
    {!observations.length && <p className="workspace-muted">No observations were retained for this run.</p>}
    <div className="observation-list">{observations.map(item => <article className="observation" key={item.evidence_id}>
      <div className="observation__heading"><strong>{readableState(item.claim_type)}</strong><span>{readableState(item.source_class)}</span></div>
      <p><b>Observed:</b> {item.original_value || 'No value'} <b>Normalized:</b> {item.normalized_value || 'No value'}</p>
      <dl><div><dt>Source</dt><dd>{item.source_id}</dd></div><div><dt>Revision</dt><dd>{item.source_revision || 'Unknown'}</dd></div><div><dt>Method</dt><dd>{item.extraction_method} · {item.extraction_version}</dd></div><div><dt>Quality</dt><dd>{item.quality} · {item.review_status}</dd></div></dl>
      {item.artifact_hash && <p className="workspace-mono">Artifact hash: {item.artifact_hash}. Original image bytes are not retained for inspection.</p>}
      <small>Evidence ID {item.evidence_id}</small>
    </article>)}</div>
    <div className="workspace-section-heading"><h3>Contradictions and findings</h3><span>{findings.length}</span></div>
    {!findings.length && <p className="workspace-muted">No deterministic contradiction was recorded. This does not establish authenticity.</p>}
    {findings.map((finding, index) => <div className="finding-row" key={`${finding.rule_id}-${index}`}><strong>{finding.possible ? 'Possible finding' : 'Finding'} · {readableState(finding.severity)}</strong><p>{finding.interpretation}</p><small>Rule {finding.rule_id} · Evidence {finding.evidence_ids?.join(', ') || 'Unavailable'}</small></div>)}
    {(run.decision?.missing_evidence || []).length > 0 && <p><strong>Missing evidence:</strong> {run.decision.missing_evidence.join(', ')}</p>}
    <p className="workspace-muted">Decision policy {run.policy_version || run.decision?.policy_version || 'unknown'} · Schema {run.schema_version || 'unknown'}</p>
  </section>;
}

function ResultObject({ title, value }) {
  if (!value) return null;
  return <section className="workspace-panel" aria-label={title}><h2>{title}</h2>
    {value.status && <p className="evidence-state evidence-state--unknown">{readableState(value.status)}</p>}
    {value.mode && <p><strong>Mode:</strong> {readableState(value.mode)} {value.hypothetical && '· Hypothetical only'}</p>}
    {value.scope && <p><strong>Scope:</strong> {readableState(value.scope)}</p>}
    {value.stages && <div className="stage-list">{Object.entries(value.stages).map(([name, stage]) =>
      <div key={name}><strong>{readableState(name)}</strong><span>{typeof stage === 'string' ? readableState(stage) : readableState(stage?.status)}</span><small>{stage?.reason || stage?.limitation}</small></div>)}</div>}
    {value.original_assessment && <div className="workspace-split"><div><h3>Original</h3><AssessmentSummary assessment={value.original_assessment} compact /></div><div><h3>Reassessed</h3><AssessmentSummary assessment={value.reassessed_assessment} compact /></div></div>}
    {value.reference_status && <p><strong>Current reference:</strong> {readableState(value.reference_status)}. Candidate-only catalog entries do not establish registration.</p>}
    {value.regulatory_status && <p><strong>Current regulatory source:</strong> {readableState(value.regulatory_status)}</p>}
    {value.current_source_revisions && <p><strong>Current eligible revisions:</strong> {value.current_source_revisions.join(', ') || 'None'}</p>}
    {value.original_source_revisions && <p><strong>Original source revisions:</strong> {value.original_source_revisions.join(', ') || 'Unknown'}</p>}
    {Array.isArray(value.assessment_changes) && value.assessment_changes.length > 0 && <div><h3>Assessment changes</h3>{value.assessment_changes.map(change =>
      <p key={change.field}>{readableState(change.field)}: {readableState(change.before)} → {readableState(change.after)}</p>)}</div>}
    {value.added_evidence_ids?.length > 0 && <p>Added evidence: {value.added_evidence_ids.join(', ')}</p>}
    {value.attribution && <p><strong>Attribution:</strong> {readableState(value.attribution)}</p>}
    {value.causes_supported_by_inputs?.length > 0 && <p>Changed inputs: {value.causes_supported_by_inputs.map(readableState).join(', ')}. This does not prove a single cause.</p>}
    {value.decision?.findings && <p>Hypothetical findings: {value.decision.findings.length}. The original run was not modified.</p>}
    {value.limitations?.length > 0 && <ul>{value.limitations.map((limit, index) => <li key={index}>{typeof limit === 'string' ? limit : JSON.stringify(limit)}</li>)}</ul>}
  </section>;
}

function ReportTools({ runId }) {
  const [report, setReport] = useState(null);
  const [verification, setVerification] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const exportReport = async () => {
    setBusy(true); setError('');
    try {
      const data = await api.exportEvidenceReport(runId);
      setReport(data);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a'); link.href = url; link.download = `pharmatrace-report-${runId}.json`; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30_000);
    } catch (problem) { setError(problem.message); } finally { setBusy(false); }
  };
  const verifyFile = async event => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (file.size > 1_000_000 || !file.name.toLowerCase().endsWith('.json')) { setError('Choose a JSON report under 1 MB.'); return; }
    setBusy(true); setError('');
    try { setVerification(await api.verifyEvidenceReport(JSON.parse(await file.text()))); }
    catch (problem) { setError(problem.message); }
    finally { setBusy(false); event.target.value = ''; }
  };
  return <section className="workspace-panel"><h2>Portable evidence report</h2><p className="workspace-muted">A signature protects report integrity when configured; it does not establish medicine authenticity or safety.</p>
    <div className="workspace-actions"><button className="btn btn--primary" onClick={exportReport} disabled={busy}>Download JSON report</button><label className="btn btn--secondary" htmlFor="report-file">Verify a report</label><input id="report-file" className="sr-only" type="file" accept="application/json,.json" onChange={verifyFile} /></div>
    {report && <p>Format {report.format} · Digest <code>{report.content_digest}</code> · {readableState(report.signing_status)}</p>}
    {verification && <p role="status">Report check: {readableState(verification.status)}. {verification.status === 'valid_trusted_signature' ? 'Configured signer is trusted.' : 'Signer trust or integrity is limited; inspect the status before relying on this report.'}</p>}
    {error && <ErrorState error={error} />}
  </section>;
}

function RunDetail({ runId }) {
  const [run, setRun] = useState(null);
  const [lineage, setLineage] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [asOf, setAsOf] = useState(today());
  const [editId, setEditId] = useState('');
  const [editValue, setEditValue] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setRun(null); setResult(null); setError('');
    Promise.all([api.evidenceRun(runId, controller.signal), api.evidenceLineage(runId, controller.signal)])
      .then(([record, ancestry]) => { setRun(record); setLineage(ancestry); })
      .catch(problem => { if (!controller.signal.aborted) setError(problem.message); });
    return () => controller.abort();
  }, [runId]);
  const execute = async (label, operation) => {
    setBusy(true); setError(''); setResult(null);
    try { setResult({ title: label, data: await operation() }); }
    catch (problem) { setError(problem.message); }
    finally { setBusy(false); }
  };
  return <div className="workspace-page">
    <div className="workspace-header"><Link to="/investigation">← Verification history</Link><span className="workspace-kicker">Evidence run</span><h1>Decision investigation</h1><p className="workspace-mono">{runId}</p></div>
    {error && <ErrorState error={error} />}
    {!run && !error && <LoadingState />}
    {run && <>
      <AssessmentSummary assessment={run.assessment} />
      <CandidateComparison resolution={run.context?.identity_resolution} />
      <div className="workspace-split"><EvidenceInspector run /><section className="workspace-panel"><h2>Decision lineage</h2>
        {lineage?.runs?.map((item, index) => <div className="lineage-row" key={item.id}><span>{index + 1}</span><div><Link to={`/investigation/${encodeURIComponent(item.id)}`}>{item.id === runId ? 'This decision' : item.parent_run_id ? 'Continuation' : 'Original run'}</Link><small>{dateLabel(item.created_at)} · {item.id}</small></div></div>)}
        {lineage?.truncated && <p>Lineage is longer than the retrieval limit.</p>}
        {(lineage?.comparisons || []).map((comparison, index) => <p key={index}>Revision {index + 1} → {index + 2}: {comparison.added_evidence_ids?.length || 0} added observations.</p>)}
        <p className="workspace-muted">Historical decisions are preserved. Raw photographs are processed transiently and cannot be reconstructed from their hashes.</p>
      </section></div>
      <section className="workspace-panel"><div className="workspace-section-heading"><h2>Replay and reassessment</h2><span>Original run remains unchanged</span></div>
        <label htmlFor="reassessment-date">Evaluation date</label><input id="reassessment-date" type="date" value={asOf} onChange={event => setAsOf(event.target.value)} />
        <div className="workspace-actions"><button className="btn btn--secondary" disabled={busy} onClick={() => execute('Historical replay', () => api.replayRun(runId))}>Replay recorded context</button>
          <button className="btn btn--secondary" disabled={busy} onClick={() => execute('Current-rule reassessment', () => api.reassessRun(runId, asOf))}>Apply current rules</button>
          <button className="btn btn--secondary" disabled={busy} onClick={() => execute('Current-source reassessment', () => api.reassessRun(runId, asOf, true))}>Check eligible current sources</button>
          {run.parent_run_id && <button className="btn btn--secondary" disabled={busy} onClick={() => execute('Decision comparison', () => api.compareRuns(run.parent_run_id, runId))}>Compare with parent</button>}</div>
        <p className="workspace-muted">Historical replay makes no new provider requests. Current-source reassessment uses only eligible published revisions and may report unavailable coverage.</p>
      </section>
      <section className="workspace-panel"><h2>Hypothetical evidence test</h2><p className="workspace-muted">This isolated calculation is not saved as a verification and does not alter historical evidence.</p>
        <form className="workspace-form" onSubmit={event => { event.preventDefault(); execute('Hypothetical evaluation', () => api.counterfactualRun(runId, [{ evidence_id: editId, normalized_value: editValue }], asOf)); }}>
          <label htmlFor="hypothetical-observation">Recorded observation</label><select id="hypothetical-observation" value={editId} onChange={event => setEditId(event.target.value)} required><option value="">Select an observation</option>{run.observations?.map(item => <option key={item.evidence_id} value={item.evidence_id}>{readableState(item.claim_type)} · {item.evidence_id}</option>)}</select>
          <label htmlFor="hypothetical-value">Hypothetical normalized value</label><input id="hypothetical-value" value={editValue} maxLength={2048} onChange={event => setEditValue(event.target.value)} required />
          <button className="btn btn--secondary" disabled={busy || !editId}>Evaluate hypothetical change</button>
        </form></section>
      {busy && <p role="status">Evaluating recorded evidence…</p>}
      {result && <ResultObject title={result.title} value={result.data} />}
      <ReportTools runId={runId} />
    </>}
  </div>;
}

export default function InvestigationPage() {
  const { runId } = useParams();
  return runId ? <RunDetail runId={runId} /> : <HistoryList />;
}
