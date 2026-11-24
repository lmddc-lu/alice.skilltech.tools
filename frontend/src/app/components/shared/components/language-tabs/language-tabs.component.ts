import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  TemplateRef,
  computed,
  contentChild,
  inject,
  input,
  model,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { _IdGenerator } from '@angular/cdk/a11y';
import { Tab, TabContent, TabList, TabPanel, Tabs } from '@angular/aria/tabs';
import { TranslatePipe } from '@ngx-translate/core';
import { INTERFACE_LANGUAGES, InterfaceLanguage, isInterfaceLanguage } from '../../../../core/interface-language';
import { ConfirmDialogComponent } from '../confirm-dialog/confirm-dialog.component';

// The "Welcome screen" block: a title, a choice between one text for every
// language and a text per language, and a panel holding the texts (prompt
// suggestions, opening question) passed as an <ng-template #languagePanel>.
// With a text per language, Angular Aria tabs over the interface languages
// pick which version the panel shows and edits; each language has its own tab
// panel, where the template renders while that tab is selected. A check marks the languages that already have text, and an empty
// language says in the panel that its users see nothing. The owner keeps the
// texts and the choice: going back to one text, it copies the selected
// language to all of them, after a confirmation when the languages differ.
@Component({
  selector: 'app-language-tabs',
  imports: [TranslatePipe, NgTemplateOutlet, ConfirmDialogComponent, Tabs, TabList, Tab, TabPanel, TabContent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="language-title-row">
      <h3 class="language-title">{{ 'languageTabs.title' | translate }}</h3>
      @let hint = 'languageTabs.hint' | translate;
      <span class="info-tooltip" tabindex="0" [attr.aria-label]="hint">
        <img src="/icons/info.svg" alt="" width="14" height="14" />
        <span class="tooltip-text" aria-hidden="true">{{ hint }}</span>
      </span>
    </div>
    <div class="language-modes" role="radiogroup" [attr.aria-label]="'languageTabs.title' | translate">
      <label class="language-mode">
        <input #sameRadio type="radio" [name]="modeName" [checked]="sameForAll()" [disabled]="modeLocked()" (change)="chooseSameForAll()" />
        {{ 'languageTabs.sameForAll' | translate }}
      </label>
      <label class="language-mode">
        <input #perLanguageRadio type="radio" [name]="modeName" [checked]="!sameForAll()" [disabled]="modeLocked()" (change)="choosePerLanguage()" />
        {{ 'languageTabs.perLanguage' | translate }}
      </label>
    </div>
    @if (sameForAll()) {
    <div class="language-panel">
      <ng-container *ngTemplateOutlet="panel()" />
    </div>
    } @else {
    <div ngTabs>
      <div
        class="language-tabs"
        ngTabList
        [selectedTab]="language()"
        (selectedTabChange)="selectLanguage($event)"
        [disabled]="disabled()"
        [attr.aria-label]="'languageTabs.label' | translate"
      >
        @for (lang of languages; track lang) {
        <button ngTab [value]="lang" class="language-tab">
          {{ 'languages.' + lang | translate }}
          @if (filled().includes(lang)) {
          <svg
            class="filled-check"
            width="12"
            height="12"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="3"
            role="img"
            [attr.aria-label]="'languageTabs.filled' | translate"
          >
            <polyline points="20 6 9 17 4 12" />
          </svg>
          }
        </button>
        }
      </div>
      @for (lang of languages; track lang) {
      <div ngTabPanel [value]="lang" class="language-panel has-tabs">
        <ng-template ngTabContent>
          @if (empty()) {
          <p class="language-empty">{{ 'languageTabs.empty' | translate }}</p>
          }
          <ng-container *ngTemplateOutlet="panel()" />
        </ng-template>
      </div>
      }
    </div>
    }
    @if (confirmingSameForAll()) {
    <app-confirm-dialog
      [title]="'languageTabs.confirmTitle' | translate"
      [message]="'languageTabs.confirmMessage' | translate: { language: ('languages.' + language() | translate) }"
      [cancelLabel]="'languageTabs.confirmCancel' | translate"
      [confirmLabel]="'languageTabs.confirmAccept' | translate"
      confirmClass="btn-primary"
      (confirmed)="confirmSameForAll()"
      (cancelled)="confirmingSameForAll.set(false)"
    />
    }
  `,
  styles: `
    :host {
      display: block;
    }

    .language-title-row {
      display: flex;
      align-items: center;
      gap: 0.4rem;
      margin-bottom: 0.5rem;
    }

    // a step above the field labels inside the panel
    .language-title {
      margin: 0;
      font-size: 1.125rem;
      font-weight: 700;
      color: var(--gray-800);
    }

    .info-tooltip {
      position: relative;
      display: inline-flex;
      cursor: help;

      img {
        opacity: 0.5;
        transition: opacity 0.2s;
      }

      &:hover img,
      &:focus-visible img {
        opacity: 0.8;
      }

      .tooltip-text {
        display: none;
        position: absolute;
        left: 50%;
        bottom: calc(100% + 6px);
        transform: translateX(-50%);
        width: max-content;
        max-width: 260px;
        padding: 0.5rem 0.75rem;
        border-radius: 0.5rem;
        background-color: #232323;
        color: #fff;
        font-size: 0.75rem;
        font-weight: 400;
        white-space: normal;
        box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
        z-index: 10;
      }

      &:hover .tooltip-text,
      &:focus-visible .tooltip-text {
        display: block;
      }
    }

    // the tabs sit on the panel's top edge
    .language-tabs {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      padding: 0 0.5rem;
      border-bottom: 1px solid var(--gray-200);
    }

    .language-tab {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      margin-bottom: -1px;
      padding: 8px 12px 10px;
      border: none;
      border-bottom: 2px solid transparent;
      background: none;
      font-family: inherit;
      font-size: 0.85rem;
      font-weight: 500;
      color: var(--gray-600);
      cursor: pointer;
      transition: color 0.15s, border-color 0.15s;

      &:hover:not([aria-disabled='true']) {
        color: var(--gray-900);
      }

      &[aria-selected='true'] {
        color: var(--gray-900);
        font-weight: 600;
        border-bottom-color: #232323;
      }

      &[aria-disabled='true'] {
        opacity: 0.45;
        cursor: not-allowed;
      }
    }

    .filled-check {
      flex-shrink: 0;
      color: var(--gray-700);
    }

    .language-modes {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem 1.5rem;
      margin-bottom: 0.75rem;
    }

    .language-mode {
      display: inline-flex;
      align-items: center;
      gap: 0.5rem;
      font-size: 0.875rem;
      color: var(--gray-700);
      cursor: pointer;

      input {
        width: 16px;
        height: 16px;
        margin: 0;
        accent-color: #232323;
        cursor: pointer;
      }

      &:has(input:disabled) {
        opacity: 0.45;
        cursor: not-allowed;
      }
    }

    .language-panel {
      display: flex;
      flex-direction: column;
      gap: 1.5rem;
      padding: 1.25rem;
      border: 1px solid var(--gray-200);
      border-radius: 0.5rem;

      // under the tabs, which draw its top edge
      &.has-tabs {
        border-top: none;
        border-radius: 0 0 0.5rem 0.5rem;
      }

      // the panel of a tab that is not selected
      &[inert] {
        display: none;
      }
    }

    .language-empty {
      margin: 0;
      padding: 0.6rem 0.75rem;
      border: 1px solid var(--gray-200);
      border-radius: 0.5rem;
      background: var(--gray-50, #f9fafb);
      font-size: 0.8rem;
      color: var(--gray-600);
    }
  `,
})
export class LanguageTabsComponent {
  readonly languages = INTERFACE_LANGUAGES;

  language = model.required<InterfaceLanguage>();
  // the texts, shown in the panel of the selected language
  panel = contentChild.required<TemplateRef<void>>('languagePanel');
  // languages that already have text
  filled = input.required<readonly InterfaceLanguage[]>();
  // locks the tabs, e.g. while an edit of the current language is unsaved
  disabled = input.required<boolean>();
  // one text for every language (no tabs) or a text per language
  sameForAll = input.required<boolean>();
  sameForAllChange = output<boolean>();
  // every language already holds the same texts: one text needs no confirmation
  uniform = input.required<boolean>();
  // locks the choice between one text and a text per language, e.g. while editing
  modeLocked = input.required<boolean>();

  readonly modeName = inject(_IdGenerator).getId('language-mode-');
  private sameRadio = viewChild.required<ElementRef<HTMLInputElement>>('sameRadio');
  private perLanguageRadio = viewChild.required<ElementRef<HTMLInputElement>>('perLanguageRadio');
  confirmingSameForAll = signal(false);

  // the selected language has no text: its users see nothing
  empty = computed(() => !this.filled().includes(this.language()));

  selectLanguage(value: string | undefined): void {
    if (value === undefined || !isInterfaceLanguage(value)) {
      throw new Error(`Language tabs: unknown language "${value}"`);
    }
    this.language.set(value);
  }

  // A click checks a radio at once; put the check back on the current mode so
  // it only moves when the owner switches (not on a cancelled confirmation or
  // a failed save).
  private keepRadiosOnMode(): void {
    this.sameRadio().nativeElement.checked = this.sameForAll();
    this.perLanguageRadio().nativeElement.checked = !this.sameForAll();
  }

  choosePerLanguage(): void {
    this.keepRadiosOnMode();
    this.sameForAllChange.emit(false);
  }

  // Going back to one text replaces the other languages: ask first when they
  // differ.
  chooseSameForAll(): void {
    this.keepRadiosOnMode();
    if (this.uniform()) {
      this.sameForAllChange.emit(true);
    } else {
      this.confirmingSameForAll.set(true);
    }
  }

  confirmSameForAll(): void {
    this.confirmingSameForAll.set(false);
    this.sameForAllChange.emit(true);
  }
}
