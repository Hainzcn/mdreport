// Run from tools/mermaid after npm ci. Packaging itself needs no npm install.
import { build } from 'esbuild';
import { readFileSync, writeFileSync } from 'node:fs';

const { metafile } = await build({
  entryPoints: ['render.mjs'], outfile: '../../src/vendor/mermaid.mjs',
  platform: 'node', format: 'esm', target: 'node20', bundle: true,
  minify: true, legalComments: 'inline', metafile: true,
});
const packages = new Set();
for (const file of Object.keys(metafile.inputs)) {
  const match = file.match(/^node_modules\/((?:@[^/]+\/)?[^/]+)\//);
  if (match) packages.add(match[1]);
}
const notices = new Map();
for (const name of [...packages].sort()) {
  const dir = 'node_modules/' + name;
  const { version } = JSON.parse(readFileSync(dir + '/package.json', 'utf8'));
  const license = readFileSync(dir + '/LICENSE', 'utf8').replaceAll('\r\n', '\n').trim();
  if (!notices.has(license)) notices.set(license, []);
  notices.get(license).push(name + ' ' + version);
}
writeFileSync('../../skill/licenses/Mermaid.txt',
  [...notices].map(([license, names]) => names.join(', ') + '\n' + license).join('\n\n') + '\n');
