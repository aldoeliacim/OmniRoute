const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.env.SEERR_ROUTES_SOURCE, 'utf8');
const jobsSource = source.slice(source.indexOf("settingsRoutes.get('/jobs'"), source.indexOf("settingsRoutes.get('/cache'"));
function handlers(job) {
  const routes = {};
  vm.runInNewContext(jobsSource, {
    settingsRoutes: { get: (path, fn) => routes[`GET ${path}`] = fn, post: (path, fn) => routes[`POST ${path}`] = fn },
    schedule_1: { scheduledJobs: [job] },
    node_schedule_1: { rescheduleJob: () => { throw new Error('null jobs must not be rescheduled'); } },
  });
  return routes;
}
function response() { return { code: null, body: null, status(code) { this.code = code; return this; }, json(body) { this.body = body; return this; } }; }
test('February31 null job remains visible instead of crashing every job listing', () => {
  const res = response();
  handlers({ id: 'download-sync', job: null })['GET /jobs']({}, res);
  assert.equal(res.code, 200);
  assert.equal(res.body[0].nextExecutionTime, null);
});
test('manual invocation of an invalid job returns actionable conflict', () => {
  let error;
  handlers({ id: 'download-sync', job: null })['POST /jobs/:jobId/run']({ params: { jobId: 'download-sync' } }, response(), x => error = x);
  assert.equal(error.status, 409);
});
test('rescheduling a null job returns conflict without crashing or changing saved config', async () => {
  let error;
  await handlers({ id: 'download-sync', job: null })['POST /jobs/:jobId/schedule']({ params: { jobId: 'download-sync' }, body: { schedule: '0 * * * * *' } }, response(), x => error = x);
  assert.equal(error.status, 409);
});
test('valid job still exposes its real next invocation', () => {
  const res = response();
  handlers({ id: 'download-sync', job: { nextInvocation: () => 'real-next-run' } })['GET /jobs']({}, res);
  assert.equal(res.body[0].nextExecutionTime, 'real-next-run');
});
