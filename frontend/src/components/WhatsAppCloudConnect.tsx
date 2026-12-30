import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE } from '../config';

declare global {
  interface Window {
    FB?: {
      init: (options: Record<string, unknown>) => void;
      login: (callback: (response: any) => void, options: Record<string, unknown>) => void;
    };
    fbAsyncInit?: () => void;
  }
}

interface CloudConfig {
  app_id: string;
  config_id: string;
  graph_version: string;
  signup_version: string;
  ready: boolean;
  missing_configuration?: string[];
  connected: boolean;
  phone_number_id?: string | null;
  display_phone_number?: string | null;
  waba_id?: string | null;
  registered?: boolean;
  is_on_business_app?: boolean;
  webhook_url?: string;
  token_expires_at?: string | null;
}

interface SignupInfo {
  messaging_account_ids: string[];
  waba_id?: string;
  phone_number_id: string;
  business_id?: string;
  is_on_biz_app: boolean;
}

interface Props {
  token: string;
  onConnectionChange: () => void;
}

export default function WhatsAppCloudConnect({ token, onConnectionChange }: Props) {
  const [config, setConfig] = useState<CloudConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [connecting, setConnecting] = useState(false);
  const [registering, setRegistering] = useState(false);
  const [pin, setPin] = useState('');
  const [feedback, setFeedback] = useState<{ type: 'success' | 'error' | 'info'; text: string } | null>(null);
  const [configLoadError, setConfigLoadError] = useState('');
  const signupInfoRef = useRef<SignupInfo | null>(null);
  const authCodeRef = useRef<string | null>(null);
  const completedRef = useRef(false);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch(API_BASE + '/v1/admin/whatsapp/cloud/config', {
        headers: { Authorization: 'Bearer ' + token }
      });
      const data = await response.json();
      if (!response.ok) {
        const detail = typeof data.detail === 'string' ? data.detail : '';
        if (response.status === 404 && detail === 'Not Found') {
          throw new Error('El backend conectado al Preview no tiene el endpoint de WhatsApp Cloud API. Revisa VITE_API_BASE/VITE_API_URL y actualiza el backend de staging.');
        }
        throw new Error(detail || 'No se pudo consultar la conexión de WhatsApp.');
      }
      setConfig(data);
      setConfigLoadError('');
    } catch (error: any) {
      setConfig(null);
      setConfigLoadError(error.message || 'No se pudo consultar la configuración en el backend.');
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { void refresh(); }, [refresh]);

  const saveSignup = useCallback(async () => {
    const code = authCodeRef.current;
    const info = signupInfoRef.current;
    if (!code || !info || completedRef.current) return;
    completedRef.current = true;
    setConnecting(true);
    setFeedback({ type: 'info', text: 'Autorización recibida. Verificando cuenta y suscribiendo webhooks…' });
    try {
      const response = await fetch(API_BASE + '/v1/admin/whatsapp/cloud/complete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
        body: JSON.stringify({ code, ...info })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'No se pudo completar la conexión con Meta.');
      setFeedback({ type: 'success', text: data.message || 'WhatsApp Cloud API conectado.' });
      await refresh();
      onConnectionChange();
    } catch (error: any) {
      completedRef.current = false;
      setFeedback({ type: 'error', text: error.message || 'Error conectando WhatsApp.' });
    } finally {
      authCodeRef.current = null;
      setConnecting(false);
    }
  }, [onConnectionChange, refresh, token]);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      let hostname = '';
      try { hostname = new URL(event.origin).hostname; } catch { return; }
      if (hostname !== 'facebook.com' && !hostname.endsWith('.facebook.com')) return;
      let payload: any;
      try { payload = typeof event.data === 'string' ? JSON.parse(event.data) : event.data; } catch { return; }
      if (payload?.type !== 'WA_EMBEDDED_SIGNUP') return;
      if (payload.event === 'FINISH' || payload.event === 'FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING') {
        const data = payload.data || {};
        const rawAccountIds = Array.isArray(data.messaging_account_ids)
          ? data.messaging_account_ids
          : data.waba_id ? [data.waba_id] : [];
        const messagingAccountIds: string[] = Array.from(new Set<string>(
          rawAccountIds.map((id: unknown) => String(id).trim()).filter((id: string) => /^\d+$/.test(id))
        ));
        if (!messagingAccountIds.length || !data.phone_number_id) {
          setFeedback({ type: 'error', text: 'Meta terminó el flujo, pero no devolvió los IDs de la cuenta y del número.' });
          return;
        }
        signupInfoRef.current = {
          messaging_account_ids: messagingAccountIds,
          waba_id: data.waba_id ? String(data.waba_id) : messagingAccountIds[0],
          phone_number_id: String(data.phone_number_id),
          business_id: data.business_id ? String(data.business_id) : undefined,
          is_on_biz_app: data.is_on_biz_app === true || data.is_on_biz_app === 'true' || payload.event === 'FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING'
        };
        void saveSignup();
      } else if (payload.event === 'CANCEL') {
        setFeedback({ type: 'info', text: 'Configuración cancelada en el paso: ' + (payload.data?.current_step || 'desconocido') + '.' });
      } else if (payload.event === 'ERROR') {
        setFeedback({ type: 'error', text: payload.data?.error_message || 'Meta reportó un error durante el registro.' });
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [saveSignup]);

  const loadSdk = async () => {
    if (window.FB) return;
    await new Promise<void>((resolve, reject) => {
      const existing = document.getElementById('facebook-jssdk') as HTMLScriptElement | null;
      if (existing) {
        const started = Date.now();
        const check = () => {
          if (window.FB) resolve();
          else if (Date.now() - started > 12000) reject(new Error('No se pudo cargar el SDK de Meta.'));
          else window.setTimeout(check, 100);
        };
        check();
        return;
      }
      window.fbAsyncInit = () => resolve();
      const script = document.createElement('script');
      script.id = 'facebook-jssdk';
      script.src = 'https://connect.facebook.net/en_US/sdk.js';
      script.async = true;
      script.defer = true;
      script.onerror = () => reject(new Error('No se pudo cargar el SDK de Meta.'));
      document.body.appendChild(script);
    });
  };

  const startSignup = async () => {
    if (!config?.ready || !config.app_id || !config.config_id) return;
    setConnecting(true);
    setFeedback(null);
    signupInfoRef.current = null;
    authCodeRef.current = null;
    completedRef.current = false;
    try {
      await loadSdk();
      if (!window.FB) throw new Error('El SDK de Meta no está disponible.');
      window.FB.init({ appId: config.app_id, autoLogAppEvents: true, xfbml: true, version: config.graph_version });
      window.FB.login((response: any) => {
        const code = response?.authResponse?.code;
        if (!code) {
          setConnecting(false);
          setFeedback({ type: 'info', text: 'El proceso se canceló o no se concedieron los permisos solicitados.' });
          return;
        }
        authCodeRef.current = String(code);
        void saveSignup();
      }, {
        config_id: config.config_id,
        response_type: 'code',
        override_default_response_type: true,
        extras: { version: config.signup_version }
      });
    } catch (error: any) {
      setConnecting(false);
      setFeedback({ type: 'error', text: error.message || 'No se pudo iniciar Embedded Signup.' });
    }
  };

  const registerNumber = async () => {
    if (!/^\d{6}$/.test(pin)) {
      setFeedback({ type: 'error', text: 'El PIN debe tener exactamente 6 dígitos.' });
      return;
    }
    setRegistering(true);
    setFeedback(null);
    try {
      const response = await fetch(API_BASE + '/v1/admin/whatsapp/cloud/register', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
        body: JSON.stringify({ pin })
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'No se pudo registrar el número.');
      setPin('');
      setFeedback({ type: 'success', text: data.message || 'Número registrado correctamente.' });
      await refresh();
      onConnectionChange();
    } catch (error: any) {
      setFeedback({ type: 'error', text: error.message || 'Error registrando el número.' });
    } finally {
      setRegistering(false);
    }
  };

  const disconnect = async () => {
    if (!window.confirm('¿Desconectar WhatsApp Cloud API de este tenant? Esto elimina el token guardado en AcidIA.')) return;
    setConnecting(true);
    try {
      const response = await fetch(API_BASE + '/v1/admin/whatsapp/cloud', {
        method: 'DELETE',
        headers: { Authorization: 'Bearer ' + token }
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'No se pudo desconectar WhatsApp.');
      setFeedback({ type: 'success', text: 'WhatsApp Cloud API desconectado.' });
      await refresh();
      onConnectionChange();
    } catch (error: any) {
      setFeedback({ type: 'error', text: error.message || 'Error desconectando WhatsApp.' });
    } finally {
      setConnecting(false);
    }
  };

  if (loading) return <div className="rounded-lg border border-white/10 bg-white/5 p-4 text-sm text-gray-400">Consultando WhatsApp Cloud API…</div>;

  return (
    <section className="space-y-4 rounded-xl border border-[#25D366]/30 bg-[#25D366]/5 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h4 className="font-semibold text-white">WhatsApp Business Platform · Cloud API</h4>
          <p className="mt-1 text-xs text-gray-400">Conecta el número de tu negocio directamente con Meta WhatsApp Business Platform.</p>
        </div>
        <span className={'rounded-full px-2.5 py-1 text-xs ' + (config?.connected ? 'bg-green-500/15 text-green-300' : 'bg-white/10 text-gray-300')}>
          {config?.connected ? 'Conectado' : 'Sin conectar'}
        </span>
      </div>

      {config?.connected ? (
        <div className="space-y-3">
          <div className="rounded-lg border border-white/10 bg-black/20 p-3 text-sm">
            <div className="text-xs text-gray-400">Número de WhatsApp</div>
            <div className="mt-1 font-mono text-white">{config.display_phone_number || config.phone_number_id}</div>
            <div className="mt-2 text-xs text-gray-400">WABA ID: {config.waba_id}</div>
            {config.token_expires_at && <div className="mt-1 text-xs text-gray-500">Token expira: {new Date(config.token_expires_at).toLocaleString()}</div>}
            <div className="mt-1 text-xs text-gray-400">Estado: {config.is_on_business_app ? 'WhatsApp Business App y Cloud API conectados' : config.registered ? 'Número registrado' : 'Pendiente de PIN de registro'}</div>
            {config.webhook_url && <div className="mt-3 border-t border-white/10 pt-2"><div className="text-xs text-gray-400">Webhook de Meta</div><div className="mt-1 break-all font-mono text-xs text-gray-300">{config.webhook_url}</div><p className="mt-1 text-xs text-gray-500">Configura esta URL en Webhooks de Meta y suscribe messages; para coexistencia agrega smb_message_echoes, account_update, history y smb_app_state_sync.</p></div>}
          </div>
          {!config.registered && !config.is_on_business_app && (
            <div className="space-y-2">
              <label className="block text-xs text-gray-300">PIN de registro de 6 dígitos (verificación en dos pasos)</label>
              <div className="flex flex-wrap gap-2">
                <input value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 6))} inputMode="numeric" autoComplete="one-time-code" placeholder="000000" className="min-w-0 flex-1 rounded-lg border border-white/10 bg-black/30 px-3 py-2 font-mono text-white outline-none focus:border-[#25D366]" />
                <button onClick={registerNumber} disabled={registering || pin.length !== 6} className="rounded-lg bg-[#25D366] px-4 py-2 text-sm font-semibold text-black disabled:cursor-not-allowed disabled:opacity-50">{registering ? 'Registrando…' : 'Registrar número'}</button>
              </div>
              <p className="text-xs text-gray-500">Define y guarda este PIN de 6 dígitos en un lugar seguro. Meta lo utiliza para proteger el registro del número.</p>
            </div>
          )}
          <button onClick={disconnect} disabled={connecting} className="text-xs text-gray-400 underline hover:text-white">Desconectar Cloud API</button>
        </div>
      ) : (
        <div className="space-y-3">
          {configLoadError ? (
            <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-200">
              {configLoadError}
            </div>
          ) : !config?.ready && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
              Para habilitar la conexión, configura en el backend: {(config?.missing_configuration || ['META_APP_ID', 'META_APP_SECRET', 'META_VERIFY_TOKEN', 'META_WHATSAPP_CONFIG_ID', 'BACKEND_URL o STAGING_BACKEND_URL']).join(', ')}.
            </div>
          )}
          <button onClick={startSignup} disabled={!config?.ready || connecting} className="inline-flex items-center justify-center gap-2 rounded-lg bg-[#25D366] px-4 py-2.5 text-sm font-semibold text-black transition hover:bg-[#20bd5a] disabled:cursor-not-allowed disabled:opacity-50">
            {connecting ? 'Conectando con Meta…' : 'Conectar WhatsApp con Meta'}
          </button>
          <p className="text-xs text-gray-500">Se abrirá una ventana segura de Meta para seleccionar tu negocio, WABA y número. Asegúrate de que el dominio del dashboard esté autorizado en Facebook Login for Business.</p>
        </div>
      )}

      {feedback && (
        <div className={'rounded-lg border p-3 text-xs ' + (feedback.type === 'error' ? 'border-red-500/30 bg-red-500/10 text-red-200' : feedback.type === 'success' ? 'border-green-500/30 bg-green-500/10 text-green-200' : 'border-blue-500/30 bg-blue-500/10 text-blue-200')}>
          {feedback.text}
        </div>
      )}
    </section>
  );
}
