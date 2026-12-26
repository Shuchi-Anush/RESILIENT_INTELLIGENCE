import { version } from '../../package.json';
import type { MetadataRoute } from 'next';

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: 'RESILIENT INTELLIGENCE ' + version,
    short_name: 'RI Workspace',
    description:
      'Local-first codebase intelligence with source-grounded evidence, dependency tracking, and temporal history.',
    start_url: '/',
    display: 'standalone',
    background_color: '#f6f8fb',
    theme_color: '#1e3a8a',
    icons: [
      {
        src: '/icon.svg',
        sizes: 'any',
        type: 'image/svg+xml',
      },
    ],
  };
}
