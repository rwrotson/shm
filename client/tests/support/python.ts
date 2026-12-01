// Runs Python in the server's environment, for checks against the server code (server/src/shm/).
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

/** The repository root; Python runs there. */
const ROOT = fileURLToPath(new URL('../../../', import.meta.url));
const SERVER = `${ROOT}server`;
// The server's uv environment (`cd server && uv sync`), where the `shm` package is installed.
const VENV_PYTHON = `${SERVER}/.venv/bin/python`;

/** The abstract test setup shared with the Python tests, never the user's config/setup.toml. */
export const FIXTURE = 'server/tests/fixtures/setup.toml';

/** Runs `script` with `python -c` from the repository root and returns its standard output. */
export function runPython(script: string): string {
  const [command, args] = existsSync(VENV_PYTHON)
    ? [VENV_PYTHON, ['-c', script]]
    : ['uv', ['run', '--project', SERVER, 'python', '-c', script]];
  return execFileSync(command, args, { cwd: ROOT, encoding: 'utf8' });
}

/** Runs `script`, which prints one JSON value, and returns that value. */
export const python = <T>(script: string): T => JSON.parse(runPython(script)) as T;
