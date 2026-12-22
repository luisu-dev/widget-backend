import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { API_BASE } from '../config'

export default function ChangePassword() {
  const navigate = useNavigate()
  const token = localStorage.getItem('zia_token') || ''
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    setError('')
    if (newPassword.length < 10) {
      setError('La contraseña debe tener al menos 10 caracteres.')
      return
    }
    if (newPassword !== confirmPassword) {
      setError('Las contraseñas no coinciden.')
      return
    }
    setLoading(true)
    try {
      const response = await fetch(`${API_BASE}/auth/change-password`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword })
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data?.detail?.message || data?.detail || 'No se pudo actualizar la contraseña.')
      navigate('/dashboard', { replace: true })
    } catch (err: any) {
      setError(err.message || 'Ocurrió un error.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <main className="min-h-screen flex items-center justify-center px-4 py-12" style={{ background: 'var(--md-background)' }}>
      <section className="w-full max-w-[440px] rounded-[24px] p-8" style={{ background: 'var(--md-surface-container)', boxShadow: 'var(--md-elevation-2)' }}>
        <h1 className="text-2xl font-bold mb-2" style={{ color: 'var(--md-on-surface)' }}>Protege tu cuenta</h1>
        <p className="text-sm mb-6" style={{ color: 'var(--md-on-surface-variant)' }}>Antes de entrar a Acid Dash, crea tu contraseña personal. La contraseña temporal dejará de funcionar.</p>
        <form onSubmit={submit} className="space-y-4">
          <div className="md-field"><label>Contraseña temporal</label><input type="password" autoComplete="current-password" required value={currentPassword} onChange={e => setCurrentPassword(e.target.value)} /></div>
          <div className="md-field"><label>Nueva contraseña</label><input type="password" autoComplete="new-password" minLength={10} required value={newPassword} onChange={e => setNewPassword(e.target.value)} /></div>
          <div className="md-field"><label>Confirmar nueva contraseña</label><input type="password" autoComplete="new-password" minLength={10} required value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)} /></div>
          {error && <p className="text-sm" style={{ color: 'var(--md-error)' }}>{error}</p>}
          <button type="submit" disabled={loading} className="md-btn-filled w-full py-3 disabled:opacity-50">{loading ? 'Guardando...' : 'Guardar contraseña y continuar'}</button>
        </form>
      </section>
    </main>
  )
}
