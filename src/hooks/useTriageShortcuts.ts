import {useEffect} from 'react';

export type TriageShortcutAction =
  | 'next'
  | 'prev'
  | 'expand'
  | 'approve'
  | 'skip'
  | 'batch_approve'
  | 'close_edit';

export interface KeyboardEventLike {
  key: string;
  shiftKey?: boolean;
  metaKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  target: EventTarget | null;
}

export interface TriageShortcutState {
  itemCount: number;
  editingActive: boolean;
  canMutateActive: boolean;
  canBatchApprove: boolean;
}

/**
 * Returns true when keyboard focus resides inside an editable form control
 * (<input>, <textarea>, <select>, or contenteditable) so typing never
 * triggers accidental triage approvals or skips.
 */
export function isEditableEventTarget(target: EventTarget | null): boolean {
  if (!target || typeof target !== 'object') return false;

  const element = target as {
    tagName?: unknown;
    isContentEditable?: unknown;
    getAttribute?: (name: string) => string | null;
    closest?: (selector: string) => unknown;
  };

  if (typeof element.tagName === 'string') {
    const tag = element.tagName.toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
      return true;
    }
  }

  if (element.isContentEditable === true) {
    return true;
  }

  if (typeof element.getAttribute === 'function') {
    const ce = element.getAttribute('contenteditable');
    if (ce !== null && ce !== 'false') {
      return true;
    }
  }

  if (typeof element.closest === 'function') {
    const editableAncestor = element.closest(
      'input, textarea, select, [contenteditable="true"], [contenteditable=""]',
    );
    if (editableAncestor) {
      return true;
    }
  }

  return false;
}

/**
 * Pure keyboard dispatcher for J / K / E / A / S / Shift+A / Escape triage shortcuts.
 */
export function resolveTriageShortcutAction(
  event: KeyboardEventLike,
  state: TriageShortcutState,
): TriageShortcutAction | null {
  if (event.metaKey || event.ctrlKey || event.altKey) {
    return null;
  }

  if (event.key === 'Escape' && state.editingActive) {
    return 'close_edit';
  }

  if (isEditableEventTarget(event.target) || state.editingActive) {
    return null;
  }

  if (state.itemCount <= 0) {
    return null;
  }

  if (event.key === 'A' && event.shiftKey) {
    return state.canBatchApprove ? 'batch_approve' : null;
  }

  const lower = event.key.toLowerCase();
  if (lower === 'j') return 'next';
  if (lower === 'k') return 'prev';
  if (lower === 'e') return 'expand';

  if (lower === 'a' && !event.shiftKey) {
    return state.canMutateActive ? 'approve' : null;
  }

  if (lower === 's' && !event.shiftKey) {
    return state.canMutateActive ? 'skip' : null;
  }

  return null;
}

export interface UseTriageShortcutsOptions extends TriageShortcutState {
  onNext: () => void;
  onPrev: () => void;
  onExpand: () => void;
  onApprove: () => void;
  onSkip: () => void;
  onBatchApprove: () => void;
  onCloseEdit: () => void;
}

export function useTriageShortcuts({
  itemCount,
  editingActive,
  canMutateActive,
  canBatchApprove,
  onNext,
  onPrev,
  onExpand,
  onApprove,
  onSkip,
  onBatchApprove,
  onCloseEdit,
}: UseTriageShortcutsOptions): void {
  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      const action = resolveTriageShortcutAction(event, {
        itemCount,
        editingActive,
        canMutateActive,
        canBatchApprove,
      });

      if (!action) return;

      event.preventDefault();
      switch (action) {
        case 'next':
          onNext();
          break;
        case 'prev':
          onPrev();
          break;
        case 'expand':
          onExpand();
          break;
        case 'approve':
          onApprove();
          break;
        case 'skip':
          onSkip();
          break;
        case 'batch_approve':
          onBatchApprove();
          break;
        case 'close_edit':
          onCloseEdit();
          break;
      }
    }

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [
    itemCount,
    editingActive,
    canMutateActive,
    canBatchApprove,
    onNext,
    onPrev,
    onExpand,
    onApprove,
    onSkip,
    onBatchApprove,
    onCloseEdit,
  ]);
}
