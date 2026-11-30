// Lets Node's test runner load the app's plain TypeScript files. The app's bundler understands imports such as
// './format' and '@/theme', but Node needs the full file name. Loaded with --import (see package.json).
import { existsSync } from 'node:fs';
import { register } from 'node:module';
import { fileURLToPath } from 'node:url';
import { isMainThread } from 'node:worker_threads';

if (isMainThread) register(import.meta.url);

const SRC = new URL('../src/', import.meta.url);

export async function resolve(specifier, context, next) {
  let target = null;
  if (specifier.startsWith('@/')) target = new URL(specifier.slice(2), SRC);
  else if (specifier.startsWith('.') && context.parentURL) target = new URL(specifier, context.parentURL);
  if (target && !existsSync(fileURLToPath(target)) && existsSync(fileURLToPath(`${target.href}.ts`))) {
    return next(`${target.href}.ts`, context);
  }
  return next(specifier, context);
}
