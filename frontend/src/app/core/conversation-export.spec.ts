import { conversationToMarkdown, exportFileName } from './conversation-export';

describe('conversation export', () => {
  it('writes each turn under its label with renumbered citations and their sources', () => {
    const markdown = conversationToMarkdown(
      'Histoire',
      [
        {
          id: 'opening-question',
          role: 'assistant',
          content: "Qu'as-tu retenu ?",
          timestamp: new Date(),
        },
        { id: 'u1', role: 'user', content: 'La Révolution', timestamp: new Date() },
        {
          id: 'a1',
          role: 'assistant',
          content: 'Elle commence en 1789 [4].',
          timestamp: new Date(),
          citations: [
            {
              id: 4,
              file_name: '{mlang en}Lesson{mlang}{mlang fr}Leçon{mlang}',
              file_id: 'f-1',
              score: null,
            },
          ],
        },
      ],
      {
        roles: { user: 'Vous', assistant: 'Histoire', teacher: 'Enseignant' },
        sources: 'Sources',
        exportedAt: 'Exporté le',
      },
      '12 oct. 2026',
      'fr'
    );

    expect(markdown).toContain('# Histoire\n\n_Exporté le: 12 oct. 2026_');
    expect(markdown).toContain("### Histoire\n\nQu'as-tu retenu ?");
    expect(markdown).toContain('### Vous\n\nLa Révolution');
    expect(markdown).toContain('Elle commence en 1789 [1].\n\nSources:\n- [1] Leçon');
  });

  it('builds a file name without characters file systems refuse', () => {
    expect(exportFileName('Cours: 3/4', new Date('2026-10-12T10:00:00Z'), 'md')).toBe(
      'Cours 3 4 - 2026-10-12.md'
    );
  });
});
