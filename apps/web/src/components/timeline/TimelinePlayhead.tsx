import { createContext, useContext } from 'react';

// Subscribe the small marker elements, not every edit control in the rows.
export const PlayheadPosition = createContext(0);

export function TimelinePlayhead() {
  const position = useContext(PlayheadPosition);
  return <i className="timeline-playhead" style={{ left: `${position}%` }} />;
}
