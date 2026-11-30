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

  it('оставляет простой текст, если ответ не JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(500, 'Internal Server Error')));
    await expect(get('/api/accounts')).rejects.toMatchObject({
      status: 500,
      message: 'Internal Server Error',
    });
  });
});
