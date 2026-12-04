#!/bin/sh
set -eu

# The proxy can accept connections before login and feature discovery return usable JSON.
node --input-type=module <<'JS'
import { setTimeout as sleep } from 'node:timers/promises';

const deadline = AbortSignal.timeout(90_000);
const base = 'http://' + process.env.PA11Y_URL;
const paths = ['/api/core/ready', '/api/core/enabled', '/api/core/user/info'];
while (true) {
  const signal = AbortSignal.any([deadline, AbortSignal.timeout(3_000)]);
  try {
    await Promise.all(paths.map(async (path) => {
      const response = await fetch(base + path, { signal });
      if (!response.ok) throw new Error(path + ': HTTP ' + response.status);
      await response.json();
    }));
    break;
  } catch (error) {
    console.error('Waiting for ' + base + ': ' + error.message);
    await sleep(1_000, undefined, { signal: deadline });
  }
}
JS

exec "$(dirname "$0")/node_modules/.bin/pa11y-ci" "$@"
