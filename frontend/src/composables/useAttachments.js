import { createResource } from 'frappe-ui'

const pendingDeletionsMap = new Map()

export function useAttachments(doctype, docname) {
  const key = `${doctype}::${docname}`
  if (!pendingDeletionsMap.has(key)) {
    pendingDeletionsMap.set(key, new Set())
  }
  const pending = pendingDeletionsMap.get(key)

  function trackOldFile(oldValue, newValue) {
    if (isFileUrl(oldValue) && oldValue !== newValue) {
      pending.add(oldValue)
    }
  }

  function processPendingDeletions() {
    if (!pending.size) return
    pending.forEach((file_url) => deleteFileRecord(doctype, docname, file_url))
    pending.clear()
    pendingDeletionsMap.delete(key)
  }

  return { trackOldFile, processPendingDeletions }
}

// files stored in Amazon S3 are served through this endpoint (see crm/storage/s3.py)
export const S3_FILE_URL_PREFIX = '/api/method/crm.storage.api.download?key='

export function isFileUrl(v) {
  return (
    typeof v === 'string' &&
    (v.startsWith('/files/') ||
      v.startsWith('/private/files/') ||
      v.startsWith(S3_FILE_URL_PREFIX))
  )
}

function deleteFileRecord(doctype, docname, file_url) {
  createResource({
    url: 'crm.api.delete_attachment',
    params: { doctype, docname, file_url },
    auto: true,
    onError: (e) => console.error('Failed to delete file attachment', e),
  })
}
