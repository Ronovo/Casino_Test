import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '../../../casino/web/static/js/games/racing.js';
import replies from '../../fixtures/racing.json';
import { byText, click, makeCtx, mount } from '../helpers.js';

const { table } = replies.seat;

let frames;

beforeEach(() => {
  frames = [];
  vi.useFakeTimers();
  vi.stubGlobal('requestAnimationFrame', (fn) => frames.push(fn));
  vi.stubGlobal('scrollTo', vi.fn());
  vi.spyOn(performance, 'now').mockReturnValue(0);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function tab(el, name) {
  click(byText(el, '.tabs button', name));
}

describe('horse racing', () => {
  it('lists the card, drops stakes the new card does not price, and sends bets', () => {
    // The seventh race of the season: Gale Warning carries weight and there is no Show price on Midnight Ledger.
    const { betting } = replies.card;
    const stakes = { 'midnight_ledger:show': 5, 'gone:win': 5, 'midnight_ledger:win': 5 };
    const ctx = makeCtx({ table, betting, visit: { stakes } });
    ctx.rerender = () => {
      el.replaceChildren();
      render(ctx, el);
    };
    const el = mount();
    expect(render(ctx, el)).toBe(0);
    expect([...el.children].map((child) => child.className)).toEqual(['bet-bar', 'felt turf', 'hint']);
    expect(ctx.visit.stakes).toEqual({ 'midnight_ledger:win': 5 });
    expect([...el.querySelectorAll('.race-card th')].slice(-3).map((th) => th.textContent)).toEqual(['Win', 'Place', 'Show']);
    expect(el.textContent).toContain('Season 1 · Race 7 of 40 · 5 furlongs · Firm going');
    expect(el.textContent).not.toContain('Reigning champion');
    expect(el.querySelector('.leaderboard')).toBeNull();

    const favorite = byText(el, '.tote tr', 'Midnight Ledger');
    expect(favorite.textContent).toContain('Stalker');
    expect(favorite.textContent).toContain('level');
    expect([...favorite.querySelectorAll('.price')].map((price) => price.firstChild.textContent)).toEqual(['3:2', '2:5', '-']);
    expect(favorite.querySelectorAll('.price')[2].disabled).toBe(true);
    const gale = byText(el, 'tbody tr', 'Gale Warning');
    expect(gale.textContent).toContain('+6 lb');
    expect(gale.textContent).toContain('6-1-4-3-1');
    click(gale.querySelectorAll('.price')[1]);
    expect(byText(el, 'tbody tr', 'Gale Warning').querySelector('.price.on .marker').textContent).toBe('5');

    tab(el, 'Standings');
    expect(ctx.visit.tab).toBe('standings');
    expect(el.querySelector('.tote')).toBeNull();
    const leaderboard = el.querySelector('.felt .leaderboard');
    expect(leaderboard.textContent).toContain('after 6 of 40 races');
    expect(leaderboard.querySelector('tbody tr').className).toBe('me');
    expect(leaderboard.querySelector('tbody tr').textContent).toContain('Gale Warning');
    tab(el, 'Race card');
    expect(el.querySelector('.felt .tote')).toBeTruthy();
    click(byText(el, 'button', 'Run the race'));
    expect(ctx.start).toHaveBeenCalledWith({ 'midnight_ledger:win': 5, 'gale_warning:place': 5 });
  });

  it('names the reigning champion and the first race of a season', () => {
    const { betting } = replies.season_over;
    const el = mount();
    render(makeCtx({ table, betting, visit: { tab: 'standings' } }), el);
    expect(el.textContent).toContain('Season 2 · Race 1 of 40');
    expect(el.querySelector('.champion').textContent).toContain('Reigning champion: Midnight Ledger');
    expect(el.querySelector('.leaderboard tbody tr').className).toBe('');
    expect(el.querySelector('.leaderboard tbody tr').textContent).toContain('first run');
  });

  it('runs the race to the line, then lays the result and the standings over the track', () => {
    const el = mount();
    const reveal = render(makeCtx({ table, round: replies.finished.round }), el);
    expect(window.scrollTo).toHaveBeenCalledWith(0, 0);
    expect([...el.children].map((child) => child.className)).toEqual(['felt turf']);
    const horses = el.querySelectorAll('.horse');
    expect([...horses].map((h) => h.textContent)).toEqual(['🏇1st', '🏇2nd', '🏇4th', '🏇6th', '🏇5th', '🏇3rd', '🏇7th', '🏇8th']);
    expect(horses[0].className).toBe('horse');

    frames.shift()(1000);
    expect(frames).toHaveLength(1);
    frames.shift()(reveal * 2);
    expect(frames).toHaveLength(0);
    expect([...horses].every((h) => h.className.includes('home'))).toBe(true);
    expect([...el.querySelectorAll('.place-badge.paid')].map((badge) => badge.textContent)).toEqual(['1st', '2nd', '3rd']);
    expect(el.querySelector('.overlay')).toBeNull();

    vi.advanceTimersByTime(reveal);
    const overlay = el.querySelector('.felt .overlay');
    expect(el.querySelector('.track')).toBeTruthy();
    expect(overlay.querySelector('.banner').textContent).toContain('YOU WIN');
    expect(overlay.querySelector('.leaderboard')).toBeNull();
    tab(overlay, 'Standings');
    expect(overlay.querySelector('.result')).toBeNull();
    expect(overlay.querySelector('.leaderboard').textContent).toContain('after 7 of 40 races');
    tab(overlay, 'Results');
    expect(byText(overlay, 'button', 'Same bets, next race')).toBeTruthy();
  });

  it('shows a finished race at the line and crowns the season champion', () => {
    const el = mount();
    const { round } = replies.season_over;
    expect(render(makeCtx({ table, round, drawn: { shown: true } }), el)).toBe(0);
    expect(frames).toHaveLength(0);
    expect(window.scrollTo).not.toHaveBeenCalled();
    expect([...el.querySelectorAll('.horse')].every((h) => h.className.includes('home'))).toBe(true);
    const overlay = el.querySelector('.overlay');
    expect(overlay.firstChild.textContent).toBe('🏆 Midnight Ledger wins season 1!');
    tab(overlay, 'Standings');
    expect(overlay.firstChild.textContent).toBe('🏆 Midnight Ledger wins season 1!');
    expect(overlay.querySelector('.leaderboard').textContent).toContain('after 40 of 40 races');
  });

  it('counts places past tenth in a field bigger than the stable', () => {
    const { round } = replies.finished;
    const el = mount();
    render(makeCtx({ table, round: { ...round, runners: round.runners.map((runner, index) => ({ ...runner, position: index + 9 })) },
      drawn: { shown: true } }), el);
    expect([...el.querySelectorAll('.place-badge')].map((badge) => badge.textContent))
      .toEqual(['9th', '10th', '11th', '12th', '13th', '14th', '15th', '16th']);
  });
});
