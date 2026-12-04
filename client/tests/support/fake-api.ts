// Serves the built panel (client/dist) and a minimal API like server/src/shm/api/: GET /api/config,
// GET /api/state, PATCH /api/zones/{id} (merged and echoed) and the library endpoints, all recorded.
import { readFile } from 'node:fs/promises';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { fileURLToPath } from 'node:url';

import type { SetupConfig } from '../../src/core/types.ts';
import { FIXTURE, runPython } from './python.ts';

export const DIST = fileURLToPath(new URL('../../dist/', import.meta.url));

type Scene = Record<string, unknown> & { kind: 'strip' | 'zigbee'; revision: number };
type Entry = Record<string, unknown> & { id: string };
type State = {
  zones: Record<string, Scene>;
  library: {
    presets: Record<string, Record<string, { name: string | null; state: unknown }>>;
    schedule: Record<string, Entry[]>;
  };
};
export type Initial = { config: SetupConfig; state: State };
type Patch = { zone: string; patch: Record<string, unknown> };
type LibraryRequest = { method: string; path: string; body: unknown };

/** The panel's first state, exported by the server code for the test setup. */
export function panelState(): Initial {
  // The first Zigbee scene starts with lamps 2 and 5 masked off, so MASK shows both lit and dark zones.
  const script =
    'import json; from shm.core.config import load_setup; from shm.devices.zones import initial_zones; ' +
    `setup = load_setup('${FIXTURE}'); ` +
    "zones = {k: {**v.json(), 'online': True} for k, v in initial_zones(setup).items()}; " +
    "first = next(z for z in zones.values() if z['kind'] == 'zigbee'); " +
    "first['active'] = [first['devices'][i] for i in (0, 2, 3)]; " +
    "library = {'slots': 8, 'max_schedule': 6, 'name_length': 12, 'presets': {}, 'schedule': {}}; " +
    "print(json.dumps({'config': setup.public(), 'state': {'zones': zones, 'library': library, 'mqtt_connected': True}}))";
  return JSON.parse(runPython(script)) as Initial;
}

const contentTypes: Record<string, string> = {
  html: 'text/html',
  css: 'text/css',
  js: 'text/javascript',
  svg: 'image/svg+xml',
  woff2: 'font/woff2',
};

const PRESET_FIELDS: Record<Scene['kind'], string[]> = {
  strip: ['power', 'hue', 'saturation', 'brightness', 'effect', 'velocity'],
  zigbee: ['power', 'hue', 'saturation', 'brightness', 'active'],
};

// The library endpoints, simplified: presets and schedule entries.
function library(
  state: State,
  zone: string,
  method: string,
  rest: string,
  body: Record<string, unknown> | undefined,
): unknown {
  const { presets, schedule } = state.library;
  const scene = state.zones[zone];
  if (!scene) return undefined;
  const slot = /^\/presets\/(\d+)(\/load)?$/.exec(rest);
  if (slot?.[1] && method === 'PUT') {
    const preset = {
      name: typeof body?.name === 'string' && body.name ? body.name.toUpperCase() : null,
      state: Object.fromEntries(PRESET_FIELDS[scene.kind].map((key) => [key, scene[key]])),
    };
    (presets[zone] ??= {})[slot[1]] = preset;
    return preset;
  }
  if (slot?.[1] && method === 'DELETE') {
    delete presets[zone]?.[slot[1]];
    return {};
  }
  if (slot?.[1] && slot[2] && method === 'POST') {
    Object.assign(scene, presets[zone]?.[slot[1]]?.state, { preset: Number(slot[1]) });
    scene.revision += 1;
    return scene;
  }
  const entries = (schedule[zone] ??= []);
  if (rest === '/schedule' && method === 'POST') {
    const entry = { id: `e${String(entries.length + 1)}`, enabled: true, ...body };
    entries.push(entry);
    return entry;
  }
  const entry = /^\/schedule\/(\w+)$/.exec(rest);
  if (entry && method === 'PUT')
    return Object.assign(entries.find((item) => item.id === entry[1]) ?? {}, body);
  if (entry && method === 'DELETE') {
    schedule[zone] = entries.filter((item) => item.id !== entry[1]);
    return {};
  }
  return undefined;
}

