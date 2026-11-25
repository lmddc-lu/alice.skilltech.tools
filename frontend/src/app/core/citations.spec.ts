import {
  formatCitations,
  groupCitations,
  renumberCitationMarkers,
  writtenCitationIds,
} from './citations';

describe('citations', () => {
  it('tags citation markers with the original source id and a gapless display id', () => {
    const html = formatCitations('First claim [3]. Second claim [7].', new Set([3, 7]));

    expect(html).toContain(
      '<sup class="inline-citation" data-citation-id="3" tabindex="0">1</sup>'
    );
    expect(html).toContain(
      '<sup class="inline-citation" data-citation-id="7" tabindex="0">2</sup>'
    );
  });

  it('splits lists and ranges into one badge per known id', () => {
    const html = formatCitations('Claim [34, 36]. Other [2-4].', new Set([2, 4, 34, 36]));

    expect(html).toBe(
      'Claim <sup class="inline-citation" data-citation-id="34" tabindex="0">1</sup>' +
        '<sup class="inline-citation" data-citation-id="36" tabindex="0">2</sup>. ' +
        'Other <sup class="inline-citation" data-citation-id="2" tabindex="0">3</sup>' +
        '<sup class="inline-citation" data-citation-id="4" tabindex="0">4</sup>.'
    );
  });

  it('keeps markers naming no known id as text and drops unknown ids from the others', () => {
    const html = formatCitations('Values [0, 99]. Claim [3, 86].', new Set([3]));

    expect(html).toContain('Values [0, 99].');
    expect(html).toContain('Claim <sup class="inline-citation" data-citation-id="3" tabindex="0">1</sup>.');
  });

  it('leaves code blocks, inline code and markdown links alone', () => {
    const content = 'Use `arr[1]` [1].\n```python\nx = [1, 2]\n```\n[2](https://example.com)';

    const html = formatCitations(content, new Set([1, 2]));

    expect(html).toContain('`arr[1]` <sup class="inline-citation" data-citation-id="1"');
    expect(html).toContain('x = [1, 2]');
    expect(html).toContain('[2](https://example.com)');
  });

  it('leaves math spans alone and drops CJK markers inside them', () => {
    const html = formatCitations('Energy $E = mc^2 【2】$ [1]', new Set([1, 2]));
    expect(html).toContain('$E = mc^2 $');
    expect(html).toContain('data-citation-id="1"');
    // a citation right after a formula gets a separating space
    expect(html).toContain('$ <sup');
  });

  it('reads every number written in prose markers while streaming', () => {
    expect(writtenCitationIds('A [3, 5] B [2-4] `c[9]`')).toEqual(new Set([3, 5, 2, 4]));
  });

  it('renumbers markers for plain text exports, one bracket per id', () => {
    expect(renumberCitationMarkers('A [7, 3]. B [9].', new Set([3, 7]))).toBe('A [1][2]. B [9].');
  });

  it('groups citations by file in display order', () => {
    const groups = groupCitations(
      [
        { id: 7, file_name: 'b.pdf', file_id: 'b', score: null },
        { id: 3, file_name: 'a.pdf', file_id: 'a', score: null },
        { id: 9, file_name: 'a.pdf', file_id: 'a', score: null },
      ],
      'see [3] and [7] and [9]'
    );
    expect(groups.map((g) => g.file_name)).toEqual(['a.pdf', 'b.pdf']);
    expect(groups[0].ids).toEqual([1, 3]);
  });
});
