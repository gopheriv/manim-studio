import { describe, expect, it } from 'vitest';
import { base64ToArrayBuffer, blobToBase64, isBase64 } from './portableAssets';

describe('portable asset encoding', () => {
  it('preserves binary bytes when embedding a blob in project JSON', async () => {
    const input = Uint8Array.from({ length: 256 }, (_, index) => index);
    const encoded = await blobToBase64(new Blob([input.buffer]));
    const decoded = new Uint8Array(base64ToArrayBuffer(encoded));

    expect(Array.from(decoded)).toEqual(Array.from(input));
  });

  it('rejects malformed base64 before project import', () => {
    expect(isBase64('AAECAw==')).toBe(true);
    expect(isBase64('not-base64')).toBe(false);
  });
});
