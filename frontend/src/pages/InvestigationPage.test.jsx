import React from 'react';
import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import InvestigationPage from './InvestigationPage';
import OfflineStatus from './OfflineStatus';
import RegulatoryReview from './RegulatoryReview';

describe('investigation routes', () => {
  it('shows owner-scoped history with a useful loading state', () => {
    const html = renderToStaticMarkup(<MemoryRouter initialEntries={['/investigation']}><Routes><Route path="/investigation" element={<InvestigationPage />} /></Routes></MemoryRouter>);
    expect(html).toContain('Verification history');
    expect(html).toContain('Loading saved evidence');
  });
  it('distinguishes offline OCR from regulatory bundle coverage', () => {
    const html = renderToStaticMarkup(<MemoryRouter><OfflineStatus /></MemoryRouter>);
    expect(html).toContain('On-device OCR');
    expect(html).toContain('May 2025 State NSQ drafts');
  });
  it('does not expose regulatory draft controls without a reviewer profile', () => {
    const html = renderToStaticMarkup(<RegulatoryReview />);
    expect(html).toContain('Checking reviewer access');
    expect(html).not.toContain('Publish approved revision');
  });
});
