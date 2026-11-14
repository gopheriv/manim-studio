import {
  Activity, AlignHorizontalJustifyCenter, ArrowDownUp, ArrowUpRight, Axis3d, BadgeCheck, Blend, Box, Braces, Brackets, Camera, ChartArea,
  ChartCandlestick, ChartColumn, ChartLine, ChartNoAxesColumn, ChartPie, ChartScatter, Circle, CircleDot, CircleGauge, Clapperboard, Clock,
  CodeXml, Combine, Cone, Copy, Cylinder, Donut, DraftingCompass, Egg, Ellipsis, Eye, EyeOff, FlipHorizontal2, Frame, Gauge, GitFork,
  Globe, Grid2x2, Grid3x3, Group, Hash, Highlighter, Layers, Layers3, LayoutGrid, LineSquiggle, List, ListOrdered, MapPin, Maximize2,
  MessageSquareText, Minus, Monitor, Mountain, Move, MoveUpRight, Network, PaintBucket, Palette, PanelRight, Pentagon, Radar, Rainbow,
  RectangleHorizontal, Repeat, Rocket, RotateCw, Route, Ruler, Scaling, Shapes, Sigma, SlidersHorizontal, Sparkles, Spline, Square,
  SquareFunction, Star, Swords, Table, Tag, Tags, Tangent, TextCursorInput, Timer, Torus, TrendingUp, Triangle, TriangleRight, Type,
  Variable, Waves, Waypoints, Weight, Wind, Zap, type LucideIcon,
} from 'lucide-react';

/**
 * Icon for each token in the catalog's icon vocabulary (services/api/app/catalog/presentation.py, ICONS).
 * A backend test fails when the two lists differ.
 */
export const BLOCK_ICONS: Record<string, LucideIcon> = {
  'scene': Clapperboard, 'camera': Camera, 'background': PaintBucket, 'resolution': Monitor, 'frame-rate': Gauge,
  'circle': Circle, 'square': Square, 'rectangle': RectangleHorizontal, 'triangle': Triangle, 'polygon': Pentagon, 'line': Minus,
  'arrow': MoveUpRight, 'vector': ArrowUpRight, 'dot': CircleDot, 'axes': Axis3d, 'grid': Grid3x3, 'function': SquareFunction,
  'ellipse': Egg, 'arc': Rainbow, 'star': Star, 'brace': Braces, 'frame': Frame, 'group': Group, 'dashed': Ellipsis, 'curve': Spline,
  'angle': TriangleRight, 'combine': Combine, 'sector': DraftingCompass, 'ring': Donut, 'path': LineSquiggle, 'tangent': Tangent,
  'arrange': LayoutGrid, 'align': AlignHorizontalJustifyCenter, 'edge': PanelRight, 'resize': Scaling, 'style': Palette, 'layer': Layers,
  'copy': Copy, 'flip': FlipHorizontal2, 'rotate': RotateCw, 'scale': Maximize2, 'move': Move,
  'text': Type, 'formula': Sigma, 'terms': TextCursorInput, 'annotation': MessageSquareText, 'list': List, 'code': CodeXml, 'number': Hash,
  'table': Table, 'legend': Tags, 'label': Tag,
  'area': ChartArea, 'bars': ChartColumn, 'marker': MapPin, 'plane': Grid2x2, 'number-line': Ruler, 'polar': Radar, 'field': Wind,
  'contour': Mountain, 'series': ChartLine,
  'histogram': ChartNoAxesColumn, 'scatter': ChartScatter, 'trend': TrendingUp, 'pie': ChartPie, 'box-plot': ChartCandlestick,
  'network': Network, 'tree': GitFork, 'route': Route, 'highlight': Highlighter,
  'cube': Box, 'sphere': Globe, 'cone': Cone, 'cylinder': Cylinder, 'torus': Torus, 'surface': Layers3,
  'matrix': Brackets, 'value': Variable, 'tracker': SlidersHorizontal, 'readout': CircleGauge,
  'reveal': Eye, 'hide': EyeOff, 'emphasis': Sparkles, 'transform': Blend, 'sequence': ListOrdered, 'wait': Timer, 'repeat': Repeat,
  'verify': BadgeCheck,
  'force': ArrowDownUp, 'mass': Weight, 'energy': Zap, 'pendulum': Clock, 'spring': Waves, 'projectile': Rocket, 'collision': Swords,
  'motion': Waypoints,
};

/** Accent key per block category. Category names contain spaces and "&", so they cannot be used as class names. */
const CATEGORY_ACCENT: Record<string, string> = {
  'Scene': 'scene', 'Geometry': 'geometry', 'Plotting & Calculus': 'plotting', 'Text': 'text', 'Algebra': 'algebra',
  'Trackers': 'trackers', 'Physics': 'physics', 'Animation': 'animation', 'Control': 'control', 'Layout & Styling': 'layout',
  'Statistics & Data': 'statistics', 'Discrete Math & Networks': 'networks', '3D & Camera': 'three-d',
};

const CATEGORY_ICON: Record<string, LucideIcon> = {
  'Scene': Clapperboard, 'Geometry': Shapes, 'Plotting & Calculus': SquareFunction, 'Text': Type, 'Algebra': Brackets,
  'Trackers': SlidersHorizontal, 'Physics': ArrowDownUp, 'Animation': Sparkles, 'Control': ListOrdered, 'Layout & Styling': LayoutGrid,
  'Statistics & Data': ChartNoAxesColumn, 'Discrete Math & Networks': Network, '3D & Camera': Box,
};

/** Foreground colour per accent key. The stylesheet defines the same values as --accent (a unit test compares them). */
const ACCENT_COLOR: Record<string, string> = {
  'scene': '#8ec2ec', 'geometry': '#69d5c5', 'plotting': '#7fd68a', 'text': '#ba9dec', 'algebra': '#d9a1e6', 'trackers': '#e3cf78',
  'physics': '#8eaeeb', 'animation': '#e4ad75', 'control': '#e394b0', 'layout': '#a4b6c9', 'statistics': '#f09a7a',
  'networks': '#6fc3e8', 'three-d': '#a5a8f2', 'default': '#9aa8b6',
};

export const BLOCK_CATEGORIES = Object.keys(CATEGORY_ACCENT);

export function accentColor(category: string): string {
  return ACCENT_COLOR[CATEGORY_ACCENT[category] ?? 'default'];
}

/** The block's own icon, or its category's icon for blocks without presentation (older servers, saved custom blocks). */
export function blockIcon(token: string | undefined, category: string): LucideIcon {
  return (token ? BLOCK_ICONS[token] : undefined) ?? CATEGORY_ICON[category] ?? Activity;
}

export function accentClass(category: string): string {
  return `accent-${CATEGORY_ACCENT[category] ?? 'default'}`;
}
