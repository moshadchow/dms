import React, { useState } from 'react';
import { queryRag } from '../api/rag.api';
import type { RagQueryResponse, RagSource } from '../api/rag.api';

interface Message {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  sources?: RagSource[];
  error?: string;
}

const EXAMPLES = [
  'What is the leave policy?',
  'Summarize the finance procedures.',
  'Which documents mention retention requirements?',
];

const styles: Record<string, React.CSSProperties> = {
  page: { display: 'flex', justifyContent: 'center', padding: '24px', height: 'calc(100vh - 64px)', boxSizing: 'border-box', background: 'var(--bg)' },
  panel: { width: '100%', maxWidth: 920, display: 'flex', flexDirection: 'column', background: 'var(--surface)', border: '1px solid var(--border-soft)', borderRadius: 16, boxShadow: '0 10px 30px rgba(15,23,42,0.08)', overflow: 'hidden' },
  header: { display: 'flex', alignItems: 'center', gap: 14, padding: '20px 24px', borderBottom: '1px solid var(--border-soft)' },
  icon: { width: 44, height: 44, borderRadius: 12, background: 'var(--primary-soft)', color: 'var(--primary)', display: 'flex', alignItems: 'center', justifyContent: 'center' },
  title: { margin: 0, fontSize: 20, fontWeight: 700, color: 'var(--text)' },
  subtitle: { margin: '2px 0 0', fontSize: 13, color: 'var(--text-secondary)' },
  messages: { flex: 1, overflowY: 'auto', padding: 24, display: 'flex', flexDirection: 'column', gap: 16 },
  empty: { flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 16, textAlign: 'center' },
  emptyTitle: { fontSize: 16, fontWeight: 600, color: 'var(--text)' },
  emptyText: { fontSize: 13, color: 'var(--text-secondary)' },
  prompt: { border: '1px solid var(--border-soft)', background: 'var(--surface-2)', borderRadius: 999, padding: '10px 16px', fontSize: 13, color: 'var(--text)', cursor: 'pointer' },
  row: { display: 'flex' },
  rowUser: { justifyContent: 'flex-end' },
  rowAssistant: { justifyContent: 'flex-start' },
  bubbleUser: { maxWidth: '78%', background: 'var(--primary)', color: '#fff', borderRadius: 16, padding: '12px 16px', fontSize: 14, lineHeight: 1.5, boxShadow: '0 4px 12px rgba(13,148,136,0.25)' },
  bubbleAssistant: { maxWidth: '78%', background: 'var(--primary-soft)', color: 'var(--text)', borderRadius: 16, padding: '12px 16px', fontSize: 14, lineHeight: 1.5, border: '1px solid var(--border)' },
  errorCard: { maxWidth: '78%', background: 'var(--danger-bg)', border: '1px solid #fecaca', borderRadius: 16, padding: '12px 16px', color: '#991b1b', fontSize: 14 },
  retryBtn: { marginTop: 8, background: 'transparent', border: '1px solid #fca5a5', color: '#991b1b', borderRadius: 8, padding: '6px 12px', fontSize: 13, cursor: 'pointer', fontWeight: 600 },
  sources: { marginTop: 10, display: 'flex', flexWrap: 'wrap', gap: 8 },
  chip: { display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 10px', borderRadius: 999, background: '#fff', border: '1px solid var(--border)', color: 'var(--primary)', fontSize: 12, textDecoration: 'none' },
  thinking: { maxWidth: '78%', background: 'var(--primary-soft)', color: 'var(--text-secondary)', borderRadius: 16, padding: '12px 16px', fontSize: 14 },
  composer: { borderTop: '1px solid var(--border-soft)', padding: 16, background: 'var(--surface)' },
  composerRow: { display: 'flex', alignItems: 'flex-end', gap: 12 },
  textarea: { flex: 1, minHeight: 56, resize: 'none', borderRadius: 14, border: '1px solid var(--border-soft)', padding: '14px 16px', fontSize: 14, lineHeight: 1.5, outline: 'none', background: 'var(--surface-2)', color: 'var(--text)', boxSizing: 'border-box', fontFamily: 'inherit' },
  sendBtn: { width: 48, height: 48, borderRadius: 14, border: 'none', background: 'var(--primary)', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', flexShrink: 0 },
  sendBtnDisabled: { opacity: 0.5, cursor: 'not-allowed' },
  privacy: { marginTop: 8, fontSize: 11, color: 'var(--text-tertiary)' },
  globalError: { margin: '0 16px 12px', padding: '10px 14px', borderRadius: 12, background: 'var(--danger-bg)', color: '#991b1b', fontSize: 13, border: '1px solid #fecaca' },
};

export default function RagChatPage() {
  const [question, setQuestion] = useState('');
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const send = async (q?: string) => {
    const text = (q ?? question).trim();
    if (!text || loading) return;
    setQuestion('');
    setError('');
    const userMsg: Message = { id: `u-${crypto.randomUUID()}`, role: 'user', text };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);
    try {
      const res: RagQueryResponse = await queryRag(text);
      setMessages((prev) => [...prev, { id: String(res.id), role: 'assistant', text: res.answer, sources: res.sources }]);
    } catch {
      setError('Unable to complete request');
      setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: 'assistant', text: '', error: 'Unable to complete request' }]);
    } finally {
      setLoading(false);
    }
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  const retry = (text: string) => send(text);

  return (
    <div style={styles.page}>
      <div style={styles.panel}>
        <header style={styles.header}>
          <div style={styles.icon}>
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            </svg>
          </div>
          <div>
            <h1 style={styles.title}>RAG Chat</h1>
            <p style={styles.subtitle}>Get answers grounded in documents you are authorized to access.</p>
          </div>
        </header>

        <div style={styles.messages}>
          {messages.length === 0 && (
            <div style={styles.empty}>
              <div style={styles.emptyTitle}>Ask a question to get started</div>
              <div style={styles.emptyText}>Answers use only documents you can access.</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, justifyContent: 'center' }}>
                {EXAMPLES.map((ex) => (
                  <button key={ex} type="button" style={styles.prompt} onClick={() => send(ex)}>
                    {ex}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => {
            if (m.role === 'assistant' && m.error) {
            return (
                <div key={m.id} style={{ ...styles.row, ...styles.rowAssistant }}>
                  <div style={styles.errorCard}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontWeight: 600 }}>
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                        <circle cx="12" cy="12" r="10" />
                        <line x1="12" y1="8" x2="12" y2="12" />
                        <line x1="12" y1="16" x2="12.01" y2="16" />
                      </svg>
                      Unable to complete request
                    </div>
                    <button type="button" style={styles.retryBtn} onClick={() => retry(m.text || '')}>
                      Try again
                    </button>
                  </div>
                </div>
              );
            }
            return (
              <div key={m.id} style={{ ...styles.row, ...(m.role === 'user' ? styles.rowUser : styles.rowAssistant) }}>
                <div style={m.role === 'user' ? styles.bubbleUser : styles.bubbleAssistant}>
                  <div style={{ whiteSpace: 'pre-wrap' }}>{m.text}</div>
                  {m.role === 'assistant' && m.sources && m.sources.length > 0 && (
                    <div style={styles.sources}>
                      {m.sources.map((s, idx) => (
                        <a key={`${s.document_id}-${idx}`} href={`/documents/${s.document_id}`} style={styles.chip}>
                          <span style={{ fontWeight: 600 }}>{s.document_title || s.file_name}</span>
                          <span style={{ opacity: 0.8 }}>{s.source_page ? `p.${s.source_page}` : `chunk ${s.chunk_index}`}</span>
                        </a>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })}

          {loading && (
            <div style={{ ...styles.row, ...styles.rowAssistant }}>
              <div style={styles.thinking}>Thinking…</div>
            </div>
          )}
        </div>

        {error && <div style={styles.globalError}>{error}</div>}

        <div style={styles.composer}>
          <div style={styles.composerRow}>
            <textarea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Ask a question about documents you can access…"
              rows={3}
              style={styles.textarea}
            />
            <button
              type="button"
              onClick={() => send()}
              disabled={!question.trim() || loading}
              style={{ ...styles.sendBtn, ...((!question.trim() || loading) ? styles.sendBtnDisabled : {}) }}
              aria-label="Send"
            >
              {loading ? (
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" style={{ animation: 'spin 1s linear infinite' }}>
                  <circle cx="12" cy="12" r="10" strokeOpacity="0.25" />
                  <path d="M4 12a8 8 0 018-8" />
                </svg>
              ) : (
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <line x1="22" y1="2" x2="11" y2="13" />
                  <polygon points="22 2 15 22 11 13 2 9 22 2" />
                </svg>
              )}
            </button>
          </div>
          <div style={styles.privacy}>Answers use only documents you can access.</div>
        </div>
      </div>
    </div>
  );
}
