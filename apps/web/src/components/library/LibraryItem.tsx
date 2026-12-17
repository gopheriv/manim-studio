import type { DragEvent } from 'react';
import { Plus } from 'lucide-react';
import type { ComponentDefinition } from '../../types';
import { accentClass } from '../../blockVisuals';
import { BlockIcon } from '../BlockIcon';

export function LibraryItem({ component, onAdd }: { component: ComponentDefinition; onAdd: () => void }) {
  const requiredInputs = component.inputs.filter((port) => port.required);
  return (
    <button
      className="library-item"
      draggable
      onClick={onAdd}
      onDragStart={(event: DragEvent<HTMLButtonElement>) => {
        event.dataTransfer.setData('application/manim-component', component.id);
        event.dataTransfer.effectAllowed = 'copy';
      }}
    >
      <span className={`library-item-icon ${accentClass(component.category)}`}>
        <BlockIcon token={component.presentation?.icon} category={component.category} size={14} />
      </span>
      <span className="library-item-copy">
        <strong>{component.name}</strong>
        <small>{component.description}</small>
        {requiredInputs.length > 0 && (
          <small className="library-input-hint">
            Needs {requiredInputs.map((port) => port.label).join(' · ')}
          </small>
        )}
      </span>
      <Plus size={14} className="library-add" />
    </button>
  );
}
