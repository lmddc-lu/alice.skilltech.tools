import { bootstrapApplication } from '@angular/platform-browser';
import { HttpNetworkFrame } from 'msw/experimental';
import { appConfig } from './app/app.config';
import { AppComponent } from './app/app.component';
import { worker } from './mocks/browser';
import { MOCK_PROVIDERS } from './mocks/mock.providers';
import { environment } from './environments/environment';

async function bootstrap() {
  await worker.start({
    // only unmocked API calls are worth a warning; dev-server requests
    // (HMR, assets, translations) pass through silently
    onUnhandledFrame({ frame, defaults }) {
      if (
        frame instanceof HttpNetworkFrame &&
        new URL(frame.data.request.url).pathname.startsWith(environment.apiBaseUrl)
      ) {
        defaults.warn();
      }
    },
    serviceWorker: { url: '/mockServiceWorker.js' },
  });
  const { loadScenarioFromUrl } = await import('./mocks/store/scenario-loader');
  loadScenarioFromUrl();
  const { startSupervisedSweep } = await import('./mocks/store/supervised-sweep');
  startSupervisedSweep();
  return bootstrapApplication(AppComponent, {
    ...appConfig,
    providers: [...(appConfig.providers ?? []), ...MOCK_PROVIDERS],
  });
}

bootstrap().catch((err) => console.error(err));
