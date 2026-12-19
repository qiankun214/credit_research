import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { Readable } from 'node:stream';
import test from 'node:test';

import { apply, createOpenHandler, inject, OPEN_ROUTE } from '../index.js';
import { launchSurfer } from '../lib/surfer.js';

async function makeFixture(t) {
  const directory = await mkdtemp(path.join(tmpdir(), 'dsh-surfer-vcd-plugin-test-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  return directory;
}

class FakeResponse {
  constructor() {
    this.statusCode = 200;
    this.headers = new Map();
    this.writableEnded = false;
    this.body = '';
  }

  setHeader(name, value) {
    this.headers.set(name.toLowerCase(), value);
  }

  end(chunk = '') {
    this.writableEnded = true;
    this.body += chunk;
  }

  json() {
    return JSON.parse(this.body);
  }
}

function makeRequest({ method = 'POST', headers = { 'content-type': 'application/json' }, body = '' } = {}) {
  const chunks = body === '' ? [] : [Buffer.from(body)];
  const request = Readable.from(chunks);
  request.method = method;
  request.headers = headers;
  return request;
}

function makeContext(directory) {
  return { session: undefined, workingDirectory: { get: () => directory } };
}

test('the open route launches through the shared operation and returns JSON', async (t) => {
  const directory = await makeFixture(t);
  const seen = [];
  const handle = createOpenHandler(makeContext(directory), {}, async (input, options) => {
    seen.push({ input, options });
    return { absolutePath: path.join(directory, input), executable: 'surfer.exe' };
  });
  const response = new FakeResponse();

  await handle(makeRequest({ body: JSON.stringify({ path: 'wave.vcd' }) }), response);

  assert.equal(response.statusCode, 200);
  assert.equal(response.headers.get('content-type'), 'application/json; charset=utf-8');
  assert.equal(response.headers.get('cache-control'), 'no-store');
  assert.deepEqual(response.json(), {
    ok: true,
    path: path.join(directory, 'wave.vcd'),
    message: `Opened ${path.join(directory, 'wave.vcd')} in Surfer.`,
  });
  assert.equal(seen.length, 1);
  assert.equal(seen[0].input, 'wave.vcd');
  assert.equal(seen[0].options.cwd, directory);
});

test('the open route only accepts POST and a bounded JSON object', async (t) => {
  const directory = await makeFixture(t);
  const handle = createOpenHandler(makeContext(directory), {}, async () => {
    throw new Error('must not launch');
  });

  {
    const response = new FakeResponse();
    await handle(makeRequest({ method: 'GET', body: '' }), response);
    assert.equal(response.statusCode, 405);
    assert.equal(response.headers.get('allow'), 'POST');
    assert.equal(response.json().code, 'METHOD_NOT_ALLOWED');
  }
  {
    const response = new FakeResponse();
    await handle(makeRequest({ headers: { 'content-type': 'text/plain' }, body: '{}' }), response);
    assert.equal(response.statusCode, 400);
    assert.equal(response.json().code, 'BAD_REQUEST');
  }
  {
    const response = new FakeResponse();
    await handle(makeRequest({ body: '{nope' }), response);
    assert.equal(response.statusCode, 400);
    assert.equal(response.json().code, 'BAD_REQUEST');
  }
  {
    const response = new FakeResponse();
    await handle(makeRequest({ body: '[]' }), response);
    assert.equal(response.statusCode, 400);
    assert.equal(response.json().code, 'BAD_REQUEST');
  }
  {
    const response = new FakeResponse();
    await handle(makeRequest({
      headers: { 'content-type': 'application/json', 'content-length': String(65 * 1024) },
      body: '',
    }), response);
    assert.equal(response.statusCode, 413);
    assert.equal(response.json().code, 'PAYLOAD_TOO_LARGE');
  }
});

test('the open route returns stable file and Surfer error codes', async (t) => {
  const directory = await makeFixture(t);
  await writeFile(path.join(directory, 'notes.txt'), 'text');
  await writeFile(path.join(directory, 'wave.vcd'), '$dumpvars\n$end\n');
  const handle = createOpenHandler(makeContext(directory), {
    surferPath: path.join(directory, 'nowhere', 'surfer.exe'),
  }, launchSurfer);

  for (const [input, status, code] of [
    ['notes.txt', 400, 'NOT_VCD'],
    ['missing.vcd', 404, 'NOT_FOUND'],
    ['wave.vcd', 503, 'SURFER_NOT_FOUND'],
  ]) {
    const response = new FakeResponse();
    await handle(makeRequest({ body: JSON.stringify({ path: input }) }), response);
    assert.equal(response.statusCode, status, input);
    assert.equal(response.json().code, code, input);
  }
});

test('apply registers one tool, one authenticated route, and disposes both', async () => {
  const registered = {};
  const disposers = [];
  const ctx = {
    effect(fn, label) {
      const dispose = fn();
      disposers.push({ label, dispose });
    },
    tools: {
      register(tool) {
        registered.tool = tool;
        return () => { registered.toolDisposed = true; };
      },
    },
    webServer: {
      register(route) {
        registered.route = route;
        return () => { registered.routeDisposed = true; };
      },
    },
    workingDirectory: { get: () => process.cwd() },
  };

  apply(ctx, {});

  assert.deepEqual(inject, ['tools', 'webServer', 'workingDirectory']);
  assert.equal(registered.tool.name, 'surfer_open_vcd');
  assert.deepEqual(Object.keys(registered.tool.parameters), ['path']);
  assert.equal(registered.tool.parameters.path.type, 'string');
  assert.equal(registered.tool.output.schema.type, 'object');
  assert.deepEqual(registered.tool.output.schema.required, ['opened', 'path', 'message']);
  const rendered = registered.tool.output.render({}, { opened: true, path: 'x.vcd', message: 'Opened x.vcd in Surfer.' });
  assert.deepEqual(rendered, [{ type: 'text', text: 'Opened x.vcd in Surfer.' }]);

  assert.equal(registered.route.kind, 'exact');
  assert.equal(registered.route.path, OPEN_ROUTE);
  assert.equal(registered.route.auth, 'required');
  assert.equal(typeof registered.route.handler, 'function');
  assert.equal(disposers.length, 2);
  for (const { dispose } of disposers) dispose();
  assert.equal(registered.toolDisposed, true);
  assert.equal(registered.routeDisposed, true);
});

test('the agent tool uses the session workspace for relative paths', async (t) => {
  const directory = await makeFixture(t);
  await writeFile(path.join(directory, 'notes.txt'), 'text');
  let tool;
  const ctx = {
    effect(fn) { fn(); },
    tools: { register(value) { tool = value; return () => {}; } },
    webServer: { register() { return () => {}; } },
    workingDirectory: { get(session) { return session.id === 'session-1' ? directory : undefined; } },
  };
  apply(ctx, {});

  await assert.rejects(
    tool.execute({ path: 'notes.txt' }, { agent: { session: { id: 'session-1' } } }),
    (error) => error.code === 'NOT_VCD' && error.message === 'Only .vcd files can be opened in Surfer.',
  );
});
