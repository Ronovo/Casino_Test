import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import blackjack from '../fixtures/blackjack.json';
import cashier from '../fixtures/cashier.json';
import nothingToExchange from '../fixtures/cashier_empty.json';
import lobby from '../fixtures/lobby.json';
import profile from '../fixtures/profile.json';
import roulette from '../fixtures/roulette.json';
import sessions from '../fixtures/session.json';
import { byText, click, fakeServer, player, reply, settle } from './helpers.js';

const PAGE = '<header id="topbar" hidden></header><main id="screen"></main>'
  + '<div id="toasts" aria-live="polite"></div><div id="modal" hidden></div>';
const CHARACTER = sessions.seated.characters[0];
const SEATED = { user: sessions.seated.user, character: sessions.seated.character, characters: [CHARACTER] };
const QUESTION = sessions.visitor.questions[1];
const TABLES = lobby.fresh.tables;
const BLACKJACK = blackjack.seat.table;
const IN_PLAY = blackjack.playing.round;
const DONE = blackjack.finished.round;
const UNLOCKED = blackjack.finished.achievements;
// Time for the dealer's hole card to turn (500ms), the pause after it and the hold on the finished table before
// the result takes the felt's place. A fresh deal lands four cards first, so it takes longer.
const HOLD = 2500;
const REVEAL = 800 + HOLD;
const REDEAL = 1100 + HOLD;

const listeners = [];
let server;

beforeEach(() => {
  const listen = window.addEventListener;
  vi.spyOn(window, 'addEventListener').mockImplementation(function track(type, listener, options) {
    listeners.push([type, listener, options]);
    return listen.call(this, type, listener, options);
  });
});

