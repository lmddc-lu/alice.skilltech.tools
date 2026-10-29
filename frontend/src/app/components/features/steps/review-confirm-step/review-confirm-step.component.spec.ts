import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { ReviewConfirmStepComponent } from './review-confirm-step.component';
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

describe('ReviewConfirmStepComponent', () => {
  let component: ReviewConfirmStepComponent;
  let fixture: ComponentFixture<ReviewConfirmStepComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ReviewConfirmStepComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    })
    .compileComponents();

    fixture = TestBed.createComponent(ReviewConfirmStepComponent);
    fixture.componentRef.setInput('data', WIZARD_DATA);
    fixture.componentRef.setInput('isProcessing', false);
    fixture.componentRef.setInput('createFailed', false);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
