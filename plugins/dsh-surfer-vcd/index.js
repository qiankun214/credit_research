import { launchSurfer, SurferOpenError } from './lib/surfer.js';

export const inject = ['tools', 'webServer', 'workingDirectory'];

export const OPEN_ROUTE = '/api/surfer-vcd/open';
const MAX_BODY_BYTES = 64 * 1024;

function writeJson(res, status, payload) {
  if (res.writableEnded) return;
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Cache-Control', 'no-store');
  res.end(JSON.stringify(payload));
}

function errorPayload(error) {
  if (error instanceof SurferOpenError) {
    return {
      status: error.status,
      body: { ok: false, code: error.code, error: error.message },
    };
  }
  return {
    status: 500,
    body: {
      ok: false,
      code: 'OPEN_FAILED',
      error: error instanceof Error ? error.message : String(error),
    },
  };
}

async function readJsonBody(req) {
  const contentType = String(req.headers['content-type'] ?? '').split(';', 1)[0].trim().toLowerCase();
  if (contentType !== 'application/json') {
    req.resume();
    throw new SurferOpenError('BAD_REQUEST', 'Content-Type must be application/json.');
  }

  const declaredLength = Number(req.headers['content-length']);
  if (Number.isFinite(declaredLength) && declaredLength > MAX_BODY_BYTES) {
    req.resume();
    throw new SurferOpenError('PAYLOAD_TOO_LARGE', 'The request body is too large.');
  }

  const chunks = [];
  let size = 0;
  let overflow = false;
  for await (const rawChunk of req) {
    if (overflow) continue;
    const chunk = Buffer.isBuffer(rawChunk) ? rawChunk : Buffer.from(rawChunk);
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      overflow = true;
      chunks.length = 0;
      continue;
    }
    chunks.push(chunk);
  }
  if (overflow) {
    throw new SurferOpenError('PAYLOAD_TOO_LARGE', 'The request body is too large.');
  }

  let payload;
  try {
    payload = JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    throw new SurferOpenError('BAD_REQUEST', 'The request body must be valid JSON.');
  }
  if (payload === null || typeof payload !== 'object' || Array.isArray(payload)) {
    throw new SurferOpenError('BAD_REQUEST', 'The request body must be a JSON object.');
  }
  return payload;
}

function toolWorkspace(ctx, exec) {
  try {
    const session = exec?.agent?.session;
    if (session) return ctx.workingDirectory.get(session);
  } catch {
    // The tool still works with an absolute path when no session cwd is available.
  }
  return process.cwd();
}

export function createOpenHandler(ctx, config = {}, launch = launchSurfer) {
  return async function handleOpen(req, res) {
    if (req.method !== 'POST') {
      res.setHeader('Allow', 'POST');
      writeJson(res, 405, {
        ok: false,
        code: 'METHOD_NOT_ALLOWED',
        error: 'Use POST to open a VCD file.',
      });
      return;
    }

    try {
      const payload = await readJsonBody(req);
      let cwd = process.cwd();
      try {
        cwd = ctx.workingDirectory.get(ctx.session) ?? cwd;
      } catch {
        // The browser passes an absolute path; relative paths use the host cwd as fallback.
      }
      const result = await launch(payload.path, {
        cwd,
        configured: config.surferPath,
        env: process.env,
        platform: process.platform,
      });
      writeJson(res, 200, {
        ok: true,
        path: result.absolutePath,
        message: `Opened ${result.absolutePath} in Surfer.`,
      });
    } catch (error) {
      const failure = errorPayload(error);
      writeJson(res, failure.status, failure.body);
    }
  };
}

export function apply(ctx, config = {}) {
  const handleOpen = createOpenHandler(ctx, config);

  ctx.effect(() => ctx.tools.register({
    name: 'surfer_open_vcd',
    description: 'Open a local VCD waveform file (.vcd) in the Surfer desktop waveform viewer. '
      + 'Pass an absolute path, or a path relative to the current session workspace. '
      + 'Use this when the user wants to inspect a VCD file in Surfer.',
    parameters: {
      path: {
        type: 'string',
        required: true,
        description: 'Path to the local .vcd file to open in Surfer.',
      },
    },
    output: {
      schema: {
        type: 'object',
        required: ['opened', 'path', 'message'],
        properties: {
          opened: { type: 'boolean', description: 'Whether Surfer was launched.' },
          path: { type: 'string', description: 'The absolute path passed to Surfer.' },
          message: { type: 'string', description: 'A short confirmation message.' },
        },
      },
      render(_args, value) {
        return [{ type: 'text', text: value.message }];
      },
    },
    async execute(args, exec) {
      const result = await launchSurfer(args.path, {
        cwd: toolWorkspace(ctx, exec),
        configured: config.surferPath,
        env: process.env,
        platform: process.platform,
      });
      return {
        opened: true,
        path: result.absolutePath,
        message: `Opened ${result.absolutePath} in Surfer.`,
      };
    },
  }), 'surfer-vcd: open tool');

  ctx.effect(() => ctx.webServer.register({
    kind: 'exact',
    path: OPEN_ROUTE,
    auth: 'required',
    handler: handleOpen,
  }), 'surfer-vcd: open route');
}
