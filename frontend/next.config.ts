import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  ...(process.env.RI_LAUNCH_BUILD === '1' ? { experimental: { cpus: 2, isrFlushToDisk: false } } : {}),
  // Backend API proxying is handled by src/app/api/[...path]/route.ts so
  // percent-encoded characters (such as %2F inside canonical-v3 IDs) pass
  // through to FastAPI's ASGI raw_path without double-decoding.
};

export default nextConfig;
