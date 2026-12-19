import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';

import {
  launchSurfer,
  resolveSurferExecutable,
  resolveVcdPath,
  SurferOpenError,
} from '../lib/surfer.js';

async function makeFixture(t) {
  const directory = await mkdtemp(path.join(tmpdir(), 'dsh-surfer-vcd-test-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  return directory;
}

async function expectOpenError(promise, code) {
  await assert.rejects(promise, (error) => {
    assert.ok(error instanceof SurferOpenError);
    assert.equal(error.code, code);
    return true;
  });
}

test('resolveVcdPath resolves relative and uppercase .VCD files', async (t) => {
  const directory = await makeFixture(t);
  const filename = path.join(directory, 'wave.VCD');
  await writeFile(filename, '$dumpvars\n$end\n');

  assert.equal(await resolveVcdPath('wave.VCD', directory), filename);
  assert.equal(await resolveVcdPath(filename, path.dirname(directory)), filename);
});

test('resolveVcdPath rejects empty, unsafe, and unsupported paths', async (t) => {
  const directory = await makeFixture(t);
  await writeFile(path.join(directory, 'notes.txt'), 'text');
  await mkdir(path.join(directory, 'folder.vcd'));

  await expectOpenError(resolveVcdPath('', directory), 'EMPTY_PATH');
  await expectOpenError(resolveVcdPath('   ', directory), 'EMPTY_PATH');
  await expectOpenError(resolveVcdPath('wave\0.vcd', directory), 'INVALID_PATH');
  await expectOpenError(resolveVcdPath('notes.txt', directory), 'NOT_VCD');
  await expectOpenError(resolveVcdPath('missing.vcd', directory), 'NOT_FOUND');
  await expectOpenError(resolveVcdPath('folder.vcd', directory), 'NOT_FILE');
});

test('resolveSurferExecutable honors an explicit path and reports a bad one', async (t) => {
  const directory = await makeFixture(t);
  const executable = path.join(directory, process.platform === 'win32' ? 'Custom Surfer.exe' : 'custom-surfer');
  await writeFile(executable, 'placeholder');

  assert.equal(
    await resolveSurferExecutable({ configured: executable, env: {}, platform: process.platform, cwd: directory }),
    executable,
  );
  await expectOpenError(
    resolveSurferExecutable({ configured: path.join(directory, 'missing-surfer.exe'), env: {}, platform: process.platform }),
    'SURFER_NOT_FOUND',
  );
});

test('Windows discovery finds a per-user Surfer installation', { skip: process.platform !== 'win32' }, async (t) => {
  const directory = await makeFixture(t);
  const executable = path.join(directory, 'Programs', 'Surfer', 'surfer.exe');
  await mkdir(path.dirname(executable), { recursive: true });
  await writeFile(executable, 'placeholder');

  assert.equal(
    await resolveSurferExecutable({ env: { LOCALAPPDATA: directory, PATH: '' }, platform: 'win32', cwd: directory }),
    executable,
  );
});

test('discovery falls back to PATH', async (t) => {
  const directory = await makeFixture(t);
  const bin = path.join(directory, 'bin');
  await mkdir(bin);
  const executable = path.join(bin, process.platform === 'win32' ? 'surfer.exe' : 'surfer');
  await writeFile(executable, 'placeholder');

  assert.equal(
    await resolveSurferExecutable({ env: { PATH: bin }, platform: process.platform, cwd: directory }),
    executable,
  );
});

test('discovery reports a helpful failure when Surfer is absent', async (t) => {
  const directory = await makeFixture(t);
  await expectOpenError(
    resolveSurferExecutable({ env: { LOCALAPPDATA: directory, PATH: '' }, platform: 'win32', cwd: directory }),
    'SURFER_NOT_FOUND',
  );
});

function fakeSpawn({ error } = {}) {
  const calls = [];
  const spawn = (executable, args, options) => {
    const child = new EventEmitter();
    child.unrefCalls = 0;
    child.unref = () => { child.unrefCalls += 1; };
    calls.push({ executable, args, options, child });
    setImmediate(() => {
      if (error) child.emit('error', error);
      else child.emit('spawn');
    });
    return child;
  };
  return { spawn, calls };
}

test('launchSurfer starts the viewer detached with the validated absolute path', async (t) => {
  const directory = await makeFixture(t);
  const executable = path.join(directory, 'surfer.exe');
  const filename = path.join(directory, 'wave.vcd');
  await writeFile(executable, 'placeholder');
  await writeFile(filename, '$dumpvars\n$end\n');
  const fake = fakeSpawn();

  const result = await launchSurfer('wave.vcd', {
    cwd: directory,
    configured: executable,
    env: {},
    platform: process.platform,
    spawn: fake.spawn,
  });

  assert.deepEqual(result, { absolutePath: filename, executable });
  assert.equal(fake.calls.length, 1);
  const call = fake.calls[0];
  assert.equal(call.executable, executable);
  assert.deepEqual(call.args, [filename]);
  assert.equal(call.options.detached, true);
  assert.equal(call.options.stdio, 'ignore');
  assert.equal(call.options.shell, false);
  assert.equal(call.options.cwd, directory);
  assert.equal(call.child.unrefCalls, 1);

  assert.doesNotThrow(() => call.child.emit('error', new Error('late viewer error')));
});

test('launchSurfer reports spawn errors without pretending the viewer started', async (t) => {
  const directory = await makeFixture(t);
  const executable = path.join(directory, 'surfer.exe');
  await writeFile(executable, 'placeholder');
  await writeFile(path.join(directory, 'wave.vcd'), '');
  const failure = Object.assign(new Error('spawn EACCES'), { code: 'EACCES' });
  const fake = fakeSpawn({ error: failure });

  const launch = launchSurfer('wave.vcd', {
    cwd: directory,
    configured: executable,
    env: {},
    platform: process.platform,
    spawn: fake.spawn,
  });
  await assert.rejects(launch, (error) => {
    assert.ok(error instanceof SurferOpenError);
    assert.equal(error.code, 'LAUNCH_FAILED');
    assert.match(error.message, /Could not start Surfer: spawn EACCES/);
    return true;
  });
  assert.equal(fake.calls[0].child.unrefCalls, 0);
});

test('launchSurfer rejects a non-VCD path before spawning anything', async (t) => {
  const directory = await makeFixture(t);
  await writeFile(path.join(directory, 'notes.txt'), 'text');
  let spawnCalls = 0;

  await expectOpenError(launchSurfer('notes.txt', {
    cwd: directory,
    spawn: () => {
      spawnCalls += 1;
      throw new Error('must not spawn');
    },
  }), 'NOT_VCD');
  assert.equal(spawnCalls, 0);
});

test('launchSurfer wraps a synchronous spawn failure', async (t) => {
  const directory = await makeFixture(t);
  const executable = path.join(directory, 'surfer.exe');
  await writeFile(executable, 'placeholder');
  await writeFile(path.join(directory, 'wave.vcd'), '');

  await assert.rejects(launchSurfer('wave.vcd', {
    cwd: directory,
    configured: executable,
    env: {},
    platform: process.platform,
    spawn: () => { throw new Error('spawn refused'); },
  }), (error) => {
    assert.ok(error instanceof SurferOpenError);
    assert.equal(error.code, 'LAUNCH_FAILED');
    assert.match(error.message, /spawn refused/);
    return true;
  });
});
