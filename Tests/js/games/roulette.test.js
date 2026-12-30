import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '../../../casino/web/static/js/games/roulette.js';
import replies from '../../fixtures/roulette.json';
import { byText, click, makeCtx, mount, rightClick } from '../helpers.js';

const { table } = replies.seat;
// The spin in the fixture lands on 17 black.
const { round } = replies.finished;

let frames;

beforeEach(() => {
  frames = [];
  vi.useFakeTimers();
  vi.stubGlobal('requestAnimationFrame', (fn) => frames.push(fn));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function cell(el, label) {
  return [...el.querySelectorAll('.cell')].find((c) => c.firstChild.textContent === label);
}

describe('roulette', () => {
  it('colors the board and sends every kind of bet', () => {
    const ctx = makeCtx({ table });
    ctx.rerender = () => {
      el.replaceChildren();
      render(ctx, el);
    };
    const el = mount();
    expect(render(ctx, el)).toBe(0);
    expect([...el.children].map((child) => child.className)).toEqual(['bet-bar', 'felt', 'hint']);
    expect([...el.querySelectorAll('.cell.green')].map((c) => c.textContent)).toEqual(['0', '00']);
    expect(cell(el, '1').className).toContain('red');
    expect(cell(el, '2').className).toContain('black');
    expect(el.querySelectorAll('.cell.column')).toHaveLength(3);
    expect(el.querySelector('.wheel').style.getPropertyValue('--pockets')).toBe('38');
    expect(el.querySelector('.roulette').style.getPropertyValue('--spin')).toBe('5000ms');
    expect(cell(el, 'Red').className).toContain('outside red');

    for (const label of ['17', '17', '2nd 12', 'Red']) {
      click(cell(el, label));
    }
    click(cell(el, '2 to 1'));
    rightClick(cell(el, '2 to 1'));
    expect(cell(el, '17').querySelector('.marker').textContent).toBe('10');
    click(byText(el, 'button', 'Spin'));
    expect(ctx.start).toHaveBeenCalledWith({ 17: 10, dozen2: 5, red: 5 });
    expect([...el.querySelectorAll('.cell.outside:not(.column)')].map((c) => c.firstChild.textContent))
      .toEqual(['1st 12', '2nd 12', '3rd 12', '1 to 18', 'Even', 'Red', 'Black', 'Odd', '19 to 36']);
  });

  it('spins the wheel, then shows the pocket and the winning number', () => {
    const ctx = makeCtx({ table, round });
    const el = mount();
    expect(render(ctx, el)).toBe(5300);
    const disc = el.querySelector('.wheel');
    expect(disc.querySelectorAll('.pocket-num')).toHaveLength(38);
    expect(cell(el, '17').className).toContain('winner');
    expect(cell(el, '17').style.animationDelay).toBe('5000ms');
    expect(cell(el, '18').disabled).toBe(true);

    frames.shift()();
    frames.shift()();
    expect(disc.className).toContain('spin');
    expect(el.querySelector('.wheel-ball').className).toBe('wheel-ball spin');
    expect(table.layout.wheel[9]).toBe('17');
    expect(disc.style.transform).toBe(`rotate(${-9 * (360 / 38) - 5 * 360}deg)`);
    expect(el.querySelector('.wheel-hub').textContent).toBe('');
    vi.advanceTimersByTime(5000);
    expect(el.querySelector('.wheel-hub').className).toBe('wheel-hub black');
    expect(el.querySelector('.wheel-hub').textContent).toBe('17');
    expect(el.querySelector('.result')).toBeNull();
    vi.advanceTimersByTime(300);
    expect(el.querySelector('.felt')).toBeNull();
    expect(byText(el, '.result button', 'Spin again')).toBeTruthy();
  });

  it('shows a wheel that has already spun at rest', () => {
    const ctx = makeCtx({ table, round, drawn: { shown: true } });
    const el = mount();
    render(ctx, el);
    expect(frames).toHaveLength(0);
    expect(el.querySelector('.wheel-ball').className).toBe('wheel-ball');
    expect(el.querySelector('.wheel').style.transform).toContain('rotate(');
    expect(el.querySelector('.wheel-hub').textContent).toBe('17');
  });
});
