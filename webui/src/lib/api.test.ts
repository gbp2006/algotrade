import { afterEach, describe, expect, it, vi } from 'vitest';
import { get } from './api';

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

  it('оставляет простой текст, если ответ не JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response(500, 'Internal Server Error')));
    await expect(get('/api/accounts')).rejects.toMatchObject({
      status: 500,
      message: 'Internal Server Error',
    });
  });
});