afterEach(async () => {
  vi.useRealTimers();
  await settle();
  for (const [type, listener, options] of listeners.splice(0)) {
    window.removeEventListener(type, listener, options);
  }
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function session(overrides = {}) {
  return { ...sessions.visitor, ...overrides };
}

/* What every reply to a seated player carries, with `extra` as the rest of the reply. */
function floor(extra = {}, playerOverrides = {}) {
  return { player: player(playerOverrides), achievements: lobby.fresh.achievements, notices: lobby.fresh.notices,
    ...extra };
}

function table(round = null, info = BLACKJACK) {
  return { ...blackjack.seat, table: info, round };
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

async function boot({ hash = '', routes = {}, ...overrides } = {}) {
  document.body.innerHTML = PAGE;
  history.replaceState(null, '', `/${hash}`);
  server = fakeServer({ 'GET session': session(overrides), 'GET lobby': lobby.fresh, ...routes });
  vi.resetModules();
  await import('../../casino/web/static/js/app.js');
  await settle();
}

async function visit(hash) {
  location.hash = hash;
  await settle();
}

function $(selector) {
  return document.querySelector(selector);
}

function button(text, root = document) {
  return byText(root, 'button', text);
}

function fill(label, value) {
  const field = byText(document, '.field', label);
  const input = field.querySelector('input, select');
  input.value = value;
  input.dispatchEvent(new Event('change'));
}

async function submit(form = $('#screen form')) {
  form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  await settle();
}

function posted(path) {
  return server.calls.filter((call) => call.method === 'POST' && call.path === path);
}

function toasts() {
  return [...document.querySelectorAll('.toast')].map((toast) => toast.textContent);
}

describe('starting up', () => {
  it('says the casino is closed when the server cannot be reached', async () => {
    await boot({ routes: { 'GET session': () => { throw new TypeError('offline'); } } });
    expect($('#screen').textContent).toBe('The casino is closed. Start the server and reload.');
  });

  it('opens on the login screen', async () => {
    await boot();
    expect(document.title).toBe("Ronovo's Casino");
    expect($('#topbar').hidden).toBe(true);
    expect($('.hero').textContent).toContain('Guess the Number');
    expect(button('Log in', $('form .tabs')).className).toBe('on');
    expect($('form > button.full').className).toBe('full primary');
  });
});

describe('accounts', () => {
  it('logs in and opens the lobby', async () => {
    await boot({ routes: { 'POST login': sessions.seated } });
    fill('Username', '  Ronovo ');
    fill('Password', 'hunter22');
    await submit();
    expect(posted('login')[0].body).toEqual({ username: 'Ronovo', password: 'hunter22', question: '', answer: '' });
    expect(location.hash).toBe('#/lobby');
    expect($('#screen').textContent).toContain('Welcome, Ronovo Ronove. You have 1,000 cr in chips.');
    expect($('#topbar').hidden).toBe(false);
    expect($('#topbar .who').textContent).toBe('Ronovo Ronove · Medium');
  });

  it('shows why a login failed', async () => {
    await boot({ routes: { 'POST login': reply(400, { error: 'Wrong username or password.' }) } });
    await submit();
    expect($('.error-text').textContent).toBe('Wrong username or password.');
  });

  it('registers with a security question', async () => {
    await boot({ routes: { 'POST register': sessions.account } });
    click(button('Create account', $('.tabs')));
    expect($('.field-hint').textContent).toBe('Usernames are 3-20 letters, numbers, _ or -. '
      + 'Passwords are 8-128 characters with at least one symbol, such as ! or ?');
    expect(byText(document, '.field-hint', 'reset your password').textContent)
      .toBe('You need this answer to reset your password. It can be made up, as long as you remember it.');
    fill('Username', 'Newcomer');
    fill('Password', 'hunter22');
    fill('Security question', QUESTION);
    fill('Answer', 'Paris');
    await submit();
    expect(posted('register')[0].body).toEqual({ username: 'Newcomer', password: 'hunter22', question: QUESTION,
      answer: 'Paris' });
    expect($('#topbar .who').textContent).toBe('Signed in as Newcomer');
  });

  it('resets a forgotten password in two steps', async () => {
    await boot({ routes: { 'POST reset-question': { question: QUESTION }, 'POST reset-password': { reset: true } } });
    click(button('Forgot password?'));
    fill('Username', 'Ronovo');
    await submit();
    expect($('form p').textContent).toBe(QUESTION);
    expect($('.field-hint').textContent).toBe(sessions.visitor.password_rule);
    expect(byText(document, '.field', 'Username').querySelector('input').readOnly).toBe(true);
    fill('Answer', 'Rex');
    fill('New password', 'newpass1');
    click(button('Reset password'));
    await submit();
    expect(posted('reset-password')[0].body).toEqual({ username: 'Ronovo', answer: 'Rex', password: 'newpass1' });
    expect($('#screen').textContent).toContain('Password changed. Log in with your new password.');
  });

  it('says when a reset cannot start, and goes back', async () => {
    await boot({ routes: { 'POST reset-question': reply(400, { error: 'There is no account with that username.' }) } });
    click(button('Forgot password?'));
    await submit();
    expect($('.error-text').textContent).toBe('There is no account with that username.');
    click(button('Back'));
    expect(button('Forgot password?')).toBeTruthy();
  });

  it('offers the portfolio login under the name the portfolio knows', async () => {
    await boot({ portfolio: true, portfolio_url: 'http://portfolio.test',
      routes: { 'GET http://portfolio.test/sso/me': { username: 'Gambler' } } });
    expect(button('Log in as Gambler')).toBeTruthy();
    expect($('form > button.full').className).toBe('full ');
    click(button('Create account', $('.tabs')));
    click(button('Log in', $('.tabs')));
    await settle();
    expect(server.calls.filter((call) => call.path.endsWith('/sso/me'))).toHaveLength(1);
    const browser = { href: '' };
    vi.stubGlobal('location', browser);
    click(button('Log in as Gambler'));
    vi.unstubAllGlobals();
    expect(browser.href).toBe('/sso/login');
  });

  it('shows why a portfolio login failed, once, and tidies the address', async () => {
    await boot({ hash: '?sso_error=Your+portfolio+login+expired.+Try+again.#/lobby', portfolio: true,
      portfolio_url: 'http://portfolio.test', routes: { 'GET http://portfolio.test/sso/me': {} } });
    expect($('.error-text').textContent).toBe('Your portfolio login expired. Try again.');
    expect(location.search).toBe('');
    expect(location.hash).toBe('#/lobby');
    click(button('Create account', $('.tabs')));
    expect($('.error-text').textContent).toBe('');
  });

  it.each([
    ['logged out of the portfolio', reply(401, {})],
    ['without a name', {}],
    ['unreachable', () => { throw new TypeError('offline'); }],
  ])('keeps the plain portfolio button when the portfolio is %s', async (_, answer) => {
    await boot({ portfolio: true, portfolio_url: 'http://portfolio.test',
      routes: { 'GET http://portfolio.test/sso/me': answer } });
    expect(button('Log in with portfolio account')).toBeTruthy();
  });

  it('links a first portfolio login to an existing account', async () => {
    let tries = 0;
    await boot({ portfolio_pending: 'Gambler', routes: { 'POST portfolio/link': () => {
      tries += 1;
      return tries === 1 ? reply(400, { error: 'Wrong username or password.' }) : sessions.seated;
    } } });
    expect($('h2').textContent).toBe('Link your account');
    expect(byText(document, '.field', 'Username').querySelector('input').value).toBe('Gambler');
    fill('Password', 'wrong');
    await submit();
    expect($('.error-text').textContent).toBe('Wrong username or password.');
    fill('Password', 'hunter22');
    await submit();
    expect(posted('portfolio/link')[1].body).toEqual({ username: 'Gambler', password: 'hunter22' });
    expect(location.hash).toBe('#/lobby');
  });

  it('makes a new account for a first portfolio login, or cancels it', async () => {
    await boot({ portfolio_pending: 'Gambler', routes: { 'POST portfolio/new': session({ user: 'Gambler' }) } });
    click(button('Make a new account'));
    await settle();
    expect($('#topbar .who').textContent).toBe('Signed in as Gambler');

    await boot({ portfolio_pending: 'Gambler', routes: { 'POST logout': session() } });
    click(button('Cancel'));
    await settle();
    expect(button('Forgot password?')).toBeTruthy();
  });
});

describe('characters', () => {
  it('sits down as an existing character', async () => {
    await boot({ user: 'Ronovo', characters: [CHARACTER], routes: { 'POST characters/select': sessions.seated } });
    const tile = byText(document, '.tile', 'Ronovo Ronove');
    expect(tile.textContent).toContain('1,000 cr');
    click(tile);
    await settle();
    expect(posted('characters/select')[0].body).toEqual({ id: 1 });
    expect($('#screen').textContent).toContain('Casino Floor');
  });

  it('makes a new character, and says why one was refused', async () => {
    let tries = 0;
    await boot({ user: 'Ronovo', routes: { 'POST characters': () => {
      tries += 1;
      return tries === 1 ? reply(400, { error: "'Lucky' is already taken." }) : sessions.seated;
    } } });
    expect(byText(document, '.field', 'Name').querySelector('input').maxLength).toBe(30);
    fill('Name', 'Lucky');
    await submit();
    expect($('.error-text').textContent).toBe("'Lucky' is already taken.");
    fill('Difficulty', 'Easy');
    await submit();
    expect(posted('characters')[1].body).toEqual({ name: 'Lucky', difficulty: 'Easy' });
  });
});

describe('navigation', () => {
  it('moves between screens from the topbar', async () => {
    await boot({ ...SEATED, hash: '#/lobby', routes: {
      'GET profile': profile.fresh, 'GET cashier': cashier.open,
      'POST characters/select': session({ user: 'Ronovo', characters: [CHARACTER] }), 'POST logout': sessions.visitor,
    } });
    click(button('Profile', $('#topbar')));
    await settle();
    expect($('#screen').textContent).toContain('No games played yet.');
    click(button('Cashier', $('#topbar')));
    await settle();
    expect($('#screen h2').textContent).toBe('Chip Exchange');
    click($('#topbar .brand'));
    await settle();
    expect($('#screen').textContent).toContain('Casino Floor');
    click(button('Tables', $('#topbar')));
    await settle();
    expect(server.calls.filter((call) => call.path === 'lobby')).toHaveLength(3);
    click(button('Switch character', $('#topbar')));
    await settle();
    expect($('#screen h2').textContent).toBe("Who's playing?");
    click(button('Log out', $('#topbar')));
    await settle();
    expect($('#topbar').hidden).toBe(true);
  });

  it('reports a topbar action that fails', async () => {
    await boot({ ...SEATED, routes: { 'POST characters/select': reply(500, {}), 'POST logout': reply(500, {}) } });
    click(button('Switch character', $('#topbar')));
    click(button('Log out', $('#topbar')));
    await settle();
    expect(toasts()).toEqual(['Something went wrong.', 'Something went wrong.']);
  });

  it('returns to the login screen when the login has run out', async () => {
    await boot({ ...SEATED, routes: { 'GET lobby': reply(401, { error: 'Log in to play.' }) } });
    expect(button('Forgot password?')).toBeTruthy();
    expect(toasts()).toEqual(['Log in to play.']);
  });

  it('shows the lobby for an unknown screen and after a missing table', async () => {
    await boot({ ...SEATED, hash: '#/nowhere' });
    expect($('#screen').textContent).toContain('Casino Floor');
    await boot({ ...SEATED, hash: '#/table/gone',
      routes: { 'GET tables/gone': reply(404, { error: 'There is no such table.' }) } });
    expect(location.hash).toBe('#/lobby');
    expect(toasts()).toEqual(['There is no such table.']);
    expect($('#screen').textContent).toContain('Casino Floor');
  });

  it('reports a screen that breaks', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {});
    await boot({ ...SEATED, hash: '#/table/mystery',
      routes: { 'GET tables/mystery': table(null, { ...BLACKJACK, key: 'mystery', game: 'craps' }) } });
    expect(toasts()).toEqual(['Something went wrong.']);
    expect(logged).toHaveBeenCalledOnce();
    expect(location.hash).toBe('#/table/mystery');
  });

  it.each([
    ['#/lobby', 'GET lobby', lobby.fresh, '#/profile', 'No games played yet.'],
    ['#/profile', 'GET profile', profile.fresh, '#/cashier', 'Chip Exchange'],
    ['#/cashier', 'GET cashier', cashier.open, '#/profile', 'No games played yet.'],
    ['#/table/blackjack', 'GET tables/blackjack', blackjack.seat, '#/profile', 'No games played yet.'],
  ])('does not draw %s once the player has moved on', async (hash, route, body, destination, shown) => {
    const slow = deferred();
    await boot({ ...SEATED, hash, routes: { 'GET profile': profile.fresh, 'GET cashier': cashier.open,
      [route]: () => slow.promise } });
    await visit(destination);
    slow.resolve(body);
    await settle();
    expect($('#screen').textContent).toContain(shown);
  });
});

describe('lobby', () => {
  it('lists the tables and marks the ones the player can not afford', async () => {
    // A player down to 2 cr with a round in progress, and a table whose game this client has no screen for.
    const mysteryTable = { ...TABLES[0], key: 'mystery', game: 'craps', title: 'Mystery' };
    await boot({ ...SEATED, routes: { 'GET lobby': { ...lobby.in_play, player: player({ credits: 2 }),
      tables: [...lobby.in_play.tables, mysteryTable] } } });
    const tiles = [...document.querySelectorAll('.tile')];
    expect(tiles).toHaveLength(7);
    const [blackjackTile, holdem] = tiles;
    expect(blackjackTile.querySelector('.badge').textContent).toBe('Round in progress');
    expect(blackjackTile.textContent).toContain('Limits 1 cr to 10,000 cr');
    expect(tiles.filter((tile) => tile.querySelector('.badge'))).toHaveLength(1);
    expect(holdem.disabled).toBe(true);
    expect(holdem.title).toBe('You need at least 3 cr to sit here');
    expect(tiles.filter((tile) => tile.disabled)).toHaveLength(1);
    const mystery = tiles.at(-1);
    expect(mystery.querySelector('.icon').textContent).toBe('🎲');
    expect(mystery.title).toBe('');
    click(blackjackTile);
    expect(location.hash).toBe('#/table/blackjack');
  });

  it('shows notices and achievements', async () => {
    await boot({ ...SEATED, routes: { 'GET lobby': { ...lobby.interrupted, achievements: UNLOCKED } } });
    expect(toasts()).toEqual(['A round was interrupted. Your 10 cr stake has been returned.',
      "Baby's First WinWin a game of Blackjack"]);
  });

  it('lets a broke player start over', async () => {
    let starts = 0;
    await boot({ ...SEATED, routes: {
      'GET lobby': floor({ tables: TABLES }, { credits: 0, broke: true }),
      'POST start-over': () => {
        starts += 1;
        return starts === 1 ? floor() : reply(400, { error: "Starting over is only for players who can't afford any table." });
      },
    } });
    click(button('Start over'));
    await settle();
    expect(server.calls.filter((call) => call.path === 'lobby')).toHaveLength(2);
    click(button('Start over'));
    await settle();
    expect(toasts()).toEqual(["Starting over is only for players who can't afford any table."]);
  });
});

describe('profile', () => {
  it('shows the record and the achievements, hiding the locked ones', async () => {
    await boot({ ...SEATED, hash: '#/profile',
      routes: { 'GET profile': { ...profile.played, player: player({ credits: 0, broke: true }) } } });
    expect([...document.querySelectorAll('tbody tr')].map((row) => [row.firstChild.textContent, row.children[4].className]))
      .toEqual([['Baccarat', ''], ['Blackjack', 'win'], ['Roulette', 'lose']]);
    expect(byText(document, '.section-title', 'Blackjack').textContent).toContain('1/6');
    expect($('.achievement:not(.locked)').textContent).toBe("★Baby's First WinWin a game of Blackjack2026-10-30 12:00:00");
    expect($('.achievement.locked').textContent).toContain('Hidden achievement');
    expect(button('Start over with fresh chips')).toBeTruthy();
  });
});

describe('cashier', () => {
  function rack() {
    return [...document.querySelectorAll('.rack-slot strong')].map((count) => count.textContent);
  }

  it('breaks chips into a smaller color and colors up', async () => {
    await boot({ ...SEATED, hash: '#/cashier', routes: { 'GET cashier': cashier.open, 'POST cashier': cashier.exchanged } });
    expect(rack()).toEqual(['×25', '×10', '×5', '×3', '×1', '×0']);
    fill('Break', 'Purple');
    expect([...byText(document, '.field', 'Into').querySelectorAll('option')].map((o) => o.value))
      .toEqual(['White', 'Red', 'Green', 'Black']);
    fill('Into', 'Black');
    await submit(document.querySelector('#screen form'));
    expect(posted('cashier')[0].body).toEqual({ action: 'break', color: 'Purple', into: 'Black', count: 1 });
    expect(rack()).toEqual(['×25', '×10', '×5', '×8', '×0', '×0']);
    expect([...byText(document, '.field', 'Break').querySelectorAll('option')].map((o) => o.value))
      .toEqual(['Red', 'Green', 'Black']);

    await boot({ ...SEATED, hash: '#/cashier', routes: { 'GET cashier': cashier.open, 'POST cashier': cashier.open } });
    expect(byText(document, 'option', 'Black (100), up to 2')).toBeTruthy();
    await submit(document.querySelectorAll('#screen form')[1]);
    expect(posted('cashier')[0].body).toEqual({ action: 'color_up', into: 'Red', count: 1 });
  });

  it('says when there is nothing to exchange, and reports a refused exchange', async () => {
    await boot({ ...SEATED, hash: '#/cashier', routes: { 'GET cashier': nothingToExchange,
      'POST cashier': reply(400, { error: "That exchange isn't possible." }) } });
    expect(rack()).toEqual(['×3', '×0', '×0', '×0', '×0', '×0']);
    expect($('#screen').textContent).toContain('You have no chips bigger than White to break.');
    expect($('#screen').textContent).toContain("You don't have enough small chips to color up.");
    await submit(document.querySelector('#screen form'));
    expect(toasts()).toEqual(["That exchange isn't possible."]);
  });
});

describe('tables', () => {
  async function sit(routes = {}, round = null, info = BLACKJACK) {
    await boot({ ...SEATED, hash: `#/table/${info.key}`, routes: { [`GET tables/${info.key}`]: table(round, info),
      ...routes } });
  }

  it('plays a round, deals again and changes bets', async () => {
    let deals = 0;
    await sit({
      'POST tables/blackjack/start': () => ((deals += 1) === 1 ? blackjack.playing : blackjack.finished),
      'POST tables/blackjack/act': blackjack.finished,
    });
    expect($('#screen h2').textContent).toBe('Blackjack');
    click($('.spot'));
    click(button('Deal'));
    await settle();
    expect(posted('tables/blackjack/start')[0].body).toEqual({ bets: { bet: 1 } });
    vi.useFakeTimers();
    click(button('Stand'));
    await vi.advanceTimersByTimeAsync(0);
    expect($('.banner')).toBeNull();
    await vi.advanceTimersByTimeAsync(REVEAL);
    expect($('.felt')).toBeNull();
    expect($('.banner').textContent).toContain('YOU WIN');
    expect(toasts()).toEqual(["Baby's First WinWin a game of Blackjack"]);
    click(button('Deal again'));
    await vi.advanceTimersByTimeAsync(REDEAL);
    expect(posted('tables/blackjack/start')[1].body).toEqual({ bets: { bet: 1 } });
    click(button('Change bets'));
    expect(button('Deal')).toBeTruthy();
  });

  it('tells the server when the player gets up, unless a round is in play', async () => {
    await sit({ 'POST tables/blackjack/leave': floor({ notices: ['Walked away.'] }) });
    click(button('← Tables'));
    await settle();
    expect(posted('tables/blackjack/leave')).toHaveLength(1);
    expect(toasts()).toEqual(['Walked away.']);

    await sit({ 'POST tables/blackjack/leave': floor() }, DONE);
    await visit('#/lobby');
    expect(posted('tables/blackjack/leave')).toHaveLength(1);

    await sit({ 'POST tables/blackjack/leave': reply(500, {}) });
    await visit('#/profile');
    expect(toasts()).toContain('Something went wrong.');

    await sit({}, IN_PLAY);
    await visit('#/lobby');
    expect(posted('tables/blackjack/leave')).toHaveLength(0);
  });

  it('plays the spin again when the same bets go down for another round', async () => {
    await sit({ 'POST tables/roulette/start': roulette.finished }, null, roulette.seat.table);
    vi.useFakeTimers();
    click($('.cell'));
    click(button('Spin'));
    await vi.advanceTimersByTimeAsync(5000);
    expect($('.wheel-hub').textContent).toBe('17');
    await vi.advanceTimersByTimeAsync(300);
    click(button('Spin again'));
    await vi.advanceTimersByTimeAsync(0);
    expect($('.wheel-hub').textContent).toBe('');
    await vi.advanceTimersByTimeAsync(5000);
    expect($('.wheel-hub').textContent).toBe('17');
  });

  it('shows the rules and payouts in a dialog', async () => {
    await sit();
    click(button('Rules & payouts'));
    const modal = $('#modal');
    expect(modal.hidden).toBe(false);
    expect(modal.textContent).toContain(BLACKJACK.rules[0][0]);
    expect(modal.querySelector('.pay-row').textContent).toBe('Win1:1');
    click(modal.querySelector('.panel'));
    expect(modal.hidden).toBe(false);
    click(modal);
    expect(modal.hidden).toBe(true);
    click(button('Rules & payouts'));
    click(button('Close', modal));
    expect(modal.hidden).toBe(true);
  });
});

describe('toasts', () => {
  it('fade after a few seconds, achievements a little later', async () => {
    await boot({ ...SEATED, routes: {
      'GET lobby': { ...lobby.fresh, player: player({ broke: true }) },
      'POST start-over': floor({ achievements: UNLOCKED }),
      'POST logout': reply(500, {}),
    } });
    vi.useFakeTimers();
    click(button('Log out', $('#topbar')));
    click(button('Start over'));
    await vi.advanceTimersByTimeAsync(0);
    expect(toasts()).toEqual(['Something went wrong.', "Baby's First WinWin a game of Blackjack"]);
    await vi.advanceTimersByTimeAsync(4500);
    expect(toasts()).toEqual(["Baby's First WinWin a game of Blackjack"]);
    await vi.advanceTimersByTimeAsync(2500);
    expect(toasts()).toEqual([]);
  });
});
