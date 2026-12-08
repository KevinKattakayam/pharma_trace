import React from 'react';

const fields = [
  ['name', 'Product'], ['ingredient', 'Ingredients'], ['strength', 'Strength'],
  ['dosage_form', 'Dosage form'], ['release_form', 'Release'],
  ['manufacturer', 'Manufacturer'], ['jurisdiction', 'Jurisdiction'], ['source', 'Source'],
];

export default function CandidateComparison({ resolution }) {
  const candidates = resolution?.candidates || [];
  if (!candidates.length) return null;
  const differences = new Set(fields.filter(([key]) =>
    new Set(candidates.map(candidate => candidate.product?.[key] || '')).size > 1
  ).map(([key]) => key));
  return <section className="workspace-panel" aria-label="Candidate comparison">
    <div className="workspace-section-heading"><h2>Possible product identities</h2><span>{resolution.status === 'resolved' ? 'Resolved from available evidence' : 'Identity not confirmed'}</span></div>
    <p className="workspace-muted">Compare the fields that distinguish these reference records. Ranking is not an authenticity probability.</p>
    <div className="candidate-scroll"><table className="candidate-table"><thead><tr><th scope="col">Field</th>{candidates.map((candidate, index) =>
      <th scope="col" key={candidate.product?.identifier || index}>Candidate {index + 1}</th>)}</tr></thead><tbody>
      {fields.map(([key, label]) => <tr key={key} className={differences.has(key) ? 'candidate-table__different' : ''}>
        <th scope="row">{label}{differences.has(key) && <span className="sr-only"> differs</span>}</th>
        {candidates.map((candidate, index) => <td key={`${key}-${index}`}>{candidate.product?.[key] || 'Not in reference'}</td>)}
      </tr>)}
      <tr><th scope="row">Missing reference fields</th>{candidates.map((candidate, index) =>
        <td key={index}>{candidate.missing?.join(', ') || 'None reported'}</td>)}</tr>
      <tr><th scope="row">Incompatibilities</th>{candidates.map((candidate, index) =>
        <td key={index}>{candidate.incompatible_fields?.join(', ') || 'None reported'}</td>)}</tr>
    </tbody></table></div>
    {resolution.reason && <p className="workspace-muted">{resolution.reason}</p>}
  </section>;
}
