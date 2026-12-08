import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { directoriesApi, type ShareLinkAccess, type ShareLinkTreeNode } from '@/api/directories.api'
import { getErrorMessage } from '@/api/client'

function formatBytes(value: number) {
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${Math.round(value / 1024)} KB`
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

function Tree({ node }: { node: ShareLinkTreeNode }) {
  return <li style={{ marginTop: '10px' }}>
    <strong>📁 {node.name}</strong>
    {node.documents.length > 0 && <ul style={{ margin: '6px 0 0 18px', color: '#475569' }}>
      {node.documents.map((doc) => <li key={doc.id}>📄 {doc.title} <span style={{ color: '#94a3b8' }}>({formatBytes(doc.file_size)})</span></li>)}
    </ul>}
    {node.children.length > 0 && <ul style={{ margin: '4px 0 0 18px' }}>{node.children.map((child) => <Tree key={child.id} node={child} />)}</ul>}
  </li>
}

export default function ShareLinkAccessPage() {
  const { token = '' } = useParams()
  const [password, setPassword] = useState('')
  const [data, setData] = useState<ShareLinkAccess | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = async (suppliedPassword?: string) => {
    setLoading(true); setError('')
    try { setData(await directoriesApi.accessShareLink(token, suppliedPassword)) }
    catch (err) { setError(getErrorMessage(err)) }
    finally { setLoading(false) }
  }
  useEffect(() => { void load() }, [token])

  const canZip = data?.share_link.allowed_actions.includes('download-zip')
  return <main style={{ maxWidth: '760px', margin: '48px auto', padding: '0 20px', fontFamily: 'DM Sans, sans-serif', color: '#1e293b' }}>
    <section style={{ background: '#fff', border: '1px solid #e2e8f0', borderRadius: '16px', padding: '28px', boxShadow: '0 8px 24px rgba(15,23,42,.06)' }}>
      <h1 style={{ margin: 0, fontSize: '1.4rem' }}>Shared directory</h1>
      {loading && <p style={{ color: '#64748b' }}>Opening shared content…</p>}
      {!loading && error && <form onSubmit={(event) => { event.preventDefault(); void load(password) }}>
        <p style={{ color: '#b91c1c' }}>{error}</p>
        <label style={{ display: 'block', fontSize: '.9rem', fontWeight: 600 }}>Password</label>
        <input autoFocus type="password" value={password} onChange={(event) => setPassword(event.target.value)} style={{ width: '100%', boxSizing: 'border-box', marginTop: '6px', padding: '10px', border: '1px solid #cbd5e1', borderRadius: '8px' }} />
        <button type="submit" style={{ marginTop: '12px', padding: '9px 14px', border: 0, borderRadius: '8px', color: '#fff', background: '#4f46e5', cursor: 'pointer' }}>Continue</button>
      </form>}
      {!loading && data && <>
        <p style={{ color: '#64748b' }}>{data.total_documents} documents · {formatBytes(data.total_size)}</p>
        {canZip && <button onClick={() => void directoriesApi.downloadShareLinkZip(token, password || undefined)} style={{ padding: '9px 14px', border: 0, borderRadius: '8px', color: '#fff', background: '#4f46e5', cursor: 'pointer' }}>Download ZIP</button>}
        <ul style={{ paddingLeft: '18px', marginTop: '18px' }}>{data.tree.map((node) => <Tree key={node.id} node={node} />)}</ul>
      </>}
    </section>
  </main>
}
