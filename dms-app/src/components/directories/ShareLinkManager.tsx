import { useEffect, useState } from 'react'
import { toast } from 'react-hot-toast'
import { directoriesApi, type ShareLink, type ShareLinkAction, type ShareLinkEmailRequest } from '@/api/directories.api'
import { getErrorMessage } from '@/api/client'

interface SendEmailModalProps {
  isOpen: boolean
  onClose: () => void
  directoryId: number
  linkId: number
  linkLabel?: string
  onSent: () => void
}

function SendEmailModal({ isOpen, onClose, directoryId, linkId, linkLabel, onSent }: SendEmailModalProps) {
  const [recipients, setRecipients] = useState('')
  const [message, setMessage] = useState('')
  const [loading, setLoading] = useState(false)

  if (!isOpen) return null

  const handleSend = async () => {
    if (!recipients.trim()) {
      toast.error('Please enter at least one recipient email')
      return
    }

    setLoading(true)
    try {
      const payload: ShareLinkEmailRequest = {
        recipient_emails: recipients.split(',').map(e => e.trim()).filter(e => e),
        message: message || undefined,
      }

      const result = await directoriesApi.sendShareLinkEmail(directoryId, linkId, payload)

      if (result.success) {
        toast.success(`Link emailed to ${result.sent_count} recipient(s)`)
        onSent()
        onClose()
      } else {
        toast.error(result.failure_reason || 'Email sending failed')
      }
    } catch (err) {
      toast.error(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{
      position: 'fixed',
      inset: 0,
      zIndex: 100,
      background: 'rgba(0,0,0,0.5)',
      display: 'flex',
      placeItems: 'center',
    }}>
      <div style={{
        width: 'min(420px, 100%)',
        background: 'var(--surface)',
        borderRadius: '14px',
        padding: '20px',
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px' }}>
          <h3 style={{ margin: 0 }}>Send "{linkLabel || 'Share Link'}" by Email</h3>
          <button onClick={onClose} className="btn btn-ghost btn-sm">✕</button>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
          <div>
            <label style={{ display: 'block', fontSize: '.85rem', fontWeight: 600, marginBottom: '4px' }}>
              Recipient emails
            </label>
            <input
              type="text"
              placeholder="partner@example.com, client@example.com"
              value={recipients}
              onChange={(e) => setRecipients(e.target.value)}
              className="input"
            />
          </div>

          <div>
            <label style={{ display: 'block', fontSize: '.85rem', fontWeight: 600, marginBottom: '4px' }}>
              Personal message (optional)
            </label>
            <textarea
              rows={3}
              maxLength={1000}
              placeholder="Please review these files before Friday..."
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              className="input"
            />
            <div style={{ fontSize: '.7rem', color: 'var(--text-tertiary)', marginTop: '4px' }}>
              {message.length}/1000 characters
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', gap: '8px', marginTop: '24px' }}>
          <button onClick={onClose} className="btn btn-ghost" style={{ flex: 1 }}>
            Cancel
          </button>
          <button onClick={handleSend} disabled={loading} className="btn btn-primary" style={{ flex: 1 }}>
            {loading ? 'Sending…' : 'Send Email'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default function ShareLinkManager({ directoryId, onClose }: { directoryId: number; onClose: () => void }) {
  const [links, setLinks] = useState<ShareLink[]>([])
  const [label, setLabel] = useState('')
  const [password, setPassword] = useState('')
  const [expiresAt, setExpiresAt] = useState('')
  const [maxDownloads, setMaxDownloads] = useState('')
  const [zip, setZip] = useState(true)
  const [sendEmail, setSendEmail] = useState(false)
  const [emailRecipients, setEmailRecipients] = useState('')
  const [emailMessage, setEmailMessage] = useState('')
  const [loading, setLoading] = useState(false)

  // Modal state for sending email to existing links
  const [sendModalOpen, setSendModalOpen] = useState(false)
  const [selectedLinkId, setSelectedLinkId] = useState<number | null>(null)
  const [selectedLinkLabel, setSelectedLinkLabel] = useState('')

  const load = async () => {
    try {
      setLinks(await directoriesApi.listShareLinks(directoryId))
    } catch (err) {
      toast.error(getErrorMessage(err))
    }
  }
  useEffect(() => { void load() }, [directoryId])

  const create = async (event: React.FormEvent) => {
    event.preventDefault()
    setLoading(true)
    try {
      const actions: ShareLinkAction[] = ['view']; if (zip) actions.push('download-zip')

      // Build the request payload
      const createPayload: any = {
        label: label || undefined,
        password: password || undefined,
        expires_at: expiresAt || null,
        max_downloads: maxDownloads ? Number(maxDownloads) : null,
        allowed_actions: actions,
      }

      // Add email fields if send_email is checked
      if (sendEmail && emailRecipients.trim()) {
        const recipientList = emailRecipients.split(',').map(e => e.trim()).filter(e => e)
        if (recipientList.length > 0) {
          createPayload.recipient_emails = recipientList
          createPayload.email_message = emailMessage || undefined
          createPayload.send_email = true
        } else {
          toast.error('Please enter at least one recipient email')
          setLoading(false)
          return
        }
      }

      const link = await directoriesApi.createShareLink(directoryId, createPayload)

      // Always show the token (even if email was sent)
      await navigator.clipboard?.writeText(`${window.location.origin}/share/${link.token}`)

      toast.success('Link created' + (link.email_sent_at ? ' and emailed' : ' and copied'))
      setLabel('')
      setPassword('')
      setExpiresAt('')
      setMaxDownloads('')
      setEmailRecipients('')
      setEmailMessage('')
      setSendEmail(false)
      await load()
    } catch (err) {
      toast.error(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  const handleSendByEmailClick = (link: ShareLink) => {
    setSelectedLinkId(link.id)
    setSelectedLinkLabel(link.label)
    setSendModalOpen(true)
  }

  const handleSendModalClose = () => {
    setSendModalOpen(false)
    setSelectedLinkId(null)
    setSelectedLinkLabel('')
    setEmailRecipients('')
    setEmailMessage('')
  }

  return <div style={{ position: 'fixed', inset: 0, zIndex: 70, background: 'rgba(15,23,42,.38)', display: 'grid', placeItems: 'center', padding: '16px' }}>
    <section style={{ width: 'min(620px, 100%)', maxHeight: '90vh', overflow: 'auto', background: 'var(--surface)', borderRadius: '14px', padding: '20px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: '12px' }}><h2 style={{ margin: 0 }}>Share links</h2><button onClick={onClose} className="btn btn-ghost">Close</button></div>

      <form onSubmit={create} style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px', marginTop: '16px' }}>
        <input className="input" placeholder="Label (optional)" value={label} onChange={(e) => setLabel(e.target.value)} />
        <input className="input" type="password" placeholder="Password (optional)" value={password} onChange={(e) => setPassword(e.target.value)} />
        <input className="input" type="datetime-local" value={expiresAt} onChange={(e) => setExpiresAt(e.target.value)} />
        <input className="input" type="number" min="1" placeholder="Download limit" value={maxDownloads} onChange={(e) => setMaxDownloads(e.target.value)} />
        <label style={{ fontSize: '.85rem' }}><input type="checkbox" checked={zip} onChange={(e) => setZip(e.target.checked)} /> Allow ZIP download</label>

        {/* Email options */}
        <label style={{ fontSize: '.85rem', gridColumn: '1 / -1' }}>
          <input type="checkbox" checked={sendEmail} onChange={(e) => setSendEmail(e.target.checked)} />
          Send email after creating
        </label>
        {sendEmail && (
          <>
            <div style={{ gridColumn: '1 / -1' }}>
              <label className="input w-full" style={{ marginBottom: '8px' }}>
                <span>Recipient emails (comma-separated)</span>
                <input
                  type="text"
                  placeholder="partner@example.com, client@example.com"
                  value={emailRecipients}
                  onChange={(e) => setEmailRecipients(e.target.value)}
                />
              </label>
            </div>
            <div style={{ gridColumn: '1 / -1' }}>
              <label className="input w-full" style={{ marginBottom: '8px' }}>
                <span>Personal message (optional, max 1000 chars)</span>
                <textarea
                  rows={2}
                  maxLength={1000}
                  placeholder="Please review these files before Friday..."
                  value={emailMessage}
                  onChange={(e) => setEmailMessage(e.target.value)}
                />
              </label>
            </div>
          </>
        )}

        <button disabled={loading} className="btn btn-primary" style={{ gridColumn: '1 / -1' }}>
          {loading ? 'Creating…' : 'Create share link'}
        </button>
      </form>

      {/* Email status display */}
      {links.length > 0 && (
        <div style={{ marginTop: '24px', padding: '12px', background: '#f8fafc', borderRadius: '8px' }}>
          <h3 style={{ margin: '0 0 8px 0', fontSize: '0.9rem' }}>Delivery Status</h3>
          {links.map((link) => (
            <div key={link.id} style={{ fontSize: '.85rem', marginBottom: '8px' }}>
              <strong>{link.label || `Link ••••${link.token_preview}`}</strong>
              {link.email_sent_at && (
                <span style={{ color: '#64748b', marginLeft: '8px' }}>
                  • Emailed {link.email_recipient_count || 0} recipient(s) on{' '}
                  {new Date(link.email_sent_at).toLocaleString()}
                </span>
              )}
            </div>
          ))}
        </div>
      )}

      <div style={{ marginTop: '20px' }}>{links.length === 0 ? <p style={{ color: 'var(--text-tertiary)' }}>No links created yet.</p> : links.map((link) => <div key={link.id} style={{ display: 'flex', gap: '10px', alignItems: 'center', padding: '10px 0', borderTop: '1px solid var(--border)' }}>
        <div style={{ flex: 1 }}>
          <strong>{link.label || `Link ••••${link.token_preview}`}</strong>
          <div style={{ fontSize: '.78rem', color: 'var(--text-tertiary)' }}>
            {link.is_active ? 'Active' : 'Revoked'} · {link.download_count}{link.max_downloads ? `/${link.max_downloads}` : ''} downloads
            {link.email_sent_at && <><br />Emailed {link.email_recipient_count} recipient(s)</>}
          </div>
        </div>

        {/* Send by email action */}
        {link.is_active && (
          <button
            className="btn btn-secondary"
            onClick={() => handleSendByEmailClick(link)}
          >
            Send by email
          </button>
        )}

        {/* Revoke action */}
        {link.is_active && (
          <button className="btn btn-secondary" onClick={async () => {
            try {
              await directoriesApi.revokeShareLink(directoryId, link.id)
              toast.success('Link revoked')
              await load()
            } catch (err) {
              toast.error(getErrorMessage(err))
            }
          }}>
            Revoke
          </button>
        )}
      </div>)}</div>

      {/* Send Email Modal */}
      <SendEmailModal
        isOpen={sendModalOpen}
        onClose={handleSendModalClose}
        directoryId={directoryId}
        linkId={selectedLinkId}
        linkLabel={selectedLinkLabel}
        onSent={load}
      />
    </section>
  </div>
}