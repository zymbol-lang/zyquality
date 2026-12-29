#!/usr/bin/env node
// What the browser's checker says about many programs, in one process.
//
// Reads a JSON array of sources from the file named in argv[2] and writes a JSON
// array to stdout: for each, its diagnostics as [severity, message, line, col, help].
// A program that makes the checker throw or run on is reported as `["crash", …]`:
// that is an answer about the checker and not about the program.

import { readFileSync } from 'fs';
import { pathToFileURL } from 'url';
import { resolve, dirname, join } from 'path';
import { fileURLToPath } from 'url';

const web = process.env.ZYQ_WEB_DIR ?? join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web');
const { checkSource } = await import(pathToFileURL(resolve(web, 'src/zymbol/zymbol.js')));

const out = [];
for (const src of JSON.parse(readFileSync(process.argv[2], 'utf8'))) {
  try {
    out.push(checkSource(src).diagnostics.map(d => {
      const [head, ...rest] = String(d.message).split('\n');
      return [d.severity, head, d.line ?? null, d.col ?? null, d.help ?? (rest.join(' ') || null)];
    }));
  } catch (e) {
    out.push([['crash', `${e?.name}: ${e?.message}`, null, null, null]]);
  }
}
process.stdout.write(JSON.stringify(out));
