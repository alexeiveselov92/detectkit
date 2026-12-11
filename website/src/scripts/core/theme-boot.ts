// Entry of the theme boot script inlined into each app page's <head> (before the
// body is parsed), so the resolved theme is on <html> before first paint.
// Built to detectkit/reporting/assets/theme-boot.js by scripts/gen-theme-asset.mjs.
import { install } from './theme-core';

install();
