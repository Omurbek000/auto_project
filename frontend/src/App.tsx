import { lazy, Suspense } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AuthProvider } from '@/features/auth/AuthContext'
import { RequireAuth } from '@/features/auth/RequireAuth'
import { ToastProvider } from '@/components/Toast'
import { Spinner } from '@/components/ui'
import { MainLayout } from '@/layouts/Layouts'

const HomePage = lazy(() => import('@/pages/HomePage').then((m) => ({ default: m.HomePage })))
const LoginPage = lazy(() => import('@/pages/auth/LoginPage').then((m) => ({ default: m.LoginPage })))
const RegisterPage = lazy(() => import('@/pages/auth/RegisterPage').then((m) => ({ default: m.RegisterPage })))
const CarDetailPage = lazy(() => import('@/pages/CarDetailPage').then((m) => ({ default: m.CarDetailPage })))
const ProfilePage = lazy(() => import('@/pages/ProfilePage').then((m) => ({ default: m.ProfilePage })))
const RentalsPage = lazy(() => import('@/pages/RentalsPage').then((m) => ({ default: m.RentalsPage })))
const FavoritesPage = lazy(() => import('@/pages/FavoritesPage').then((m) => ({ default: m.FavoritesPage })))
const MyCarsPage = lazy(() => import('@/pages/MyCarsPage').then((m) => ({ default: m.MyCarsPage })))
const OwnerStatsPage = lazy(() => import('@/pages/OwnerStatsPage').then((m) => ({ default: m.OwnerStatsPage })))
const ChatsPage = lazy(() => import('@/pages/chat/ChatsPage').then((m) => ({ default: m.ChatsPage })))
const ChatPage = lazy(() => import('@/pages/chat/ChatPage').then((m) => ({ default: m.ChatPage })))
const ComplaintsPage = lazy(() => import('@/pages/ComplaintsPage').then((m) => ({ default: m.ComplaintsPage })))
const AdminDashboardPage = lazy(() => import('@/pages/admin/AdminDashboardPage').then((m) => ({ default: m.AdminDashboardPage })))
const AdminUsersPage = lazy(() => import('@/pages/admin/AdminUsersPage').then((m) => ({ default: m.AdminUsersPage })))
const AdminComplaintsPage = lazy(() => import('@/pages/admin/AdminComplaintsPage').then((m) => ({ default: m.AdminComplaintsPage })))
const AdminAuditPage = lazy(() => import('@/pages/admin/AdminAuditPage').then((m) => ({ default: m.AdminAuditPage })))

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <ToastProvider>
            <Suspense
              fallback={(
                <div style={{ display: 'flex', justifyContent: 'center', padding: '80px 20px' }}>
                  <Spinner label="Загрузка…" />
                </div>
              )}
            >
              <Routes>
                <Route element={<MainLayout />}>
                  <Route path="/" element={<HomePage />} />
                  <Route path="/car/:id" element={<CarDetailPage />} />

                  <Route path="/profile" element={<RequireAuth><ProfilePage /></RequireAuth>} />
                  <Route path="/rentals" element={<RequireAuth><RentalsPage /></RequireAuth>} />
                  <Route path="/favorites" element={<RequireAuth><FavoritesPage /></RequireAuth>} />
                  <Route path="/chat" element={<RequireAuth><ChatsPage /></RequireAuth>} />
                  <Route path="/chat/:id" element={<RequireAuth><ChatPage /></RequireAuth>} />
                  <Route path="/complaints" element={<RequireAuth><ComplaintsPage /></RequireAuth>} />

                  <Route path="/my-cars" element={<RequireAuth ownerOnly><MyCarsPage /></RequireAuth>} />
                  <Route path="/owner/stats" element={<RequireAuth ownerOnly><OwnerStatsPage /></RequireAuth>} />

                  <Route path="/admin/dashboard" element={<RequireAuth adminOnly><AdminDashboardPage /></RequireAuth>} />
                  <Route path="/admin/users" element={<RequireAuth adminOnly><AdminUsersPage /></RequireAuth>} />
                  <Route path="/admin/complaints" element={<RequireAuth adminOnly><AdminComplaintsPage /></RequireAuth>} />
                  <Route path="/admin/audit" element={<RequireAuth adminOnly><AdminAuditPage /></RequireAuth>} />
                </Route>

                <Route path="/login" element={<LoginPage />} />
                <Route path="/register" element={<RegisterPage />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
          </ToastProvider>
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
