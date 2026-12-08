import React from 'react';

const dimensions = [
  ['identity', 'Medicine identity'],
  ['record_existence', 'Registry record'],
  ['packaging_consistency', 'Packaging'],
  ['regulatory_alert', 'Regulatory alerts'],
  ['serialized_identifier', 'Serialized identifier'],
  ['supply_chain_provenance', 'Supply-chain provenance'],
  ['physical_authenticity', 'Physical authenticity'],
  ['chemical_quality', 'Chemical quality'],
];

const concerning = new Set(['conflicting', 'inconsistent', 'matched', 'rejected', 'expired']);
const supported = new Set(['resolved', 'found', 'consistent', 'verified_issued']);

export function evidenceTone(value) {
  if (concerning.has(value)) return 'concern';
  if (supported.has(value)) return 'supported';
  return 'unknown';
}

export function readableState(value) {
  return String(value || 'unavailable').replaceAll('_', ' ');
}

export default function AssessmentSummary({ assessment, compact = false }) {
  if (!assessment) return <p className="workspace-muted">Typed assessment unavailable for this record. Inspect its original evidence before drawing a conclusion.</p>;
  return <section className="assessment" aria-label="Verification assessment">
    {!compact && <div className="workspace-section-heading"><h2>What the evidence establishes</h2><span>Assessment v{assessment.schema_version || 'unknown'}</span></div>}
    <div className="assessment__grid">
      {dimensions.map(([key, label]) => <div className="assessment__item" key={key}>
        <span>{label}</span><strong className={`evidence-state evidence-state--${evidenceTone(assessment[key])}`}>{readableState(assessment[key])}</strong>
      </div>)}
    </div>
    {!compact && <p className="workspace-caution">A barcode, registry record or issuer serial does not establish the physical medicine’s authenticity or chemical quality. Human review remains required.</p>}
  </section>;
}
