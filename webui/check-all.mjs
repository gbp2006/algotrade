/* Проверяет 7 разделов: меню, вкладки, диалоги, безопасные контролы, правку счёта, deep-link, ошибки JS. */
import puppeteer from 'puppeteer-core';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const url = process.argv[2] || 'http://192.168.0.230/ui/';
// Секреты только из окружения или auth.json: ALGO_UI_USER / ALGO_UI_PASSWORD / ALGO_UI_TOKEN.
const uiUser = process.env.ALGO_UI_USER || '';
const uiPassword = process.env.ALGO_UI_PASSWORD || '';
const readLocalToken = () => {
  if (process.env.ALGO_UI_TOKEN) return process.env.ALGO_UI_TOKEN;
  const authPath = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'auth.json');
  if (!existsSync(authPath)) return '';
  try {
    const data = JSON.parse(readFileSync(authPath, 'utf8'));
    return String(data?.panel_ui_token || '');
  } catch {
    return '';
  }
};
const uiToken = readLocalToken();
const browser = await puppeteer.launch({
  executablePath: '/usr/bin/google-chrome',
  headless: true,
  args: ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
});
const problems = [];
const watch = (p) => {
  p.on('console', (msg) => {
    if (msg.type() === 'error') problems.push(`console: ${msg.text()}`);
  });
  p.on('pageerror', (err) => problems.push(`pageerror: ${err.message}`));
  p.on('requestfailed', (req) =>
    problems.push(`requestfailed: ${req.url()} ${req.failure()?.errorText ?? ''}`));
};
const openPage = async (withWatch = true) => {
  const p = await browser.newPage();
  if (withWatch) watch(p);
  if (uiToken && !(uiUser && uiPassword)) {
    await p.setExtraHTTPHeaders({ Authorization: `Bearer ${uiToken}` });
  }
  return p;
};
const page = await openPage();

// Проверяем только подписи вкладок: они стабильны и не зависят от данных.
const REQUIRED = [
  ['Сводка и кривая капитала', 'Предупреждения и ошибки', 'Позиции', 'Аллокация',
    'Метрики и статистика'],
  ['Свечи и индикаторы', 'Сделки роботов (журнал заявок)', 'Заявки брокера', 'Денежные потоки',
    'Роботов в бою', 'Сделок в журнале', 'Торговые инструменты', 'Добавить для торгов'],
  ['Описания алгоритмов', 'Шаблоны роботов', 'Дублировать в шаблон',
    'Экспорт JSON', 'Импорт JSON'],
  ['Мои роботы', 'Расписание', 'Дневник', 'Переименовать',
    'По счетам', 'Общий список'],
  ['Счета', 'Брокеры и коннекторы', 'Операции', 'Работают роботы',
    'Портфель против депозита', 'Депозит брокера', 'Опросить счета'],
  ['Сделки и заявки', 'Операции по счетам', 'История пересчёта лотности',
    'Создать копию журнала'],
  ['Все логи', 'Заявки и сделки', 'Роботы', 'Планировщик', 'Отказы прогона', 'Здоровье и API'],
];
const historyPanels = [
  'Журнал сделок и заявок',
  'Пополнения, снятия и дивиденды',
  'Пересчёт лотности после операций',
];

// Панель теперь закрыта паролем: получаем сессию и кладём cookie в браузер.
if (uiUser && uiPassword) {
  const origin = new URL(url).origin;
  const res = await fetch(`${origin}/api/login`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ user: uiUser, password: uiPassword, remember: true }),
  });
  if (!res.ok) throw new Error(`вход в панель: HTTP ${res.status}`);
  const raw = res.headers.get('set-cookie') || '';
  const value = raw.split(';')[0]?.split('=').slice(1).join('=') || '';
  if (!value) throw new Error('вход в панель: сервер не вернул cookie');
  await page.setCookie({ name: 'algo_panel', value, url: `${origin}/`,
    httpOnly: true, sameSite: 'Lax' });
}

await page.goto(url, { waitUntil: 'networkidle2', timeout: 30000 });
await page.waitForSelector('button[role="tab"]', { timeout: 15000 });
await new Promise((r) => setTimeout(r, 1500));

