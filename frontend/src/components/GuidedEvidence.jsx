import React, { useState } from 'react';

export default function GuidedEvidence({ result, onContinue }) {
  const [selected, setSelected] = useState(null);
  const [image, setImage] = useState(null);
  const [text, setText] = useState('');
  const [stopped, setStopped] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const plan = result?.recovery_plan;
  if (!plan || stopped) return null;
  const actions = (plan.actions || []).filter(action => action.feasibility === 'user_resolvable');
  const external = (plan.actions || []).filter(action => action.feasibility === 'external_authority');

  const chooseFile = (event) => {
    setError('');
    const file = event.target.files?.[0];
    if (!file) return;
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 8_000_000) {
      setError('Use a JPEG, PNG or WebP image under 8 MB.');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => setImage(reader.result);
    reader.onerror = () => setError('This image could not be read.');
    reader.readAsDataURL(file);
  };

  const submit = async (event) => {
    event.preventDefault();
    if (!image || !selected) return;
    setBusy(true); setError('');
    try {
      await onContinue({ image, extractedText: text, actionId: selected });
      setImage(null); setText(''); setSelected(null);
    } catch (problem) {
      setError(problem.message);
    } finally {
      setBusy(false);
    }
  };

  return <section className="workspace-panel guided-evidence" aria-label="Guided evidence acquisition">
    <div className="workspace-section-heading"><h2>What evidence would help next?</h2><span>Policy {plan.policy_version || 'unknown'}</span></div>
    <p>Identity and packaging evidence can remain uncertain. Additional images do not establish physical authenticity.</p>
    {result.image_quality?.findings?.length > 0 && <ul aria-label="Image quality findings">
      {result.image_quality.findings.map(finding => <li key={finding.code}>{finding.explanation} {finding.action}</li>)}
    </ul>}
    {plan.stop_reason && <p role="status">Further image collection stopped: {plan.stop_reason.replaceAll('_', ' ')}. Human review may still be needed.</p>}
    {external.map(action => <p key={action.action_id} role="status">{action.reason} {action.instruction}</p>)}
    {actions.length > 0 && <ol className="guided-evidence__actions">{actions.map((action, index) => <li key={action.action_id}>
      <span className="workspace-kicker">{index === 0 ? 'Recommended next' : 'Alternative'} · {action.target_claim?.replaceAll('_', ' ')}</span>
      <strong>{action.instruction}</strong><p>{action.reason}</p>
      {action.candidate_distinctions?.length > 1 && <p>May distinguish: {action.candidate_distinctions.join(' / ')}.</p>}
      {action.contradiction_ids?.length > 0 && <p>Related contradictions: {action.contradiction_ids.join(', ')}.</p>}
      <small>{action.usefulness || 'Usefulness unknown'} · {action.effort || 'Effort unknown'} · {action.prior_attempts || 0} previous attempts</small>
    </li>)}</ol>}
    {actions.length > 0 && result.evidence_reference && <form onSubmit={submit}>
      <label htmlFor="evidence-action">Choose a useful region</label>
      <select id="evidence-action" value={selected || ''} onChange={event => setSelected(event.target.value)} required>
        <option value="">Choose a region</option>
        {actions.map(action => <option key={action.action_id} value={action.action_id}>{action.instruction}</option>)}
      </select>
      <label htmlFor="evidence-image">Photograph of that region</label>
      <input id="evidence-image" type="file" accept="image/jpeg,image/png,image/webp" onChange={chooseFile} required />
      <label htmlFor="evidence-text">Clearly readable printed text (optional, user supplied)</label>
      <textarea id="evidence-text" value={text} maxLength={4000} onChange={event => setText(event.target.value)} />
      <button className="btn btn--primary" type="submit" disabled={!image || !selected || busy}>{busy ? 'Updating evidence…' : 'Add evidence'}</button>
    </form>}
    {actions.length > 0 && !result.evidence_reference && <p>Sign in and save a verification to add more evidence.</p>}
    {error && <p role="alert">{error}</p>}
    <button type="button" className="btn btn--secondary" onClick={() => setStopped(true)}>Stop collecting evidence</button>
  </section>;
}
