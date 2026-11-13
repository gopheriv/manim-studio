import Editor, { loader } from '@monaco-editor/react';
import { useEffect, useState } from 'react';
import * as monaco from 'monaco-editor/editor/editor.api';
import 'monaco-editor/languages/definitions/python/register';
import editorWorker from 'monaco-editor/editor/editor.worker?worker';

Object.defineProperty(self, 'MonacoEnvironment', {
  configurable: true,
  value: { getWorker: () => new editorWorker() },
});

loader.config({ monaco });

const studioTheme = {
  base: 'vs-dark' as const,
  inherit: true,
  rules: [],
  colors: {
    'editor.background': '#101720',
    'editor.foreground': '#c4d0d9',
    'editorLineNumber.foreground': '#506174',
    'editorLineNumber.activeForeground': '#9aabba',
    'editor.selectionBackground': '#26394a',
    'editor.lineHighlightBackground': '#141f2b',
    'editorCursor.foreground': '#63d6c7',
    'editorIndentGuide.background1': '#273442',
  },
};

export default function MonacoCodeEditor({ code, sourceLine }: { code: string; sourceLine?: number }) {
  const [editor, setEditor] = useState<monaco.editor.IStandaloneCodeEditor | null>(null);
  useEffect(() => {
    if (!editor || sourceLine === undefined) return;
    editor.setPosition({ lineNumber: sourceLine, column: 1 });
    editor.revealLineInCenterIfOutsideViewport(sourceLine);
  }, [code, editor, sourceLine]);

  return <Editor
    height="100%"
    language="python"
    theme="manim-studio-dark"
    value={code}
    beforeMount={(instance) => instance.editor.defineTheme('manim-studio-dark', studioTheme)}
    onMount={(instance) => setEditor(instance)}
    loading={<div className="monaco-loading">Loading Python editor…</div>}
    options={{
      ariaLabel: 'Generated ManimCE Python source',
      automaticLayout: true,
      contextmenu: false,
      domReadOnly: true,
      fontFamily: 'Cascadia Code, Consolas, monospace',
      fontSize: 12,
      lineHeight: 20,
      lineNumbers: 'on',
      lineNumbersMinChars: 2,
      minimap: { enabled: false },
      overviewRulerLanes: 0,
      padding: { top: 10, bottom: 12 },
      readOnly: true,
      renderLineHighlight: 'line',
      scrollBeyondLastLine: false,
      tabSize: 4,
      wordWrap: 'on',
    }}
  />;
}