// Applies a setup edit like the server: the config and the scene's state follow. Returns an error text for a refusal.
function editSetup(
  config: SetupConfig,
  state: State,
  devices: FakeDevice[],
  id: string,
  body: Record<string, unknown>,
): string | null {
  const scene = config.scenes.find((item) => item.id === id);
  const zone = state.zones[id];
  if (!scene || !zone) return 'Unknown scene';
  if (typeof body.name === 'string') {
    scene.name = body.name;
    zone.name = body.name;
  }
  if (Array.isArray(body.lamps) && scene.kind === 'zigbee') {
    const lamps = body.lamps as string[];
    const added = lamps.filter((lamp) => !scene.devices.includes(lamp));
    if (added.some((lamp) => devices.find((device) => device.name === lamp)?.scene)) {
      return 'A lamp belongs to another scene';
    }
    for (const device of devices) {
      if (lamps.includes(device.name)) device.scene = id;
      else if (device.scene === id) device.scene = null;
    }
    scene.devices = lamps;
    zone.devices = lamps;
    const active = new Set([...(zone.active as string[]), ...added]);
    zone.active = lamps.filter((lamp) => active.has(lamp));
    zone.disabled =
      (zone.disabled as string[] | undefined)?.filter((lamp) => lamps.includes(lamp)) ?? [];
  }
  if (Array.isArray(body.strips) && scene.kind === 'strip') {
    scene.strips = body.strips as typeof scene.strips;
    scene.devices = scene.strips.map((strip) => strip.id);
    zone.devices = scene.devices;
    scene.leds = scene.strips.reduce((total, strip) => total + strip.leds, 0);
  }
  if ('current_limit_ma' in body && scene.kind === 'strip') {
    scene.current_limit_ma = body.current_limit_ma as number | null;
  }
  if (typeof body.psu === 'boolean' && config.psu) {
    const others = config.psu.scenes.filter((item) => item !== id);
    config.psu.scenes = body.psu ? [...others, id] : others;
  }
  zone.revision += 1;
  return null;
}

async function readBody(request: IncomingMessage): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  return Buffer.concat(chunks).toString('utf8');
}

const parse = (text: string): Record<string, unknown> | undefined => {
  try {
    return JSON.parse(text) as Record<string, unknown>;
  } catch {
    return undefined;
  }
};

type FakeDevice = {
  name: string;
  ieee: string | null;
  model: string | null;
  scene: string | null;
};
type SetupRequest = { method: string; path: string; body: Record<string, unknown> };

export type FakeApi = {
  url: string;
  patches: Patch[];
  requests: LibraryRequest[];
  /** Setup edits (PATCH /api/setup/scenes/{id}) in order. */
  setupRequests: SetupRequest[];
  /** The bridge's lights served by GET /api/devices. */
  devices: FakeDevice[];
  /** How many GET /api/devices requests still answer 503. */
  unavailable: { count: number };
  /** The fake server's current instance (a setup edit starts a new one). */
  readonly instance: string;
  close(): Promise<void>;
};

