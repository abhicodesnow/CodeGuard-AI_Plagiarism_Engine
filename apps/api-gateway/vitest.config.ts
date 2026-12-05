import { createRequire } from 'node:module';
import { defineConfig } from 'vitest/config';

const require = createRequire(import.meta.url);

export default defineConfig({
  resolve: {
    alias: {
      // Load graphql the way Node does at runtime (its "main" entry). Vite
      // would otherwise pick the ESM build for our code while @graphql-tools
      // gets the CommonJS one, and graphql refuses to mix two copies.
      graphql: require.resolve('graphql'),
    },
  },
  test: {
    include: ['test/**/*.test.ts'],
  },
});
