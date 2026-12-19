import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('../client.js', import.meta.url), 'utf8');

function loadClient(fetchImpl) {
  let definition;
  const React = {
    Fragment: 'Fragment',
    createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }),
    useState: value => [value, () => {}],
    useEffect: () => {},
    useRef: value => ({ current: value }),
  };
  const context = {
    window: { __ModuleLoader__: { load: value => { definition = value; } } },
    fetch: fetchImpl,
    AbortController,
    setTimeout,
    clearTimeout,
  };
  vm.runInNewContext(source, context, { filename: 'client.js' });
  assert.ok(definition);
  return definition.factory(name => {
    assert.equal(name, 'react');
    return React;
  });
}

function makeContext({ hasSidebar = true } = {}) {
  const tabs = [];
  const files = [];
  const slots = [];
  const cleanups = [];
  const state = { seatDisposed: false, sidebarDisposed: [] };
  const sidebar = {
    registerTabAction(action) {
      tabs.push(action);
      return () => { state.sidebarDisposed.push(action.id); };
    },
    registerFileAction(action) {
      files.push(action);
      return () => { state.sidebarDisposed.push(action.id); };
    },
  };
  const ctx = {
    effect(fn) {
      const cleanup = fn();
      if (typeof cleanup === 'function') cleanups.push(cleanup);
    },
    locale: {
      register() {
        return () => {};
      },
    },
    slots: {
      inject(_name, fn) {
        return fn();
      },
      register(config, component) {
        slots.push({ config, component });
        return () => {};
      },
    },
    inject(dependencies, callback) {
      assert.deepEqual(Array.from(dependencies), ['betterSidebar']);
      const injected = {
        get(name) {
          assert.equal(name, 'betterSidebar');
          return hasSidebar ? sidebar : undefined;
        },
        locale: {
          bind(namespace) {
            assert.equal(namespace, 'surfer-vcd');
            return key => `t:${key}`;
          },
        },
      };
      const cleanup = callback(injected);
      return {
        dispose() {
          state.seatDisposed = true;
          if (typeof cleanup === 'function') cleanup();
        },
      };
    },
  };
  return {
    ctx,
    tabs,
    files,
    slots,
    state,
    cleanup() {
      for (const fn of cleanups) fn();
    },
  };
}

function response({ ok, status, body }) {
  return {
    ok,
    status,
    async json() {
      return body;
    },
  };
}

test('client keeps the stock slot and registers optional better-sidebar actions', () => {
  const calls = [];
  const plugin = loadClient(async (...args) => {
    calls.push(args);
    return response({ ok: true, status: 200, body: { ok: true } });
  });
  const harness = makeContext();
  plugin.apply(harness.ctx);

  assert.deepEqual(Array.from(plugin.inject), ['slots', 'locale']);
  assert.deepEqual(harness.slots.map(entry => entry.config.name), ['sidebar.right.tab.document.actions']);
  assert.equal(harness.tabs.length, 1);
  assert.equal(harness.files.length, 1);
  const tab = harness.tabs[0];
  const file = harness.files[0];
  for (const action of [tab, file]) {
    assert.equal(typeof action.run, 'function');
    assert.equal(action.when({ path: 'C:\\waveforms\\sample.VCD', isDir: false }), true);
    assert.equal(action.when({ path: 'C:\\waveforms\\sample.vcd.bak', isDir: false }), false);
    assert.equal(action.when({ path: 'C:\\waveforms', isDir: true }), false);
  }
  assert.equal(tab.label(), 't:action.open');
  assert.equal(tab.title(), 't:tooltip.open');
  assert.equal(tab.icon(18).props.size, 18);
  assert.equal(calls.length, 0);
});

test('better-sidebar actions open the selected VCD through the authenticated route', async () => {
  const calls = [];
  const plugin = loadClient(async (url, options) => {
    calls.push({ url, options });
    return response({ ok: true, status: 200, body: { ok: true } });
  });
  const harness = makeContext();
  plugin.apply(harness.ctx);
  const filePath = 'E:\\credit_reserach\\result\\wave.VCD';
  const failures = [];

  await harness.files[0].run({ path: filePath, fail: message => failures.push(message) });

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/surfer-vcd/open');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(calls[0].options.body), { path: filePath });
  assert.deepEqual(failures, []);
});

test('better-sidebar actions report localized Host errors', async () => {
  const plugin = loadClient(async () => response({
    ok: false,
    status: 404,
    body: { ok: false, code: 'SURFER_NOT_FOUND', error: 'Surfer was not found' },
  }));
  const harness = makeContext();
  plugin.apply(harness.ctx);

  let failure;
  await harness.tabs[0].run({
    path: 'E:\\missing.wave.vcd',
    fail: message => { failure = message; },
  });
  assert.equal(failure, 't:error.missing');
});

test('client can unload its better-sidebar actions and tolerate an absent service', () => {
  const plugin = loadClient(async () => response({ ok: true, status: 200, body: { ok: true } }));
  const harness = makeContext();
  plugin.apply(harness.ctx);
  harness.cleanup();
  assert.equal(harness.state.seatDisposed, true);
  assert.deepEqual(harness.state.sidebarDisposed, ['surfer-vcd:open-file', 'surfer-vcd:open-tab']);

  const withoutSidebar = makeContext({ hasSidebar: false });
  assert.doesNotThrow(() => plugin.apply(withoutSidebar.ctx));
  assert.equal(withoutSidebar.tabs.length, 0);
  assert.equal(withoutSidebar.files.length, 0);
  assert.doesNotThrow(() => withoutSidebar.cleanup());
});
