import { describe, expect, it } from 'vitest';
import { isPortConnectionCompatible } from './connectionValidation';
import type { PortDefinition } from './types';

const output = (capabilities?: string[]): PortDefinition => ({
  id: 'object', label: 'Object', type: 'mobject', required: false, multiple: false, capabilities,
});
const axesInput: PortDefinition = {
  id: 'axes', label: 'Axes', type: 'mobject', required: false, multiple: false,
  requiresCapabilities: ['coordinate_system'],
};

describe('isPortConnectionCompatible', () => {
  it('rejects a generic mobject at the function graph axes input', () => {
    expect(isPortConnectionCompatible(output(), axesInput)).toBe(false);
  });

  it('accepts an axes or number plane with the coordinate-system capability', () => {
    expect(isPortConnectionCompatible(output(['coordinate_system', 'two_dimensional_axes']), axesInput)).toBe(true);
  });

  it('keeps legacy generic mobject connections valid when no capability is required', () => {
    expect(isPortConnectionCompatible(output(), {
      id: 'object', label: 'Object', type: 'mobject', required: true, multiple: false,
    })).toBe(true);
  });
});
