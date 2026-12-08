import { apiClient } from './client'
import type {
  Directory,
  DirectoryNode,
  DirectoryCreateRequest,
  DirectoryUpdateRequest,
  DirectoryMoveRequest,
} from '@/types/directory.types'

export type ShareLinkAction = 'view' | 'download' | 'download-zip'
export interface ShareLink {
  id: number; directory_id: number; company_id: number; created_by: number
  token_preview: string; expires_at: string | null; max_downloads: number | null
  download_count: number; is_active: boolean; label: string | null
  allowed_actions: ShareLinkAction[]; created_at: string; updated_at: string
  // Email notification fields (Spec 40 Addendum)
  email_sent_at?: string | null; email_sent_by?: number | null; email_recipient_count: number
}
export interface CreatedShareLink extends ShareLink { token: string }
export interface ShareLinkCreateRequest {
  expires_at?: string | null; max_downloads?: number | null; password?: string
  label?: string; allowed_actions?: ShareLinkAction[]
  // Email notification fields (Spec 40 Addendum)
  recipient_emails?: string[]; email_message?: string; send_email?: boolean
}
export interface ShareLinkEmailRequest {
  recipient_emails: string[];
  message?: string;
}
export interface ShareLinkEmailResponse {
  success: boolean;
  sent_count: number;
  total_recipients: number;
  failure_reason?: string | null;
  message?: string | null;
}
export interface ShareLinkTreeNode {
  id: number; name: string; description?: string | null; children: ShareLinkTreeNode[]
  documents: Array<{ id: number; title: string; file_name: string; file_type: string; mime_type: string; file_size: number; status: string; created_at: string }>
}
export interface ShareLinkAccess { share_link: ShareLink; tree: ShareLinkTreeNode[]; total_documents: number; total_size: number }

export const directoriesApi = {
  list: async (): Promise<Directory[]> => {
    const res = await apiClient.get<Directory[]>('/directories')
    return res.data
  },

  listByCategory: async (categoryId: number): Promise<Directory[]> => {
    const res = await apiClient.get<Directory[]>(`/directories/category/${categoryId}`)
    return res.data
  },

  listAll: async (): Promise<Directory[]> => {
    const res = await apiClient.get<Directory[]>('/directories')
    return res.data
  },

  getTree: async (categoryId: number): Promise<DirectoryNode[]> => {
    const res = await apiClient.get<DirectoryNode[]>(`/directories/category/${categoryId}/tree`)
    return res.data
  },

  get: async (id: number): Promise<Directory> => {
    const res = await apiClient.get<Directory>(`/directories/${id}`)
    return res.data
  },

  create: async (data: DirectoryCreateRequest): Promise<Directory> => {
    const res = await apiClient.post<Directory>('/directories', data)
    return res.data
  },

  update: async (id: number, data: DirectoryUpdateRequest): Promise<Directory> => {
    const res = await apiClient.patch<Directory>(`/directories/${id}`, data)
    return res.data
  },

  move: async (id: number, data: DirectoryMoveRequest): Promise<Directory> => {
    const res = await apiClient.patch<Directory>(`/directories/${id}/move`, data)
    return res.data
  },

  delete: async (id: number): Promise<void> => {
    await apiClient.delete(`/directories/${id}`)
  },

  downloadAsZip: async (id: number, directoryName: string): Promise<void> => {
    const res = await apiClient.get(`/directories/${id}/download-zip`, {
      responseType: 'blob',
    })
    const blob = res.data as Blob
    if (blob.type === 'application/json') {
      const text = await blob.text()
      const json = JSON.parse(text)
      throw new Error(json.detail || 'Download failed')
    }
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${directoryName}.zip`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  },

  createShareLink: async (directoryId: number, data: ShareLinkCreateRequest): Promise<CreatedShareLink> => {
    const res = await apiClient.post<CreatedShareLink>(`/directories/${directoryId}/share-links`, data)
    return res.data
  },

  listShareLinks: async (directoryId: number): Promise<ShareLink[]> => {
    const res = await apiClient.get<ShareLink[]>(`/directories/${directoryId}/share-links`)
    return res.data
  },

  revokeShareLink: async (directoryId: number, linkId: number): Promise<void> => {
    await apiClient.delete(`/directories/${directoryId}/share-links/${linkId}`)
  },

  accessShareLink: async (token: string, password?: string): Promise<ShareLinkAccess> => {
    const res = await apiClient.get<ShareLinkAccess>(`/share-links/${token}`, { params: password ? { password } : undefined })
    return res.data
  },

  downloadShareLinkZip: async (token: string, password?: string): Promise<void> => {
    const res = await apiClient.get(`/share-links/${token}/download-zip`, { params: password ? { password } : undefined, responseType: 'blob' })
    const url = URL.createObjectURL(res.data as Blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = 'shared-directory.zip'
    anchor.click()
    URL.revokeObjectURL(url)
  },

  // Spec 40 Addendum: Send share link by email
  sendShareLinkEmail: async (directoryId: number, linkId: number, data: ShareLinkEmailRequest): Promise<ShareLinkEmailResponse> => {
    const res = await apiClient.post<ShareLinkEmailResponse>(`/directories/${directoryId}/share-links/${linkId}/send-email`, data)
    return res.data
  },
}
