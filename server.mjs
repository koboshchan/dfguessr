import { createServer } from 'node:http';
import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(fileURLToPath(import.meta.url));
const names = { dam: 'Zero Dam', spaceport: 'Spaceport' };
const assets = join(root, 'data');
const manifest = JSON.parse(await readFile(join(assets, 'manifest.json'), 'utf8'));
const maps = new Map();
const faceNames = ['east', 'north', 'west', 'south', 'up', 'down'];
const routes = new Map([
  ['/', ['public/index.html', 'text/html']],
  ['/style.css', ['public/style.css', 'text/css']],
  ['/game.js', ['public/game.js', 'text/javascript']],
  ['/panorama.js', ['public/panorama.js', 'text/javascript']],
]);
for (const [id, name] of Object.entries(names)) {
  const map = manifest[id];
  if (!map || !map.spots?.length) throw Error(`No captures for ${name}`);
  if (!(Number.isFinite(map.aspect) && map.aspect > 0)) throw Error(`Invalid overview aspect for ${name}`);
  const { left, right, bottom, top } = map.bounds;
  if (![left, right, bottom, top].every(Number.isFinite) || right <= left || top <= bottom) {
    throw Error(`Invalid overview bounds for ${name}`);
  }
  const overview = `/assets/${id}/overview.webp`;
  routes.set(overview, [`data/${id}/overview.webp`, 'image/webp']);
  routes.set(`/assets/${id}/cover.webp`, [`data/${id}/cover.webp`, 'image/webp']);
  const spots = map.spots.map(({ id: key, xyz, detailSize }) => {
    if (!/^[a-z0-9-]+$/.test(key) || !Array.isArray(xyz) || xyz.length !== 3 || !xyz.every(Number.isFinite)
        || xyz[0] < left || xyz[0] > right || xyz[1] < bottom || xyz[1] > top) {
      throw Error(`Invalid capture location for ${name}`);
    }
    const preview = detailSize === undefined ? `${id}/${key}.jpg` : `${id}/${key}/preview.jpg`;
    const panorama = `/assets/${preview}`;
    if (routes.has(panorama)) throw Error(`Duplicate capture ${key}`);
    routes.set(panorama, [`data/${preview}`, 'image/jpeg']);
    let detail;
    if (detailSize !== undefined) {
      if (!Number.isInteger(detailSize) || detailSize < 512 || detailSize > 4096) {
        throw Error(`Invalid panorama detail size for ${name}/${key}`);
      }
      const faces = faceNames.map(face => {
        const file = `${id}/${key}/${face}.webp`;
        const url = `/assets/${file}`;
        routes.set(url, [`data/${file}`, 'image/webp']);
        return url;
      });
      detail = { size: detailSize, faces };
    }
    return { name, overview, panorama, detail, bounds: map.bounds, aspect: map.aspect, xyz };
  });
  maps.set(id, spots);
}

function shuffle(values) {
  const list = [...values];
  for (let i = list.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [list[i], list[j]] = [list[j], list[i]];
  }
  return list;
}

const catalog = [...maps].map(([id, spots]) => ({ id, name: names[id], locations: spots.length }));

function deck(mode) {
  if (mode !== 'mixed') return shuffle(maps.get(mode)).slice(0, 5);
  const [first, second] = shuffle([...maps.values()].map(shuffle));
  const rounds = [];
  for (let i = 0; i < Math.max(first.length, second.length) && rounds.length < 5; i++) {
    for (const pool of [first, second]) {
      if (pool[i] && rounds.length < 5) rounds.push(pool[i]);
    }
  }
  return rounds;
}

const sessions = new Map();
const ttl = 60 * 60 * 1000;
setInterval(() => {
  for (const [id, game] of sessions) {
    if (Date.now() - game.touched > ttl) sessions.delete(id);
  }
}, 60_000).unref();

function round(game) {
  const { name, overview, panorama, detail, aspect } = game.rounds[game.index];
  return { name, overview, panorama, detail, aspect, index: game.index, count: game.rounds.length, total: game.total };
}

function json(res, status, data) {
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(data));
}

async function readJson(req) {
  let body = '';
  for await (const chunk of req) {
    body += chunk;
    if (body.length > 2048) return null;
  }
  try { return JSON.parse(body); } catch { return null; }
}

async function handle(req, res) {
  const path = req.url.split('?')[0];
  if (req.method === 'GET' && path === '/api/maps') return json(res, 200, catalog);
  if (req.method === 'POST' && path === '/api/start') {
    const mode = (await readJson(req))?.map ?? 'mixed';
    if (mode !== 'mixed' && !maps.has(mode)) return json(res, 400, { error: 'Choose Zero Dam, Spaceport, or both maps.' });
    const id = randomUUID();
    const game = { rounds: deck(mode), index: 0, total: 0, touched: Date.now(), result: null };
    sessions.set(id, game);
    return json(res, 200, { id, round: round(game) });
  }
  if (req.method === 'POST' && ['/api/guess', '/api/next'].includes(path)) {
    const data = await readJson(req);
    if (!data || typeof data.id !== 'string' || !Number.isInteger(data.index)) {
      return json(res, 400, { error: 'Invalid round request.' });
    }
    const game = sessions.get(data.id);
    if (!game || Date.now() - game.touched > ttl) return json(res, 404, { error: 'Session expired. Reload to play again.' });
    game.touched = Date.now();
    if (path === '/api/next' && data.index === game.index - 1) return json(res, 200, round(game));
    if (data.index !== game.index) return json(res, 409, { error: 'This round is no longer active.' });
    if (path === '/api/next') {
      if (!game.result || game.result.done) return json(res, 409, { error: 'There is no next round.' });
      game.index++;
      game.result = null;
      return json(res, 200, round(game));
    }
    if (!game.result) {
      const { x, y } = data;
      if (![x, y].every(value => Number.isFinite(value) && value >= 0 && value <= 1)) {
        return json(res, 400, { error: 'Choose a point on the map.' });
      }
      const { bounds: { left, right, bottom, top }, xyz } = game.rounds[game.index];
      const actual = { x: (xyz[0] - left) / (right - left), y: (top - xyz[1]) / (top - bottom) };
      const distance = Math.hypot((x - actual.x) * (right - left), (y - actual.y) * (top - bottom));
      const points = Math.round(5000 * Math.exp(-distance / (0.19 * Math.hypot(right - left, top - bottom))));
      game.total += points;
      game.result = { actual, guess: { x, y }, meters: distance * 0.0254, points, total: game.total, done: game.index === game.rounds.length - 1 };
    }
    return json(res, 200, game.result);
  }
  const route = req.method === 'GET' && routes.get(path);
  if (!route) return json(res, 404, { error: 'Not found.' });
  const [file, type] = route;
  const bytes = await readFile(join(root, file));
  const headers = { 'Content-Type': type, 'Content-Length': bytes.length };
  if (path.startsWith('/assets/')) headers['Cache-Control'] = 'private, max-age=3600';
  res.writeHead(200, headers);
  res.end(bytes);
}

const port = Number(process.env.DFCS_GUESSR_PORT || 5176);
createServer((req, res) => {
  handle(req, res).catch(error => {
    console.error(error);
    if (!res.headersSent && !res.destroyed) json(res, 500, { error: 'Could not load game data.' });
  });
}).listen(port, '127.0.0.1', () => console.log(`DFCS Field Recon at http://127.0.0.1:${port}`));
