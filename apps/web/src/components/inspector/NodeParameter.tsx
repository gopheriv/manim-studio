import { useState } from 'react';
import { bindableKeys } from '../../bindings';
import { useLive } from '../../live/LiveContext';
import { parameterPresentation } from '../../parameterEditing';
import { getComponentById, useStudio } from '../../store';
import type { ParameterDefinition, StudioNode } from '../../types';
import type { MenuPoint } from '../layout/MenuBar';
import { BindingEditor, BindingMenu } from './BindingRows';
import { ParameterField } from './ParameterFields';

/** One parameter of a block: its control, or the expression it follows. */
export function NodeParameter({ node, name, spec, label, range, highlighted, invalid, showHelp = false }: {
  node: StudioNode; name: string; spec: ParameterDefinition;
  /** What a reusable block calls it. */
  label?: string;
  range?: readonly [number, number]; highlighted?: boolean; invalid?: boolean; showHelp?: boolean;
}) {
  const live = useLive();
  const component = useStudio((state) => getComponentById(state.components, node.data.componentId));
  const updateParameter = useStudio((state) => state.updateParameter);
  const [menu, setMenu] = useState<{ key?: string; at: MenuPoint } | null>(null);
  const shown = parameterPresentation(component?.presentation, name, spec);
  const item = label ? { ...shown, label } : shown;
  // While a slider moves, the panel shows the value on the stage.
  const parameters = live?.nodes.find((entry) => entry.id === node.id)?.data.parameters ?? node.data.parameters;
  const keys = bindableKeys(component?.capabilities?.bindable, name);
  const on = keys.some((key) => node.data.bindings?.[key]);
  const fx = keys.length ? {
    on, open: (at: MenuPoint) => setMenu({ at }),
    editor: on ? <BindingEditor node={node} keys={keys} spec={spec} label={item.label} onMenu={(key, at) => setMenu({ key, at })} /> : undefined,
  } : undefined;
  return <>
    <ParameterField name={name} spec={spec} item={item} fx={fx} value={parameters[name] ?? spec.default} onChange={(value) => updateParameter(node.id, name, value)}
      onSlide={live ? (value) => live.slide(node.id, name, value) : undefined} onSettle={live?.settle} range={range} highlighted={highlighted} invalid={invalid} showHelp={showHelp} />
    {menu && <BindingMenu node={node} spec={spec} label={item.label} at={menu.at} keys={menu.key ? [menu.key] : keys} onClose={() => setMenu(null)} />}
  </>;
}
