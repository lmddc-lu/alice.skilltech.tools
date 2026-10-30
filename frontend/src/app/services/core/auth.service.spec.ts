import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { AuthService } from './auth.service';
import { UserInfoI, UserValidationI } from '../../interfaces/userinfo-i';
import { environment } from '../../../environments/environment';

const USER: UserInfoI = {
  provider_id: 'p1',
  email: 'user@example.com',
  name: 'User',
  role: 'user',
  id: 'u1',
  is_active: true,
};

const USER_INFO_URL = `${environment.apiBaseUrl}/oauth/user_info`;

describe('AuthService', () => {
  let service: AuthService;
  let http: HttpTestingController;

  beforeEach(() => {
    // Cached user info, as left by a previous visit.
    localStorage.setItem('userInfo', JSON.stringify(USER));
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(AuthService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
    localStorage.removeItem('userInfo');
  });

  it('checkSession asks the API even when user info is cached', () => {
    let result: UserValidationI | undefined;
    service.checkSession().subscribe((r) => (result = r));
    http.expectOne(USER_INFO_URL).flush(USER);

    expect(result?.is_valid).toBeTrue();

    // Within the verification window the cached check is reused.
    service.checkSession().subscribe();
    http.expectNone(USER_INFO_URL);
  });

  it('checkSession reports an expired session as invalid and clears the cache', () => {
    spyOn(console, 'error');
    let result: UserValidationI | undefined;
    service.checkSession().subscribe((r) => (result = r));
    http
      .expectOne(USER_INFO_URL)
      .flush({ detail: 'Not authenticated' }, { status: 401, statusText: 'Unauthorized' });

    expect(result?.is_valid).toBeFalse();
    expect(service.userInfo()).toBeNull();
    expect(localStorage.getItem('userInfo')).toBeNull();
  });
});
