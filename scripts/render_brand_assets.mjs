// Render the checked-in vector artwork locally, including all icon layers.
import { readFile, writeFile } from 'node:fs/promises';
import { Resvg } from '@resvg/resvg-js';

const assets = new URL('../site/assets/', import.meta.url);

async function render(name, svg, width, height, options) {
  const image = new Resvg(svg, options).render();
  if (image.width !== width || image.height !== height) {
    throw new Error(`${name}.png should be ${width} × ${height} but rendered at ${image.width} × ${image.height}`);
  }
  await writeFile(new URL(name + '.png', assets), image.asPng());
}

for (const [name, width, height] of [['social-card', 1200, 630], ['github-preview', 1280, 640]]) {
  const artwork = await readFile(new URL(name + '.svg', assets));
  await render(name, artwork, width, height, {
    font: { loadSystemFonts: true, defaultFontFamily: 'Arial', sansSerifFamily: 'DejaVu Sans' }
  });
}

const icon = await readFile(new URL('favicon.svg', assets));
for (const [name, size] of [['favicon-32', 32], ['apple-touch-icon', 180]]) {
  await render(name, icon, size, size, {
    fitTo: { mode: 'width', value: size },
    font: { loadSystemFonts: false },
    // iOS supplies its own rounded mask. Keep the corners opaque underneath it.
    ...(size === 180 ? { background: '#0069bf' } : {})
  });
}
console.log('Social cards and app icons rendered locally.');
