const assert = require('node:assert/strict');
const fs = require('node:fs');
const { urls } = require('./.pa11yci.js');

const report = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const pages = Object.entries(report.results);
assert.equal(report.total, urls.length);
assert.equal(report.passes, urls.length);
assert.equal(report.errors, 0);
assert.equal(pages.length, urls.length);

for (const scenario of urls) {
  const expected = new URL(scenario.url ?? scenario);
  // Pa11y keys results by the final URL, so a successful login must match its dashboard redirect.
  if (expected.searchParams.get('pa11y') === 'smoke-login-admin') {
    expected.pathname = '/app/dash';
    expected.search = '';
  }
  const page = pages.find(([url]) => {
    const actual = new URL(url);
    return (
      actual.origin === expected.origin &&
      actual.pathname === expected.pathname &&
      actual.searchParams.get('pa11y') === expected.searchParams.get('pa11y')
    );
  });
  assert.ok(page, `Missing scenario: ${expected}`);
  assert.deepEqual(page[1], []);
}
