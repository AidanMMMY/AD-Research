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

it('distinguishes Southeast Asian editions from country names and other languages', () => {
  expect(sourceLanguage('vi_VN')).toBe('越南文');
  expect(sourceLanguage('id-ID')).toBe('印尼文');
  expect(sourceLanguage('it-IT')).toBe('意大利文');
  expect(sourceLanguage('fil-PH')).toBe('菲律宾文 / 他加禄文');
  expect(sourceLanguage('tl')).toBe(sourceLanguage('fil'));
  expect(sourceLanguage('my-MM')).toBe('缅甸文');
  expect(sourceLanguage('ms-MY')).toBe('马来文');
});
