/**
 * What Datadog used to supply: global variables, and a fresh value per run.
 * The values come from CI variables, else `e2e/.env`, else the repo-root `.env` (both git-ignored).
 */
import * as dotenv from 'dotenv';
import * as path from 'path';

dotenv.config({ path: path.join(__dirname, '..', '.env') });        // e2e/.env
dotenv.config({ path: path.join(__dirname, '..', '..', '.env') });  // the repo-root .env

/** `globals.BASE_URL` — reads process.env, and says which name is missing rather than sending "undefined". */
export const globals: Record<string, string> = new Proxy(
  {},
  {
    get(_t, name: string) {
      const value = process.env[name];
      if (value === undefined || value === '') {
        throw new Error(
          `global variable ${name} is not set — add it to .env`,
        );
      }
      return value;
    },
  },
) as Record<string, string>;

const POOLS = {
  numeric: '0123456789',
  alphabetic: 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ',
  alphanumeric: 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
};

/** Datadog's `{{ numeric(8) }}` local variables: a new value each run, so records don't collide. */
export function runId(kind: keyof typeof POOLS, length: number): string {
  const pool = POOLS[kind] ?? POOLS.numeric;
  let out = '';
  for (let i = 0; i < length; i++) out += pool[Math.floor(Math.random() * pool.length)];
  return out;
}
