import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import FacebookConnect from '../components/dashboard/FacebookConnect'
import Integrations from '../components/Integrations'
import WhatsAppCloudConnect from '../components/WhatsAppCloudConnect'
import { API_BASE } from '../config'

type OnboardingData = {
  business_name: string
  assistant_tone: string
  contact_email: string
  contact_phone: string
  notification_phone: string
  whatsapp_business_phone: string
  website_type: 'existing' | 'build_with_acidia' | 'later'
  website_url: string
}

const initialData: OnboardingData = {
  business_name: '',
  assistant_tone: 'Cálido y profesional',
  contact_email: '',
  contact_phone: '',
  notification_phone: '',
  whatsapp_business_phone: '',
  website_type: 'later',
  website_url: '',
}

export default function Onboarding() {
  const navigate = useNavigate()
  const token = localStorage.getItem('zia_token') || ''
  const [step, setStep] = useState(0)
  const [planKey, setPlanKey] = useState<'starter_web' | 'ecommerce' | 'founders'>('starter_web')
  const [data, setData] = useState<OnboardingData>(initialData)
  const [tenantSlug, setTenantSlug] = useState('')
  const [googleLoading, setGoogleLoading] = useState(false)
  const [stripeLoading, setStripeLoading] = useState(false)
  const [connectionError, setConnectionError] = useState('')
  const [useContactForNotifications, setUseContactForNotifications] = useState(false)
  const [useContactForWhatsapp, setUseContactForWhatsapp] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!token) { navigate('/login', { replace: true }); return }
    fetch(`${API_BASE}/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
      .then(async response => {
        const profile = await response.json()
        if (!response.ok) throw new Error('No se pudo cargar tu cuenta.')
        if (profile.onboarding_complete || profile.is_acidia_admin || profile.user?.role === 'admin') { navigate('/dashboard', { replace: true }); return }
        const saved = profile.onboarding || {}
        setTenantSlug(profile.tenant?.slug || profile.tenant_slug || '')
        setPlanKey(profile.plan === 'ecommerce' ? 'ecommerce' : profile.plan === 'founders' ? 'founders' : 'starter_web')
        setData(prev => ({ ...prev, ...saved, contact_email: saved.contact_email || profile.user?.email || '' }))
        setUseContactForNotifications(Boolean(saved.contact_phone && saved.notification_phone === saved.contact_phone))
        setUseContactForWhatsapp(Boolean(saved.contact_phone && saved.whatsapp_business_phone === saved.contact_phone))
        setStep(Number(profile.onboarding_step || 0))
      })
      .catch(err => setError(err.message || 'Ocurrió un error.'))
      .finally(() => setLoading(false))
  }, [])

  const save = async (nextStep: number, completed = false) => {
    setSaving(true)
    setError('')
    try {
      const response = await fetch(`${API_BASE}/auth/onboarding`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ ...data, step: nextStep, completed })
      })
      const result = await response.json().catch(() => ({}))
      if (!response.ok) {
        const detail = typeof result?.detail === 'string' ? result.detail : ''
        if (response.status === 404 && detail === 'Not Found') {
          throw new Error('El backend de staging no reconoce /auth/onboarding. Actualiza el backend de staging a la rama del Preview y vuelve a intentarlo.')
        }
        throw new Error(detail || 'No se pudo guardar tu configuración.')
      }
      if (completed) navigate('/dashboard', { replace: true })
      else setStep(nextStep)
    } catch (err: any) {
      setError(err.message || 'Ocurrió un error.')
    } finally {
      setSaving(false)
    }
  }

  const update = (key: keyof OnboardingData, value: string) => {
    setError('')
    setData(prev => ({
      ...prev,
      [key]: value,
      ...(key === 'contact_phone' && useContactForNotifications ? { notification_phone: value } : {}),
      ...(key === 'contact_phone' && useContactForWhatsapp ? { whatsapp_business_phone: value } : {}),
    }))
  }

  const toggleContactNumber = (kind: 'notifications' | 'whatsapp') => {
    setError('')
    if (kind === 'notifications') {
      const next = !useContactForNotifications
      setUseContactForNotifications(next)
      setData(prev => ({ ...prev, notification_phone: next ? prev.contact_phone : '' }))
      return
    }
    const next = !useContactForWhatsapp
    setUseContactForWhatsapp(next)
    setData(prev => ({ ...prev, whatsapp_business_phone: next ? prev.contact_phone : '' }))
  }

  const connectGoogleCalendar = async () => {
    setGoogleLoading(true)
    setConnectionError('')
    try {
      const response = await fetch(`${API_BASE}/auth/google/connect`, { headers: { Authorization: `Bearer ${token}` } })
      const result = await response.json().catch(() => ({}))
      if (!response.ok || !result.auth_url) throw new Error(result.detail || 'No se pudo iniciar la conexión con Google Calendar.')
      window.location.href = result.auth_url
    } catch (err: any) {
      setConnectionError(err.message || 'No se pudo conectar Google Calendar.')
      setGoogleLoading(false)
    }
  }

  const connectStripe = () => {
    if (!tenantSlug) {
      setConnectionError('No encontramos el espacio de tu negocio para iniciar Stripe. Actualiza la página e inténtalo de nuevo.')
      return
    }
    setStripeLoading(true)
    setConnectionError('')
    window.location.href = `${API_BASE}/v1/admin/stripe/onboard?tenant_slug=${encodeURIComponent(tenantSlug)}&token=${encodeURIComponent(token)}`
  }

  if (loading) return <main className="min-h-screen flex items-center justify-center" style={{ background: 'var(--md-background)', color: 'var(--md-on-surface)' }}>Preparando tu espacio...</main>

  const title = ['Tu negocio', 'Integraciones', 'Tu sitio web', 'Todo listo'][step]
  const subtitle = [
    'Cuéntanos lo esencial para configurar la experiencia de tu asistente.',
    'Conecta ahora lo que quieras. Todo es opcional y puedes hacerlo después.',
    'Indícanos cómo quieres gestionar tu sitio web.',
    'Tu espacio está preparado. Las integraciones pendientes seguirán disponibles en Acid Dash.'
  ][step]

  return (
    <main className="min-h-screen px-4 py-10" style={{ background: 'var(--md-background)' }}>
      <section className="max-w-[680px] mx-auto">
        <div className="mb-8">
          <p className="text-sm font-semibold" style={{ color: 'var(--md-primary)' }}>AcidIA · Configuración inicial</p>
          <h1 className="text-3xl font-bold mt-2" style={{ color: 'var(--md-on-surface)' }}>{title}</h1>
          <p className="mt-2" style={{ color: 'var(--md-on-surface-variant)' }}>{subtitle}</p>
          <div className="flex gap-2 mt-6">
            {[0,1,2,3].map(item => <div key={item} className="h-1.5 flex-1 rounded-full" style={{ background: item <= step ? 'var(--md-primary)' : 'var(--md-outline-variant)' }} />)}
          </div>
        </div>

        <div className="rounded-[24px] p-6 sm:p-8 space-y-5" style={{ background: 'var(--md-surface-container)', boxShadow: 'var(--md-elevation-2)' }}>
          {step === 0 && <>
            <div className="md-field"><label>Nombre del negocio</label><input required value={data.business_name} onChange={e => update('business_name', e.target.value)} placeholder="Nombre de tu empresa" /></div>
            <div className="md-field"><label>Tono del asistente</label><select value={data.assistant_tone} onChange={e => update('assistant_tone', e.target.value)}><option>Cálido y profesional</option><option>Formal y directo</option><option>Amigable y cercano</option><option>Técnico y especializado</option></select></div>
            <div className="md-field"><label>Correo de contacto</label><input type="email" value={data.contact_email} onChange={e => update('contact_email', e.target.value)} placeholder="contacto@empresa.com" /></div>
            <div className="md-field"><label>Teléfono de contacto</label><input type="tel" value={data.contact_phone} onChange={e => update('contact_phone', e.target.value)} placeholder="+52..." /></div>
            <div className="md-field"><label htmlFor="notification-phone">Número para notificaciones</label><input id="notification-phone" type="tel" value={data.notification_phone} onChange={e => update('notification_phone', e.target.value)} disabled={useContactForNotifications} placeholder={useContactForNotifications ? 'Se usará el teléfono de contacto' : '+52...'} /></div>
            <button type="button" role="switch" aria-checked={useContactForNotifications} onClick={() => toggleContactNumber('notifications')} className="flex w-full items-center justify-between rounded-xl border px-4 py-3 text-left" style={{ borderColor: 'var(--md-outline-variant)', color: 'var(--md-on-surface)' }}>
              <span><span className="block text-sm font-medium">Usar el teléfono de contacto para notificaciones</span><span className="mt-1 block text-xs" style={{ color: 'var(--md-on-surface-variant)' }}>El número se actualizará junto con el teléfono de contacto.</span></span>
              <span className="ml-4 inline-flex h-6 w-11 shrink-0 items-center rounded-full p-1 transition-colors" style={{ background: useContactForNotifications ? 'var(--md-primary)' : 'var(--md-outline-variant)' }}><span className={'h-4 w-4 rounded-full bg-white transition-transform ' + (useContactForNotifications ? 'translate-x-5' : 'translate-x-0')} /></span>
            </button>
            <div className="md-field"><label htmlFor="whatsapp-business-phone">Número de WhatsApp Business</label><input id="whatsapp-business-phone" type="tel" value={data.whatsapp_business_phone} onChange={e => update('whatsapp_business_phone', e.target.value)} disabled={useContactForWhatsapp} placeholder={useContactForWhatsapp ? 'Se usará el teléfono de contacto' : '+52...'} /></div>
            <button type="button" role="switch" aria-checked={useContactForWhatsapp} onClick={() => toggleContactNumber('whatsapp')} className="flex w-full items-center justify-between rounded-xl border px-4 py-3 text-left" style={{ borderColor: 'var(--md-outline-variant)', color: 'var(--md-on-surface)' }}>
              <span><span className="block text-sm font-medium">Usar el teléfono de contacto para WhatsApp Business</span><span className="mt-1 block text-xs" style={{ color: 'var(--md-on-surface-variant)' }}>El número se actualizará junto con el teléfono de contacto.</span></span>
              <span className="ml-4 inline-flex h-6 w-11 shrink-0 items-center rounded-full p-1 transition-colors" style={{ background: useContactForWhatsapp ? 'var(--md-primary)' : 'var(--md-outline-variant)' }}><span className={'h-4 w-4 rounded-full bg-white transition-transform ' + (useContactForWhatsapp ? 'translate-x-5' : 'translate-x-0')} /></span>
            </button>
          </>}

          {step === 1 && <div className="space-y-4">
            <p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>Conecta tus cuentas ahora. Cada conexión es opcional y puedes configurarla después desde Acid Dash.</p>
            <div className="space-y-3">
              <section className="rounded-xl border p-4 space-y-3" style={{ borderColor: 'var(--md-outline-variant)' }}>
                <div><h3 className="font-semibold" style={{ color: 'var(--md-on-surface)' }}>Google Calendar</h3><p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>Agenda citas y recibe notificaciones.</p></div>
                <button type="button" onClick={connectGoogleCalendar} disabled={googleLoading} className="md-btn-outlined px-4 py-2 disabled:opacity-50">{googleLoading ? 'Conectando…' : 'Conectar Google Calendar'}</button>
              </section>
              <section className="rounded-xl border p-4 space-y-3" style={{ borderColor: 'var(--md-outline-variant)' }}>
                <div><h3 className="font-semibold" style={{ color: 'var(--md-on-surface)' }}>Stripe</h3><p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>Conecta la cuenta de pagos de tu negocio.</p></div>
                <button type="button" onClick={connectStripe} disabled={stripeLoading || !tenantSlug} className="md-btn-outlined px-4 py-2 disabled:opacity-50">{stripeLoading ? 'Abriendo Stripe…' : 'Conectar Stripe'}</button>
              </section>
              <section className="rounded-xl border p-4 space-y-3" style={{ borderColor: 'var(--md-outline-variant)' }}>
                <div><h3 className="font-semibold" style={{ color: 'var(--md-on-surface)' }}>Facebook e Instagram</h3><p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>Conecta mensajes y comentarios de Meta.</p></div>
                <FacebookConnect token={token} onConnectionChange={() => undefined} />
              </section>
              <section className="rounded-xl border p-4" style={{ borderColor: 'var(--md-outline-variant)' }}>
                <WhatsAppCloudConnect token={token} onConnectionChange={() => undefined} />
              </section>
            </div>
            {connectionError && <p className="text-sm" style={{ color: 'var(--md-error)' }}>{connectionError}</p>}
          </div>}

          {step === 2 && <>
            <div className="space-y-3">
              <h2 className="text-lg font-semibold" style={{ color: 'var(--md-on-surface)' }}>Conecta tu tienda y catálogo</h2>
              <p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>Conecta Stripe o Shopify para que el asistente pueda consultar los productos de tu negocio. Puedes hacerlo después si prefieres.</p>
              <Integrations token={token} onConnectionChange={() => undefined} planKey={planKey} onboardingEcommerce />
            </div>
            <div className="space-y-3">
              <h2 className="text-lg font-semibold" style={{ color: 'var(--md-on-surface)' }}>Tu sitio web</h2>
              {([
                ['existing', 'Ya tengo un sitio web'],
                ['build_with_acidia', 'Quiero que AcidIA desarrolle mi sitio web'],
                ['later', 'Lo decidiré después'],
              ] as const).map(([value, label]) => <label key={value} className="flex items-center gap-3 rounded-xl p-4 border cursor-pointer" style={{ borderColor: data.website_type === value ? 'var(--md-primary)' : 'var(--md-outline-variant)', background: data.website_type === value ? 'var(--md-primary-container)' : 'transparent' }}><input type="radio" name="website_type" checked={data.website_type === value} onChange={() => update('website_type', value)} /><span className="text-sm" style={{ color: 'var(--md-on-surface)' }}>{label}</span></label>)}
            </div>
            {data.website_type !== 'later' && <div className="md-field"><label>{data.website_type === 'existing' ? 'URL de tu sitio web' : 'Sitio web actual (opcional)'}</label><input type="url" value={data.website_url} onChange={e => update('website_url', e.target.value)} placeholder="https://tuempresa.com" /></div>}
            {data.website_type === 'build_with_acidia' && <p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>Al terminar, enviaremos una solicitud al equipo de AcidIA para contactarte y coordinar el desarrollo.</p>}
          </>}

          {step === 3 && <div className="space-y-3">
            <p style={{ color: 'var(--md-on-surface)' }}>Tu cuenta ya tiene acceso al paquete <strong>{planKey === 'ecommerce' ? 'E-commerce' : planKey === 'founders' ? 'Founders' : 'Starter Web'}</strong>. Puedes terminar ahora y conectar tus servicios cuando estés listo.</p>
            <p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>No perderás esta configuración si sales y vuelves más tarde.</p>
          </div>}

          {error && <p className="text-sm" style={{ color: 'var(--md-error)' }}>{error}</p>}
          <div className="flex items-center justify-between gap-3 pt-3">
            <button type="button" onClick={() => step === 0 ? navigate('/login') : save(step - 1)} disabled={saving} className="md-btn-outlined px-4 py-2">{step === 0 ? 'Salir' : 'Atrás'}</button>
            {step < 3
              ? <button type="button" disabled={saving || (step === 0 && !data.business_name.trim())} onClick={() => save(step + 1)} className="md-btn-filled px-5 py-2 disabled:opacity-50">{saving ? 'Guardando...' : 'Continuar'}</button>
              : <button type="button" disabled={saving} onClick={() => save(3, true)} className="md-btn-filled px-5 py-2 disabled:opacity-50">{saving ? 'Finalizando...' : 'Entrar a Acid Dash'}</button>}
          </div>
        </div>
      </section>
    </main>
  )
}
