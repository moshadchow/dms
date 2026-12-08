import { Routes, Route, Navigate } from 'react-router-dom'
import { Suspense, lazy, Component, type ReactNode } from 'react'
import ProtectedRoute from '@/components/auth/ProtectedRoute'
import AppLayout from '@/components/layout/AppLayout'
import Spinner from '@/components/ui/Spinner'

const LoginPage     = lazy(() => import('@/pages/LoginPage'))
const AzureCallbackPage = lazy(() => import('@/pages/AzureCallbackPage'))
const DashboardPage = lazy(() => import('@/pages/DashboardPage'))
const DocumentsPage = lazy(() => import('@/pages/DocumentsPage'))
const MemoListPage = lazy(() => import('@/pages/MemoListPage'))
const MemoDraftPage = lazy(() => import('@/pages/MemoDraftPage'))
const MemoDetailPage = lazy(() => import('@/pages/MemoDetailPage'))
const AdminPage     = lazy(() => import('@/pages/AdminPage'))
const CompanyProfilePage = lazy(() => import('@/pages/CompanyProfilePage'))
const AuditTrailPage = lazy(() => import('@/pages/AuditTrailPage'))
const BackupsPage = lazy(() => import('@/pages/BackupsPage'))
const DbBackupsPage = lazy(() => import('@/pages/DbBackupsPage'))
const PendingApprovalPage = lazy(() => import('@/pages/PendingApprovalPage'))
const ApprovalHistoryPage = lazy(() => import('@/pages/ApprovalHistoryPage'))
const ForceChangePasswordPage = lazy(() => import('@/pages/ForceChangePasswordPage'))
const CorrespondenceListPage = lazy(() => import('@/pages/CorrespondenceListPage'))
const CorrespondenceCreatePage = lazy(() => import('@/pages/CorrespondenceCreatePage'))
const CorrespondenceDetailPage = lazy(() => import('@/pages/CorrespondenceDetailPage'))
const CorrespondenceEditPage = lazy(() => import('@/pages/CorrespondenceEditPage'))
const RagChatPage = lazy(() => import('@/pages/RagChatPage'))
const ShareLinkAccessPage = lazy(() => import('@/pages/ShareLinkAccessPage'))
const NotFoundPage  = lazy(() => import('@/pages/NotFoundPage'))
const ForbiddenPage = lazy(() => import('@/pages/ForbiddenPage'))

function PageLoader() {
  return (
    <div style={{ display: 'flex', height: '100vh', alignItems: 'center', justifyContent: 'center', backgroundColor: '#f8fafc' }}>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '12px' }}>
        <Spinner size="lg" />
        <p style={{ color: '#94a3b8', fontSize: '0.85rem' }}>Loading…</p>
      </div>
    </div>
  )
}

// ── Error Boundary ────────────────────────────────────────────────
interface EBState { hasError: boolean; message: string }
class ErrorBoundary extends Component<{ children: ReactNode }, EBState> {
  state: EBState = { hasError: false, message: '' }

  static getDerivedStateFromError(error: Error): EBState {
    return { hasError: true, message: error.message }
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ display: 'flex', height: '100vh', alignItems: 'center', justifyContent: 'center', backgroundColor: '#f8fafc', padding: '2rem' }}>
          <div style={{ textAlign: 'center', maxWidth: '400px' }}>
            <div style={{ width: '56px', height: '56px', backgroundColor: '#fef2f2', borderRadius: '14px', display: 'flex', alignItems: 'center', justifyContent: 'center', margin: '0 auto 1rem' }}>
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#ef4444" strokeWidth="2">
                <circle cx="12" cy="12" r="10"/>
                <line x1="12" y1="8" x2="12" y2="12"/>
                <line x1="12" y1="16" x2="12.01" y2="16"/>
              </svg>
            </div>
            <h2 style={{ fontWeight: 700, color: '#1e293b', margin: '0 0 0.5rem' }}>Something went wrong</h2>
            <p style={{ color: '#94a3b8', fontSize: '0.875rem', margin: '0 0 1.5rem' }}>{this.state.message}</p>
            <button
              onClick={() => window.location.reload()}
              style={{ padding: '8px 18px', backgroundColor: '#1e293b', color: '#fff', border: 'none', borderRadius: '8px', fontSize: '0.875rem', fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit' }}
            >
              Reload page
            </button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

// ── App ───────────────────────────────────────────────────────────
export default function App() {
  return (
    <ErrorBoundary>
      <Suspense fallback={<PageLoader />}>
        <Routes>
          {/* Public */}
          <Route path="/login"           element={<LoginPage />} />
          <Route path="/auth/callback"   element={<AzureCallbackPage />} />
          <Route path="/forbidden"       element={<ForbiddenPage />} />
          <Route path="/share/:token"    element={<ShareLinkAccessPage />} />

          {/* Authenticated */}
          <Route element={<ProtectedRoute />}>
            <Route element={<AppLayout />}>
              <Route index                        element={<Navigate to="/dashboard" replace />} />
              <Route path="/dashboard"            element={<DashboardPage />} />
              <Route path="/force-change-password" element={<ForceChangePasswordPage />} />
              <Route path="/directory/:directoryId" element={<DocumentsPage />} />
              <Route path="/search" element={<DocumentsPage />} />
              <Route path="/admin"                element={<AdminPage />} />
              <Route path="/admin/company-profile" element={<CompanyProfilePage />} />
              <Route path="/admin/audit-trail"    element={<AuditTrailPage />} />
              <Route path="/admin/backups"        element={<BackupsPage />} />
              <Route path="/admin/db-backups"     element={<DbBackupsPage />} />
              <Route path="/approvals/pending"    element={<PendingApprovalPage />} />
              <Route path="/approvals/history"    element={<ApprovalHistoryPage />} />
              <Route path="/correspondence"         element={<CorrespondenceListPage />} />
              <Route path="/correspondence/new"      element={<CorrespondenceCreatePage />} />
              <Route path="/correspondence/:id"      element={<CorrespondenceDetailPage />} />
              <Route path="/correspondence/:id/edit" element={<CorrespondenceEditPage />} />
              <Route path="/memos"           element={<MemoListPage />} />
              <Route path="/memos/new"       element={<MemoDraftPage key="new" />} />
              <Route path="/memos/:id"       element={<MemoDetailPage />} />
              <Route path="/rag" element={<RagChatPage />} />
            </Route>
          </Route>

          {/* Catch-all */}
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </Suspense>
    </ErrorBoundary>
  )
}
