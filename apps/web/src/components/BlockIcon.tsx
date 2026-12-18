import { createElement } from 'react';
import { blockIcon } from '../blockVisuals';

export function BlockIcon({
  token,
  category,
  size,
}: {
  token: string | undefined;
  category: string;
  size: number;
}) {
  return createElement(blockIcon(token, category), { size });
}
