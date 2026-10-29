import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { BasicInfoStepComponent } from './basic-info-step.component';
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

describe('BasicInfoStepComponent', () => {
  let component: BasicInfoStepComponent;
  let fixture: ComponentFixture<BasicInfoStepComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [BasicInfoStepComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    })
    .compileComponents();

    fixture = TestBed.createComponent(BasicInfoStepComponent);
    fixture.componentRef.setInput('data', WIZARD_DATA);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
