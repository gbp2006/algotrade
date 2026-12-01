import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, get } from './api';

const response = (status: number, text: string) => ({
  ok: false,
  status,
  statusText: 'Error',
  text: async () => text,
});

describe('ApiError', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('показывает detail ответа FastAPI, а не сырой JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      response(409, '{"detail":"Счёт 2115210 уже добавлен"}')));
    await expect(get('/api/accounts')).rejects.toMatchObject({
      status: 409,
      message: 'Счёт 2115210 уже добавлен',
    });
  });

  it('запрашивает реальные исполнения отдельным read-only вызовом', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, statusText: 'OK',
      json: async () => [{ id: 1, real_price: 12.337, commission: 1.14 }],
    });
    vi.stubGlobal('fetch', fetchMock);
    const rows = await api.tradeExecutions(30);
    expect(fetchMock).toHaveBeenCalledWith('/api/trades/executions?limit=30',
      expect.any(Object));
    expect(rows[0]?.real_price).toBe(12.337);
  });

  it('запрашивает копию журнала и возвращает её путь', async () => {
    const backup = { ok: true, backup: 'results/backup/trades.db' };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => backup,
    });
    vi.stubGlobal('fetch', fetchMock);
    await expect(api.journalBackup()).resolves.toEqual(backup);
    expect(fetchMock).toHaveBeenCalledWith('/api/journal/backup',
      expect.objectContaining({ method: 'POST' }));
  });

  it('регистрирует точный инструмент с датой начала истории', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, json: async () => ({ symbol: 'SiZ6@RTSX' }),
    });
    vi.stubGlobal('fetch', fetchMock);
    await api.addMarketInstrument('SiZ6@RTSX', '2021-01-01');
    expect(fetchMock).toHaveBeenCalledWith('/api/market-instruments',
      expect.objectContaining({
        method: 'POST', body: JSON.stringify({ symbol: 'SiZ6@RTSX', history_start: '2021-01-01' }),
      }));
  });

  it('отмечает алерты прочитанными и возвращает их списком', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, statusText: 'OK',
      json: async () => ({ items: [{ id: 'acc:1', detail: 'ошибка', at: '2026-11-30T12:00:00' }] }),
    });
    vi.stubGlobal('fetch', fetchMock);
    await api.ackAlerts([{ id: 'acc:1', detail: 'ошибка' }], ['acc:1']);
    expect(fetchMock).toHaveBeenCalledWith('/api/alerts/ack',
      expect.objectContaining({ method: 'POST',
        body: JSON.stringify({ items: [{ id: 'acc:1', detail: 'ошибка' }], active: ['acc:1'] }) }));
  });

  it('вызывает закрытие фонда денежного рынка', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, statusText: 'OK',
      json: async () => ({ ok: true, closed: 0 }),
    });
    vi.stubGlobal('fetch', fetchMock);
    await api.mmClose('fund-1');
    expect(fetchMock).toHaveBeenCalledWith('/api/money-market/fund-1/close',
      expect.objectContaining({ method: 'POST' }));
  });

  it('оставляет простой текст, если ответ не JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(500, 'Internal Server Error')));
    await expect(get('/api/accounts')).rejects.toMatchObject({
      status: 500,
      message: 'Internal Server Error',
    });
  });
});
