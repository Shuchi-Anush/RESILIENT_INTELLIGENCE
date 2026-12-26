import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, '../frontend');
fs.mkdirSync(path.join(frontendRoot,'tmp'),{recursive:true});
const workDir = fs.mkdtempSync(path.join(frontendRoot, 'tmp', 'unit-'));



let exitCode = 1;

try {
  const tsconfigPath = path.join(workDir, 'tsconfig.json');
  fs.writeFileSync(
    tsconfigPath,
    JSON.stringify({
      compilerOptions: {
        target: 'ES2022',
        module: 'commonjs',
        moduleResolution: 'node',
        esModuleInterop: true,
        strict: true,
        skipLibCheck: true,
        noEmit: false,
        outDir: path.join(workDir, 'out'),
        baseUrl: frontendRoot,
        typeRoots: [path.join(frontendRoot, 'node_modules', '@types')],
        paths: { '@/*': ['src/*'] },
      },
      files: ['frontend_unit.test.ts', 'academy_unit.test.ts'].map(f => path.join(frontendRoot, 'tests', f)),
    }),
    'utf8',
  );

  const tsc = spawnSync(
    process.execPath,
    [path.join(frontendRoot, 'node_modules', 'typescript', 'bin', 'tsc'), '-p', tsconfigPath],
    { cwd: frontendRoot, stdio: 'inherit' },
  );
  if (tsc.status !== 0) {
    exitCode = tsc.status ?? 1;
  } else {
    const preloadPath = path.join(workDir, 'alias.cjs');
    const outSrc = path.join(workDir, 'out', 'src');
    fs.writeFileSync(
      preloadPath,
      `const Module = require('node:module');
const path = require('node:path');
const outSrc = ${JSON.stringify(outSrc)};
const orig = Module._resolveFilename;
Module._resolveFilename = function (request, parent, isMain, options) {
  if (typeof request === 'string' && request.startsWith('@/')) {
    return orig.call(this, path.join(outSrc, request.slice(2)), parent, isMain, options);
  }
  return orig.call(this, request, parent, isMain, options);
};
`,
      'utf8',
    );

    const testEntry = path.join(workDir, 'out', 'tests', 'frontend_unit.test.js');
    const runner = spawnSync(
      process.execPath,
      ['--require', preloadPath, '--test', testEntry, path.join(workDir, 'out','tests','academy_unit.test.js')],
      { cwd: frontendRoot, stdio: 'inherit' },
    );
    exitCode = runner.status ?? 1;
  }
} finally {
  
}
process.exit(exitCode);
