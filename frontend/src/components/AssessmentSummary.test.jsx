import React from 'react';
import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import AssessmentSummary from './AssessmentSummary';
import CandidateComparison from './CandidateComparison';

describe('evidence workspace presentation', () => {
  it('keeps unavailable coverage and physical authenticity neutral', () => {
    const html = renderToStaticMarkup(<AssessmentSummary assessment={{ schema_version: '1.0', identity: 'ambiguous', regulatory_alert: 'unavailable', physical_authenticity: 'not_established', chemical_quality: 'not_assessed' }} />);
    expect(html).toContain('Medicine identity');
    expect(html).toContain('unavailable');
    expect(html).toContain('not established');
    expect(html).toContain('not assessed');
    expect(html).not.toContain('genuine');
    expect(html).not.toContain('100%');
  });

  it('highlights meaningful candidate differences without confirming the first candidate', () => {
    const html = renderToStaticMarkup(<CandidateComparison resolution={{ status: 'ambiguous', candidates: [
      { product: { identifier: 'a', name: 'Example', strength: '500 mg', dosage_form: 'tablet', source: 'unreviewed_catalog' }, missing: ['manufacturer'] },
      { product: { identifier: 'b', name: 'Example', strength: '1000 mg', dosage_form: 'tablet', source: 'unreviewed_catalog' }, missing: ['manufacturer'] },
    ] }} />);
    expect(html).toContain('Identity not confirmed');
    expect(html).toContain('candidate-table__different');
    expect(html).toContain('500 mg');
    expect(html).toContain('1000 mg');
    expect(html).toContain('Not in reference');
    expect(html).not.toContain('100%');
  });
});
