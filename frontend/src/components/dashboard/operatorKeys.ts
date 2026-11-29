/**
 * Who answers the operator's single-key shortcuts.
 *
 * MasterControl in the header toggles blackout on B everywhere. The busking
 * panel on the dashboard has its own blackout (the faded one) on the same key.
 * Both reaching the same latch would toggle it twice: on, then straight off.
 * While a busking panel is mounted it claims B, and MasterControl stands back.
 */

let blackoutKeyClaims = 0;

/** Claim the B key. Returns the function that gives it back. */
export function claimBlackoutKey(): () => void {
  blackoutKeyClaims += 1;
  let released = false;
  return () => {
    if (released) return;
    released = true;
    blackoutKeyClaims -= 1;
  };
}

export function blackoutKeyClaimed(): boolean {
  return blackoutKeyClaims > 0;
}

// Inputs that take keystrokes as text. A slider (range), checkbox or button
// does not: after dragging the grand master the shortcuts must still work.
const NON_TEXT_INPUTS = new Set([
  'range', 'checkbox', 'radio', 'button', 'submit', 'reset', 'color', 'file', 'image',
]);

/** True while the operator is typing, when single-key shortcuts must not fire. */
export function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el || typeof el.tagName !== 'string') return false;
  const tag = el.tagName;
  if (tag === 'INPUT') {
    const type = ((el as HTMLInputElement).type || 'text').toLowerCase();
    return !NON_TEXT_INPUTS.has(type);
  }
  return tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(el.isContentEditable);
}
