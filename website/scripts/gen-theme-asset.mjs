/*
 * gen-theme-asset.mjs — ship the app theme to the Python HTML shells (RFC 0004).
 *
 * Writes two committed assets into detectkit/reporting/assets/:
 *   - tokens.css     a verbatim copy of src/styles/tokens.css (the one colour source)
 *   - theme-boot.js  src/scripts/core/theme-boot.ts as a minified IIFE
 * The report, tune and ui shells (detectkit/reporting/theme.py) inline both into
 * <head>, so the theme is set before first paint and no shell copies tokens.
 *
 *   node scripts/gen-theme-asset.mjs        (part of: npm run build:bundles)
 *
 * Same generated-asset pattern as gen-report-bundle.mjs; CI fails on a stale copy.
 */
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const here = path.dirname(fileURLToPath(import.meta.url));
const WEBSITE = path.resolve(here, '..');
const REPO = path.resolve(WEBSITE, '..');
const TOKENS = path.join(WEBSITE, 'src', 'styles', 'tokens.css');
const BOOT = path.join(WEBSITE, 'src', 'scripts', 'core', 'theme-boot.ts');
const OUT_DIR = path.join(REPO, 'detectkit', 'reporting', 'assets');

async function main() {
  await fs.mkdir(OUT_DIR, { recursive: true });

  const css = await fs.readFile(TOKENS, 'utf8');
  if (css.includes('</style')) throw new Error('tokens.css must not contain "</style"');
  await fs.writeFile(path.join(OUT_DIR, 'tokens.css'), css, 'utf8');

  const result = await build({
    entryPoints: [BOOT],
    bundle: true,
    write: false,
    format: 'iife',
    platform: 'browser',
    target: 'es2019',
    minify: true,
    legalComments: 'none',
    logLevel: 'info',
  });
  const js = result.outputFiles[0].text;
  if (js.includes('</script')) throw new Error('theme-boot.js must not contain "</script"');
  await fs.writeFile(path.join(OUT_DIR, 'theme-boot.js'), js, 'utf8');

  console.log(
    `gen-theme-asset: wrote detectkit/reporting/assets/tokens.css (${css.length} B) ` +
      `+ theme-boot.js (${js.length} B)`,
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
