import { apiClient } from './client'
import type {
  Directory,
  DirectoryNode,
  DirectoryCreateRequest,
  DirectoryUpdateRequest,
  DirectoryMoveRequest,
} from '@/types/directory.types'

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
}
