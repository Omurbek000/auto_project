import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios, { AxiosError, type AxiosAdapter } from 'axios'
import client, { API_URL, apiErrorText, mediaUrl, setUnauthorizedHandler, tokenStore } from './client'

describe('mediaUrl', () => {
  it('возвращает пустую строку для пустого пути', () => {
    expect(mediaUrl(null)).toBe('')
    expect(mediaUrl(undefined)).toBe('')
    expect(mediaUrl('')).toBe('')
  })

  it('оставляет абсолютные http(s)-ссылки без изменений', () => {
    expect(mediaUrl('https://cdn.example.com/a.jpg')).toBe('https://cdn.example.com/a.jpg')
    expect(mediaUrl('http://cdn.example.com/a.jpg')).toBe('http://cdn.example.com/a.jpg')
  })

  it('добавляет API_URL к относительному пути', () => {
    expect(mediaUrl('/media/a.jpg')).toBe(`${API_URL}/media/a.jpg`)
    expect(mediaUrl('media/a.jpg')).toBe(`${API_URL}/media/a.jpg`)
  })
})

describe('apiErrorText', () => {
  const axiosError = (data: unknown, status?: number) => ({
    isAxiosError: true,
    response: status === undefined && data === undefined ? undefined : { status, data },
    message: 'Request failed',
  }) as AxiosError

  it('возвращает detail строкой', () => {
    expect(apiErrorText(axiosError({ detail: 'Неверный код' }, 400))).toBe('Неверный код')
  })

  it('сериализует объектный detail', () => {
    expect(apiErrorText(axiosError({ detail: { code: 'bad' } }, 400))).toBe(
      JSON.stringify({ code: 'bad' }),
    )
  })

  it('собирает ошибки по полям', () => {
    expect(
      apiErrorText(axiosError({ email: ['Уже занят'], password: ['Слишком простой'] }, 400)),
    ).toBe('email: Уже занят; password: Слишком простой')
  })

  it('игнорирует non_field_errors, если есть ошибки полей', () => {
    expect(
      apiErrorText(axiosError({ non_field_errors: ['Общая'], username: ['Занят'] }, 400)),
    ).toBe('username: Занят')
  })

  it('возвращает сообщение для 401 без данных', () => {
    expect(apiErrorText(axiosError(undefined, 401))).toBe('Сессия истекла, войдите заново')
  })

  it('возвращает сообщение при отсутствии соединения', () => {
    expect(apiErrorText(axiosError(undefined))).toBe('Нет соединения с сервером')
  })

  it('возвращает message обычной ошибки', () => {
    expect(apiErrorText(new Error('boom'))).toBe('boom')
  })

  it('возвращает запасной текст для неизвестной ошибки', () => {
    expect(apiErrorText('oops')).toBe('Произошла ошибка')
  })
})

describe('tokenStore', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('сохраняет, читает и очищает токены', () => {
    tokenStore.set('access-1', 'refresh-1')
    expect(tokenStore.getAccess()).toBe('access-1')
    expect(tokenStore.getRefresh()).toBe('refresh-1')
    tokenStore.setAccess('access-2')
    expect(tokenStore.getAccess()).toBe('access-2')
    tokenStore.clear()
    expect(tokenStore.getAccess()).toBeNull()
    expect(tokenStore.getRefresh()).toBeNull()
  })
})

describe('client interceptors', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
    setUnauthorizedHandler(null)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    setUnauthorizedHandler(null)
  })

  it('добавляет Authorization из tokenStore', async () => {
    tokenStore.set('access-1', 'refresh-1')
    let authHeader: unknown
    const adapter: AxiosAdapter = async (config) => {
      authHeader = config.headers.Authorization
      return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
    }
    await client.get('/ping', { adapter })
    expect(authHeader).toBe('Bearer access-1')
  })

  it('обновляет access и ротирует refresh при 401 и повторяет запрос', async () => {
    tokenStore.set('old-access', 'old-refresh')
    const calls: unknown[] = []
    const adapter: AxiosAdapter = async (config) => {
      calls.push(config.headers.Authorization)
      if (calls.length === 1) {
        throw new AxiosError('Unauthorized', 'ERR_BAD_REQUEST', config, undefined, {
          data: {},
          status: 401,
          statusText: 'Unauthorized',
          headers: {},
          config,
        })
      }
      return { data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config }
    }
    const postSpy = vi
      .spyOn(axios, 'post')
      .mockResolvedValue({ data: { access: 'new-access', refresh: 'new-refresh' } })

    const response = await client.get('/protected', { adapter })

    expect(response.data).toEqual({ ok: true })
    expect(calls).toHaveLength(2)
    expect(calls[0]).toBe('Bearer old-access')
    expect(calls[1]).toBe('Bearer new-access')
    expect(postSpy).toHaveBeenCalledWith(`${API_URL}/token/refresh/`, { refresh: 'old-refresh' })
    expect(tokenStore.getAccess()).toBe('new-access')
    expect(tokenStore.getRefresh()).toBe('new-refresh')
  })

  it('очищает токены и вызывает обработчик при неудачном обновлении', async () => {
    tokenStore.set('old-access', 'old-refresh')
    const onUnauthorized = vi.fn()
    setUnauthorizedHandler(onUnauthorized)
    const adapter: AxiosAdapter = async (config) => {
      throw new AxiosError('Unauthorized', 'ERR_BAD_REQUEST', config, undefined, {
        data: {},
        status: 401,
        statusText: 'Unauthorized',
        headers: {},
        config,
      })
    }
    vi.spyOn(axios, 'post').mockRejectedValue(new Error('refresh failed'))

    await expect(client.get('/protected', { adapter })).rejects.toBeTruthy()
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(tokenStore.getAccess()).toBeNull()
    expect(tokenStore.getRefresh()).toBeNull()
  })
})
