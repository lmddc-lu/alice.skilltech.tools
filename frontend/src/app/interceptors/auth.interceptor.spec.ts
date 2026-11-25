import { TestBed } from '@angular/core/testing';
import {
  HttpClient,
  HttpErrorResponse,
  HttpHandlerFn,
  HttpInterceptorFn,
  HttpRequest,
  provideHttpClient,
  withInterceptors,
} from '@angular/common/http';
import {
  HttpTestingController,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { throwError } from 'rxjs';

import { authInterceptor } from './auth.interceptor';
import { AuthService } from '../services/core/auth.service';
import { environment } from '../../environments/environment';

describe('authInterceptor', () => {
  const interceptor: HttpInterceptorFn = (req, next) =>
    TestBed.runInInjectionContext(() => authInterceptor(req, next));

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withInterceptors([authInterceptor])),
        provideHttpClientTesting(),
        provideRouter([]),
      ],
    });
  });

  it('should be created', () => {
    expect(interceptor).toBeTruthy();
  });

  it('refreshes and retries a user_info request whose access token expired', () => {
    const logout = spyOn(TestBed.inject(AuthService), 'logout');
    const http = TestBed.inject(HttpClient);
    const httpMock = TestBed.inject(HttpTestingController);
    const userInfoUrl = `${environment.apiBaseUrl}/oauth/user_info`;
    let body: unknown;

    http.get(userInfoUrl).subscribe((res) => (body = res));

    httpMock
      .expectOne(userInfoUrl)
      .flush(null, { status: 401, statusText: 'Unauthorized' });
    httpMock.expectOne(`${environment.apiBaseUrl}/oauth/refresh`).flush({});
    httpMock.expectOne(userInfoUrl).flush({ id: 'u1' });

    expect(body).toEqual({ id: 'u1' });
    expect(logout).not.toHaveBeenCalled();
    httpMock.verify();
  });

  it('logs out when the refresh itself is refused', () => {
    const logout = spyOn(TestBed.inject(AuthService), 'logout');
    const http = TestBed.inject(HttpClient);
    const httpMock = TestBed.inject(HttpTestingController);
    const userInfoUrl = `${environment.apiBaseUrl}/oauth/user_info`;
    let failed = false;

    http.get(userInfoUrl).subscribe({ error: () => (failed = true) });

    httpMock
      .expectOne(userInfoUrl)
      .flush(null, { status: 401, statusText: 'Unauthorized' });
    httpMock
      .expectOne(`${environment.apiBaseUrl}/oauth/refresh`)
      .flush(null, { status: 401, statusText: 'Unauthorized' });

    expect(failed).toBeTrue();
    expect(logout).toHaveBeenCalled();
    httpMock.verify();
  });

  it('finishes the refresh when the request that started it is cancelled', () => {
    const http = TestBed.inject(HttpClient);
    const httpMock = TestBed.inject(HttpTestingController);
    const chatbotsUrl = `${environment.apiBaseUrl}/chatbots`;
    const refreshUrl = `${environment.apiBaseUrl}/oauth/refresh`;

    // The first request starts a refresh, then is cancelled (e.g. navigation).
    const cancelled = http.get(chatbotsUrl).subscribe();
    httpMock.expectOne(chatbotsUrl).flush(null, { status: 401, statusText: 'Unauthorized' });
    const firstRefresh = httpMock.expectOne(refreshUrl);
    cancelled.unsubscribe();
    expect(firstRefresh.cancelled).toBeFalse();
    firstRefresh.flush({});

    // A later 401 starts its own refresh instead of waiting forever.
    let body: unknown;
    http.get(chatbotsUrl).subscribe((res) => (body = res));
    httpMock.expectOne(chatbotsUrl).flush(null, { status: 401, statusText: 'Unauthorized' });
    httpMock.expectOne(refreshUrl).flush({});
    httpMock.expectOne(chatbotsUrl).flush([{ id: 'c1' }]);

    expect(body).toEqual([{ id: 'c1' }]);
    httpMock.verify();
  });

  it('shares one refresh between concurrent 401s', () => {
    const http = TestBed.inject(HttpClient);
    const httpMock = TestBed.inject(HttpTestingController);
    const firstUrl = `${environment.apiBaseUrl}/chatbots`;
    const secondUrl = `${environment.apiBaseUrl}/library`;
    const bodies: unknown[] = [];

    http.get(firstUrl).subscribe((res) => bodies.push(res));
    http.get(secondUrl).subscribe((res) => bodies.push(res));
    httpMock.expectOne(firstUrl).flush(null, { status: 401, statusText: 'Unauthorized' });
    httpMock.expectOne(secondUrl).flush(null, { status: 401, statusText: 'Unauthorized' });
    httpMock.expectOne(`${environment.apiBaseUrl}/oauth/refresh`).flush({});
    httpMock.expectOne(firstUrl).flush('first');
    httpMock.expectOne(secondUrl).flush('second');

    expect(bodies).toEqual(['first', 'second']);
    httpMock.verify();
  });

  it('passes a room refusal through without refreshing or logging out', (done) => {
    const logout = spyOn(TestBed.inject(AuthService), 'logout');
    const refusal = new HttpErrorResponse({
      status: 401,
      url: '/api/v2/rooms/abc/join',
    });
    const next: HttpHandlerFn = () => throwError(() => refusal);
    const req = new HttpRequest('POST', '/api/v2/rooms/abc/join', {});

    interceptor(req, next).subscribe({
      next: () => fail('expected the refusal to propagate'),
      error: (err) => {
        expect(err).toBe(refusal);
        expect(logout).not.toHaveBeenCalled();
        done();
      },
    });
  });
});
