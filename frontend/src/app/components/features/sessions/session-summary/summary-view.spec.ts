import { RoomSummary } from '../../../../interfaces/session-i';
import { summaryView } from './session-summary.component';

describe('summaryView', () => {
  const summary: RoomSummary = {
    questions: ['a'],
    topics: ['b'],
    difficulties: ['c', 'other'],
    flagged: ['d'],
    follow_up: ['e'],
  };

  it('puts flagged content aside and keeps the others as columns, in order', () => {
    const view = summaryView(summary);
    expect(view.columns.map((c) => c.points)).toEqual([['a'], ['b'], ['c', 'other'], ['e']]);
    expect(view.flagged).toEqual(['d']);
  });

  it('cuts the repeated count from flagged points', () => {
    const flagged = ['1 message signalé pour données personnelles (adresse)', 'd'];
    expect(summaryView({ ...summary, flagged }).flagged).toEqual(['Données personnelles (adresse)', 'd']);
  });

  it('takes the first point of difficulty for the preview, empty when there is none', () => {
    expect(summaryView(summary).preview).toBe('c');
    expect(summaryView({ ...summary, difficulties: [] }).preview).toBe('');
  });
});
