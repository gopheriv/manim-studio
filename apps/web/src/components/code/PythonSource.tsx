import { memo, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { indexPython, PAGE_LINES, pythonPage } from './pythonTokens';
import './pythonSource.css';

type Props = { code: string; sourceLine?: number };

function PythonSource({ code, sourceLine }: Props) {
  const source = useMemo(() => indexPython(code), [code]);
  const count = source.lines.length;
  const line = sourceLine != null && Number.isInteger(sourceLine) && sourceLine >= 1 && sourceLine <= count ? sourceLine : undefined;
  const pages = Math.ceil(count / PAGE_LINES);
  const targetPage = line === undefined ? undefined : Math.floor((line - 1) / PAGE_LINES);
  const [requestedPage, setPage] = useState(targetPage ?? 0);
  const page = Math.min(requestedPage, pages - 1);
  const rows = useMemo(() => pythonPage(source, page), [source, page]);
  const viewport = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLOListElement>(null);
  const selected = useRef<HTMLLIElement>(null);
  const [copyStatus, setCopyStatus] = useState('');

  useLayoutEffect(() => {
    if (targetPage !== undefined) setPage(targetPage);
  }, [source, line, targetPage]);

  useLayoutEffect(() => {
    const panel = viewport.current;
    const row = selected.current;
    if (!panel || !row) return;
    const outer = panel.getBoundingClientRect();
    const inner = row.getBoundingClientRect();
    // Reveal only inside the Code panel, without moving the canvas or document.
    if (inner.top < outer.top || inner.bottom > outer.bottom) {
      panel.scrollTop += inner.top - outer.top - Math.max(0, (panel.clientHeight - inner.height) / 2);
    }
  }, [source, line, page]);

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(code);
      setCopyStatus('Copied.');
    } catch {
      setCopyStatus('Clipboard unavailable. Select the source or use Export Python.');
    }
  }
  const first = page * PAGE_LINES;
  return <div className="python-viewer" onKeyDown={(event) => {
    // The workspace listens on window: typing, native selection/copy and scrolling
    // here must never act on the selected graph node or start its timeline.
    const command = event.ctrlKey || event.metaKey;
    const globalAction = command && (event.key.toLowerCase() === 's' || event.key === 'Enter');
    if (!globalAction && event.key !== 'Escape') event.stopPropagation();
  }}>
    <div className="python-tools">
      {pages > 1 && <nav aria-label="Python source pages">
        <button type="button" aria-label="Previous source page" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Lines {first + 1}–{first + rows.length} of {count}</span>
        <button type="button" aria-label="Next source page" disabled={page === pages - 1} onClick={() => setPage(page + 1)}>Next</button>
      </nav>}
      <span role="status">{copyStatus}</span>
      <button type="button" onClick={copyCode}>Copy Python</button>
    </div>
    <div key={page} className="python-source" role="region" aria-label="Generated ManimCE Python source"
      tabIndex={0} ref={viewport} onKeyDown={(event) => {
        if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'a' && list.current) {
          event.preventDefault();
          event.stopPropagation();
          window.getSelection()?.selectAllChildren(list.current);
        }
      }} onCopy={(event) => {
        const selection = window.getSelection();
        const lines = list.current;
        // Select All includes off-page source. Partial selections keep native browser copy.
        if (selection && lines && selection.anchorNode === lines && selection.focusNode === lines
          && selection.anchorOffset === 0 && selection.focusOffset === lines.childNodes.length) {
          event.clipboardData.setData('text/plain', code);
          event.preventDefault();
        }
      }}>
      <ol className="python-lines" aria-label="Numbered source lines" start={first + 1} ref={list}>
        {rows.map((tokens, i) => {
          const number = first + i + 1;
          return <li key={number} data-line={number} aria-posinset={number} aria-setsize={count}
            aria-current={number === line ? 'location' : undefined} ref={number === line ? selected : undefined}>
            <span aria-hidden="true" className="python-number" data-number={number} />
            <code>{tokens.map((token, j) => typeof token === 'string' ? token :
              <span key={j} className={'python-token-' + token.kind}>{token.text}</span>)}</code>
          </li>;
        })}
      </ol>
    </div>
  </div>;
}

export default memo(PythonSource);
