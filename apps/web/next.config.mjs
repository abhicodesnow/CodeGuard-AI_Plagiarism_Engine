import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repoRoot = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

/** @type {import('next').NextConfig} */
const nextConfig = {
  // Self-contained server bundle (.next/standalone) for apps/web/Dockerfile
  output: 'standalone',
  experimental: {
    // Trace dependencies from the monorepo root (pnpm workspace) so the
    // standalone bundle includes packages resolved outside apps/web.
    outputFileTracingRoot: repoRoot,
  },
};

export default nextConfig;