/** Starts the panel server on a free port with its own copy of `initial`. */
export async function startFakeApi(initial: Initial): Promise<FakeApi> {
  const { config, state } = structuredClone(initial);
  const patches: Patch[] = [];
  const requests: LibraryRequest[] = [];
  const setupRequests: SetupRequest[] = [];
  const unavailable = { count: 0 };
  // The lights of the bridge: the setup's lamps (held by their scenes) and two free ones.
  const devices: FakeDevice[] = [
    ...config.scenes.flatMap((scene) =>
      scene.kind === 'zigbee'
        ? scene.devices.map((name) => ({ name, ieee: null, model: 'TEST BULB', scene: scene.id }))
        : [],
    ),
    { name: 'free_1', ieee: '0x1', model: 'TEST BULB', scene: null },
    { name: 'free_2', ieee: '0x2', model: 'TEST LAMP', scene: null },
  ];
  // One server instance until a setup edit; every write publishes a new snapshot sequence.
  let instance = 'fake-api';
  let instances = 0;
  let sequence = 0;
  const json = (response: ServerResponse, body: unknown) => {
    response
      .writeHead(200, { 'content-type': 'application/json', 'x-shm-instance-id': instance })
      .end(JSON.stringify(body));
  };
  const notFound = (response: ServerResponse) => {
    response.writeHead(404).end('not found');
  };

  const handle = async (request: IncomingMessage, response: ServerResponse) => {
    const method = request.method ?? 'GET';
    const path = new URL(request.url ?? '/', 'http://127.0.0.1').pathname;
    if (path === '/api/config') return json(response, config);
    if (path === '/api/state')
      return json(response, { ...state, sync: { instance_id: instance, sequence } });
    if (path === '/api/devices') {
      if (unavailable.count > 0) {
        unavailable.count -= 1;
        return void response
          .writeHead(503, { 'content-type': 'application/json' })
          .end('{"detail":"Zigbee bridge is unavailable"}');
      }
      return json(response, devices);
    }
    const edited = /^\/api\/setup\/scenes\/(\w+)$/.exec(path)?.[1];
    if (edited && method === 'PATCH') {
      if (request.headers['x-shm-instance-id'] !== instance) {
        return void response
          .writeHead(409, { 'content-type': 'application/json', 'x-shm-instance-id': instance })
          .end('{"detail":"The server restarted"}');
      }
      const body = parse(await readBody(request)) ?? {};
      setupRequests.push({ method, path, body });
      const conflict = editSetup(config, state, devices, edited, body);
      if (conflict) {
        return void response
          .writeHead(422, { 'content-type': 'application/json' })
          .end(JSON.stringify({ detail: conflict }));
      }
      instances += 1;
      instance = `fake-api-${String(instances)}`;
      sequence = 0;
      return json(response, config);
    }
    const zone = /^\/api\/zones\/(\w+)$/.exec(path)?.[1];
    const scene = zone ? state.zones[zone] : undefined;
    if (zone && scene && method === 'PATCH') {
      const patch = parse(await readBody(request)) ?? {};
      patches.push({ zone, patch });
      Object.assign(scene, patch, { preset: null });
      scene.revision += 1;
      sequence += 1;
      return json(response, scene);
    }
    const libraryPath = /^\/api\/zones\/(\w+)(\/.+)$/.exec(path);
    if (libraryPath?.[1] && libraryPath[2] && state.zones[libraryPath[1]]) {
      const body =
        method === 'PUT' || method === 'POST' ? parse(await readBody(request)) : undefined;
      requests.push({ method, path: path.slice('/api/zones'.length), body });
      sequence += 1;
      const result = library(state, libraryPath[1], method, libraryPath[2], body);
      return result === undefined ? notFound(response) : json(response, result);
    }
    const file = path === '/' ? 'index.html' : path.slice(1);
    try {
      const body = await readFile(new URL(file, `file://${DIST}`));
      const type = contentTypes[file.split('.').pop() ?? ''] ?? 'application/octet-stream';
      response.writeHead(200, { 'content-type': type }).end(body);
    } catch {
      notFound(response);
    }
  };

  const server = createServer((request, response) => {
    handle(request, response).catch((error: unknown) => {
      response.writeHead(500).end(String(error));
    });
  });
  // No WebSocket (/api/ws): answer the upgrade with 404 like any unknown path.
  server.on('upgrade', (_request, socket) => {
    socket.end('HTTP/1.1 404 Not Found\r\ncontent-length: 0\r\n\r\n');
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${String(port)}/`,
    patches,
    requests,
    setupRequests,
    devices,
    unavailable,
    get instance() {
      return instance;
    },
    close: () =>
      new Promise((resolve) => {
        server.closeAllConnections();
        server.close(() => {
          resolve();
        });
      }),
  };
}
