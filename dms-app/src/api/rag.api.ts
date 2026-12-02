import { apiClient } from './client';

export interface RagSource { document_id: number; document_title: string; file_name: string; chunk_index: number; source_page?: number; }
export interface RagQueryResponse { id: number; question: string; answer: string; sources: RagSource[]; created_at: string; }

export async function queryRag(question: string): Promise<RagQueryResponse> {
  const res = await apiClient.post('/rag/query', { question });
  return res.data;
}

export async function getRagHistory(): Promise<RagQueryResponse[]> {
  const res = await apiClient.get('/rag/history');
  return res.data;
}

export async function deleteRagHistory(id: number): Promise<void> {
  await apiClient.delete(`/rag/history/${id}`);
}