const results = [];
for (let i = 0; i < 7; i += 1) {
  await page.evaluate((index) => {
    document.querySelectorAll('aside nav button')[index]?.click();
  }, i);
  await page.waitForFunction((label) => [...document.querySelectorAll('button[role="tab"]')]
    .some((item) => item.textContent?.trim() === label), { timeout: 15000 }, REQUIRED[i][0]);
  const tabCount = await page.$$eval('button[role="tab"]', (tabs) => tabs.length);
  let seen = '';
  // Radix Tabs реагирует на клик мышью; DOM click() не переключает панель,
  // поэтому проверяем реальное содержимое каждой вкладки, а не одни подписи.
  for (let j = 0; j < tabCount; j += 1) {
    const tab = (await page.$$('button[role="tab"]'))[j];
    const tabLabel = await tab?.evaluate((el) => el.textContent.trim());
    if (tab) await tab.click();
    if (i === 0 && tabLabel === 'Аллокация') {
      try {
        await page.waitForFunction(() => [...document.querySelectorAll('[role="tabpanel"] button')]
          .some((button) => button.textContent.trim() === 'Ребалансировать сейчас'),
        { timeout: 15000 });
      } catch (error) {
        if (error.name !== 'TimeoutError') throw error;
      }
    } else if (i === 5) {
      await page.waitForFunction((title) => document
        .querySelector('[role="tabpanel"][data-state="active"]')?.textContent.includes(title),
      { timeout: 15000 }, historyPanels[j]);
    } else {
      await new Promise((r) => setTimeout(r, 500));
    }
    seen += await page.evaluate(() => document.body.innerText || '');
  }
  // Заголовки таблиц выводятся через CSS в верхнем регистре — сравниваем без регистра.
  const seenLower = seen.toLowerCase();
  for (const marker of REQUIRED[i] ?? []) {
    if (!seenLower.includes(marker.toLowerCase())) {
      problems.push(`раздел ${i}: нет «${marker}»`);
    }
  }
  // Управление фондом перенесено из строки робота в «Портфель и обзор».
  if (i === 0 && !seen.includes('Ребалансировать сейчас')) {
    problems.push('раздел 0: нет кнопки внеочередного ребаланса фонда');
  }
  if (i === 3 && seen.includes('Ребаланс фонда')) {
    problems.push('раздел 3: кнопки фонда остались в строке робота');
  }
  // Тестовый контур убран 29.11: в «Счетах» и Библиотеке не должно быть TEST-форм.
  if ((i === 2 || i === 4) && seenLower.includes('test')) {
    problems.push(`раздел ${i}: остались элементы TEST-контура`);
  }
  // Вкладка «Боевой контур» удалена: её кнопки разнесены по шапке и разделам.
  if (i === 3 && seen.includes('Боевой контур')) {
    problems.push('раздел 2: вкладка «Боевой контур» всё ещё есть');
  }
  const info = await page.evaluate((tabs) => ({
    name: document.querySelector('aside nav [aria-current="page"]')?.textContent?.trim() ?? '?',
    length: document.getElementById('root')?.innerHTML.length ?? 0,
    text: (document.body.innerText || '').slice(0, 90).replace(/\n/g, ' '),
    tabs,
  }), tabCount);
  results.push({ ...info, errors: problems.length });
}

const base = url.replace(/\/ui\/?$/, '').replace(/\/$/, '');

// Диалоги проверяем только открытием/отменой: никаких сохранений и заявок.
// Настоящий клик мышью нужен и здесь (Radix слушает mousedown).
const clickButton = async (p, text, root = p) => {
  for (const handle of await root.$$('button')) {
    const label = (await handle.evaluate((item) => item.textContent ?? '')).trim();
    if (label !== text) continue;
    // Скрытые панели вкладок тоже остаются в DOM — кликать по ним нельзя.
    if (!await handle.boundingBox()) continue;
    await handle.evaluate((item) => item.scrollIntoView({ block: 'center', inline: 'center' }));
    try {
      await handle.click();
    } catch {
      // Кнопка в горизонтально прокрученной таблице: DOM-клик всё равно сработает.
      await handle.evaluate((item) => item.click());
    }
    return true;
  }
  return false;
};
const checkDialog = async (p, openText, marker, closeText) => {
  if (!await clickButton(p, openText)) {
    problems.push(`диалоги: нет кнопки «${openText}»`);
    return;
  }
  await new Promise((r) => setTimeout(r, 500));
  const dialog = await p.$('[role="dialog"]');
  if (!dialog) { problems.push(`диалог «${openText}» не открылся`); return; }
  const text = (await dialog.evaluate((item) => item.innerText || '')).toLowerCase();
  if (!text.includes(marker.toLowerCase())) problems.push(`диалог «${openText}»: нет «${marker}»`);
  if (!await clickButton(p, closeText, dialog)) problems.push(`диалог «${openText}»: нет кнопки «${closeText}»`);
  await new Promise((r) => setTimeout(r, 400));
  if (await p.$('[role="dialog"]')) problems.push(`диалог «${openText}» не закрылся`);
};

