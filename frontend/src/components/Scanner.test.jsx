import React from 'react';
import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import Scanner from './Scanner';

describe('initial image acquisition', () => {
  it('offers a package-photo input without promising remote or physical authentication', () => {
    const html = renderToStaticMarkup(<Scanner onImageCapture={() => {}} />);
    expect(html).toContain('id="package-photo-upload"');
    expect(html).toContain('accept="image/jpeg,image/png,image/webp"');
    expect(html).toContain('Text extraction runs on this device.');
    expect(html).toContain('external vision analysis is off by default');
    expect(html).toContain('Allow this photo to be sent to the configured external vision provider');
    expect(html).toContain('type="checkbox"');
  });
});
