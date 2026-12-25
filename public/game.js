import { createPanorama } from './panorama.js';

const byId = id => document.getElementById(id);
const lobby = byId('lobby');
const gameView = byId('game');
const map = byId('map');
const overview = byId('overview');
const action = byId('action');
const feedback = byId('feedback');
const notice = byId('notice');
const expand = byId('resize');
const back = byId('back');
const playButtons = [...document.querySelectorAll('[data-mode]')];
const points = new Intl.NumberFormat();
let panorama, id, round, guess, result, mode = 'mixed', busy = false, playable = false;

async function post(path, data) {
  const response = await fetch('/api/' + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  const value = await response.json();
  if (!response.ok) throw Error(value.error);
  return value;
}

function showNotice(error) {
  notice.textContent = error.message;
  notice.hidden = false;
}

function setExpanded(expanded) {
  expand.closest('.panel').classList.toggle('expanded', expanded);
  expand.setAttribute('aria-expanded', expanded);
  expand.setAttribute('aria-label', expanded ? 'Shrink map' : 'Expand map');
}

async function showRound(next) {
  playable = false;
  round = next;
  guess = null;
  result = null;
  gameView.classList.remove('revealed');
  setExpanded(false);
  byId('reveal').hidden = true;
  map.tabIndex = 0;
  renderPins();
  byId('map-name').textContent = round.name;
  byId('round').textContent = `${round.index + 1} / ${round.count}`;
  byId('score').textContent = points.format(round.total);
  overview.style.setProperty('--aspect', round.aspect);
  overview.src = round.overview;
  feedback.textContent = 'Loading panorama…';
  action.textContent = 'Submit guess';
  await Promise.all([overview.decode(), panorama.load(round.panorama, round.detail)]);
  feedback.textContent = 'Click the map to place your guess.';
  playable = true;
}

function place(element, point) {
  element.hidden = !point;
  if (!point) return;
  element.style.left = `${100 * point.x}%`;
  element.style.top = `${100 * point.y}%`;
}

function renderPins() {
  place(byId('guess'), guess);
  place(byId('actual'), result?.actual);
  const line = byId('line');
  line.hidden = !result;
  if (!result) return;
  const dx = (result.actual.x - guess.x) * map.clientWidth;
  const dy = (result.actual.y - guess.y) * map.clientHeight;
  line.style.left = `${guess.x * 100}%`;
  line.style.top = `${guess.y * 100}%`;
  line.style.width = `${Math.hypot(dx, dy)}px`;
  line.style.transform = `rotate(${Math.atan2(dy, dx)}rad)`;
}

new ResizeObserver(renderPins).observe(map);
const clamp = value => Math.max(0, Math.min(1, value));
function pick(x, y) {
  if (!playable || result || busy) return;
  guess = { x: clamp(x), y: clamp(y) };
  renderPins();
  feedback.textContent = 'Guess placed.';
  action.disabled = false;
}

map.addEventListener('click', event => {
  const rect = map.getBoundingClientRect();
  pick((event.clientX - rect.left - map.clientLeft) / map.clientWidth,
    (event.clientY - rect.top - map.clientTop) / map.clientHeight);
});
map.addEventListener('keydown', event => {
  const step = event.shiftKey ? .05 : .012;
  const keys = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
  if (!keys[event.key] && event.key !== 'Enter') return;
  event.preventDefault();
  const [dx, dy] = keys[event.key] ?? [0, 0];
  pick((guess?.x ?? .5) + dx, (guess?.y ?? .5) + dy);
});
expand.onclick = () => setExpanded(expand.getAttribute('aria-expanded') !== 'true');
byId('zoom-in').onclick = () => panorama?.zoom(-6);
byId('zoom-out').onclick = () => panorama?.zoom(6);

async function start() {
  const game = await post('start', { map: mode });
  id = game.id;
  await showRound(game.round);
}

async function update(operation) {
  if (busy) return;
  busy = true;
  action.disabled = true;
  back.disabled = true;
  notice.hidden = true;
  try {
    await operation();
  } catch (error) {
    showNotice(error);
  } finally {
    busy = false;
    back.disabled = false;
    action.disabled = !playable || !(guess || result);
  }
}

function showLobby(show) {
  gameView.hidden = show;
  lobby.hidden = !show;
  byId('round-status').hidden = show;
  document.body.classList.toggle('in-round', !show);
}

back.onclick = () => {
  if (busy) return;
  playable = false;
  notice.hidden = true;
  showLobby(true);
  byId('play-mixed').focus();
};

for (const button of playButtons) {
  button.onclick = () => update(async () => {
    mode = button.dataset.mode;
    showLobby(false);
    try {
      panorama ??= createPanorama(byId('view'), byId('compass'));
      await start();
    } catch (error) {
      showLobby(true);
      button.focus();
      throw error;
    }
  });
}

action.onclick = () => update(async () => {
  if (result?.done) return start();
  if (result) return showRound(await post('next', { id, index: round.index }));
  result = await post('guess', { id, index: round.index, ...guess });
  guess = result.guess;
  byId('score').textContent = points.format(result.total);
  const distance = result.meters >= 1000 ? `${(result.meters / 1000).toFixed(2)} km` : `${Math.round(result.meters)} m`;
  const label = document.createElement('small');
  label.textContent = ' points';
  byId('result-points').replaceChildren(`+${points.format(result.points)}`, label);
  const finalScore = byId('final-score');
  finalScore.hidden = !result.done;
  finalScore.textContent = `Final score ${points.format(result.total)} / ${points.format(round.count * 5000)}`;
  feedback.textContent = `${distance} from the capture location`;
  byId('reveal').hidden = false;
  gameView.classList.add('revealed');
  map.tabIndex = -1;
  renderPins();
  action.textContent = result.done ? 'Play again' : 'Next round';
});

fetch('/api/maps')
  .then(response => {
    if (!response.ok) throw Error('Could not load map counts.');
    return response.json();
  })
  .then(maps => {
    for (const entry of maps) byId(`count-${entry.id}`).textContent = `${entry.locations} locations`;
  })
  .catch(showNotice);
