import type React from 'react';

export function createSpecularHandlers<T extends HTMLElement>() {
  return {
    onPointerMove: (_event: React.PointerEvent<T>) => {},
    onPointerLeave: (_event: React.PointerEvent<T>) => {},
  };
}

export function initGlobalLiquidGlass(): () => void {
  return () => {};
}