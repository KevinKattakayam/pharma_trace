import React, { useEffect, useState } from 'react';
import api from '../utils/api';

export default function RegulatoryReview() {
  const [revision, setRevision] = useState('');
  const [source, setSource] = useState(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [selectedRow, setSelectedRow] = useState(null);
  const [correction, setCorrection] = useState('');
  const [sourceId, setSourceId] = useState('');
  const [sourceUrl, setSourceUrl] = useState('');
  const [sourceMonth, setSourceMonth] = useState('');
  const [sourceType, setSourceType] = useState('alert_pdf');
  const [file, setFile] = useState(null);
  const [role, setRole] = useState(null);
  const [roleChecked, setRoleChecked] = useState(false);
  const [inventory, setInventory] = useState(null);
  const [inventoryFilter, setInventoryFilter] = useState('');
  const [inventoryBusy, setInventoryBusy] = useState(false);
  const [inventoryError, setInventoryError] = useState('');
  useEffect(() => {
    let active = true;
    api.investigationActor().then(actor => { if (active) setRole(actor.role); })
      .catch(() => { if (active) setRole(null); })
      .finally(() => { if (active) setRoleChecked(true); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    if (role !== 'regulator' && role !== 'admin') return;
    let active = true;
    api.regulatorySources().then(data => { if (active) setInventory(data); })
      .catch(problem => { if (active) setInventoryError(problem.message); });
    return () => { active = false; };
  }, [role]);
  const fetchInventory = async (offset = 0, filter = inventoryFilter) => {
    setInventoryBusy(true); setInventoryError('');
    try { setInventory(await api.regulatorySources(20, offset, filter)); }
    catch (problem) { setInventoryError(problem.message); }
    finally { setInventoryBusy(false); }
  };
  const openRevision = async value => {
    setRevision(value); setBusy(true); setError('');
    try { setSource(await api.regulatorySource(value)); } catch (problem) { setError(problem.message); }
    finally { setBusy(false); }
  };
  const load = async event => { event?.preventDefault(); await openRevision(revision.trim()); };
  const transition = async action => {
    setBusy(true); setError(''); setMessage('');
    try { const data = await api.regulatoryAction(revision.trim(), action); setMessage(`Transition returned ${data.status || data.state || action}.`); await load(); await fetchInventory(0); }
    catch (problem) { setError(problem.message); }
    finally { setBusy(false); }
  };
  const ingest = async event => {
    event.preventDefault(); if (!file) return;
    if (file.size > 20_000_000) { setError('Source file exceeds 20 MB.'); return; }
    setBusy(true); setError(''); setMessage('');
    try {
      const metadata = { source_id: sourceId, source_url: sourceUrl, document_type: sourceType };
      if (sourceMonth) metadata.month = sourceMonth;
      const created = await api.regulatoryIngest(file, metadata);
      setMessage('Source staged as a draft. Independent review and approval remain required.');
      if (created.revision) setRevision(created.revision);
      await fetchInventory(0);
    } catch (problem) { setError(problem.message); } finally { setBusy(false); }
  };
  const correct = async event => {
    event.preventDefault(); setBusy(true); setError('');
    try {
      const replacement = JSON.parse(correction);
      await api.regulatoryCorrection(revision, selectedRow, replacement);
      setMessage(`Entry ${selectedRow} corrected. Review and approval must apply to this content.`);
      setSelectedRow(null); await load(); await fetchInventory(0);
    } catch (problem) { setError(problem.message); } finally { setBusy(false); }
  };
  return <div className="workspace-page"><div className="workspace-header"><span className="workspace-kicker">Restricted workflow</span><h1>Regulatory review</h1><p>Review applies to an exact source revision. Backend roles and independent approval rules govern every transition.</p></div>
    {!roleChecked ? <p role="status" className="workspace-panel">Checking reviewer access…</p> : role !== 'regulator' && role !== 'admin' ? <p role="alert" className="workspace-panel">Reviewer access is required. This view does not grant publication rights.</p> : <>
      {role === 'admin' && <form className="workspace-panel workspace-form" onSubmit={ingest}><h2>Stage a local official artifact</h2><p>Import creates draft records only. Record the genuine official source reference; no approval is inferred.</p>
        <label htmlFor="reg-source-id">Source identifier</label><input id="reg-source-id" value={sourceId} maxLength={60} onChange={event => setSourceId(event.target.value)} required />
        <label htmlFor="reg-source-url">Official source URL</label><input id="reg-source-url" type="url" value={sourceUrl} maxLength={2048} onChange={event => setSourceUrl(event.target.value)} required />
        <label htmlFor="reg-document-type">Document type</label><select id="reg-document-type" value={sourceType} onChange={event => setSourceType(event.target.value)}><option value="alert_pdf">Alert PDF</option><option value="alert_csv">Alert CSV</option><option value="policy_pdf">Policy PDF draft</option></select>
        <label htmlFor="reg-month">Reporting month {sourceType === 'alert_pdf' ? '(required for alert PDF extraction)' : '(if established)'}</label><input id="reg-month" type="month" value={sourceMonth} onChange={event => setSourceMonth(event.target.value)} required={sourceType === 'alert_pdf'} />
        <label htmlFor="reg-file">Local source file</label><input id="reg-file" type="file" accept="application/pdf,text/csv,.pdf,.csv" onChange={event => setFile(event.target.files?.[0] || null)} required />
        <button className="btn btn--primary" disabled={busy || !file}>Stage source draft</button>
      </form>}
      <section className="workspace-panel"><h2>Source and revision inventory</h2><p className="workspace-muted">Draft counts and status are review metadata, not published regulatory evidence.</p>
        <form className="workspace-actions" onSubmit={event => { event.preventDefault(); fetchInventory(0); }}><label htmlFor="inventory-source">Source identifier filter</label><input id="inventory-source" value={inventoryFilter} maxLength={60} onChange={event => setInventoryFilter(event.target.value)} /><button className="btn btn--secondary" disabled={inventoryBusy}>Filter revisions</button></form>
        {!inventory && !inventoryError && <p role="status">Loading source revisions…</p>}
        {inventoryError && <p role="alert">Source inventory unavailable: {inventoryError}</p>}
        {inventory?.revisions?.length === 0 && <p>No source revisions found in this scope.</p>}
        <div className="workspace-list">{inventory?.revisions?.map(item => <div className="workspace-list-row" key={item.revision}><span><strong>{item.source_id}</strong><small>{item.revision} · {item.status} · {item.draft_count} draft rows, {item.reviewed_count} reviewed</small><small>Reporting {item.first_reporting_month || 'unknown'} to {item.last_reporting_month || 'unknown'} · Retrieved {item.retrieved_at || 'unknown'}</small><small>Previous revision {item.previous_revision || 'none'} · Coverage {item.coverage_state}</small></span><button className="btn btn--secondary" disabled={busy} onClick={() => openRevision(item.revision)}>Inspect revision</button></div>)}</div>
        {inventory?.has_more && <button className="btn btn--secondary" disabled={inventoryBusy} onClick={() => fetchInventory(inventory.next_offset)}>{inventoryBusy ? 'Loading…' : 'Next revisions'}</button>}
      </section>
      <form className="workspace-panel workspace-form" onSubmit={load}><label htmlFor="source-revision">Source revision identifier</label><input id="source-revision" value={revision} onChange={event => setRevision(event.target.value)} maxLength={100} required /><button disabled={busy} className="btn btn--primary">Open draft source</button></form>
      {source && <section className="workspace-panel"><h2>Revision {source.revision}</h2><p>{source.rows?.length || 0} extracted rows. No row is authoritative until an eligible reviewed revision is published.</p><div className="workspace-actions">
        <button className="btn btn--secondary" disabled={busy} onClick={() => transition('submit')}>Submit for review</button>
        {role === 'admin' && <><button className="btn btn--secondary" disabled={busy} onClick={() => transition('approve')}>Approve reviewed revision</button><button className="btn btn--secondary" disabled={busy} onClick={() => transition('publish')}>Publish approved revision</button><button className="btn btn--secondary" disabled={busy} onClick={() => transition('reject')}>Reject revision</button><button className="btn btn--secondary" disabled={busy} onClick={() => transition('supersede')}>Supersede</button></>}
      </div><details><summary>Extraction rows and source references</summary><div className="workspace-list">{source.rows?.map((row, index) => <div className="workspace-list-row" key={index}><span><strong>Entry {row.row_number || index + 1}</strong><small>Page {row.source_page || row.page || 'unknown'} · Review {row.review_status || 'required'}</small></span><button className="btn btn--secondary" onClick={() => { setSelectedRow(row.row_number); setCorrection(JSON.stringify(Object.fromEntries(Object.entries(row).filter(([key]) => key !== 'row_number')), null, 2)); }}>Review and correct</button><pre className="workspace-pre">{JSON.stringify(row, null, 2)}</pre></div>)}</div></details>
      {selectedRow !== null && <form className="workspace-form" onSubmit={correct}><h3>Correct entry {selectedRow}</h3><p>Compare against the original document before submitting. The backend validates source references and records the correction actor.</p><label htmlFor="correction-json">Corrected record JSON</label><textarea id="correction-json" rows={12} maxLength={16000} value={correction} onChange={event => setCorrection(event.target.value)} required /><div className="workspace-actions"><button className="btn btn--primary" disabled={busy}>Save reviewed correction</button><button type="button" className="btn btn--secondary" onClick={() => setSelectedRow(null)}>Cancel</button></div></form>}
      <details><summary>Audit actions</summary><div className="workspace-list">{source.actions?.map((action, index) => <p key={index}>{action.state} · {action.actor || 'Actor unavailable'} · {action.acted_at || 'Time unavailable'}</p>)}</div></details></section>}
      {message && <p role="status" className="workspace-panel">{message}</p>}
      {error && <p role="alert" className="workspace-panel workspace-error">{error}</p>}
    </>}
  </div>;
}
