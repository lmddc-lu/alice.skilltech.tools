import { signal } from '@angular/core';
import { mockStore } from '../store/mock-store';

class PanelState {
  readonly collapsed = signal<boolean>(false);
  readonly scenario = signal<string | null>(null);
  readonly selectedChatbotId = signal<string | null>(null);
  readonly latencyMs = signal<number>(0);

  toQueryParams(): Record<string, string | null> {
    return {
      state: this.scenario() ?? null,
    };
  }
}

export const panelState = new PanelState();

// the store resolves the scenario from the URL, then from the last one loaded
panelState.scenario.set(mockStore.scenario);
