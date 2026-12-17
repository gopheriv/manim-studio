import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { BLOCK_CATEGORIES, BLOCK_ICONS, accentClass, accentColor, blockIcon } from './blockVisuals';

function readStylesWithImports(entryUrl: URL): string {
  const source = readFileSync(fileURLToPath(entryUrl), 'utf8');
  return source.replace(/@import\s+['"](\.[^'"]+)['"];/g, (_match, relativePath: string) =>
    readStylesWithImports(new URL(relativePath, entryUrl)),
  );
}

const styles = readStylesWithImports(new URL('./styles.css', import.meta.url));

describe('block visuals', () => {
  it('maps every icon token to a distinct component for the common shapes', () => {
    for (const [token, icon] of Object.entries(BLOCK_ICONS)) expect(icon, token).toBeTruthy();
    expect(new Set(['circle', 'square', 'triangle', 'polygon', 'line', 'dot'].map((token) => BLOCK_ICONS[token])).size).toBe(6);
  });

  it('falls back to the category icon, then to a neutral one', () => {
    expect(blockIcon('circle', 'Geometry')).toBe(BLOCK_ICONS.circle);
    expect(blockIcon(undefined, 'Geometry')).not.toBe(blockIcon(undefined, 'Text'));
    expect(blockIcon('no-such-token', 'Geometry')).toBe(blockIcon(undefined, 'Geometry'));
    expect(blockIcon(undefined, 'Unknown category')).toBeTruthy();
  });

  it('gives every category a valid accent class that the stylesheet defines', () => {
    expect(BLOCK_CATEGORIES).toHaveLength(13);
    for (const category of BLOCK_CATEGORIES) {
      const name = accentClass(category);
      expect(name, category).toMatch(/^accent-[a-z-]+$/);
      expect(styles.includes(`.${name} { --accent: ${accentColor(category)};`), `${category} -> .${name}`).toBe(true);
    }
    expect(accentClass('Plotting & Calculus')).toBe('accent-plotting');
    expect(accentClass('Something new')).toBe('accent-default');
    expect(styles.includes(`.accent-default { --accent: ${accentColor('Something new')};`)).toBe(true);
    expect(new Set(BLOCK_CATEGORIES.map(accentColor)).size).toBe(13);
  });
});
