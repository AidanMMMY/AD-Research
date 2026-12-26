import { expect, it } from 'vitest';
import { languageOptions, sourceLanguage } from '../src/utils/newsLanguage';

it('recognises source tags without guessing from translated headlines', () => {
  for (const option of languageOptions) expect(sourceLanguage(option.value)).toBe(option.label);
  expect(sourceLanguage(' en_US ')).toBe('英文');
  expect(sourceLanguage('ZH-Hant')).toBe('中文');
  expect(sourceLanguage('fr-CA')).toBe('法文');
  expect(sourceLanguage('no')).toBe('其他语言');
  expect(sourceLanguage(null)).toBe('未标明');
  expect(sourceLanguage('und')).toBe('未标明');
});
