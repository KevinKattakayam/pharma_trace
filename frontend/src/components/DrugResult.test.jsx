import React from 'react';
import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import DrugResult from './DrugResult';
import SafetyIntelPanel from './SafetyIntelPanel';

describe('verification result evidence', () => {
  it('shows ambiguous candidates with provenance and no invented audit signature', () => {
    const data = {
      verdict: 'unknown', brand_name: 'Alpha', evidence: [],
      assessment: { physical_authenticity: 'not_established', chemical_quality: 'not_assessed' },
      identity_resolution: { status: 'ambiguous', reason: 'Strength missing', candidates: [
        { product: { identifier: 'A', name: 'Alpha', strength: '500 mg', dosage_form: 'tablet',
          source: 'bundled_cdsco_approvals_unreviewed', jurisdiction: 'IN' }, missing: ['manufacturer'] },
      ] },
      batch_alerts: { coverage: { status: 'available', earliest_month: '2025-01', latest_month: '2025-01', is_sample_data: false } },
    };
    const html = renderToStaticMarkup(<MemoryRouter><DrugResult data={data} /></MemoryRouter>);
    expect(html).toContain('Identity requires confirmation');
    expect(html).toContain('Medicine identity requires confirmation');
    expect(html).toContain('Observed name: Alpha (unconfirmed)');
    expect(html).toContain('bundled_cdsco_approvals_unreviewed');
    expect(html).toContain('500 mg');
    expect(html).toContain('source coverage and freshness are not established');
    expect(html).toContain('Audit hash unavailable');
    expect(html).not.toContain('7d8f...3e21');
    expect(html).not.toContain('ensemble of AI agents');
  });
});

describe('regulatory evidence detail', () => {
  it('separates confirmed published matches from possible batch references', () => {
    const data = { verdict: 'unknown', batch_alerts: { status: 'match', coverage: {
      status: 'available', earliest_month: '2025-01', latest_month: '2025-01', is_sample_data: false,
    }, matches: [
      { eligible: true, product_name: 'Medicine A', category: 'nsq', alert_month: '2025-01', source_revision: 'r1' },
      { eligible: false, product_name: 'Medicine B', category: 'nsq', alert_month: '2025-01' },
    ] } };
    const html = renderToStaticMarkup(<SafetyIntelPanel data={data} />);
    expect(html).toContain('Confirmed product and batch alert');
    expect(html).toContain('Possible batch reference');
    expect(html).toContain('revision r1');
  });

  it('does not present an unscoped source response as a clear regulatory search', () => {
    const html = renderToStaticMarkup(<SafetyIntelPanel data={{ verdict: 'unknown', recall_status: 'none_found',
      assessment: { regulatory_alert: 'unavailable' } }} />);
    expect(html).toContain('complete and current coverage is not established');
    expect(html).not.toContain('No recall found in the sources checked');
  });
});
