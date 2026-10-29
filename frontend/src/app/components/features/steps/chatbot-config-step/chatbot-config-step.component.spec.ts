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
});
