import { Signal, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs';

// The languages of the interface; mirror of InterfaceLanguage
// (api models/enums.py). Ordered as the editors show their tabs.
export type InterfaceLanguage = 'fr' | 'de' | 'en' | 'lb';
export const INTERFACE_LANGUAGES: readonly InterfaceLanguage[] = ['fr', 'de', 'en', 'lb'];

// Prompt suggestions and opening questions are written per interface
// language. A missing language has none: the chat shows nothing then.
export type LocalizedSuggestions = Partial<Record<InterfaceLanguage, string[]>>;
export type LocalizedText = Partial<Record<InterfaceLanguage, string>>;

export function isInterfaceLanguage(value: string): value is InterfaceLanguage {
  return (INTERFACE_LANGUAGES as readonly string[]).includes(value);
}

function toInterfaceLanguage(value: string | null): InterfaceLanguage {
  if (value === null || !isInterfaceLanguage(value)) {
    throw new Error(`Unsupported interface language "${value}"; expected one of ${INTERFACE_LANGUAGES.join(', ')}`);
  }
  return value;
}

/** The first of the browser's preferred languages the interface exists in, or
 * null when it exists in none of them. Only the primary subtag counts, so
 * "de-LU" gives "de". Takes navigator.languages, most preferred first. */
export function browserInterfaceLanguage(browserLanguages: readonly string[]): InterfaceLanguage | null {
  const primaryTags = browserLanguages.map((tag) => tag.split('-')[0].toLowerCase());
  return primaryTags.find(isInterfaceLanguage) ?? null;
}

/** The language the interface is shown in, following the language selector.
 * Must be called in an injection context. */
export function injectInterfaceLanguage(): Signal<InterfaceLanguage> {
  const translate = inject(TranslateService);
  return toSignal(translate.onLangChange.pipe(map((event) => toInterfaceLanguage(event.lang))), {
    initialValue: toInterfaceLanguage(translate.getCurrentLang()),
  });
}

/** Drops the languages with nothing written, so a missing language is the one
 * way to say "none in that language". Values are trimmed. */
export function compactSuggestions(suggestions: LocalizedSuggestions): LocalizedSuggestions {
  const result: LocalizedSuggestions = {};
  for (const lang of INTERFACE_LANGUAGES) {
    const items = (suggestions[lang] ?? []).map((s) => s.trim()).filter((s) => s !== '');
    if (items.length) result[lang] = items;
  }
  return result;
}

/** Same as compactSuggestions, for one text per language. */
export function compactText(text: LocalizedText): LocalizedText {
  const result: LocalizedText = {};
  for (const lang of INTERFACE_LANGUAGES) {
    const value = (text[lang] ?? '').trim();
    if (value) result[lang] = value;
  }
  return result;
}

/** Gives each of `languages` the same value, keeping the other languages. */
export function setInLanguages<T>(
  values: Partial<Record<InterfaceLanguage, T>>,
  languages: readonly InterfaceLanguage[],
  value: T
): Partial<Record<InterfaceLanguage, T>> {
  return { ...values, ...Object.fromEntries(languages.map((lang) => [lang, value])) };
}

/** True when every interface language holds the same opening question and
 * suggestions. Blank values count as nothing, so all empty is the same too. */
export function sameInEveryLanguage(text: LocalizedText, suggestions: LocalizedSuggestions): boolean {
  const [questions, lists] = [compactText(text), compactSuggestions(suggestions)];
  const welcome = (lang: InterfaceLanguage) => JSON.stringify([questions[lang] ?? '', lists[lang] ?? []]);
  return INTERFACE_LANGUAGES.every((lang) => welcome(lang) === welcome(INTERFACE_LANGUAGES[0]));
}

/** One line of a summary: a value and its language, or no language when the
 * value is the same in every language. */
export interface LanguageEntry<T> {
  lang: InterfaceLanguage | null;
  value: T;
}

/** The languages that have a value, for a summary. Every language holding the
 * same value gives a single entry without a language. Expects compacted values. */
export function languageEntries<T>(values: Partial<Record<InterfaceLanguage, T>>): LanguageEntry<T>[] {
  const entries = INTERFACE_LANGUAGES.flatMap((lang) => {
    const value = values[lang];
    return value === undefined ? [] : [{ lang, value }];
  });
  const sameEverywhere =
    entries.length === INTERFACE_LANGUAGES.length &&
    entries.every((entry) => JSON.stringify(entry.value) === JSON.stringify(entries[0].value));
  return sameEverywhere ? [{ lang: null, value: entries[0].value }] : entries;
}
