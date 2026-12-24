import type React from 'react';

function supportsSpecular(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  const finePointer = window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const reducedTransparency = window.matchMedia(
    '(prefers-reduced-transparency: reduce)',
  ).matches;
  return finePointer && !reducedMotion && !reducedTransparency;
}

export function createSpecularHandlers<T extends HTMLElement>() {
  return {
    onPointerMove: (event: React.PointerEvent<T>) => {
      if (!supportsSpecular()) return;
      const el = event.currentTarget;
      const rect = el.getBoundingClientRect();
      const x = Math.round(event.clientX - rect.left);
      const y = Math.round(event.clientY - rect.top);
      el.style.setProperty('--specular-x', `${x}px`);
      el.style.setProperty('--specular-y', `${y}px`);
      el.setAttribute('data-specular', 'active');
    },
    onPointerLeave: (event: React.PointerEvent<T>) => {
      event.currentTarget.removeAttribute('data-specular');
    },
  };
}
