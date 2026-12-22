import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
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
  const [planKey, setPlanKey] = useState<'starter_web' | 'ecommerce'>('starter_web')
  const [data, setData] = useState<OnboardingData>(initialData)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!token) { navigate('/login', { replace: true }); return }
    fetch(`${API_BASE}/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
      .then(async response => {
        const profile = await response.json()
        if (!response.ok) throw new Error('No se pudo cargar tu cuenta.')
        if (profile.onboarding_complete) { navigate('/dashboard', { replace: true }); return }
        const saved = profile.onboarding || {}
        setPlanKey(profile.plan === 'ecommerce' ? 'ecommerce' : 'starter_web')
        setData(prev => ({ ...prev, ...saved, contact_email: saved.contact_email || profile.user?.email || '' }))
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
      if (!response.ok) throw new Error(result?.detail || 'No se pudo guardar tu configuración.')
      if (completed) navigate('/dashboard', { replace: true })
      else setStep(nextStep)
    } catch (err: any) {
      setError(err.message || 'Ocurrió un error.')
    } finally {
      setSaving(false)
    }
  }

  const update = (key: keyof OnboardingData, value: string) => setData(prev => ({ ...prev, [key]: value }))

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
            <div className="md-field"><label>Número para notificaciones</label><input type="tel" value={data.notification_phone} onChange={e => update('notification_phone', e.target.value)} placeholder="Puede ser el mismo de contacto" /></div>
            <button type="button" onClick={() => update('notification_phone', data.contact_phone)} className="text-xs underline text-left" style={{ color: 'var(--md-primary)' }}>Usar el mismo número de contacto para notificaciones</button>
            <div className="md-field"><label>Número de WhatsApp Business (si es distinto)</label><input type="tel" value={data.whatsapp_business_phone} onChange={e => update('whatsapp_business_phone', e.target.value)} placeholder="+52..." /></div>
            <button type="button" onClick={() => update('whatsapp_business_phone', data.contact_phone)} className="text-xs underline text-left" style={{ color: 'var(--md-primary)' }}>Usar el mismo número de contacto para WhatsApp Business</button>
          </>}

          {step === 1 && <div className="space-y-3">
            {[
              ['Google Calendar', 'Agenda citas y recibe notificaciones.'],
              ['Stripe', 'Acepta pagos y administra tu catálogo interno.'],
              ['Facebook e Instagram', 'Conecta mensajes y comentarios de Meta.'],
              ['WhatsApp Business', 'Atiende conversaciones desde WhatsApp.'],
              ...(planKey === 'ecommerce' ? [
                ['Shopify', 'Sincroniza tu tienda y catálogo.'],
                ['Mercado Libre', 'Gestiona preguntas y respuestas de tus publicaciones.'],
              ] : []),
            ].map(([name, description]) => <div key={name} className="rounded-xl p-4 border flex items-start gap-3" style={{ borderColor: 'var(--md-outline-variant)' }}><span className="mt-1 h-2 w-2 rounded-full" style={{ background: 'var(--md-primary)' }} /><div><p className="font-semibold" style={{ color: 'var(--md-on-surface)' }}>{name}</p><p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>{description}</p></div><span className="ml-auto text-xs" style={{ color: 'var(--md-on-surface-variant)' }}>Opcional</span></div>)}
            <p className="text-sm" style={{ color: 'var(--md-on-surface-variant)' }}>Puedes conectar cada servicio desde la sección Integraciones de Acid Dash. No necesitas tenerlos listos para continuar.</p>
          </div>}

          {step === 2 && <>
            <div className="space-y-3">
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
            <p style={{ color: 'var(--md-on-surface)' }}>Tu cuenta ya tiene acceso al paquete <strong>{planKey === 'ecommerce' ? 'E-commerce' : 'Starter Web'}</strong>. Puedes terminar ahora y conectar tus servicios cuando estés listo.</p>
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