// Проверяем кнопку и результат без создания файла на WSL.
await page.goto(`${base}/history`, { waitUntil: 'domcontentloaded' });
await page.waitForFunction(() => [...document.querySelectorAll('[role="tab"]')]
  .some((item) => item.textContent?.trim() === 'Сделки и заявки'), { timeout: 15000 });
await clickButton(page, 'Сделки и заявки');
const onBackupRequest = (req) => {
  if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/journal/backup') {
    return req.respond({ status: 200, contentType: 'application/json',
      body: '{"ok":true,"backup":"results/backup/check-trades.db"}' });
  }
  return req.continue();
};
await page.setRequestInterception(true);
page.on('request', onBackupRequest);
try {
  if (!await clickButton(page, 'Создать копию журнала')) {
    problems.push('журнал: нет кнопки создания копии');
  } else {
    await page.waitForFunction(() => document.querySelector('main [role="tabpanel"] [role="status"]')
      ?.textContent.includes('results/backup/check-trades.db'), { timeout: 15000 });
  }
} finally {
  page.off('request', onBackupRequest);
  await page.setRequestInterception(false);
}

// Вкладка «Счета» сохраняется в localStorage — после обхода разделов и
// обхода разделов страница может открыться не на списке счетов.
const openAccountsList = async (p) => {
  await p.goto(`${base}/accounts`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await new Promise((r) => setTimeout(r, 1200));
  for (const handle of await p.$$('button[role="tab"]')) {
    const label = await handle.evaluate((item) => item.textContent ?? '');
    if (label.includes('Счета')) { await handle.click(); break; }
  }
  await p.waitForFunction(() => [...document.querySelectorAll('button')]
    .some((item) => item.textContent?.trim() === 'Изменить'), { timeout: 15000 });
};

// Регрессия правки счёта: старый ID уходит в URL PATCH, новый — только в new_id.
// Запрос перехватывается и не меняет реальные данные.
await openAccountsList(page);
let patched = null;
const onRequest = (req) => {
  if (req.method() === 'PATCH' && req.url().includes('/api/accounts/')) {
    patched = { url: req.url(), body: req.postData() || '' };
    return req.respond({ status: 200, contentType: 'application/json', body: '{}' });
  }
  req.continue();
};
await page.setRequestInterception(true);
page.on('request', onRequest);
try {
  await page.evaluate(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((item) => item.textContent?.trim() === 'Изменить');
    btn?.click();
  });
  await new Promise((r) => setTimeout(r, 500));
  await page.evaluate(() => {
    const input = document.querySelector('input[placeholder="например 2115210 или КлФ-2115210"]');
    if (!input) throw new Error('нет поля ID счёта');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, 'КлФ-9999999');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await new Promise((r) => setTimeout(r, 250));
  await page.evaluate(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((item) => item.textContent?.trim() === 'Сохранить');
    btn?.click();
  });
  await new Promise((r) => setTimeout(r, 900));
} finally {
  page.off('request', onRequest);
  await page.setRequestInterception(false);
}
if (!patched) problems.push('правка счёта: PATCH не отправлен');
else {
  const oldId = decodeURIComponent((patched.url.split('/api/accounts/')[1] || '').split('?')[0]);
  const body = JSON.parse(patched.body || '{}');
  if (oldId === 'КлФ-9999999') problems.push('правка счёта: новый ID попал в URL');
  if (body.new_id !== 'КлФ-9999999') problems.push('правка счёта: новый ID не передан в new_id');
}

