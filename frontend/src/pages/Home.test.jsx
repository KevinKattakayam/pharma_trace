import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router-dom';
import Home from './Home';
import Navbar from '../components/Navbar';

afterEach(() => vi.unstubAllGlobals());

describe('workspace overview and navigation', () => {
  it('gives useful empty-state actions without invented operational metrics', () => {
    const html = renderToStaticMarkup(<MemoryRouter><Home /></MemoryRouter>);
    expect(html).toContain('Start verification');
    expect(html).toContain('Authenticated accounts can retain evidence decisions');
    expect(html).toContain('unreviewed drafts');
    expect(html).not.toContain('Counterfeits Flagged');
    expect(html).not.toContain('100%');
  });

  it('provides semantic mobile and desktop navigation without exposing restricted review to a guest', () => {
    vi.stubGlobal('navigator', { onLine: true });
    const html = renderToStaticMarkup(<MemoryRouter><Navbar /></MemoryRouter>);
    expect(html).toContain('Primary navigation');
    expect(html).toContain('Mobile navigation');
    expect(html).toContain('Clinic sign in');
    expect(html).not.toContain('Regulatory review');
  });
});
