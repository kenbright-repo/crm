import { describe, expect, it, vi } from 'vitest'

vi.mock('frappe-ui', () => ({ createResource: vi.fn() }))

const { isFileUrl, S3_FILE_URL_PREFIX } = await import(
  '@/composables/useAttachments.js'
)

describe('isFileUrl', () => {
  it('recognises local public and private files', () => {
    expect(isFileUrl('/files/logo.png')).toBe(true)
    expect(isFileUrl('/private/files/contract.pdf')).toBe(true)
  })

  it('recognises files stored in S3', () => {
    expect(
      isFileUrl(
        `${S3_FILE_URL_PREFIX}crm/site/private/files/ab12/contract.pdf`,
      ),
    ).toBe(true)
  })

  it('ignores other urls and values', () => {
    expect(isFileUrl('https://example.com/files/x.png')).toBe(false)
    expect(isFileUrl('/api/method/crm.api.other?key=x')).toBe(false)
    expect(isFileUrl('')).toBe(false)
    expect(isFileUrl(null)).toBe(false)
  })
})
