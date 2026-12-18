import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import PythonSource from './PythonSource';
import { indexPython, PAGE_LINES, pythonPage, type PythonToken } from './pythonTokens';

const textOf = (row: PythonToken[]) => row.map((token) => typeof token === 'string' ? token : token.text).join('');

describe('read-only Python source', () => {
  it('colors generated Python without changing whitespace, comments, quoted text or trailing blank lines', () => {
    const code = "from manim import *\r\n\ttext = Text(r'# area <em>π</em>') # label\r\nx = .5e-2 + 0xFF\r\n";
    const rows = pythonPage(indexPython(code), 0);
    expect(rows.map(textOf)).toEqual(code.split('\r\n'));
    expect(rows[0]).toContainEqual({ kind: 'keyword', text: 'from' });
    expect(rows[1]).toContainEqual({ kind: 'comment', text: '# label' });
    expect(rows[1]).toContainEqual({ kind: 'string', text: "r'# area <em>π</em>'" });
    expect(rows[2]).toContainEqual({ kind: 'number', text: '.5e-2' });
    expect(rows[2]).toContainEqual({ kind: 'number', text: '0xFF' });
  });

  it('keeps string state across pages and resets it at the closing quote', () => {
    const source = [...Array<string>(PAGE_LINES - 1).fill('pass'), 'text = r"""start', '  # still a string', 'end""" # real comment'].join('\n');
    const rows = pythonPage(indexPython(source), 1);
    expect(rows[0]).toEqual([{ kind: 'string', text: '  # still a string' }]);
    expect(rows[1]).toEqual([{ kind: 'string', text: 'end"""' }, ' ', { kind: 'comment', text: '# real comment' }]);
  });

  it('handles escaped quotes and single-quoted line continuations', () => {
    const rows = pythonPage(indexPython("s = 'a\\'b\\\n# text' # real\n# ''' is inside a comment\nreturn self"), 0);
    expect(rows[1]).toEqual([{ kind: 'string', text: "# text'" }, ' ', { kind: 'comment', text: '# real' }]);
    expect(rows[3]).toEqual([{ kind: 'keyword', text: 'return' }, ' ', { kind: 'builtin', text: 'self' }]);
  });

  it('does not generate a DOM span per coordinate on huge literal lines', () => {
    const long = 'points = [' + '1.235, '.repeat(5000) + ']';
    expect(pythonPage(indexPython(long), 0)).toEqual([[long]]);
  });

  it('renders code as text, jumps to a 1-based line, and bounds mounted rows', () => {
    const code = Array.from({ length: PAGE_LINES * 3 }, (_, i) => i === PAGE_LINES + 1 ? "value = '<em>π</em>'" : '# ' + i).join('\n');
    const html = renderToStaticMarkup(<PythonSource code={code} sourceLine={PAGE_LINES + 2} />);
    expect(html).toContain('aria-label="Generated ManimCE Python source"');
    expect(html).toContain('&lt;em&gt;π&lt;/em&gt;');
    expect(html).not.toContain('<em>');
    expect(html).toMatch(/data-line="252"[^>]*aria-current="location"/);
    expect(html.match(/<li /g)).toHaveLength(PAGE_LINES);
    expect(html).not.toContain('data-line="1"');
    expect(html).toContain('Copy Python');
  });

  it('does not point to the wrong line when a source mapping is stale or invalid', () => {
    for (const sourceLine of [undefined, 0, 3, NaN, 1.5]) {
      const html = renderToStaticMarkup(<PythonSource code={'pass\n'} sourceLine={sourceLine} />);
      expect(html).not.toContain('aria-current=');
      expect(html).toContain('data-line="2"');
    }
  });
});
