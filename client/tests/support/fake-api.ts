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

const COLOR_FIELDS = ['hue', 'saturation', 'brightness'];
const STRIP_FIELDS = [...COLOR_FIELDS, 'effect', 'velocity'];
type Parts = Record<string, unknown>[];
type Values = Record<string, unknown>;
type Lamps = Record<string, Values>;

// The part of each device, from the setup's subscenes (the first when none lists it).
function partOf(config: SetupConfig, zone: string, device: string): number {
  const parts = config.scenes.find((scene) => scene.id === zone)?.subscenes ?? [];
  return Math.max(
    0,
    parts.findIndex((part) => part.includes(device)),
  );
}

// SAVE like the server: each device's effective values (its part, then its own lamp values).
function savePreset(config: SetupConfig, scene: Scene, zone: string): Record<string, Values> {
  const fields = scene.kind === 'strip' ? STRIP_FIELDS : COLOR_FIELDS;
  const parts = scene.parts as Parts;
  const lamps = (scene.lamps ?? {}) as Lamps;
  return Object.fromEntries(
    (scene.devices as string[]).map((device) => {
      const part = parts[partOf(config, zone, device)] ?? {};
      const values = Object.fromEntries(fields.map((key) => [key, part[key]]));
      return [device, { ...values, ...lamps[device] }];
    }),
  );
}

// LOAD like the server: a part takes its first saved device's values (else the first saved device
// of the scene); lamps that differ get their own values; MASK follows `active`.
function loadPreset(
  config: SetupConfig,
  scene: Scene,
  zone: string,
  saved: { power: boolean; devices: Record<string, Values>; active?: string[] },
): void {
  const devices = scene.devices as string[];
  const present = devices.filter((device) => device in saved.devices);
  const parts = scene.parts as Parts;
  const lamps: Lamps = {};
  const fields = scene.kind === 'strip' ? STRIP_FIELDS : COLOR_FIELDS;
  scene.parts = parts.map((part, index) => {
    const members = present.filter((device) => partOf(config, zone, device) === index);
    const first = members[0] ?? present[0];
    if (first === undefined) return part;
    const values = Object.fromEntries(fields.map((key) => [key, saved.devices[first]?.[key]]));
    if (scene.kind === 'zigbee' && members[0] !== undefined) {
      for (const device of members) {
        const own = COLOR_FIELDS.filter((key) => saved.devices[device]?.[key] !== values[key]);
        if (own.length > 0)
          lamps[device] = Object.fromEntries(own.map((key) => [key, saved.devices[device]?.[key]]));
      }
    }
    return { ...part, ...values };
  });
  scene.power = saved.power;
  if (scene.kind === 'zigbee' && saved.active) {
    const disabled = (scene.disabled ?? []) as string[];
    scene.active = devices.filter(
      (device) => saved.active?.includes(device) && !disabled.includes(device),
    );
  }
  if (scene.kind === 'zigbee') scene.lamps = lamps;
}

// Applies a PATCH like the server: `parts` ({"<n>": fields}) merge field by field.
function applyPatch(scene: Scene, patch: Record<string, unknown>): void {
  const { parts, ...rest } = patch;
  Object.assign(scene, rest);
  const current = scene.parts as Parts;
  for (const [number, values] of Object.entries((parts ?? {}) as Record<string, object>)) {
    const index = Number(number) - 1;
    current[index] = { ...current[index], ...values };
  }
}

