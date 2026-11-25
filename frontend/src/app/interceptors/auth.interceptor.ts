import { HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { HttpClient } from '@angular/common/http';
import { Observable, catchError, finalize, map, shareReplay, switchMap, throwError } from 'rxjs';
import { AuthService } from '../services/core/auth.service';
import { environment } from '../../environments/environment';

// The refresh in flight, shared by every request that got a 401 meanwhile.
let refresh$: Observable<void> | null = null;

export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const authService = inject(AuthService);
  const router = inject(Router);
  const http = inject(HttpClient);

  if (!req.url.startsWith('/api/')) {
    return next(req);
  }

  const authReq = req.clone({
    withCredentials: true,
  });

  // Student room endpoints authenticate with a room cookie, not the teacher
  // login. Their refusals are 403/404/409/410 and must never trigger the
  // refresh-then-logout path below, which would bounce a student (or a
  // teacher testing a room in the same browser) to the OAuth logout page.
  if (req.url.startsWith(`${environment.apiBaseUrl}/rooms/`)) {
    return next(authReq);
  }

  return next(authReq).pipe(
    catchError((err) => {
      if (err.status !== 401) {
        return throwError(() => err);
      }

      // A refused refresh must not refresh again, or it would loop. The
      // shared refresh below handles the logout.
      if (req.url.includes('/oauth/refresh')) {
        return throwError(() => err);
      }

      // Every other endpoint, user_info included, refreshes then retries
      // once. When the refresh fails, each request fails with its own error.
      return refreshSession(http, authService, router).pipe(
        catchError(() => throwError(() => err)),
        switchMap(() => next(authReq))
      );
    })
  );
};

// Starts a refresh, or joins the one in flight. The POST is not tied to the
// request that started it: shareReplay without refCount keeps it running
// when that request is cancelled (navigation, component destroy), so the
// shared state is always reset when the POST ends. Also used by the chat
// stream, which calls fetch() and so bypasses this interceptor.
export function refreshSession(
  http: HttpClient,
  authService: AuthService,
  router: Router
): Observable<void> {
  refresh$ ??= http
    .post(`${environment.apiBaseUrl}/oauth/refresh`, null, {
      withCredentials: true,
    })
    .pipe(
      map(() => undefined),
      catchError((refreshErr) => {
        handleLogout(authService, router);
        return throwError(() => refreshErr);
      }),
      finalize(() => {
        refresh$ = null;
      }),
      shareReplay({ bufferSize: 1, refCount: false })
    );
  return refresh$;
}

// Teacher pages (the dashboard layout routes): the login lands there anyway,
// so no return URL is kept for them.
const TEACHER_URL = /^\/(chatbots|library|sessions)(?=[/?#]|$)/;

function handleLogout(authService: AuthService, router: Router): void {
  const currentUrl = router.url;
  if (
    currentUrl &&
    currentUrl !== '/' &&
    !TEACHER_URL.test(currentUrl)
  ) {
    sessionStorage.setItem('returnUrl', currentUrl);
  }
  authService.logout();
}
