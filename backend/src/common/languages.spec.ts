import { isSupportedLanguage, normalizeLanguage, SUPPORTED_LANGUAGES } from './languages';

describe('supported language contract', () => {
  it.each(['ru', 'en', 'de', 'zh', 'tg', 'hy', 'uz', 'kk', 'av'])(
    'accepts priority translation language %s',
    (language) => {
      expect(isSupportedLanguage(language)).toBe(true);
      expect(normalizeLanguage(language)).toBe(language);
    },
  );

  it('keeps the previous languages available alongside the priority set', () => {
    expect(SUPPORTED_LANGUAGES).toContain('fr');
    expect(SUPPORTED_LANGUAGES).toContain('ja');
    expect(SUPPORTED_LANGUAGES).toContain('th');
  });

  it('rejects auto as a persisted user preference', () => {
    expect(isSupportedLanguage('auto')).toBe(false);
  });
});