// The library endpoints, simplified: presets and schedule entries.
function library(
  config: SetupConfig,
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
      state: {
        power: scene.power,
        devices: savePreset(config, scene, zone),
        ...(scene.kind === 'zigbee' && { active: scene.active }),
      },
    };
    (presets[zone] ??= {})[slot[1]] = preset;
    return preset;
  }
  if (slot?.[1] && method === 'DELETE') {
    delete presets[zone]?.[slot[1]];
    return {};
  }
  if (slot?.[1] && slot[2] && method === 'POST') {
    const saved = presets[zone]?.[slot[1]]?.state as
      { power: boolean; devices: Record<string, Values>; active?: string[] } | undefined;
    if (saved) loadPreset(config, scene, zone, saved);
    scene.preset = Number(slot[1]);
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

// The partition after an edit like the server: a given one is taken; otherwise removed devices leave
// their part, empty parts vanish and new devices join part 1. The scene's part states follow the parts
// (a new part copies part 1, dropped parts are cut).
function syncSubscenes(
  scene: SetupConfig['scenes'][number],
  zone: Record<string, unknown>,
  before: string[],
  given: unknown,
): void {
  let parts: string[][];
  if (Array.isArray(given)) parts = (given as string[][]).map((part) => [...part]);
  else {
    parts = scene.subscenes
      .map((part) => part.filter((device) => scene.devices.includes(device)))
      .filter((part) => part.length);
    const added = scene.devices.filter((device) => !before.includes(device));
    if (parts.length) parts[0].push(...added);
    else parts = [scene.devices.slice()];
  }
  if (!parts.length) parts = [[]];
  scene.subscenes = parts;
  const values = zone.parts as Record<string, unknown>[];
  while (values.length < parts.length) values.push(structuredClone(values[0]));
  values.length = parts.length;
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
  const devicesBefore = [...scene.devices];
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
  syncSubscenes(scene, state.zones[id], devicesBefore, body.subscenes);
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

const MAX_SCENES = 9;

// POST /api/setup/scenes: an empty scene at the end, its state cloned from a scene of the same kind.
function addScene(
  config: SetupConfig,
  state: State,
  body: Record<string, unknown>,
): string | SetupConfig {
  const name = typeof body.name === 'string' ? body.name.trim() : '';
  const { kind } = body;
  if (!name || (kind !== 'zigbee' && kind !== 'strip')) return 'Invalid scene';
  if (config.scenes.length >= MAX_SCENES) return 'At most 9 scenes';
  const base =
    name
      .toLowerCase()
      .replace(/[^a-z0-9_]+/g, '_')
      .replace(/^_+|_+$/g, '') || 'scene';
  const taken = new Set(config.scenes.map((scene) => scene.id));
  let id = base;
  for (let n = 2; taken.has(id); n++) id = `${base}_${String(n)}`;
  const template = Object.values(state.zones).find((zone) => zone.kind === kind)!;
  const empty = { devices: [], active: [], disabled: [], lamps: {}, revision: 0, preset: null };
  state.zones[id] = { ...structuredClone(template), id, name, ...empty };
  if (kind === 'zigbee') config.scenes.push({ id, name, kind, devices: [], subscenes: [[]] });
  else
    config.scenes.push({
      id,
      name,
      kind,
      devices: [],
      subscenes: [[]],
      leds: 0,
      strips: [],
      current_limit_ma: null,
    });
  return config;
}

// DELETE /api/setup/scenes/{id}: the scene leaves the config, the state, the PSU and its lamps' claims.
function removeScene(
  config: SetupConfig,
  state: State,
  devices: FakeDevice[],
  id: string,
): string | null {
  if (!config.scenes.some((scene) => scene.id === id)) return 'Unknown scene';
  if (config.scenes.length === 1) return 'The setup needs at least one scene';
  config.scenes = config.scenes.filter((scene) => scene.id !== id);
  // Like the server, the PSU stays even when it feeds no scene.
  if (config.psu) config.psu.scenes = config.psu.scenes.filter((item) => item !== id);
  delete state.zones[id];
  for (const device of devices) if (device.scene === id) device.scene = null;
  return null;
}

// PUT /api/setup/order: every scene once.
function orderScenes(config: SetupConfig, ids: unknown): string | null {
  const current = config.scenes.map((scene) => scene.id);
  if (
    !Array.isArray(ids) ||
    ids.length !== current.length ||
    !current.every((id) => ids.includes(id))
  )
    return 'ids must list every scene once';
  config.scenes = (ids as string[]).map((id) => config.scenes.find((scene) => scene.id === id)!);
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
  /** Setup requests (PATCH and DELETE /api/setup/scenes/{id}, POST /api/setup/scenes, PUT /api/setup/order) in order. */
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
    const setupRoute =
      (edited !== undefined && (method === 'PATCH' || method === 'DELETE')) ||
      (path === '/api/setup/scenes' && method === 'POST') ||
      (path === '/api/setup/order' && method === 'PUT');
    if (setupRoute) {
      if (request.headers['x-shm-instance-id'] !== instance) {
        return void response
          .writeHead(409, { 'content-type': 'application/json', 'x-shm-instance-id': instance })
          .end('{"detail":"The server restarted"}');
      }
      const body = method === 'DELETE' ? {} : (parse(await readBody(request)) ?? {});
      setupRequests.push({ method, path, body });
      let refusal: string | null;
      if (method === 'POST') {
        const added = addScene(config, state, body);
        refusal = typeof added === 'string' ? added : null;
      } else if (method === 'DELETE') refusal = removeScene(config, state, devices, edited!);
      else if (method === 'PUT') refusal = orderScenes(config, body.ids);
      else refusal = editSetup(config, state, devices, edited!, body);
      if (refusal) {
        return void response
          .writeHead(422, { 'content-type': 'application/json' })
          .end(JSON.stringify({ detail: refusal }));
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
      applyPatch(scene, patch);
      scene.preset = null;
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
      const result = library(config, state, libraryPath[1], method, libraryPath[2], body);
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
