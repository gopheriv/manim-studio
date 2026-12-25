/**
 * The small language of the live strip and of block expressions, read the way people write it: 2x, x^2 (or x**2),
 * sin x, |x|, pi, e. It is parsed here, never evaluated as JavaScript. The API reads the same language
 * (`services/api/app/verification/written_formula.py`), and `services/api/tests/written_formulas.json` keeps the two in step.
 */
export type Env = Readonly<Record<string, number>>;
export type EnvFunctions = Readonly<Record<string, (value: number) => number>>;
export type Evaluate = (env: Env, functions?: EnvFunctions) => number;

/** A part of the formula. `fixed` says that it holds numbers only. */
type Part = { run: Evaluate; fixed: boolean };
type TokenKind = 'number' | 'variable' | 'constant' | 'function' | 'raised' | 'symbol' | 'end';
type Token = { kind: TokenKind; text: string };

const MATH: EnvFunctions = {
  sin: Math.sin, cos: Math.cos, tan: Math.tan, exp: Math.exp, log: Math.log, sqrt: Math.sqrt, abs: Math.abs,
  ln: Math.log, log10: Math.log10, log2: Math.log2, sec: (value) => 1 / Math.cos(value), csc: (value) => 1 / Math.sin(value), cot: (value) => 1 / Math.tan(value),
};
const CONSTANTS: Env = { pi: Math.PI, e: Math.E };
/** Names people know from elsewhere. Without this rule `asin(a)` could be read as a*sin(a). */
const UNAVAILABLE = /^(?:(?:a|ar|arc)(?:sin|cos|tan|sec|csc|cot)h?|(?:sin|cos|tan|sec|csc|cot)h|floor|ceil|round|min|max|sign|sgn|mod|root|cbrt)$/;
const SPELLINGS: Readonly<Record<string, string>> = {
  '·': '*', '×': '*', '⋅': '*', '∙': '*', '÷': '/', '−': '-', '–': '-', 'π': ' pi ', 'θ': ' theta ', '[': '(', ']': ')', '{': '(', '}': ')',
};
const RAISED = '⁰¹²³⁴⁵⁶⁷⁸⁹';
const TOKEN = /\s*(?:((?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)|([a-z]\w*)|(⁻?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|(\*\*|[-+*/%^()|√]))/iy;
const LETTERS = /^[a-z]+$/i;
const MAX_LENGTH = 200;
const END: Token = { kind: 'end', text: '' };

const fail = (): never => { throw new Error('unreadable'); };

/** One name, or several written together (xy, 2pix, xsin). Null when part of it is unknown. */
function readWord(word: string, names: readonly string[], callable: readonly string[]): Token[] | null {
  const known = new Map<string, Token[] | null>();
  const split = (rest: string): Token[] | null => {
    const before = known.get(rest);
    if (before !== undefined) return before;
    let found: Token[] | null = null;
    for (let end = rest.length; end > 0 && !found; end--) {
      const text = names.includes(rest.slice(0, end)) ? rest.slice(0, end) : rest.slice(0, end).toLowerCase();
      const kind: TokenKind | null = names.includes(text) ? 'variable' : callable.includes(text) || Object.hasOwn(MATH, text) ? 'function' : Object.hasOwn(CONSTANTS, text) ? 'constant' : null;
      if (!kind) {
        if (UNAVAILABLE.test(text)) break;
        continue;
      }
      if (end === rest.length) found = [{ kind, text }];
      // Only letters are taken apart: x2 could be x*2 or x^2.
      else if (LETTERS.test(rest)) {
        const tail = split(rest.slice(end));
        if (tail) found = [{ kind, text }, ...tail];
      }
    }
    known.set(rest, found);
    return found;
  };
  return split(word);
}

function tokenize(source: string, names: readonly string[], callable: readonly string[]): Token[] {
  const text = source.replace(/[·×⋅∙÷−–πθ[\]{}]/g, (character) => SPELLINGS[character]).trimEnd();
  const tokens: Token[] = [];
  TOKEN.lastIndex = 0;
  while (TOKEN.lastIndex < text.length) {
    const match = TOKEN.exec(text);
    if (!match) return fail();
    const [, number, word, raised, symbol] = match;
    if (number) tokens.push({ kind: 'number', text: number });
    else if (word) tokens.push(...readWord(word, names, callable) ?? fail());
    else if (raised) tokens.push({ kind: 'symbol', text: '^' }, { kind: 'raised', text: raised.replace('⁻', '-').replace(/[⁰-⁹¹²³]/g, (digit) => String(RAISED.indexOf(digit))) });
    else tokens.push({ kind: 'symbol', text: symbol === '**' ? '^' : symbol });
  }
  return tokens;
}

const plain = (kind: TokenKind) => kind === 'number' || kind === 'variable' || kind === 'constant';
const apply = (left: Part, right: Part, work: (a: number, b: number) => number): Part => {
  const [a, b] = [left.run, right.run];
  return { run: (env, fns) => work(a(env, fns), b(env, fns)), fixed: left.fixed && right.fixed };
};
const times = (a: number, b: number) => a * b;
const WORK: Readonly<Record<string, (a: number, b: number) => number>> = {
  '+': (a, b) => a + b, '-': (a, b) => a - b, '*': times, '/': (a, b) => a / b, '%': (a, b) => a - b * Math.floor(a / b), '^': (a, b) => a ** b,
};

/** Null when the text cannot be read, can be read in two ways, or names something that is not in `names` or `callable`. */
export function parseExpression(source: string, names: readonly string[], callable: readonly string[] = []): Evaluate | null {
  if (!source.trim() || source.length > MAX_LENGTH) return null;
  let tokens: Token[] = [];
  let index = 0;
  /** Whether the part being read stands between two bars, where the next bar closes it. */
  let bars = false;

  const next = () => tokens[index] ?? END;
  const at = (symbols: string) => next().kind === 'symbol' && symbols.includes(next().text);
  const take = (symbol: string) => { const here = at(symbol); if (here) index++; return here; };
  const startsValue = () => plain(next().kind) || next().kind === 'function' || at('(√') || (at('|') && !bars);

  const sum = (): Part => {
    let left = product();
    while (at('+-')) {
      const symbol = tokens[index++].text;
      left = apply(left, product(), WORK[symbol]);
    }
    return left;
  };
  const product = (): Part => {
    let left = signed();
    let divided = false;
    for (;;) {
      if (at('*/%')) {
        const symbol = tokens[index++].text;
        left = apply(left, signed(), WORK[symbol]);
        divided = symbol !== '*';
      } else if (startsValue()) {
        // 1/2x is read as 1/(2x) by some and as (1/2)x by others.
        if (next().kind === 'number' || divided) fail();
        left = apply(left, signed(), times);
      } else return left;
    }
  };
  const signed = (): Part => {
    let minus = false;
    while (at('+-')) minus = (tokens[index++].text === '-') !== minus;
    const value = power();
    return minus ? { run: (env, fns) => -value.run(env, fns), fixed: value.fixed } : value;
  };
  const power = (): Part => {
    const base = value();
    if (!take('^')) return base;
    const simple = plain(next().kind) || at('+-');
    const exponent = next().kind === 'raised' ? number(tokens[index++].text) : signed();
    // In e^2x the x may belong to the power; in x^2y nobody reads it so.
    if (simple && base.fixed && startsValue() && (next().kind === 'variable' || next().kind === 'constant' || (exponent.fixed && next().kind !== 'function'))) fail();
    return apply(base, exponent, WORK['^']);
  };
  const number = (text: string): Part => {
    const value = Number(text);
    return Number.isFinite(value) ? { run: () => value, fixed: true } : fail();
  };
  const group = (close: string): Part => {
    const outside = bars;
    bars = close === '|';
    const inside = sum();
    if (!take(close)) fail();
    bars = outside;
    return inside;
  };
  const call = (name: string, argument: Part): Part => callable.includes(name)
    ? { run: (env, fns) => fns?.[name]?.(argument.run(env, fns)) ?? NaN, fixed: false }
    : { run: (env, fns) => MATH[name](argument.run(env, fns)), fixed: false };
  const value = (): Part => {
    const { kind, text } = next();
    index++;
    if (kind === 'number') return number(text);
    if (kind === 'variable') return { run: (env) => env[text] ?? NaN, fixed: false };
    if (kind === 'constant') return { run: () => CONSTANTS[text], fixed: true };
    if (kind === 'function') return called(text);
    if (kind !== 'symbol') return fail();
    if (text === '(') return group(')');
    if (text === '|') return call('abs', group('|'));
    if (text !== '√') return fail();
    if (take('(')) return call('sqrt', group(')'));
    if (!plain(next().kind)) fail();
    const root = call('sqrt', value());
    return at('^') || (startsValue() && next().kind !== 'function') ? fail() : root;
  };
  const called = (name: string): Part => {
    let raised = 0;
    if (take('^')) {
      const { kind, text } = next();
      raised = (kind === 'number' || kind === 'raised') && /^\d+$/.test(text) ? Number(text) : 0;
      if (!raised) fail();
      index++;
    }
    const argument = take('(') ? group(')') : take('|') ? call('abs', group('|')) : callable.includes(name) ? fail() : bareArgument();
    const result = call(name, argument);
    return raised ? { run: (env, fns) => result.run(env, fns) ** raised, fixed: false } : result;
  };
  /** What sin x, sin 2x and sin x^2 are taken of. Everything less obvious needs brackets. */
  const bareArgument = (): Part => {
    if (!plain(next().kind)) fail();
    let argument = power();
    while (next().kind === 'variable' || next().kind === 'constant') argument = apply(argument, power(), times);
    return next().kind === 'number' || at('/%(√') || (at('|') && !bars) || (at('*') && argument.fixed) ? fail() : argument;
  };

  try {
    tokens = tokenize(source, names, callable);
    const whole = sum();
    return index === tokens.length ? whole.run : null;
  } catch {
    return null;
  }
}

/** The first word that stands for nothing the expression may use. */
export function unknownWord(source: string, names: readonly string[]): string | null {
  return (source.match(/(?<![\w.])[a-z]\w*/gi) ?? []).find((word) => !readWord(word, names, [])) ?? null;
}

/** The formula itself when it is written with a name for its value (y = x^2, f(x) = x^2). Null for an equation such as x^2 + y^2 = 4. */
export function rightSide(source: string, names: readonly string[]): string | null {
  if (!source.includes('=')) return source;
  const [left, right, ...more] = source.replaceAll('θ', ' theta ').split('=');
  const match = /^\s*(?:|([a-z])'?(?:\s*\(\s*([a-z]+(?:\s*,\s*[a-z]+)*)\s*\))?|dy\s*\/\s*dx)\s*$/i.exec(left);
  if (more.length || !match || (match[1] && names.includes(match[1]))) return null;
  return (match[2] ?? '').split(',').every((name) => !name.trim() || names.includes(name.trim())) ? right : null;
}

/** A stored formula as people write powers: x^2 for x**2. Both are read the same way. */
export const writtenFormula = (source: string): string => source.replaceAll('**', '^');

/** The function of x in a block's Expression. */
export function parseCurve(written: unknown): Evaluate | null {
  return parseExpression(rightSide(String(written ?? ''), ['x']) ?? '', ['x']);
}

/** Splits `slope = (f(t+h)-f(t))/h` into its name and body. */
export function splitDefinition(source: string): { name: string | null; body: string } {
  const match = /^\s*([a-z]\w*)\s*=(.*)$/i.exec(source);
  return match ? { name: match[1], body: match[2] } : { name: null, body: source };
}

/** Fixed decimals with a true minus sign, and no "-0.00". */
export function formatValue(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '…';
  const shown = Math.abs(value) < 0.5 / 10 ** digits ? 0 : value;
  return shown.toFixed(digits).replace('-', '−');
}
