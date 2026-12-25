import { describe, expect, it, vi } from 'vitest';
import { loadAgain } from './lazyPanel';

describe('loading a panel', () => {
  it('survives a lost request, and reports one that keeps failing', async () => {
    const once = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue('panel');
    await expect(loadAgain(once, [0, 0])).resolves.toBe('panel');
    expect(once).toHaveBeenCalledTimes(2);
    const never = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));
    await expect(loadAgain(never, [0, 0])).rejects.toThrow('Failed to fetch');
    expect(never).toHaveBeenCalledTimes(3);
  });
});