// Регрессия сохранения ключа через диалог «Изменить»: секрет идёт в /api/keys,
// ссылка — в PATCH счёта. Оба запроса перехватываются — данные не меняются.
let keyPost = null;
let keyPatch = null;
const onKeyRequest = (req) => {
  if (req.method() === 'POST' && req.url().includes('/api/keys')) {
    keyPost = req.postData() || '';
    return req.respond({ status: 200, contentType: 'application/json',
      body: '{"key_ref":"acc:2115213","saved":true}' });
  }
  if (req.method() === 'PATCH' && req.url().includes('/api/accounts/')) {
    keyPatch = { url: req.url(), body: req.postData() || '' };
    return req.respond({ status: 200, contentType: 'application/json', body: '{}' });
  }
  req.continue();
};
await page.setRequestInterception(true);
page.on('request', onKeyRequest);
try {
  await page.evaluate(() => {
    const btn = [...document.querySelectorAll('button')]
      .find((item) => item.textContent?.trim() === 'Изменить');
    btn?.click();
  });
  await new Promise((r) => setTimeout(r, 400));
  await page.evaluate(() => {
    const input = document.querySelector('[role="dialog"] input[type="password"]');
    if (!input) throw new Error('нет поля API-ключа');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, 'tapi_sk_тестовый');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await new Promise((r) => setTimeout(r, 250));
  await page.evaluate(() => {
    const btn = [...document.querySelectorAll('[role="dialog"] button')]
      .find((item) => item.textContent?.trim() === 'Сохранить');
    btn?.click();
  });
  await new Promise((r) => setTimeout(r, 900));
} finally {
  page.off('request', onKeyRequest);
  await page.setRequestInterception(false);
}
if (!keyPost || !JSON.parse(keyPost || '{}').secret) problems.push('ключ: секрет не отправлен в /api/keys');
if (!keyPatch) problems.push('ключ: PATCH счёта с key_ref не отправлен');
else {
  const accId = decodeURIComponent((keyPatch.url.split('/api/accounts/')[1] || '').split('?')[0]);
  const body = JSON.parse(keyPatch.body || '{}');
  if (body.key_ref !== `acc:${accId}`) problems.push('ключ: PATCH не привязал acc:<id> к счёту');
}

// Регрессия поиска по строкам таблицы: react-table уходил в бесконечный
// setState-цикл на нестабильной ссылке отфильтрованных строк, вкладка
// умирала («страница подвешена»). Здесь проверяем, что ввод в поле поиска
// не вешает страницу и таблица фильтруется.
const searchQuery = await page.evaluate(() => {
  // Первая ячейка — номер строки, поиск берём из второй колонки.
  const cell = document.querySelector('tbody tr td:nth-child(2)');
  return (cell?.textContent ?? '').trim().slice(0, 3);
});
if (!searchQuery) problems.push('поиск по строкам: в таблице счетов нет строк');
else {
  try {
    await page.evaluate((text) => {
      const input = document.querySelector('input[placeholder="Поиск по строкам таблицы"]');
      if (!input) throw new Error('нет поля поиска по строкам');
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      setter.call(input, text);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }, searchQuery);
    const filtered = await Promise.race([
      page.evaluate(() => document.querySelectorAll('tbody tr').length),
      new Promise((_, reject) => setTimeout(() => reject(new Error('страница не отвечает 5 c')), 5000)),
    ]);
    if (!filtered) problems.push('поиск по строкам: все строки отфильтровались');
  } catch (error) {
    problems.push(`поиск по строкам: ${error.message}`);
  }
}

// Таблица роботов: те же возможности, что у счетов — сортировка, видимость
// колонок, поиск по строкам и отсутствие ограничения по высоте.
const robotTable = await openPage();
await robotTable.goto(`${base}/robots`, { waitUntil: 'domcontentloaded', timeout: 30000 });
await new Promise((r) => setTimeout(r, 1800));
// Вкладка сохраняется в localStorage — открываем именно «Мои роботы»,
// где и находится таблица.
for (const handle of await robotTable.$$('button[role="tab"]')) {
  const label = await handle.evaluate((item) => item.textContent ?? '');
  if (label.includes('Мои роботы')) { await handle.click(); break; }
}
await clickButton(robotTable, 'Общий список');
await new Promise((r) => setTimeout(r, 1200));
const tableUi = await robotTable.evaluate(() => {
  const wrapper = document.querySelector('table')?.parentElement;
  return {
    rows: document.querySelectorAll('tbody tr').length,
    firstCell: (document.querySelector('tbody tr td')?.textContent ?? '').trim(),
    counter: (document.body.innerText || '').includes('Строк:'),
    search: !!document.querySelector('input[aria-label="Поиск роботов"]'),
    columns: [...document.querySelectorAll('button')]
      .some((item) => item.textContent?.trim().startsWith('Колонки')),
    filter: [...document.querySelectorAll('button')]
      .some((item) => item.textContent?.trim().startsWith('Фильтр')),
    sortable: [...document.querySelectorAll('thead th')]
      .filter((item) => (item.textContent ?? '').includes('↕')).length,
    maxHeight: wrapper?.style.maxHeight ?? '',
  };
});
if (!tableUi.rows) problems.push('роботы: нет строк таблицы');
if (tableUi.firstCell !== '1') problems.push(`роботы: нет нумерации строк (${tableUi.firstCell})`);
if (!tableUi.counter) problems.push('роботы: нет счётчика строк');
if (!tableUi.search) problems.push('роботы: нет поиска по строкам таблицы');
if (!tableUi.filter) problems.push('роботы: нет быстрого фильтра');
if (!tableUi.columns) problems.push('роботы: нет переключателя колонок');
if (!tableUi.sortable) problems.push('роботы: колонки не сортируются');
if (tableUi.maxHeight !== 'none') problems.push(`роботы: таблица ограничена по высоте (${tableUi.maxHeight || 'нет стиля'})`);
// Два независимых меню: фильтр и колонки.
await robotTable.evaluate(() => {
  [...document.querySelectorAll('button')]
    .find((item) => item.textContent?.trim().startsWith('Фильтр'))?.click();
});
await new Promise((r) => setTimeout(r, 300));
let menuText = (await robotTable.evaluate(() => document.body.innerText || '')).toLowerCase();
if (!menuText.includes('быстрый фильтр')) problems.push('роботы: нет быстрого фильтра');
await robotTable.evaluate(() => {
  [...document.querySelectorAll('button')]
    .find((item) => item.textContent?.trim().startsWith('Колонки'))?.click();
});
await new Promise((r) => setTimeout(r, 300));
menuText = (await robotTable.evaluate(() => document.body.innerText || '')).toLowerCase();
if (!menuText.includes('видимость колонок')) problems.push('роботы: нет галок видимости колонок');
if (tableUi.rows) {
  await robotTable.evaluate(() => {
    const th = [...document.querySelectorAll('thead th')]
      .find((item) => (item.textContent ?? '').trim().startsWith('Equity'));
    th?.click();
  });
  await new Promise((r) => setTimeout(r, 250));
  const sorted = await robotTable.evaluate(() => [...document.querySelectorAll('thead th')]
    .some((item) => /▲|▼/.test(item.textContent ?? '')));
  if (!sorted) problems.push('роботы: клик по заголовку не сортирует');

  const toggle = await robotTable.evaluate(() => {
    const label = [...document.querySelectorAll('label')]
      .find((item) => (item.textContent ?? '').trim() === 'Позиция');
    const checkbox = label?.querySelector('input[type="checkbox"]');
    if (!checkbox) return null;
    // В заголовке есть стрелка сортировки: «Позиция↕», сравниваем префикс.
    const visible = [...document.querySelectorAll('thead th')]
      .some((item) => (item.textContent ?? '').trim().startsWith('Позиция'));
    checkbox.click();
    return visible;
  });
  await new Promise((r) => setTimeout(r, 250));
  const visible = await robotTable.evaluate(() => [...document.querySelectorAll('thead th')]
    .some((item) => (item.textContent ?? '').trim().startsWith('Позиция')));
  if (toggle === null || visible === toggle) problems.push('роботы: переключатель колонок не работает');

  // Перетаскивание заголовка меняет порядок колонок (Equity ставим перед «Статус»).
  const dragged = await robotTable.evaluate(() => {
    const ths = [...document.querySelectorAll('thead th')];
    const src = ths.find((item) => (item.textContent ?? '').trim().startsWith('Equity'));
    const dst = ths.find((item) => (item.textContent ?? '').trim().startsWith('Статус'));
    if (!src || !dst) return false;
    const dt = new DataTransfer();
    src.dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: dt }));
    dst.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }));
    dst.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }));
    src.dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: dt }));
    return true;
  });
  await new Promise((r) => setTimeout(r, 250));
  const order = await robotTable.evaluate(() => [...document.querySelectorAll('thead th')]
    .map((item) => (item.textContent ?? '').trim()));
  const indexOf = (prefix) => order.findIndex((item) => item.startsWith(prefix));
  if (!dragged || indexOf('Equity') < 0 || indexOf('Equity') >= indexOf('Статус')) {
    problems.push('роботы: перетаскивание колонок не меняет порядок');
  }
}
await robotTable.close();

