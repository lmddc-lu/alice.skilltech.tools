import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { ChatAccessDialogComponent } from './chat-access-dialog.component';

describe('ChatAccessDialogComponent', () => {
  let component: ChatAccessDialogComponent;
  let fixture: ComponentFixture<ChatAccessDialogComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChatAccessDialogComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        provideTranslateService({ fallbackLang: 'en', lang: 'en' }),
      ],
    })
    .compileComponents();

    fixture = TestBed.createComponent(ChatAccessDialogComponent);
    fixture.componentRef.setInput('dialogType', 'password');
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
