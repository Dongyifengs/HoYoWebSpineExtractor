import { defineConfig } from 'vite';
import { readdirSync, readFileSync } from 'node:fs';

export default defineConfig({
  base: './',
  plugins: [{
    name: 'project-catalog',
    generateBundle() {
      const catalog = JSON.parse(readFileSync('catalog.json', 'utf8'));
      for (const entry of catalog.projects) {
        const manifest = JSON.parse(readFileSync(entry.manifest, 'utf8'));
        for (const key of ['title', 'game', 'eventDate', 'kind', 'cover', 'subtitle', 'tags', 'spineCount', 'textureCount']) {
          entry[key] = manifest[key];
        }
      }
      this.emitFile({ type: 'asset', fileName: 'catalog.json', source: JSON.stringify(catalog) });
      const files = readdirSync('projects', { recursive: true })
        .filter((name) => name.endsWith('.json') || /[\\/]captures[\\/][^\\/]+\.webp$/.test(name))
        .map((name) => `projects/${name.replaceAll('\\', '/')}`);
      for (const fileName of files) this.emitFile({ type: 'asset', fileName, source: readFileSync(fileName) });
    },
  }],
  build: {
    rollupOptions: {
      input: [
        'index.html',
        ...readdirSync('projects').map((name) => `projects/${name}/index.html`),
      ],
    },
  },
});
