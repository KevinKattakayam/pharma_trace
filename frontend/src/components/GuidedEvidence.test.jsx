import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import GuidedEvidence from './GuidedEvidence';
import api from '../utils/api';

describe('guided evidence acquisition', () => {
  it('shows candidate-distinguishing guidance without promising authentication', () => {
    const html = renderToStaticMarkup(<GuidedEvidence result={{ evidence_reference: 'owned-run',
      image_quality: { findings: [{ code: 'possible_blur', explanation: 'Text may be blurred.', action: 'Hold steady.' }] },
      recovery_plan: { actions: [{ action_id: 'capture_strength_panel', feasibility: 'user_resolvable',
        instruction: 'Capture the strength panel.', reason: 'This distinguishes the candidates.',
        candidate_distinctions: ['500 mg', '1000 mg'] }] } }} onContinue={async () => {}} />);
    expect(html).toContain('Capture the strength panel.');
    expect(html).toContain('500 mg / 1000 mg');
    expect(html).toContain('Text may be blurred.');
    expect(html).toContain('physical authenticity');
    expect(html).not.toContain('genuine medicine');
  });

  it('shows external source limits without asking for a photograph', () => {
    const html = renderToStaticMarkup(<GuidedEvidence result={{ recovery_plan: { actions: [
      { action_id: 'wait_regulatory_source', feasibility: 'external_authority',
        reason: 'Regulatory source unavailable.', instruction: 'Wait for an official update.' } ] } }} />);
    expect(html).toContain('Regulatory source unavailable.');
    expect(html).not.toContain('Photograph of that region');
  });

  it('forwards captured OCR text with the image rather than nesting the capture object', async () => {
    const request = vi.spyOn(api, 'request').mockResolvedValue({});
    await api.verifyImage({ image: 'base64-image', extracted_text: 'BATCH B123' });
    const payload = JSON.parse(request.mock.calls[0][1].body);
    expect(payload.image).toBe('base64-image');
    expect(payload.extracted_text).toBe('BATCH B123');
    expect(payload.allow_external_vision).toBe(false);
    request.mockRestore();
  });

  it('forwards external vision permission only after explicit opt-in', async () => {
    const request = vi.spyOn(api, 'request').mockResolvedValue({});
    await api.verifyImage({ image: 'base64-image', allow_external_vision: true });
    expect(JSON.parse(request.mock.calls[0][1].body).allow_external_vision).toBe(true);
    request.mockRestore();
  });
});
