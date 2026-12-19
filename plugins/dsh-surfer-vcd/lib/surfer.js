import { spawn as spawnProcess } from 'node:child_process';
import { constants as fsConstants } from 'node:fs';
import { access, stat } from 'node:fs/promises';
import path from 'node:path';

const ERROR_STATUS = {
  EMPTY_PATH: 400,
  INVALID_PATH: 400,
  NOT_VCD: 400,
  BAD_REQUEST: 400,
  NOT_FOUND: 404,
  PAYLOAD_TOO_LARGE: 413,
  NOT_FILE: 422,
  SURFER_NOT_FOUND: 503,
  LAUNCH_FAILED: 502,
};

/**
 * A failure that can be shown to the user without exposing an internal stack.
 */
export class SurferOpenError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'SurferOpenError';
    this.code = code;
    this.status = ERROR_STATUS[code] ?? 500;
  }
}

async function isExecutableFile(candidate, platform) {
  try {
    const info = await stat(candidate);
    if (!info.isFile()) return false;
    await access(candidate, platform === 'win32' ? fsConstants.F_OK : fsConstants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/**
 * Validate the requested waveform and return its absolute local path.
 */
export async function resolveVcdPath(inputPath, cwd = process.cwd()) {
  if (typeof inputPath !== 'string' || inputPath.trim() === '') {
    throw new SurferOpenError('EMPTY_PATH', 'A .vcd file path is required.');
  }
  if (inputPath.includes('\0')) {
    throw new SurferOpenError('INVALID_PATH', 'The file path is invalid.');
  }

  const requested = inputPath.trim();
  if (path.extname(requested).toLowerCase() !== '.vcd') {
    throw new SurferOpenError('NOT_VCD', 'Only .vcd files can be opened in Surfer.');
  }

  const absolutePath = path.resolve(cwd, requested);
  let info;
  try {
    info = await stat(absolutePath);
  } catch (error) {
    if (error?.code === 'ENOENT' || error?.code === 'ENOTDIR') {
      throw new SurferOpenError('NOT_FOUND', `VCD file not found: ${absolutePath}`);
    }
    throw new SurferOpenError('INVALID_PATH', `Cannot access the VCD file: ${error?.message ?? absolutePath}`);
  }
  if (!info.isFile()) {
    throw new SurferOpenError('NOT_FILE', `The path is not a regular file: ${absolutePath}`);
  }
  return absolutePath;
}

function executableCandidates(env, platform) {
  const executableName = platform === 'win32' ? 'surfer.exe' : 'surfer';
  const candidates = [];

  if (platform === 'win32') {
    if (env.LOCALAPPDATA) {
      candidates.push(path.join(env.LOCALAPPDATA, 'Programs', 'Surfer', executableName));
    }
    for (const key of ['ProgramFiles', 'ProgramW6432', 'ProgramFiles(x86)']) {
      if (env[key]) candidates.push(path.join(env[key], 'Surfer', executableName));
    }
  } else if (platform === 'darwin') {
    candidates.push('/Applications/Surfer.app/Contents/MacOS/surfer');
    if (env.HOME) {
      candidates.push(path.join(env.HOME, 'Applications', 'Surfer.app', 'Contents', 'MacOS', 'surfer'));
    }
  } else {
    candidates.push('/usr/local/bin/surfer', '/usr/bin/surfer', '/snap/bin/surfer');
    if (env.HOME) candidates.push(path.join(env.HOME, '.local', 'bin', 'surfer'));
  }

  const pathValue = env.PATH ?? env.Path ?? '';
  for (const rawDirectory of pathValue.split(path.delimiter)) {
    const directory = rawDirectory.trim().replace(/^"(.*)"$/, '$1');
    if (directory) candidates.push(path.join(directory, executableName));
  }
  return candidates;
}

/**
 * Resolve an explicitly configured Surfer executable, or find an installed one.
 */
export async function resolveSurferExecutable({
  configured,
  env = process.env,
  platform = process.platform,
  cwd = process.cwd(),
} = {}) {
  const explicit = typeof configured === 'string' && configured.trim() !== ''
    ? configured.trim()
    : (typeof env.SURFER_PATH === 'string' ? env.SURFER_PATH.trim() : '');

  if (explicit) {
    const candidate = path.resolve(cwd, explicit);
    if (await isExecutableFile(candidate, platform)) return candidate;
    throw new SurferOpenError(
      'SURFER_NOT_FOUND',
      `Configured Surfer executable was not found or is not executable: ${candidate}`,
    );
  }

  const seen = new Set();
  for (const candidate of executableCandidates(env, platform)) {
    const key = platform === 'win32' ? candidate.toLowerCase() : candidate;
    if (seen.has(key)) continue;
    seen.add(key);
    if (await isExecutableFile(candidate, platform)) return candidate;
  }

  throw new SurferOpenError(
    'SURFER_NOT_FOUND',
    'Surfer was not found. Install Surfer or set SURFER_PATH to its executable.',
  );
}

/**
 * Start Surfer for one VCD file. The viewer is detached from the DSH process.
 */
export async function launchSurfer(inputPath, {
  cwd = process.cwd(),
  configured,
  env = process.env,
  platform = process.platform,
  spawn = spawnProcess,
} = {}) {
  const absolutePath = await resolveVcdPath(inputPath, cwd);
  const executable = await resolveSurferExecutable({
    configured,
    env,
    platform,
    cwd,
  });

  let child;
  try {
    child = spawn(executable, [absolutePath], {
      detached: true,
      stdio: 'ignore',
      shell: false,
      cwd: path.dirname(absolutePath),
    });
  } catch (error) {
    throw new SurferOpenError('LAUNCH_FAILED', `Could not start Surfer: ${error?.message ?? String(error)}`);
  }

  await new Promise((resolve, reject) => {
    const onSpawn = () => {
      child.removeListener('error', onError);
      // A detached viewer can still report an error after its spawn event.
      // Keep that late event from becoming an uncaught exception in DSH.
      child.on('error', () => {});
      resolve();
    };
    const onError = (error) => {
      child.removeListener('spawn', onSpawn);
      reject(new SurferOpenError('LAUNCH_FAILED', `Could not start Surfer: ${error?.message ?? String(error)}`));
    };
    child.once('spawn', onSpawn);
    child.once('error', onError);
  });

  try {
    child.unref();
  } catch {
    // Spawn already succeeded; unref availability does not affect the launch.
  }
  return { absolutePath, executable };
}
