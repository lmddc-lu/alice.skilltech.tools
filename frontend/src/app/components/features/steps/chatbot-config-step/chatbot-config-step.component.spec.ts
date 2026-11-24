import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { ChatbotConfigStepComponent } from './chatbot-config-step.component';
import { WizardData } from '../../new-chatbot/new-chatbot.component';

const WIZARD_DATA: WizardData = {
  name: '',
  description: '',
  chatbotType: 'assistant',
  customPersona: '',
  promptSuggestions: {},
  openingQuestion: {},
  welcomeSameForAll: true,
  citeSources: true,
};

describe('ChatbotConfigStepComponent', () => {
  let component: ChatbotConfigStepComponent;
  let fixture: ComponentFixture<ChatbotConfigStepComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatbotConfigStepComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    })
    .compileComponents();

    fixture = TestBed.createComponent(ChatbotConfigStepComponent);
    fixture.componentRef.setInput('data', WIZARD_DATA);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('writes an edit to every language with one text, to the selected one per language', () => {
    const emitted: Partial<WizardData>[] = [];
    component.dataChange.subscribe((change) => emitted.push(change));
    component.language.set('de');

    component.updateOpeningQuestion('Hallo?');
    expect(emitted.at(-1)?.openingQuestion).toEqual({ fr: 'Hallo?', de: 'Hallo?', en: 'Hallo?', lb: 'Hallo?' });

    fixture.componentRef.setInput('data', { ...WIZARD_DATA, welcomeSameForAll: false });
    component.updateOpeningQuestion('Hallo?');
    expect(emitted.at(-1)?.openingQuestion).toEqual({ de: 'Hallo?' });
  });
});
