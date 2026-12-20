// Keyboard helpers shared by the Game-Style Keybinding Recorder (Settings) and the
// global shortcut handler in App. Combos use the canonical Rust order
// `Win+Ctrl+Alt+Shift+Key` and the exact key names accepted by `parse_vk`.

export interface ModifierFlags {
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  metaKey: boolean;
}

const MODIFIER_CODES = new Set([
  'ControlLeft',
  'ControlRight',
  'ShiftLeft',
  'ShiftRight',
  'AltLeft',
  'AltRight',
  'MetaLeft',
  'MetaRight',
  'OSLeft',
  'OSRight',
  'AltGr',
  'CapsLock',
]);

export function isModifierCode(code: string): boolean {
  return MODIFIER_CODES.has(code);
}

const CODE_KEY_MAP: Record<string, string> = {
  Space: 'Space',
  Tab: 'Tab',
  Enter: 'Enter',
  NumpadEnter: 'Enter',
  Escape: 'Esc',
  Backspace: 'Backspace',
  Delete: 'Delete',
  Insert: 'Insert',
  Home: 'Home',
  End: 'End',
  PageUp: 'PageUp',
  PageDown: 'PageDown',
  ArrowUp: 'Up',
  ArrowDown: 'Down',
  ArrowLeft: 'Left',
  ArrowRight: 'Right',
  Comma: ',',
  Period: '.',
  Slash: '/',
  Semicolon: ';',
  Quote: "'",
  BracketLeft: '[',
  Backslash: '\\',
  BracketRight: ']',
  Minus: '-',
  Equal: '=',
  Backquote: '`',
};

/** Maps a `KeyboardEvent.code` to the canonical key name used in shortcut specs. */
export function codeToShortcutKey(code: string): string | null {
  if (!code) return null;
  const letter = /^Key([A-Z])$/.exec(code);
  if (letter) return letter[1];
  const digit = /^Digit([0-9])$/.exec(code);
  if (digit) return digit[1];
  const numpad = /^Numpad([0-9])$/.exec(code);
  if (numpad) return numpad[1];
  const fn = /^F([1-9]|1\d|2[0-4])$/.exec(code);
  if (fn) return `F${fn[1]}`;
  return CODE_KEY_MAP[code] ?? null;
}

/** Builds `Win+Ctrl+Alt+Shift+Key` in the exact order the Rust core emits. */
export function buildShortcutCombo(e: ModifierFlags, key: string): string {
  const parts: string[] = [];
  if (e.metaKey) parts.push('Win');
  if (e.ctrlKey) parts.push('Ctrl');
  if (e.altKey) parts.push('Alt');
  if (e.shiftKey) parts.push('Shift');
  if (key) {
    parts.push(key);
    return parts.join('+');
  }
  return parts.length > 0 ? `${parts.join('+')}+` : '';
}

/** Live text shown while the user is holding only modifier keys. */
export function modifierPreview(e: ModifierFlags): string {
  const parts: string[] = [];
  if (e.metaKey) parts.push('Win');
  if (e.ctrlKey) parts.push('Ctrl');
  if (e.altKey) parts.push('Alt');
  if (e.shiftKey) parts.push('Shift');
  return parts.length > 0 ? `${parts.join('+')}+…` : '';
}

const KEY_ALIASES: Record<string, string> = {
  SPACEBAR: 'SPACE',
  RETURN: 'ENTER',
  ESCAPE: 'ESC',
  DEL: 'DELETE',
  INS: 'INSERT',
  PGUP: 'PAGEUP',
  PGDN: 'PAGEDOWN',
};

function canonicalKeyName(name: string): string {
  const up = name.trim().toUpperCase();
  return KEY_ALIASES[up] ?? up;
}

export interface ParsedCombo {
  win: boolean;
  ctrl: boolean;
  alt: boolean;
  shift: boolean;
  key: string;
}

/** Parses `Win+Ctrl+Alt+Shift+Key` into modifier booleans + the key name. */
export function parseCombo(raw: string): ParsedCombo | null {
  const parts = raw
    .split('+')
    .map((p) => p.trim())
    .filter((p) => p.length > 0);
  if (parts.length === 0) return null;
  const key = parts[parts.length - 1];
  const out: ParsedCombo = { win: false, ctrl: false, alt: false, shift: false, key };
  for (const mod of parts.slice(0, -1)) {
    switch (mod.toLowerCase()) {
      case 'win':
      case 'windows':
      case 'super':
      case 'meta':
        out.win = true;
        break;
      case 'ctrl':
      case 'control':
        out.ctrl = true;
        break;
      case 'alt':
        out.alt = true;
        break;
      case 'shift':
        out.shift = true;
        break;
      default:
        return null;
    }
  }
  return out;
}

/** True when a keyboard event matches the given combo string. */
export function matchesShortcutEvent(e: ModifierFlags & { code: string; key: string }, raw: string): boolean {
  const combo = parseCombo(raw);
  if (!combo) return false;
  if (Boolean(e.ctrlKey) !== combo.ctrl) return false;
  if (Boolean(e.altKey) !== combo.alt) return false;
  if (Boolean(e.shiftKey) !== combo.shift) return false;
  if (Boolean(e.metaKey) !== combo.win) return false;
  const codeKey = codeToShortcutKey(e.code);
  const want = canonicalKeyName(combo.key);
  if (codeKey && canonicalKeyName(codeKey) === want) return true;
  // Fallback for layouts where the physical code is not mapped (digits/symbols).
  const fallback = e.key.length === 1 || e.key === ' ' ? (e.key === ' ' ? 'SPACE' : e.key.toUpperCase()) : canonicalKeyName(e.key);
  return fallback === want;
}
