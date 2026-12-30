import { expect, it } from 'vitest';
import { noteFailure, noteSource } from '@/utils/researchNote';

it('keeps generation time distinct from the stored quote date and model', () => {
  const note = { id: 1, instrument_code: 'X', note_type: 'daily_summary', content: '正文', generated_at: '2026-12-30' };
  expect(noteSource(note)).toBe('');
  expect(noteSource({ ...note, quote_date: '2026-12-29', generation_model: 'MiniMax-M4' }))
    .toBe('行情截至 2026-12-29 · MiniMax-M4');
});

it('handles structured service errors and does not encourage duplicate generation on timeout', () => {
  expect(noteFailure({ response: { status: 503, data: { detail: { error_code: 'LLM_UNAVAILABLE' } } } })).toContain('未保存');
  expect(noteFailure({ code: 'ECONNABORTED' })).toContain('确认是否已保存');
  expect(noteFailure({ response: { status: 504 } })).toContain('确认是否已保存');
});
