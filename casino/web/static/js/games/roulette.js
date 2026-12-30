import { add, credits, h } from '../dom.js';
import { chipLabel, SLIP_HINT, betBar, betSlip, byKey, settleRound, slipHandlers } from '../ui.js';

const SPIN_MS = 5000;
const FULL_TURNS = 5;
const POCKET_COLORS = { red: '#b3242f', black: '#17181c', green: '#1f8a48' };
// The even-money boxes, left to right along the bottom of the board.
const OUTSIDE = ['low', 'even', 'red', 'black', 'odd', 'high'];

function wheelEl(ctx, spots, pocket) {
  const { wheel } = ctx.table.layout;
  const step = 360 / wheel.length;
  const slices = wheel.map((name, index) =>
    `${POCKET_COLORS[spots[name].color]} ${index * step}deg ${(index + 1) * step}deg`);
  const disc = h('div', {
    class: 'wheel',
    style: { '--pockets': String(wheel.length), background: `conic-gradient(from ${-step / 2}deg, ${slices.join(', ')})` },
  }, wheel.map((name, index) => h('span', {
    class: 'pocket-num', style: { transform: `rotate(${index * step}deg) translateY(var(--pocket-orbit))` },
  }, name)));
  const hub = h('div', { class: 'wheel-hub' });
  const ball = h('div', { class: 'wheel-ball' });
  const box = h('div', { class: 'wheel-box' },
    h('div', { class: 'wheel-bowl' }), h('div', { class: 'wheel-pointer' }), disc, hub, ball);

  if (pocket !== null) {
    // Turning the disc backwards by the pocket's angle brings that pocket under the pointer at the top.
    const rest = `rotate(${-(wheel.indexOf(pocket) * step) - 360 * FULL_TURNS}deg)`;
    const settle = () => {
      hub.textContent = pocket;
      hub.classList.add(ctx.round.color);
    };
    if (ctx.drawn.shown) {
      disc.style.transform = rest;
      settle();
    } else {
      ctx.drawn.shown = true;
      // The transition only runs if the browser has painted the starting position first.
      requestAnimationFrame(() => requestAnimationFrame(() => {
        disc.classList.add('spin');
        ball.classList.add('spin');
        disc.style.transform = rest;
      }));
      setTimeout(settle, SPIN_MS);
    }
  }
  return box;
}

function boardEl(ctx, spots, slip, winner) {
  const playing = !ctx.round;
  const cell = (key, extra, style) => {
    const amount = slip.get(key);
    const won = key === winner;
    const el = h('button', {
      class: `cell ${extra} ${won ? 'winner' : ''}`, style, disabled: !playing,
      title: playing ? SLIP_HINT : '',
      ...slipHandlers(slip, key),
    }, spots[key].name, amount ? h('span', { class: 'marker' }, chipLabel(amount)) : null);
    if (won) {
      el.style.animationDelay = `${SPIN_MS}ms`;
    }
    return el;
  };
  const pocket = (key, style) => cell(key, spots[key].color, style);

  const cells = [h('div', {
    style: { gridColumn: '1', gridRow: '1 / span 3', display: 'flex', flexDirection: 'column', gap: '2px' },
  }, ['0', '00'].map((key) => pocket(key, { flex: '1' })))];
  for (let row = 0; row < 3; row += 1) {
    for (let column = 1; column <= 12; column += 1) {
      cells.push(pocket(String(column * 3 - row), { gridColumn: String(column + 1), gridRow: String(row + 1) }));
    }
    cells.push(cell(`column${3 - row}`, 'outside column', { gridColumn: '14', gridRow: String(row + 1) }));
  }
  for (let dozen = 1; dozen <= 3; dozen += 1) {
    cells.push(cell(`dozen${dozen}`, 'outside', { gridColumn: `${dozen * 4 - 2} / span 4`, gridRow: '4' }));
  }
  OUTSIDE.forEach((key, index) => {
    cells.push(cell(key, `outside ${key === 'red' ? 'red' : ''}`, { gridColumn: `${2 + index * 2} / span 2`, gridRow: '5' }));
  });
  return h('div', { class: 'board' }, cells);
}

export function render(ctx, mount) {
  const { round } = ctx;
  const felt = h('div', { class: 'felt' });
  const spots = byKey(ctx.table.layout.spots);
  const slip = betSlip(ctx);

  add(felt, h('div', { class: 'roulette', style: { '--spin': `${SPIN_MS}ms` } }, wheelEl(ctx, spots, round ? round.pocket : null),
    boardEl(ctx, spots, slip, round ? round.pocket : null)));
  if (!round) {
    add(mount,
      betBar(ctx, slip, { label: 'Spin', onDeal: () => ctx.start({ ...slip.stakes }) }),
      felt,
      h('p', { class: 'hint' }, `Each bet: ${credits(ctx.table.min_bet)} minimum. Click the board to place chips; right-click takes one back.`));
    return 0;
  }
  add(mount, felt);
  settleRound(ctx, felt, round, { delay: SPIN_MS + 300, again: 'Spin again' });
  return SPIN_MS + 300;
}