// Подтверждение удаления счёта и инспектор JSON логов: открыть и отменить.
const dialogs = await openPage();
await openAccountsList(dialogs);
await checkDialog(dialogs, 'Удалить', 'Удалить счёт', 'Отмена');
await dialogs.goto(`${base}/logs`, { waitUntil: 'domcontentloaded', timeout: 30000 });
await new Promise((r) => setTimeout(r, 2200));
await checkDialog(dialogs, 'JSON', 'Контекст:', 'Закрыть');

// Алгоритмы и шаблоны: редактор шаблона и диалог развёртывания — только открытие/отмена.
await dialogs.goto(`${base}/library`, { waitUntil: 'domcontentloaded', timeout: 30000 });
await new Promise((r) => setTimeout(r, 1500));
if (!await clickButton(dialogs, 'Дублировать в шаблон')) {
  problems.push('библиотека: нет кнопки «Дублировать в шаблон»');
} else {
  await new Promise((r) => setTimeout(r, 500));
  const libText = (await dialogs.evaluate(() => document.body.innerText || '')).toLowerCase();
  if (!libText.includes('новый шаблон робота') || !libText.includes('идея: что и почему торгуем')) {
    problems.push('библиотека: редактор шаблона не открылся');
  }
  // Предпросмотр на истории: только чтение, сервер считает 60 дней M5.
  if (!await clickButton(dialogs, 'Проверить на истории')) {
    problems.push('библиотека: нет кнопки «Проверить на истории»');
  } else {
    await dialogs.waitForFunction(() => [...document.querySelectorAll('[role="status"]')]
      .some((el) => /сделок|Предпросмотр недоступен/.test(el.textContent ?? '')), { timeout: 30000 })
      .catch(() => problems.push('библиотека: сводка предпросмотра не появилась'));
  }
  if (!await clickButton(dialogs, 'Отмена')) problems.push('библиотека: нет «Отмена» в редакторе');
}
await clickButton(dialogs, 'Шаблоны роботов');
await new Promise((r) => setTimeout(r, 500));
if (await clickButton(dialogs, 'Развернуть')) {
  await new Promise((r) => setTimeout(r, 500));
  const deployDialog = await dialogs.$('[role="dialog"]');
  if (!deployDialog) problems.push('библиотека: диалог развёртывания не открылся');
  else {
    const disabled = await deployDialog.evaluate((el) =>
      [...el.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Развернуть')?.disabled);
    if (disabled !== true) problems.push('библиотека: развёртывание доступно без выбранного счёта');
    const eligible = await deployDialog.$('input[type="checkbox"]:not(:disabled)');
    if (eligible) {
      await eligible.click();
      const enabled = await deployDialog.evaluate((el) =>
        [...el.querySelectorAll('button')].some((b) => b.textContent.trim() === 'Развернуть' && !b.disabled));
      if (!enabled) problems.push('библиотека: выбор счёта не разрешил развёртывание');
    }
    if (!await clickButton(dialogs, 'Отмена', deployDialog)) {
      problems.push('библиотека: нет «Отмена» в диалоге развёртывания');
    }
  }
}
// Импорт идей: загружаем валидный файл, смотрим предпросмотр и отменяем —
// никаких мутаций в Библиотеке и тем более заявок.
const ideaFile = '/tmp/opencode/library-ideas-check.json';
writeFileSync(ideaFile, JSON.stringify({
  format: 'algo-ideas', version: 1, specs: [],
  templates: [{ id: 'check-idea', spec_id: 'prostushka', name: 'Проверка импорта' }],
}));
const fileInput = await dialogs.$('input[type="file"]');
if (!fileInput) problems.push('библиотека: нет поля импорта JSON');
else {
  await fileInput.uploadFile(ideaFile);
  await new Promise((r) => setTimeout(r, 500));
  const ideaText = await dialogs.evaluate(() => document.body.innerText || '');
  if (!ideaText.includes('Импорт идей') || !ideaText.includes('Проверка импорта')) {
    problems.push('библиотека: предпросмотр импорта не открылся');
  }
  if (!await clickButton(dialogs, 'Отмена')) {
    problems.push('библиотека: нет «Отмена» в диалоге импорта');
  }
}
await dialogs.close();

// Прямые ссылки всех разделов: панель сама меняет URL через pushState,
// поэтому обновление страницы обязано открывать тот же раздел, а не 404.
const deep = await openPage();
for (const [path, label] of [
  ['/portfolio', 'Портфель и обзор'], ['/charts', 'Торговля и графики'],
  ['/library', 'Алгоритмы и шаблоны'], ['/robots', 'Роботы'],
  ['/accounts', 'Счета и брокеры'], ['/history', 'Операции и сделки'],
  ['/logs', 'Логи и диагностика'], ['/ui/logs', 'Логи и диагностика'],
]) {
  await deep.goto(`${base}${path}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await new Promise((r) => setTimeout(r, 900));
  const active = await deep.evaluate(() =>
    document.querySelector('aside nav [aria-current="page"]')?.textContent?.trim() ?? '');
  if (!active.includes(label)) problems.push(`deep-link ${path}: активен «${active}», ждали «${label}»`);
}
await deep.close();

const narrow = await openPage();
try {
  await narrow.setViewport({ width: 390, height: 844, isMobile: true, hasTouch: true });
  await narrow.goto(`${base}/robots`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await narrow.waitForSelector('aside nav [aria-current="page"]', { timeout: 15000 });
  const layout = await narrow.evaluate(() => {
    const nav = document.querySelector('aside nav');
    const trading = [...document.querySelectorAll('main header button')].find((item) =>
      item.textContent?.includes('Торговля:'))?.getBoundingClientRect();
    return {
      scrollable: nav.scrollWidth > nav.clientWidth,
      overflow: document.documentElement.scrollWidth > window.innerWidth,
      visible: trading && trading.left >= 0 && trading.right <= 390 && trading.top < 844,
    };
  });
  if (!layout.scrollable || layout.overflow || !layout.visible) {
    problems.push('узкий экран: навигация, ширина страницы или видимость торговли');
  }
  await narrow.click('aside summary');
  const themeBefore = await narrow.$eval('html', (item) => item.dataset.theme);
  const themeButton = await narrow.waitForSelector('aside details[open] button', { visible: true, timeout: 5000 });
  await themeButton.click();
  await narrow.waitForFunction((initial) => document.documentElement.dataset.theme !== initial,
    { timeout: 5000 }, themeBefore);
} catch (error) {
  problems.push(`узкий экран: ${error.message}`);
} finally {
  await narrow.close();
}

const linksPage = await openPage();
try {
  await linksPage.setViewport({ width: 900, height: 800 });
  await linksPage.goto(`${base}/robots`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await linksPage.waitForSelector('input[aria-label="Поиск роботов"]', { timeout: 15000 });
  await clickButton(linksPage, 'По счетам');
  const accountLink = await linksPage.waitForSelector('h3 a[href*="/accounts?detail="]', { timeout: 15000 });
  const accountUrl = await accountLink.evaluate((link) => link.href);
  await accountLink.click();
  const dialog = '[role="dialog"]';
  await linksPage.waitForFunction((selector) => document.querySelector(selector)?.textContent
    .includes('История стоимости портфеля'), { timeout: 15000 }, dialog);
  const robotLink = await linksPage.waitForSelector(`${dialog} a[href*="/robots?detail="]`, { timeout: 15000 });
  await robotLink.click();
  await linksPage.waitForSelector(`${dialog} a[href*="/accounts?detail="]`, { timeout: 15000 });
  await linksPage.waitForFunction((selector) => document.querySelector(selector)?.textContent
    .includes('Последний запуск по основному расписанию'), { timeout: 15000 }, dialog);
  await linksPage.evaluate(() => window.history.back());
  await linksPage.waitForFunction((url) => window.location.href === url, { timeout: 15000 }, accountUrl);
  await linksPage.reload({ waitUntil: 'domcontentloaded' });
  const period = `${dialog} select[aria-label="Период истории счёта"]`;
  await linksPage.waitForSelector(period, { timeout: 15000 });
  await linksPage.select(period, '7');
  // Загрузка графика меняет размеры карточки. Клавиатурная активация кнопки
  // проверяет закрытие независимо от положения липкой шапки.
  const closeButton = await linksPage.waitForSelector(
    `${dialog} header button::-p-text(Закрыть)`, { visible: true, timeout: 15000 },
  );
  await closeButton.press('Enter');
  try {
    await linksPage.waitForFunction((selector) => !document.querySelector(selector)
      && !new URLSearchParams(location.search).has('detail'), { timeout: 15000 }, dialog);
  } catch (error) {
    throw new Error('после кнопки «Закрыть» осталась карточка или параметр detail', { cause: error });
  }
} catch (error) {
  problems.push(`счета и роботы: ${error.message}`);
} finally {
  await linksPage.close();
}

const chartPage = await openPage();
try {
  await chartPage.goto(`${base}/charts`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await chartPage.waitForSelector('button[role="tab"]', { timeout: 15000 });
  await clickButton(chartPage, 'Свечи и индикаторы');
  const instrument = 'select[aria-label="Торговый инструмент графика"]';
  const canvas = '[aria-label="График свечей"] canvas';
  await chartPage.waitForFunction((selector) => [...(document.querySelector(selector)?.options ?? [])]
    .some((option) => option.value), { timeout: 15000 }, instrument);
  const symbol = await chartPage.$eval(instrument, (select) =>
    [...select.options].find((option) => option.value).value);
  await chartPage.select(instrument, symbol);
  const original = await chartPage.waitForSelector(canvas, { timeout: 15000 });
  await chartPage.$eval('[role="tabpanel"][data-state="active"] fieldset', (group) => {
    const layer = [...group.querySelectorAll('label')].find((label) =>
      label.textContent.trim() === 'Сделки роботов');
    layer.querySelector('input').click();
  });
  await chartPage.evaluate(() => new Promise((resolve) =>
    requestAnimationFrame(() => requestAnimationFrame(resolve))));
  if (!await original.evaluate((node) => node.isConnected)) {
    problems.push('график: смена слоя пересоздала холст и сбросила масштаб');
  }
  for (const label of ['Весь период', 'К последней свече']) {
    if (!await clickButton(chartPage, label)) problems.push(`график: нет кнопки «${label}»`);
  }
  await clickButton(chartPage, 'Заявки брокера');
  if (await chartPage.$(instrument)) {
    problems.push('график: настройки свечей видны во вкладке заявок');
  }
} catch (error) {
  problems.push(`график: ${error.message}`);
} finally {
  await chartPage.close();
}

for (const failingPath of ['/api/journal', '/api/cash-flows']) {
  const historyPage = await openPage(false);
  const failureMessage = 'Проверка отображения ошибки загрузки';
  try {
    await historyPage.setRequestInterception(true);
    historyPage.on('request', (req) => {
      const { pathname } = new URL(req.url());
      if (pathname !== '/api/journal' && pathname !== '/api/cash-flows') return req.continue();
      const failed = pathname === failingPath;
      const data = pathname === '/api/journal' ? [] : { items: [] };
      return req.respond({ status: failed ? 503 : 200, contentType: 'application/json',
        body: JSON.stringify(failed ? { detail: failureMessage } : data) });
    });
    await historyPage.goto(`${base}/history`, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await historyPage.waitForSelector('button[role="tab"]', { timeout: 15000 });
    const expected = [
      ['/api/journal', 'Сделки и заявки', 'Сделок по фильтру нет'],
      ['/api/cash-flows', 'Операции по счетам', 'Операций пока нет'],
      ['/api/cash-flows', 'История пересчёта лотности', 'Пересчётов пока не было'],
    ];
    for (const [path, tab, emptyMessage] of expected) {
      if (!await clickButton(historyPage, tab)) throw new Error(`нет вкладки «${tab}»`);
      const failed = path === failingPath;
      await historyPage.waitForFunction((shown, hidden) => {
        const panel = document.querySelector('[role="tabpanel"][data-state="active"]');
        return panel?.textContent.includes(shown) && !panel.textContent.includes(hidden);
      }, { timeout: 15000 }, failed ? failureMessage : emptyMessage, failed ? emptyMessage : failureMessage);
    }
    if (failingPath === '/api/cash-flows') {
      await historyPage.goto(`${base}/accounts`, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await historyPage.waitForSelector('button[role="tab"]', { timeout: 15000 });
      if (!await clickButton(historyPage, 'Операции')) throw new Error('нет вкладки операций по счетам');
      await historyPage.waitForFunction((message) => {
        const panel = document.querySelector('[role="tabpanel"][data-state="active"]');
        return panel?.textContent.includes(message) && !panel.textContent.includes('Операций пока нет');
      }, { timeout: 15000 }, failureMessage);
    }
  } catch (error) {
    problems.push(`история при сбое ${failingPath}: ${error.message}`);
  } finally {
    await historyPage.close();
  }
}

console.log(JSON.stringify({ results, problems }, null, 2));
await browser.close();
if (problems.length || results.some((row) => row.length < 100)) process.exitCode = 1;
