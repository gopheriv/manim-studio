import { describe, expect, it } from 'vitest';
import { readAccountLink } from './accountLinks';

const token = 'A'.repeat(21) + '_-' + 'z9'.repeat(10);

describe('readAccountLink', () => {
  it('reads invite and reset links from the fragment', () => {
    expect(readAccountLink(`#invite=${token}`)).toEqual({ purpose: 'invite', token });
    expect(readAccountLink(`#reset=${token}`)).toEqual({ purpose: 'reset', token });
  });

  it('ignores anything that is not exactly one well-formed link', () => {
    for (const hash of ['', '#', `#invite=${token}x`, `#invite=${token.slice(1)}`, `#login=${token}`, `#invite=${token}&next=/`, `?invite=${token}`]) {
      expect(readAccountLink(hash)).toBeNull();
    }
  });
});
