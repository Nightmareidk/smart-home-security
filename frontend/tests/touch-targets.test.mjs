// R14: touch targets of at least 48 x 48 dp. The browser check 38 measures every control as it is drawn on every screen;
// this one also covers controls that only appear sometimes (such as "Stop speaking" while JARVIS talks, and the saved
// conversations), by reading the height that each Pressable's style sets.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const files = (dir) => readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(path.join(dir, e.name)) : e.name.endsWith('.tsx') ? [path.join(dir, e.name)] : []));

function smallPressables(file) {
  const text = readFileSync(file, 'utf8');
  const styles = Object.fromEntries([...text.matchAll(/^ {2}(\w+): \{([^\n]*)\},?\r?$/gm)].map((m) => [m[1], m[2]]));
  const found = [];
  for (const m of text.matchAll(/<Pressable\b((?:(?!<[A-Z/])[\s\S])*?)style=\{(\[[^\]]*\]|\{[^}]*\}|styles\.\w+)/g)) {
    const style = m[2];
    const body = [...style.matchAll(/styles\.(\w+)/g)].map((s) => styles[s[1]] ?? '').join(' ') + style;
    const heights = [...body.matchAll(/(?:minHeight|height): (\d+)/g)].map((h) => Number(h[1]));
    if (heights.length && Math.max(...heights) < 48) found.push(`${path.relative(SRC, file)}:${text.slice(0, m.index).split('\n').length} ${style}`);
  }
  return found;
}

test('no Pressable sets a height under 48', () => {
  assert.deepEqual(files(SRC).flatMap(smallPressables), []);
});

test('the controls that were too small now have room for a finger', () => {
  const jarvis = readFileSync(path.join(SRC, 'app', '(tabs)', 'jarvis.tsx'), 'utf8');
  assert.match(jarvis, /smallButton: \{ minHeight: 48, minWidth: 48,/); // "Stop speaking"
  assert.match(jarvis, /chip: \{ minHeight: 48,/); // the example questions
  const drawer = readFileSync(path.join(SRC, 'components', 'conversation-drawer.tsx'), 'utf8');
  assert.match(drawer, /accessibilityLabel=\{`Open: \$\{c\.title\}`\} style=\{\{ minHeight: 48,/); // a saved conversation
  assert.match(drawer, /small: \{ minHeight: 48,/); // rename and delete
  assert.match(readFileSync(path.join(SRC, 'components', 'history-settings.tsx'), 'utf8'), /choice: \{ minHeight: 48,/); // keep for
});
