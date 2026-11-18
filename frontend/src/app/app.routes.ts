import { inject } from '@angular/core';
import { RedirectFunction, Router, Routes } from '@angular/router';
import { authGuard } from './guard/auth.guard';
import { adminGuard } from './guard/admin.guard';

export const routes: Routes = [
  {
    path: '',
    loadComponent: () =>
      import('./components/pages/welcome/welcome.component').then(
        (m) => m.WelcomeComponent
      ),
  },
  {
    path: 'chat/:id',
    loadComponent: () =>
      import('./components/pages/chat/chat.component').then(
        (m) => m.ChatComponent
      ),
  },
  {
    path: 'admin',
    canActivate: [adminGuard],
    children: [
      {
        path: '',
        loadComponent: () =>
          import(
            './components/pages/admin/admin-dashboard/admin-dashboard.component'
          ).then((m) => m.AdminDashboardComponent),
      },
      {
        path: 'jobs',
        loadComponent: () =>
          import('./components/pages/admin/admin-jobs/admin-jobs.component').then(
            (m) => m.AdminJobsComponent
          ),
      },
      {
        path: 'jobs/:id',
        loadComponent: () =>
          import(
            './components/pages/admin/admin-job-detail/admin-job-detail.component'
          ).then((m) => m.AdminJobDetailComponent),
      },
    ],
  },
  {
    // Teacher pages, behind the login, in the dashboard layout. Listed after
    // the public pages so their paths never reach the guard.
    path: '',
    canActivate: [authGuard],
    loadComponent: () =>
      import('./components/pages/dashboard/dashboard.component').then(
        (m) => m.DashboardComponent
      ),
    children: [
      {
        path: 'chatbots',
        data: { tab: 'chatbots' },
        loadComponent: () =>
          import('./components/features/overview/overview.component').then(
            (m) => m.OverviewComponent
          ),
      },
      {
        path: 'chatbots/new',
        loadComponent: () =>
          import(
            './components/features/new-chatbot/new-chatbot.component'
          ).then((m) => m.NewChatbotComponent),
      },
      {
        path: 'chatbots/:id',
        loadComponent: () =>
          import(
            './components/features/edit-chatbot/edit-chatbot.component'
          ).then((m) => m.EditChatbotComponent),
      },
      {
        path: 'library',
        data: { tab: 'library' },
        loadComponent: () =>
          import('./components/features/overview/overview.component').then(
            (m) => m.OverviewComponent
          ),
      },
      {
        path: 'sessions',
        data: { tab: 'sessions' },
        loadComponent: () =>
          import('./components/features/overview/overview.component').then(
            (m) => m.OverviewComponent
          ),
      },
      {
        path: 'sessions/new',
        loadComponent: () =>
          import(
            './components/features/sessions/session-create/session-create.component'
          ).then((m) => m.SessionCreateComponent),
      },
      {
        path: 'sessions/:id',
        loadComponent: () =>
          import(
            './components/features/sessions/session-dashboard/session-dashboard.component'
          ).then((m) => m.SessionDashboardComponent),
      },
      {
        path: 'sessions/:id/print',
        loadComponent: () =>
          import(
            './components/features/sessions/session-print/session-print.component'
          ).then((m) => m.SessionPrintComponent),
      },
      // The room conversation now lives in the session dashboard's right pane;
      // old links land there with the room selected.
      {
        path: 'sessions/:id/rooms/:roomId',
        redirectTo: ({ params }) =>
          inject(Router).createUrlTree(['/sessions', params['id']], {
            queryParams: { room: params['roomId'] },
          }),
      },
    ],
  },
  {
    // Old /dashboard/... links (bookmarks, the OAuth callback of an API not
    // yet redeployed) land on the same page without the prefix.
    path: 'dashboard',
    children: [
      {
        path: '',
        pathMatch: 'full',
        redirectTo: redirectKeepingQuery(() => ['/chatbots']),
      },
      {
        path: 'new',
        redirectTo: redirectKeepingQuery(() => ['/chatbots/new']),
      },
      {
        path: 'edit/:id',
        redirectTo: redirectKeepingQuery(({ params }) => [
          '/chatbots',
          params['id'],
        ]),
      },
      {
        path: '**',
        redirectTo: redirectKeepingQuery(({ url }) => [
          '/',
          ...url.map((segment) => segment.path),
        ]),
      },
    ],
  },
  {
    path: '**',
    redirectTo: '',
  },
];
