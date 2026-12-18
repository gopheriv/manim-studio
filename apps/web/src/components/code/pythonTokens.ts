// A presentation lexer, not a Python parser. Source is always rendered as text;
// these tokens only choose a color. Strings may span page boundaries.
export const PAGE_LINES = 250;
const MAX_COLORED_LINE = 4096;
const KEYWORDS = new Set('False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield'.split(' '));
const BUILTINS = new Set('self super range len int float str tuple list dict set enumerate zip min max abs round print'.split(' '));
const PREFIXES = /^(?:r|u|b|f|t|br|rb|fr|rf|tr|rt)$/i;
type Quote = "'" | '"' | "'''" | '"""';
type Kind = 'keyword' | 'builtin' | 'number' | 'string' | 'comment';
export type PythonToken = { kind: Kind; text: string } | string;
type Emit = (kind: Kind, start: number, end: number) => void;

function scanLine(text: string, incoming?: Quote, emit?: Emit): Quote | undefined {
  // Indexing other pages only needs quote state, not tokens for every identifier.
  if (!emit && !incoming && !text.includes("'") && !text.includes('"')) return;
  const matcher = /#|'''|"""|'|"|[A-Za-z_]\w*|0[xX][\da-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?[jJ]?/g;
  let at = 0;
  let open = incoming;
  while (at < text.length || open) {
    let start = at;
    if (!open) {
      matcher.lastIndex = at;
      const next = matcher.exec(text);
      if (!next) break;
      const word = next[0];
      start = next.index;
      at = matcher.lastIndex;
      if (word === '#') { emit?.('comment', start, text.length); break; }
      let quoteAt = start;
      if (word[0] !== '"' && word[0] !== "'") {
        if (!PREFIXES.test(word) || (text[at] !== '"' && text[at] !== "'")) {
          if (KEYWORDS.has(word)) emit?.('keyword', start, at);
          else if (BUILTINS.has(word)) emit?.('builtin', start, at);
          else if (/^[.\d]/.test(word)) emit?.('number', start, at);
          continue;
        }
        quoteAt = at;
      }
      const quote = text[quoteAt] as "'" | '"';
      open = (text.startsWith(quote.repeat(3), quoteAt) ? quote.repeat(3) : quote) as Quote;
      at = quoteAt + open.length;
    }
    let escapedNewline = false;
    while (at < text.length) {
      if (text[at] === '\\') {
        escapedNewline = at + 1 === text.length;
        at = Math.min(text.length, at + 2);
      } else if (text.startsWith(open, at)) {
        at += open.length;
        open = undefined;
        break;
      } else at++;
    }
    emit?.('string', start, at);
    if (open) return open.length === 3 || escapedNewline ? open : undefined;
  }
}

export function indexPython(code: string) {
  const lines = code.split(/\r\n?|\n/);
  const pageQuotes: (Quote | undefined)[] = [undefined];
  let quote: Quote | undefined;
  // The last page has no following checkpoint. Avoid the entire prepass on short scenes.
  const stop = Math.floor((lines.length - 1) / PAGE_LINES) * PAGE_LINES;
  for (let i = 0; i < stop; i++) {
    quote = scanLine(lines[i], quote);
    if ((i + 1) % PAGE_LINES === 0) pageQuotes.push(quote);
  }
  return { lines, pageQuotes };
}

export function pythonPage(index: ReturnType<typeof indexPython>, page: number): PythonToken[][] {
  const first = page * PAGE_LINES;
  let quote = index.pageQuotes[page];
  return index.lines.slice(first, first + PAGE_LINES).map((text) => {
    // A generated literal can be megabytes on a single line: show it intact as one
    // text node rather than creating a span for every coordinate.
    if (text.length > MAX_COLORED_LINE) {
      quote = scanLine(text, quote);
      return [text];
    }
    const row: PythonToken[] = [];
    let tail = 0;
    quote = scanLine(text, quote, (kind, start, end) => {
      if (start > tail) row.push(text.slice(tail, start));
      if (end > start) row.push({ kind, text: text.slice(start, end) });
      tail = end;
    });
    if (tail < text.length) row.push(text.slice(tail));
    return row;
  });
}
