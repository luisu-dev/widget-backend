import { useState, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import FacebookConnect from './dashboard/FacebookConnect';
import WhatsAppCloudConnect from './WhatsAppCloudConnect';

import { API_BASE } from '../config'

interface IntegrationsProps {
  token: string;
  onConnectionChange: () => void;
  planKey?: string;
  onboardingEcommerce?: boolean;
  initialSection?: string;
}

type CalendarFieldKey =
  | 'name'
  | 'email'
  | 'whatsapp'
  | 'phone'
  | 'company'
  | 'service'
  | 'notes'
  | 'date'
  | 'time';

const CALENDAR_FIELD_OPTIONS: Array<{ key: CalendarFieldKey; labelKey: string }> = [
  { key: 'name', labelKey: 'integrations.calendar_fields.name' },
  { key: 'email', labelKey: 'integrations.calendar_fields.email' },
  { key: 'whatsapp', labelKey: 'integrations.calendar_fields.whatsapp' },
  { key: 'phone', labelKey: 'integrations.calendar_fields.phone' },
  { key: 'company', labelKey: 'integrations.calendar_fields.company' },
  { key: 'service', labelKey: 'integrations.calendar_fields.service' },
  { key: 'notes', labelKey: 'integrations.calendar_fields.notes' },
  { key: 'date', labelKey: 'integrations.calendar_fields.date' },
  { key: 'time', labelKey: 'integrations.calendar_fields.time' }
];

const ecommerceActionButtonClass = 'inline-flex min-h-10 items-center justify-center rounded-lg border border-[#04d9b5]/50 bg-[#04d9b5]/15 px-4 py-2 text-sm font-semibold text-[#04d9b5] transition hover:bg-[#04d9b5]/25 disabled:cursor-not-allowed disabled:opacity-50';

interface GoogleCalendarItem {
  id: string;
  summary: string;
  primary?: boolean;
  access_role?: string;
  time_zone?: string;
}

export default function Integrations({ token, onConnectionChange, planKey = 'starter_web', onboardingEcommerce = false, initialSection }: IntegrationsProps) {
  const canUseEcommerce = planKey === 'ecommerce';
  const maxCatalogProducts = planKey === 'ecommerce' ? 100 : 20;
  const { t } = useTranslation();
  const [activeSection, setActiveSection] = useState<string | null>(initialSection || null);
  const [whatsappStatus, setWhatsappStatus] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [connectedPagesCount, setConnectedPagesCount] = useState(0);
  const [calendarLoading, setCalendarLoading] = useState(false);
  const [googleConnectionLoading, setGoogleConnectionLoading] = useState(false);
  const [googleCalendars, setGoogleCalendars] = useState<GoogleCalendarItem[]>([]);
  const [calendarFeedback, setCalendarFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const [calendarConfig, setCalendarConfig] = useState({
    enabled: false,
    calendar_id: '',
    timezone: 'America/Mexico_City',
    duration_minutes: 30,
    collect_fields: ['name', 'email', 'service', 'date', 'time'] as CalendarFieldKey[],
    oauth_client_configured: false,
    service_account_configured: false,
    user_connection_configured: false,
    auth_mode: 'none',
    google_account_email: '',
    ready: false
  });

  // WhatsApp activation form
  const [showWhatsAppForm, setShowWhatsAppForm] = useState(false);
  const [whatsappForm, setWhatsappForm] = useState({
    business_name: '',
    phone_number: '',
    contact_email: '',
    additional_info: ''
  });
  const [whatsappRequestSent, setWhatsappRequestSent] = useState(false);

  // Twilio configuration form
  const [showTwilioForm, setShowTwilioForm] = useState(false);
  const [twilioForm, setTwilioForm] = useState({
    account_sid: '',
    auth_token: '',
    whatsapp_from: ''
  });

  // Shopify integration
  const [shopifyForm, setShopifyForm] = useState({ domain: '', adminToken: '', storefrontToken: '', storeUrl: '', tokenType: 'admin' as 'admin' | 'storefront' });
  const [shopifyStatus, setShopifyStatus] = useState<{ connected: boolean; shopName?: string; domain?: string } | null>(null);
  const [shopifyLoading, setShopifyLoading] = useState(false);
  const [shopifyFeedback, setShopifyFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const [shopifyProducts, setShopifyProducts] = useState<any[]>([]);
  const [shopifyProductsLoading, setShopifyProductsLoading] = useState(false);
  const [shopifyExpanded, setShopifyExpanded] = useState(false);
  const [mercadoLibreStatus, setMercadoLibreStatus] = useState<any>(null);
  const [mercadoLibreQuestions, setMercadoLibreQuestions] = useState<any[]>([]);
  const [mercadoLibreDrafts, setMercadoLibreDrafts] = useState<Record<string, string>>({});
  const [mercadoLibreLoading, setMercadoLibreLoading] = useState(false);
  const [mercadoLibreFeedback, setMercadoLibreFeedback] = useState<string | null>(null);

  // Tenants/brands for multi-brand integrations
  const [tenants, setTenants] = useState<any[]>([]);

  // Stripe-managed catalog
  const [catalogSource, setCatalogSource] = useState<'stripe' | 'shopify'>('stripe');
  const [catalogAvailability, setCatalogAvailability] = useState({ stripe_available: false, shopify_available: false });
  const [stripeProducts, setStripeProducts] = useState<any[]>([]);
  const [stripeProductsLoading, setStripeProductsLoading] = useState(false);
  const [catalogSaving, setCatalogSaving] = useState(false);
  const [catalogFeedback, setCatalogFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const [editingCatalogProduct, setEditingCatalogProduct] = useState<string | null>(null);
  const [showCatalogForm, setShowCatalogForm] = useState(false);
  const emptyCatalogProductForm = { name: '', description: '', amount: '', currency: 'mxn', image: '', appointmentEnabled: false, appointmentType: '', appointmentDurationMinutes: '30', appointmentCollectFields: ['name', 'email'] as string[] };
  const [catalogProductForm, setCatalogProductForm] = useState(emptyCatalogProductForm);


  useEffect(() => {
    fetchTenants();
    if (!onboardingEcommerce) {
      fetchWhatsAppStatus();
      fetchConnectedPagesCount();
      fetchGoogleCalendarSettings();
    }
    if (canUseEcommerce) fetchShopifyStatus();
    fetchCatalogSource();
  }, []);

  useEffect(() => {
    if (canUseEcommerce && !onboardingEcommerce) fetchMercadoLibreStatus();
  }, [canUseEcommerce]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const googleConnected = params.get('google_connected') === 'true';
    const googleError = params.get('google_error');

    if (!googleConnected && !googleError) return;

    if (googleConnected) {
      setCalendarFeedback({ type: 'success', text: t('integrations.google_connected_success') });
      fetchGoogleCalendarSettings();
      fetchGoogleCalendars();
      onConnectionChange();
    } else if (googleError) {
      setCalendarFeedback({ type: 'error', text: googleError });
    }

    params.delete('google_connected');
    params.delete('google_error');
    const nextQuery = params.toString();
    const nextUrl = `${window.location.pathname}${nextQuery ? `?${nextQuery}` : ''}`;
    window.history.replaceState({}, '', nextUrl);
  }, [onConnectionChange]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const mlConnected = params.get('mercadolibre_connected') === 'true';
    const mlError = params.get('mercadolibre_error');
    if (mlConnected || mlError) {
      if (mlConnected) {
        setMercadoLibreFeedback('Mercado Libre quedó conectado.');
        fetchMercadoLibreStatus();
      } else {
        setMercadoLibreFeedback('No se pudo completar la autorización de Mercado Libre.');
      }
      params.delete('mercadolibre_connected');
      params.delete('mercadolibre_error');
      const nextQuery = params.toString();
      window.history.replaceState({}, '', `${window.location.pathname}${nextQuery ? `?${nextQuery}` : ''}`);
    }
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const shopifyConnected = params.get('shopify_connected') === 'true';
    const shopName = params.get('shop');

    if (!shopifyConnected) return;

    fetchShopifyStatus();
    fetchCatalogSource();
    setShopifyFeedback({ type: 'success', text: t('integrations.shopify_connected_success', { shop: shopName ? ` "${shopName}"` : '' }) });

    params.delete('shopify_connected');
    params.delete('shop');
    const nextQuery = params.toString();
    window.history.replaceState({}, '', `${window.location.pathname}${nextQuery ? `?${nextQuery}` : ''}`);
  }, []);

  const fetchConnectedPagesCount = async () => {
    try {
      const res = await fetch(`${API_BASE}/auth/facebook/pages`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (res.ok) {
        const data = await res.json();
        setConnectedPagesCount(data.pages?.length || 0);
      }
    } catch (error) {
      console.error('Error fetching pages count:', error);
    }
  };

  const handleConnectionChange = () => {
    fetchConnectedPagesCount();
    onConnectionChange();
  };

  const fetchMercadoLibreStatus = async () => {
    try {
      const response = await fetch(`${API_BASE}/v1/admin/mercadolibre/status`, { headers: { Authorization: `Bearer ${token}` } });
      if (response.ok) setMercadoLibreStatus(await response.json());
    } catch (error) {
      console.error('Error fetching Mercado Libre status:', error);
    }
  };

  const connectMercadoLibre = async () => {
    setMercadoLibreLoading(true);
    setMercadoLibreFeedback(null);
    try {
      const response = await fetch(`${API_BASE}/v1/admin/mercadolibre/connect`, { headers: { Authorization: `Bearer ${token}` } });
      const result = await response.json();
      if (!response.ok) throw new Error(result?.detail || 'No se pudo iniciar la conexión.');
      window.location.href = result.auth_url;
    } catch (error: any) {
      setMercadoLibreFeedback(error.message || 'No se pudo conectar Mercado Libre.');
      setMercadoLibreLoading(false);
    }
  };

  const disconnectMercadoLibre = async () => {
    setMercadoLibreLoading(true);
    try {
      const response = await fetch(`${API_BASE}/v1/admin/mercadolibre/disconnect`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error('No se pudo desconectar Mercado Libre.');
      setMercadoLibreStatus({ connected: false });
      setMercadoLibreQuestions([]);
    } catch (error: any) {
      setMercadoLibreFeedback(error.message || 'No se pudo desconectar Mercado Libre.');
    } finally {
      setMercadoLibreLoading(false);
    }
  };

  const fetchMercadoLibreQuestions = async () => {
    setMercadoLibreLoading(true);
    setMercadoLibreFeedback(null);
    try {
      const response = await fetch(`${API_BASE}/v1/admin/mercadolibre/questions`, { headers: { Authorization: `Bearer ${token}` } });
      const result = await response.json();
      if (!response.ok) throw new Error(result?.detail || 'No se pudieron cargar las preguntas.');
      setMercadoLibreQuestions(result.questions || []);
    } catch (error: any) {
      setMercadoLibreFeedback(error.message || 'No se pudieron cargar las preguntas.');
    } finally {
      setMercadoLibreLoading(false);
    }
  };

  const requestMercadoLibreApproval = async (question: any) => {
    const draft = (mercadoLibreDrafts[String(question.id)] || '').trim();
    setMercadoLibreLoading(true);
    setMercadoLibreFeedback(null);
    try {
      const response = await fetch(`${API_BASE}/v1/admin/mercadolibre/draft`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          question_id: Number(question.id),
          question_text: question.text,
          item_title: question.item_title || question.item?.title || '',
          draft_text: draft || undefined
        })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result?.detail || 'No se pudo enviar la propuesta a WhatsApp.');
      setMercadoLibreFeedback(`Propuesta enviada a ${result.sent_to}. Responde APROBAR ${result.pending_answer_id} o RECHAZAR ${result.pending_answer_id} desde el número autorizado.`);
      setMercadoLibreDrafts(prev => ({ ...prev, [String(question.id)]: result.draft_text || '' }));
    } catch (error: any) {
      setMercadoLibreFeedback(error.message || 'No se pudo solicitar la aprobación.');
    } finally {
      setMercadoLibreLoading(false);
    }
  };


  const fetchTenants = async () => {
    try {
      const res = await fetch(`${API_BASE}/auth/tenants`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (res.ok) {
        const data = await res.json();
        const ownedTenants = data.tenants || [];
        if (ownedTenants.length) {
          setTenants(ownedTenants);
          return;
        }
      }
      const profileResponse = await fetch(`${API_BASE}/auth/me`, { headers: { Authorization: `Bearer ${token}` } });
      if (!profileResponse.ok) return;
      const profile = await profileResponse.json();
      const tenant = profile.tenant;
      if (tenant?.slug) setTenants([{ slug: tenant.slug, name: tenant.name || tenant.slug, stripe_acct: tenant.stripe_acct || null }]);
    } catch (error) {
      console.error('Error fetching tenants:', error);
    }
  };

  const fetchWhatsAppStatus = async () => {
    try {
      const res = await fetch(`${API_BASE}/v1/admin/twilio/status`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (res.ok) {
        const data = await res.json();
        setWhatsappStatus(data);
      }
    } catch (error) {
      console.error('Error fetching WhatsApp status:', error);
    }
  };

  const fetchShopifyStatus = async () => {
    try {
      const res = await fetch(`${API_BASE}/v1/admin/shopify/status`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (res.ok) {
        const data = await res.json();
        setShopifyStatus({
          connected: Boolean(data.connected),
          domain: data.domain || undefined,
          shopName: data.shop_name || undefined,
        });
        if (onboardingEcommerce && data.connected) {
          setShopifyExpanded(true);
          void handleShopifyPreview();
        }
      }
    } catch (error) {
      console.error('Error fetching Shopify status:', error);
    }
  };

  const handleShopifyOAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    setShopifyLoading(true);
    setShopifyFeedback(null);
    try {
      const domain = shopifyForm.domain.trim();
      if (!domain) throw new Error(t('integrations.shopify_domain_required'));
      const res = await fetch(`${API_BASE}/v1/admin/shopify/oauth/start?shop=${encodeURIComponent(domain)}`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || t('integrations.connection_start_error'));
      window.location.href = data.auth_url;
    } catch (err: any) {
      setShopifyFeedback({ type: 'error', text: err.message });
      setShopifyLoading(false);
    }
  };

  const handleShopifyConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    setShopifyLoading(true);
    setShopifyFeedback(null);
    try {
      const payload: any = {
        shopify_domain: shopifyForm.domain.trim(),
        shopify_store_url: shopifyForm.storeUrl.trim() || undefined,
      };
      if (shopifyForm.tokenType === 'admin') {
        payload.shopify_admin_token = shopifyForm.adminToken.trim();
      } else {
        payload.shopify_storefront_token = shopifyForm.storefrontToken.trim();
      }
      const res = await fetch(`${API_BASE}/v1/admin/shopify/connect`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Error al conectar con Shopify');
      setShopifyFeedback({ type: 'success', text: data.message });
      setShopifyStatus({ connected: true, shopName: data.shop_name, domain: data.domain });
      fetchCatalogSource();
      setShopifyForm({ domain: '', adminToken: '', storefrontToken: '', storeUrl: '', tokenType: 'admin' });
      onConnectionChange();
    } catch (err: any) {
      setShopifyFeedback({ type: 'error', text: err.message });
    } finally {
      setShopifyLoading(false);
    }
  };

  const handleShopifyDisconnect = async () => {
    if (!confirm(t('integrations.shopify_disconnect_confirm'))) return;
    setShopifyLoading(true);
    try {
      await fetch(`${API_BASE}/v1/admin/shopify/disconnect`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` }
      });
      setShopifyStatus({ connected: false });
      setShopifyProducts([]);
      fetchCatalogSource();
      setShopifyFeedback({ type: 'success', text: 'Shopify desconectado.' });
      onConnectionChange();
    } catch {
      setShopifyFeedback({ type: 'error', text: 'Error al desconectar.' });
    } finally {
      setShopifyLoading(false);
    }
  };

  const handleShopifyPreview = async () => {
    setShopifyProductsLoading(true);
    setShopifyProducts([]);
    try {
      const res = await fetch(`${API_BASE}/v1/admin/shopify/products`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Error');
      setShopifyProducts(data.products || []);
    } catch (err: any) {
      setShopifyFeedback({ type: 'error', text: err.message });
    } finally {
      setShopifyProductsLoading(false);
    }
  };


  const fetchCatalogSource = async () => {
    try {
      const res = await fetch(`${API_BASE}/v1/admin/catalog/source`, { headers: { Authorization: `Bearer ${token}` } });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'No se pudo cargar la fuente del catálogo');
      setCatalogAvailability({ stripe_available: Boolean(data.stripe_available), shopify_available: Boolean(data.shopify_available) });
      setCatalogSource(data.source === 'shopify' ? 'shopify' : 'stripe');
      if (data.stripe_available) fetchStripeCatalog();
    } catch (error: any) {
      setCatalogFeedback({ type: 'error', text: error.message });
    }
  };

  const fetchStripeCatalog = async () => {
    setStripeProductsLoading(true);
    try {
      const res = await fetch(`${API_BASE}/v1/admin/catalog/products`, { headers: { Authorization: `Bearer ${token}` } });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'No se pudo cargar el catálogo de Stripe');
      setStripeProducts(data.products || []);
    } catch (error: any) {
      setCatalogFeedback({ type: 'error', text: error.message });
    } finally {
      setStripeProductsLoading(false);
    }
  };

  const handleCatalogSourceChange = async (source: 'stripe' | 'shopify') => {
    setCatalogSaving(true);
    setCatalogFeedback(null);
    try {
      const res = await fetch(`${API_BASE}/v1/admin/catalog/source`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ source })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'No se pudo cambiar la fuente');
      setCatalogSource(source);
      setCatalogFeedback({ type: 'success', text: t('integrations.catalog_source_saved') });
      onConnectionChange();
    } catch (error: any) {
      setCatalogFeedback({ type: 'error', text: error.message });
    } finally {
      setCatalogSaving(false);
    }
  };

  const resetCatalogForm = () => {
    setCatalogProductForm(emptyCatalogProductForm);
    setEditingCatalogProduct(null);
    setShowCatalogForm(false);
  };

  const startEditCatalogProduct = (product: any) => {
    setCatalogProductForm({
      name: product.name || '',
      description: product.description || '',
      amount: product.amount == null ? '' : String(product.amount),
      currency: (product.currency || 'MXN').toLowerCase(),
      image: product.image || '',
      appointmentEnabled: Boolean(product.appointment?.enabled),
      appointmentType: product.appointment?.type || '',
      appointmentDurationMinutes: String(product.appointment?.duration_minutes || 30),
      appointmentCollectFields: product.appointment?.collect_fields || ['name', 'email']
    });
    setEditingCatalogProduct(product.id);
    setShowCatalogForm(true);
  };

  const handleSaveCatalogProduct = async (e: React.FormEvent) => {
    e.preventDefault();
    setCatalogSaving(true);
    setCatalogFeedback(null);
    try {
      const editing = Boolean(editingCatalogProduct);
      const endpoint = editing
        ? `${API_BASE}/v1/admin/catalog/products/${encodeURIComponent(editingCatalogProduct!)}`
        : `${API_BASE}/v1/admin/catalog/products`;
      const res = await fetch(endpoint, {
        method: editing ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          ...catalogProductForm,
          amount: Number(catalogProductForm.amount),
          appointment: {
            enabled: catalogProductForm.appointmentEnabled,
            type: catalogProductForm.appointmentType,
            duration_minutes: Number(catalogProductForm.appointmentDurationMinutes),
            collect_fields: catalogProductForm.appointmentCollectFields
          }
        })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'No se pudo guardar el producto');
      await fetchStripeCatalog();
      resetCatalogForm();
      setCatalogFeedback({ type: 'success', text: t(editing ? 'integrations.catalog_product_updated' : 'integrations.catalog_product_created') });
    } catch (error: any) {
      setCatalogFeedback({ type: 'error', text: error.message });
    } finally {
      setCatalogSaving(false);
    }
  };

  const handleArchiveCatalogProduct = async (product: any) => {
    if (!confirm(t('integrations.catalog_archive_confirm', { name: product.name }))) return;
    setCatalogSaving(true);
    setCatalogFeedback(null);
    try {
      const res = await fetch(`${API_BASE}/v1/admin/catalog/products/${encodeURIComponent(product.id)}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` }
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'No se pudo archivar el producto');
      await fetchStripeCatalog();
      setCatalogFeedback({ type: 'success', text: t('integrations.catalog_product_archived') });
    } catch (error: any) {
      setCatalogFeedback({ type: 'error', text: error.message });
    } finally {
      setCatalogSaving(false);
    }
  };

  const fetchGoogleCalendarSettings = async () => {
    try {
      const res = await fetch(`${API_BASE}/v1/admin/google-calendar/settings`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (res.ok) {
        const data = await res.json();
        setCalendarConfig({
          enabled: Boolean(data.enabled),
          calendar_id: data.calendar_id || '',
          timezone: data.timezone || 'America/Mexico_City',
          duration_minutes: Number(data.duration_minutes || 30),
          collect_fields: (data.collect_fields || ['name', 'email', 'service', 'date', 'time']) as CalendarFieldKey[],
          oauth_client_configured: Boolean(data.oauth_client_configured),
          service_account_configured: Boolean(data.service_account_configured),
          user_connection_configured: Boolean(data.user_connection_configured),
          auth_mode: data.auth_mode || 'none',
          google_account_email: data.google_account_email || '',
          ready: Boolean(data.ready)
        });
        if (data.user_connection_configured) {
          fetchGoogleCalendars();
        } else {
          setGoogleCalendars([]);
        }
      }
    } catch (error) {
      console.error('Error fetching Google Calendar settings:', error);
    }
  };

  const fetchGoogleCalendars = async () => {
    try {
      setGoogleConnectionLoading(true);
      const res = await fetch(`${API_BASE}/v1/admin/google-calendar/calendars`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) {
        const errorData = await res.json().catch(() => ({}));
        throw new Error(errorData.detail || 'No se pudieron cargar los calendarios');
      }
      const data = await res.json();
      setGoogleCalendars(data.calendars || []);
    } catch (error) {
      console.error('Error fetching Google calendars:', error);
      setGoogleCalendars([]);
    } finally {
      setGoogleConnectionLoading(false);
    }
  };

  const toggleCalendarField = (field: CalendarFieldKey) => {
    setCalendarConfig((prev) => {
      const hasField = prev.collect_fields.includes(field);
      let next = hasField
        ? prev.collect_fields.filter((f) => f !== field)
        : [...prev.collect_fields, field];

      if (!next.includes('date')) next = [...next, 'date'];
      if (!next.includes('time')) next = [...next, 'time'];

      return { ...prev, collect_fields: next as CalendarFieldKey[] };
    });
  };

  const handleSaveGoogleCalendar = async () => {
    setCalendarLoading(true);
    try {
      const payload = {
        enabled: calendarConfig.enabled,
        calendar_id: calendarConfig.calendar_id.trim(),
        timezone: calendarConfig.timezone.trim() || 'America/Mexico_City',
        duration_minutes: Number(calendarConfig.duration_minutes || 30),
        collect_fields: calendarConfig.collect_fields
      };

      const res = await fetch(`${API_BASE}/v1/admin/google-calendar/settings`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`
        },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        const errorData = await res.json().catch(() => ({}));
        throw new Error(errorData.detail || t('integrations.calendar_save_error'));
      }
      const data = await res.json();
      setCalendarConfig((prev) => ({
        ...prev,
        enabled: Boolean(data.enabled),
        calendar_id: data.calendar_id || '',
        timezone: data.timezone || 'America/Mexico_City',
        duration_minutes: Number(data.duration_minutes || 30),
        collect_fields: (data.collect_fields || prev.collect_fields) as CalendarFieldKey[],
        oauth_client_configured: Boolean(data.oauth_client_configured),
        service_account_configured: Boolean(data.service_account_configured),
        user_connection_configured: Boolean(data.user_connection_configured),
        auth_mode: data.auth_mode || prev.auth_mode,
        google_account_email: data.google_account_email || prev.google_account_email,
        ready: Boolean(data.ready)
      }));
      setCalendarFeedback({ type: 'success', text: t('integrations.calendar_saved') });
    } catch (error: any) {
      console.error('Error saving Google Calendar settings:', error);
      setCalendarFeedback({ type: 'error', text: error.message || t('integrations.calendar_save_error_fallback') });
    } finally {
      setCalendarLoading(false);
    }
  };

  const handleGoogleConnect = async () => {
    try {
      setGoogleConnectionLoading(true);
      setCalendarFeedback(null);
      const res = await fetch(`${API_BASE}/auth/google/connect`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) {
        const errorData = await res.json().catch(() => ({}));
        throw new Error(errorData.detail || t('integrations.google_connect_error'));
      }
      const data = await res.json();
      window.location.href = data.auth_url;
    } catch (error: any) {
      console.error('Error starting Google OAuth:', error);
      setCalendarFeedback({ type: 'error', text: error.message || t('integrations.google_connect_error_fallback') });
      setGoogleConnectionLoading(false);
    }
  };

  const handleGoogleDisconnect = async () => {
    if (!confirm(t('integrations.google_disconnect_confirm'))) {
      return;
    }

    try {
      setGoogleConnectionLoading(true);
      setCalendarFeedback(null);
      const res = await fetch(`${API_BASE}/auth/google/disconnect`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) {
        const errorData = await res.json().catch(() => ({}));
        throw new Error(errorData.detail || 'No se pudo desconectar Google');
      }

      setGoogleCalendars([]);
      setCalendarConfig((prev) => ({
        ...prev,
        user_connection_configured: false,
        auth_mode: prev.service_account_configured ? 'service_account' : 'none',
        google_account_email: '',
        ready: prev.enabled && Boolean(prev.calendar_id) && prev.service_account_configured
      }));
      setCalendarFeedback({ type: 'success', text: t('integrations.google_disconnected') });
      onConnectionChange();
    } catch (error: any) {
      console.error('Error disconnecting Google:', error);
      setCalendarFeedback({ type: 'error', text: error.message || 'No se pudo desconectar Google.' });
    } finally {
      setGoogleConnectionLoading(false);
    }
  };

  const handleWhatsAppRequest = async () => {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/v1/admin/whatsapp/request-activation`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`
        },
        body: JSON.stringify(whatsappForm)
      });

      if (!res.ok) {
        throw new Error('Error al enviar solicitud');
      }

      setWhatsappRequestSent(true);
      setShowWhatsAppForm(false);
      // Reset form
      setWhatsappForm({
        business_name: '',
        phone_number: '',
        contact_email: '',
        additional_info: ''
      });
    } catch (error: any) {
      console.error('Error sending WhatsApp request:', error);
      alert('Error al enviar solicitud. Intenta de nuevo.');
    } finally {
      setLoading(false);
    }
  };

  const handleTwilioConfig = async () => {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/v1/admin/twilio/configure`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`
        },
        body: JSON.stringify(twilioForm)
      });

      if (!res.ok) {
        const errorData = await res.json();
        throw new Error(errorData.detail || 'Error al configurar Twilio');
      }

      const data = await res.json();
      setShowTwilioForm(false);
      await fetchWhatsAppStatus();

      // Mostrar webhook URL
      alert(t('integrations.twilio_success', { url: data.webhook_url }));

      // Reset form
      setTwilioForm({
        account_sid: '',
        auth_token: '',
        whatsapp_from: ''
      });
    } catch (error: any) {
      console.error('Error configuring Twilio:', error);
      alert(error.message || t('integrations.twilio_error'));
    } finally {
      setLoading(false);
    }
  };

  const toggleSection = (section: string) => {
    setActiveSection(activeSection === section ? null : section);
  };

  return (
    <div className="space-y-6">
      {!onboardingEcommerce && <div>
        <h2 className="text-2xl font-bold text-white mb-2">{t('integrations.title')}</h2>
        <p className="text-gray-400">
          {t('integrations.subtitle')}
        </p>
      </div>}

      {!onboardingEcommerce && <>
      {/* Redes Sociales */}
      <div className="bg-black/40 backdrop-blur border border-white/10 rounded-xl overflow-hidden">
        <button
          onClick={() => toggleSection('social')}
          className="w-full px-6 py-5 flex items-center justify-between hover:bg-white/5 transition group"
        >
          <div className="flex items-center space-x-4">
            <h3 className="text-base font-medium text-white group-hover:text-[#04d9b5] transition">
              {t('integrations.social')}
            </h3>
            <span className="text-xs text-gray-400">Facebook • Instagram</span>
          </div>
          <div className="flex items-center space-x-3">
            {connectedPagesCount > 0 ? (
              <span className="text-xs text-green-400">
                {t(connectedPagesCount === 1 ? 'integrations.connected_count' : 'integrations.connected_count_plural', { count: connectedPagesCount })}
              </span>
            ) : (
              <span className="text-xs text-gray-500">{t('integrations.not_connected_plural')}</span>
            )}
            <svg
              className={`w-4 h-4 text-[#04d9b5] transition-transform ${activeSection === 'social' ? 'rotate-180' : ''}`}
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
          </div>
        </button>

        {activeSection === 'social' && (
          <div className="px-6 py-4 border-t border-white/10 bg-black/20">
            <FacebookConnect token={token} onConnectionChange={handleConnectionChange} />
          </div>
        )}
      </div>

      {/* WhatsApp */}
      <div className="bg-black/40 backdrop-blur border border-white/10 rounded-xl overflow-hidden">
        <button
          onClick={() => toggleSection('whatsapp')}
          className="w-full px-6 py-5 flex items-center justify-between hover:bg-white/5 transition group"
        >
          <div className="flex items-center space-x-4">
            <h3 className="text-base font-medium text-white group-hover:text-[#04d9b5] transition">
              WhatsApp
            </h3>
            <span className="text-xs text-gray-400">{t('integrations.whatsapp_subtitle')}</span>
          </div>
          <div className="flex items-center space-x-3">
            {whatsappStatus?.configured ? (
              <span className="text-xs text-green-400">{t('integrations.connected')}</span>
            ) : (
              <span className="text-xs text-gray-500">{t('integrations.not_connected')}</span>
            )}
            <svg
              className={`w-4 h-4 text-[#04d9b5] transition-transform ${activeSection === 'whatsapp' ? 'rotate-180' : ''}`}
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
          </div>
        </button>

        {activeSection === 'whatsapp' && (
          <div className="px-6 py-4 border-t border-white/10 bg-black/20 space-y-4">
            <WhatsAppCloudConnect token={token} onConnectionChange={handleConnectionChange} />
            <div className="border-t border-white/10 pt-4">
              <div className="mb-3 text-xs font-semibold uppercase tracking-wide text-gray-500">Proveedor alternativo: Twilio</div>
            {whatsappStatus?.configured ? (
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  <div className="w-3 h-3 bg-green-500 rounded-full animate-pulse"></div>
                  <span className="text-green-400 font-medium text-sm">{t('integrations.whatsapp_connected')}</span>
                </div>
                <div className="bg-white/5 border border-white/10 rounded-lg p-3 space-y-2">
                  <div>
                    <div className="text-xs text-gray-400">{t('integrations.whatsapp_number')}</div>
                    <div className="text-white font-mono text-sm">{whatsappStatus.whatsapp_from}</div>
                  </div>
                  <div className="pt-2 border-t border-white/10">
                    <div className="text-xs text-gray-400 mb-1">{t('integrations.twilio_webhook')}</div>
                    <div className="text-white font-mono text-xs break-all bg-black/30 p-2 rounded">
                      {whatsappStatus.webhook_url}
                    </div>
                    <p className="text-xs text-gray-500 mt-1">
                      {t('integrations.twilio_webhook_hint')}
                    </p>
                  </div>
                </div>
                <button
                  onClick={() => {
                    setShowTwilioForm(true);
                    setTwilioForm({
                      account_sid: '',
                      auth_token: '',
                      whatsapp_from: ''
                    });
                  }}
                  className="w-full px-4 py-2 rounded-lg bg-white/5 border border-white/10 text-gray-300 hover:bg-white/10 transition text-sm"
                >
                  {t('integrations.reconfigure_credentials')}
                </button>
              </div>
            ) : whatsappRequestSent ? (
              <div className="bg-green-500/20 border border-green-500/40 rounded-lg p-4">
                <p className="text-green-300 text-sm">
                  {t('integrations.request_sent')}
                </p>
              </div>
            ) : showTwilioForm ? (
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <h4 className="text-white text-sm font-medium">{t('integrations.configure_twilio')}</h4>
                  <button
                    onClick={() => setShowTwilioForm(false)}
                    className="text-gray-400 hover:text-white text-xs"
                  >
                    ← {t('integrations.back')}
                  </button>
                </div>

                <div className="bg-blue-500/10 border border-blue-500/30 rounded-lg p-3">
                  <p className="text-blue-300 text-xs">
                    {t('integrations.twilio_credentials_hint')} <br />
                    <a href="https://console.twilio.com" target="_blank" rel="noopener noreferrer" className="underline">
                      console.twilio.com
                    </a>
                  </p>
                </div>

                <div className="space-y-3">
                  <div>
                    <label className="block text-xs text-gray-400 mb-1">Account SID *</label>
                    <input
                      type="text"
                      value={twilioForm.account_sid}
                      onChange={(e) => setTwilioForm({ ...twilioForm, account_sid: e.target.value })}
                      placeholder="ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5] font-mono"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-gray-400 mb-1">Auth Token *</label>
                    <input
                      type="password"
                      value={twilioForm.auth_token}
                      onChange={(e) => setTwilioForm({ ...twilioForm, auth_token: e.target.value })}
                      placeholder="********************************"
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5] font-mono"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-gray-400 mb-1">{t('integrations.twilio_from_number')}</label>
                    <input
                      type="text"
                      value={twilioForm.whatsapp_from}
                      onChange={(e) => setTwilioForm({ ...twilioForm, whatsapp_from: e.target.value })}
                      placeholder="whatsapp:+14155238886 o +14155238886"
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5] font-mono"
                    />
                    <p className="text-xs text-gray-500 mt-1">
                      {t('integrations.twilio_from_hint')}
                    </p>
                  </div>
                </div>

                <div className="flex gap-2">
                  <button
                    onClick={() => setShowTwilioForm(false)}
                    className="flex-1 px-4 py-2 rounded-lg bg-white/5 border border-white/10 text-gray-300 hover:bg-white/10 transition text-sm"
                  >
                    {t('integrations.cancel')}
                  </button>
                  <button
                    onClick={handleTwilioConfig}
                    disabled={loading || !twilioForm.account_sid || !twilioForm.auth_token || !twilioForm.whatsapp_from}
                    className="flex-1 px-4 py-2 rounded-lg bg-[#04d9b5]/20 border border-[#04d9b5]/40 text-[#04d9b5] hover:bg-[#04d9b5]/30 transition text-sm disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {loading ? t('integrations.saving') : t('integrations.save_config')}
                  </button>
                </div>
              </div>
            ) : showWhatsAppForm ? (
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <h4 className="text-white text-sm font-medium">{t('integrations.whatsapp_request_title')}</h4>
                  <button
                    onClick={() => setShowWhatsAppForm(false)}
                    className="text-gray-400 hover:text-white text-xs"
                  >
                    ← {t('integrations.back')}
                  </button>
                </div>

                <div className="space-y-3">
                  <div>
                    <label className="block text-xs text-gray-400 mb-1">{t('integrations.business_name')}</label>
                    <input
                      type="text"
                      value={whatsappForm.business_name}
                      onChange={(e) => setWhatsappForm({ ...whatsappForm, business_name: e.target.value })}
                      placeholder={t('integrations.business_placeholder')}
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-gray-400 mb-1">{t('integrations.phone_number')}</label>
                    <input
                      type="tel"
                      value={whatsappForm.phone_number}
                      onChange={(e) => setWhatsappForm({ ...whatsappForm, phone_number: e.target.value })}
                      placeholder="+52 1234567890"
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                    />
                    <p className="text-xs text-gray-500 mt-1">
                      {t('integrations.phone_hint')}
                    </p>
                  </div>

                  <div>
                    <label className="block text-xs text-gray-400 mb-1">{t('integrations.contact_email')}</label>
                    <input
                      type="email"
                      value={whatsappForm.contact_email}
                      onChange={(e) => setWhatsappForm({ ...whatsappForm, contact_email: e.target.value })}
                      placeholder="contacto@tunegocio.com"
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                    />
                  </div>

                  <div>
                    <label className="block text-xs text-gray-400 mb-1">{t('integrations.additional_info')}</label>
                    <textarea
                      value={whatsappForm.additional_info}
                      onChange={(e) => setWhatsappForm({ ...whatsappForm, additional_info: e.target.value })}
                      placeholder={t('integrations.additional_info_placeholder')}
                      rows={3}
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                    />
                  </div>
                </div>

                <div className="flex gap-2">
                  <button
                    onClick={() => setShowWhatsAppForm(false)}
                    className="flex-1 px-4 py-2 rounded-lg bg-white/5 border border-white/10 text-gray-300 hover:bg-white/10 transition text-sm"
                  >
                    {t('integrations.cancel')}
                  </button>
                  <button
                    onClick={handleWhatsAppRequest}
                    disabled={loading || !whatsappForm.business_name || !whatsappForm.phone_number || !whatsappForm.contact_email}
                    className="flex-1 px-4 py-2 rounded-lg bg-[#04d9b5]/20 border border-[#04d9b5]/40 text-[#04d9b5] hover:bg-[#04d9b5]/30 transition text-sm disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {loading ? t('integrations.sending') : t('integrations.send_request')}
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <p className="text-gray-300 text-sm">
                  {t('integrations.whatsapp_intro')}
                </p>
                <ul className="space-y-2 text-xs text-gray-400">
                  <li className="flex items-center gap-2">
                    <svg className="w-3 h-3 text-[#04d9b5]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                    </svg>
                    {t('integrations.ai_replies')}
                  </li>
                  <li className="flex items-center gap-2">
                    <svg className="w-3 h-3 text-[#04d9b5]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                    </svg>
                    {t('integrations.catalog_integration')}
                  </li>
                  <li className="flex items-center gap-2">
                    <svg className="w-3 h-3 text-[#04d9b5]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                    </svg>
                    {t('integrations.support_247')}
                  </li>
                </ul>

                <div className="space-y-2 pt-2">
                  <button
                    onClick={() => setShowWhatsAppForm(true)}
                    className="w-full px-4 py-2 rounded-lg bg-[#04d9b5]/20 border border-[#04d9b5]/40 text-[#04d9b5] hover:bg-[#04d9b5]/30 transition text-sm"
                  >
                    {t('integrations.request_activation')}
                  </button>
                  <p className="text-xs text-gray-400">
                    {t('integrations.request_activation_hint')}
                  </p>
                </div>
              </div>
            )}
            </div>
          </div>
        )}
      </div>

      {/* Google Calendar */}
      <div className="bg-black/40 backdrop-blur border border-white/10 rounded-xl overflow-hidden">
        <button
          onClick={() => toggleSection('calendar')}
          className="w-full px-6 py-5 flex items-center justify-between hover:bg-white/5 transition group"
        >
          <div className="flex items-center space-x-4">
            <h3 className="text-base font-medium text-white group-hover:text-[#04d9b5] transition">
              Google Calendar
            </h3>
            <span className="text-xs text-gray-400">{t('integrations.calendar_subtitle')}</span>
          </div>
          <div className="flex items-center space-x-3">
            {calendarConfig.ready ? (
              <span className="text-xs text-green-400">{t('integrations.ready')}</span>
            ) : (
              <span className="text-xs text-gray-500">{t('integrations.pending')}</span>
            )}
            <svg
              className={`w-4 h-4 text-[#04d9b5] transition-transform ${activeSection === 'calendar' ? 'rotate-180' : ''}`}
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
          </div>
        </button>

        {activeSection === 'calendar' && (
          <div className="px-6 py-4 border-t border-white/10 bg-black/20 space-y-4">
            {calendarFeedback && (
              <div className={`rounded-lg border p-3 text-sm ${calendarFeedback.type === 'success' ? 'border-green-500/40 bg-green-500/10 text-green-300' : 'border-red-500/40 bg-red-500/10 text-red-200'}`}>
                {calendarFeedback.text}
              </div>
            )}

            <div className="rounded-lg bg-white/5 border border-white/10 p-4 space-y-3">
              <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                <div>
                  <p className="text-sm text-white font-medium">{t('integrations.google_account')}</p>
                  <p className="text-xs text-gray-400">
                    {calendarConfig.user_connection_configured
                      ? t('integrations.google_connected_as', { email: calendarConfig.google_account_email || t('integrations.google_no_email') })
                      : t('integrations.google_connect_hint')}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {calendarConfig.user_connection_configured ? (
                    <>
                      <button
                        onClick={fetchGoogleCalendars}
                        disabled={googleConnectionLoading}
                        className="px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-sm text-white hover:bg-white/10 transition disabled:opacity-50"
                      >
                        {googleConnectionLoading ? t('integrations.refreshing') : t('integrations.refresh_calendars')}
                      </button>
                      <button
                        onClick={handleGoogleDisconnect}
                        disabled={googleConnectionLoading}
                        className="px-3 py-2 rounded-lg bg-red-500/10 border border-red-500/30 text-sm text-red-300 hover:bg-red-500/20 transition disabled:opacity-50"
                      >
                        {t('integrations.disconnect_google')}
                      </button>
                    </>
                  ) : (
                    <button
                      onClick={handleGoogleConnect}
                      disabled={googleConnectionLoading || !calendarConfig.oauth_client_configured}
                      className="px-3 py-2 rounded-lg bg-[#04d9b5]/20 border border-[#04d9b5]/40 text-sm text-[#04d9b5] hover:bg-[#04d9b5]/30 transition disabled:opacity-50"
                    >
                      {googleConnectionLoading ? t('integrations.connecting') : t('integrations.connect_google')}
                    </button>
                  )}
                </div>
              </div>

              {!calendarConfig.oauth_client_configured && (
                <div className="rounded-lg border border-orange-500/30 bg-orange-500/10 p-3 text-xs text-orange-300">
                  {t('integrations.oauth_missing')}
                </div>
              )}
            </div>

            <div className="flex items-center justify-between rounded-lg bg-white/5 border border-white/10 p-3">
              <div>
                <p className="text-sm text-white font-medium">{t('integrations.auto_schedule')}</p>
                <p className="text-xs text-gray-400">{t('integrations.auto_schedule_hint')}</p>
              </div>
              <button
                onClick={() => setCalendarConfig((prev) => ({ ...prev, enabled: !prev.enabled }))}
                className={`w-14 h-8 rounded-full transition ${calendarConfig.enabled ? 'bg-[#04d9b5]' : 'bg-gray-600'}`}
              >
                <div className={`w-6 h-6 bg-white rounded-full transition-transform ${calendarConfig.enabled ? 'translate-x-7' : 'translate-x-1'}`} />
              </button>
            </div>

            <div className="space-y-3">
              {calendarConfig.user_connection_configured && (
                <div>
                  <label className="block text-xs text-gray-400 mb-1">{t('integrations.google_calendar')}</label>
                  <select
                    value={calendarConfig.calendar_id}
                    onChange={(e) => {
                      const selectedId = e.target.value;
                      const selectedCalendar = googleCalendars.find((calendar) => calendar.id === selectedId);
                      setCalendarConfig((prev) => ({
                        ...prev,
                        calendar_id: selectedId,
                        timezone: selectedCalendar?.time_zone || prev.timezone
                      }));
                    }}
                    className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                  >
                    <option value="">{t('integrations.select_calendar')}</option>
                    {googleCalendars.map((calendar) => (
                      <option key={calendar.id} value={calendar.id}>
                        {calendar.primary ? t('integrations.primary') : calendar.summary} ({calendar.id})
                      </option>
                    ))}
                  </select>
                  <p className="mt-1 text-xs text-gray-500">
                    {googleConnectionLoading ? t('integrations.loading_calendars') : t('integrations.manual_calendar_hint')}
                  </p>
                </div>
              )}
              <div>
                <label className="block text-xs text-gray-400 mb-1">Calendar ID</label>
                <input
                  type="text"
                  value={calendarConfig.calendar_id}
                  onChange={(e) => setCalendarConfig((prev) => ({ ...prev, calendar_id: e.target.value }))}
                  placeholder="ej. negocio@group.calendar.google.com"
                  className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm placeholder-gray-500 focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                />
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs text-gray-400 mb-1">{t('integrations.timezone')}</label>
                  <select
                    value={calendarConfig.timezone}
                    onChange={(e) => setCalendarConfig((prev) => ({ ...prev, timezone: e.target.value }))}
                    className="w-full px-3 py-2 rounded-lg bg-[#0f0f17] border border-white/10 text-white text-sm focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                  >
                    <optgroup label={t('integrations.timezone_mexico')}>
                      <option value="America/Mexico_City">{t('integrations.timezone_mexico_city')}</option>
                      <option value="America/Cancun">{t('integrations.timezone_cancun')}</option>
                      <option value="America/Monterrey">Monterrey (CST/CDT)</option>
                      <option value="America/Chihuahua">Chihuahua (MST/MDT)</option>
                      <option value="America/Tijuana">Tijuana (PST/PDT)</option>
                      <option value="America/Guatemala">Guatemala (CST)</option>
                    </optgroup>
                    <optgroup label={t('integrations.timezone_south_america')}>
                      <option value="America/Bogota">Bogotá (COT)</option>
                      <option value="America/Lima">Lima (PET)</option>
                      <option value="America/Santiago">Santiago (CLT)</option>
                      <option value="America/Buenos_Aires">Buenos Aires (ART)</option>
                      <option value="America/Sao_Paulo">São Paulo (BRT)</option>
                      <option value="America/Caracas">Caracas (VET)</option>
                    </optgroup>
                    <optgroup label={t('integrations.timezone_spain')}>
                      <option value="Europe/Madrid">Madrid (CET/CEST)</option>
                    </optgroup>
                    <optgroup label={t('integrations.timezone_usa')}>
                      <option value="America/New_York">{t('integrations.timezone_new_york')}</option>
                      <option value="America/Chicago">Chicago (CST/CDT)</option>
                      <option value="America/Denver">Denver (MST/MDT)</option>
                      <option value="America/Los_Angeles">{t('integrations.timezone_los_angeles')}</option>
                    </optgroup>
                    <optgroup label={t('integrations.timezone_other')}>
                      <option value="UTC">UTC</option>
                    </optgroup>
                  </select>
                </div>
                <div>
                  <label className="block text-xs text-gray-400 mb-1">{t('integrations.duration')}</label>
                  <input
                    type="number"
                    min={15}
                    max={180}
                    value={calendarConfig.duration_minutes}
                    onChange={(e) => setCalendarConfig((prev) => ({ ...prev, duration_minutes: Number(e.target.value || 30) }))}
                    className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                  />
                </div>
              </div>
            </div>

            <div className="rounded-lg bg-white/5 border border-white/10 p-3">
              <p className="text-sm text-white font-medium mb-2">{t('integrations.collect_fields')}</p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                {CALENDAR_FIELD_OPTIONS.map((field) => (
                  <label key={field.key} className="flex items-center gap-2 text-sm text-gray-300">
                    <input
                      type="checkbox"
                      checked={calendarConfig.collect_fields.includes(field.key)}
                      disabled={field.key === 'date' || field.key === 'time'}
                      onChange={() => toggleCalendarField(field.key)}
                      className="accent-[#04d9b5]"
                    />
                    <span>{t(field.labelKey)}</span>
                  </label>
                ))}
              </div>
              <p className="text-xs text-gray-500 mt-2">{t('integrations.required_date_time')}</p>
            </div>

            <div className={`rounded-lg border p-3 text-xs ${calendarConfig.user_connection_configured || calendarConfig.service_account_configured ? 'bg-green-500/10 border-green-500/30 text-green-300' : 'bg-orange-500/10 border-orange-500/30 text-orange-300'}`}>
              {calendarConfig.user_connection_configured
                ? t('integrations.calendar_user_mode')
                : calendarConfig.service_account_configured
                  ? t('integrations.calendar_service_mode')
                  : t('integrations.calendar_missing_mode')}
            </div>

            <button
              onClick={handleSaveGoogleCalendar}
              disabled={calendarLoading || !calendarConfig.calendar_id}
              className="w-full px-4 py-2 rounded-lg bg-[#04d9b5]/20 border border-[#04d9b5]/40 text-[#04d9b5] hover:bg-[#04d9b5]/30 transition text-sm disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {calendarLoading ? t('integrations.saving') : t('integrations.save_calendar')}
            </button>
          </div>
        )}
      </div>
      </>}

      {/* E-commerce */}
      <div className="bg-black/40 backdrop-blur border border-white/10 rounded-xl overflow-hidden">
        <button
          onClick={() => toggleSection('ecommerce')}
          className="w-full px-6 py-5 flex items-center justify-between hover:bg-white/5 transition group"
        >
          <div className="flex items-center space-x-4">
            <h3 className="text-base font-medium text-white group-hover:text-[#04d9b5] transition">
              E-commerce
            </h3>
            <span className="text-xs text-gray-400">{canUseEcommerce ? 'Stripe · Mercado Libre · Shopify · Catálogo' : 'Stripe · Catálogo'}</span>
          </div>
          <div className="flex items-center space-x-3">
            <svg
              className={`w-4 h-4 text-[#04d9b5] transition-transform ${activeSection === 'ecommerce' ? 'rotate-180' : ''}`}
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
          </div>
        </button>

        {activeSection === 'ecommerce' && (
          <div className="px-6 py-4 border-t border-white/10 bg-black/20 space-y-6">
            {/* Stripe - Multi-brand */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-sm font-medium text-white">Stripe</h4>
              </div>
              <p className="text-xs text-gray-400 mb-3">
                {t('integrations.stripe_desc')}
              </p>

              {/* Lista de marcas/tenants con Stripe */}
              <div className="space-y-2">
                {tenants.length > 0 ? (
                  tenants.map((tenant) => (
                    <div
                      key={tenant.slug}
                      className="flex items-center justify-between p-3 rounded-lg bg-white/5 border border-white/10"
                    >
                      <div className="flex-1">
                        <div className="text-white text-sm font-medium">{tenant.name}</div>
                        <div className="text-xs text-gray-500">{tenant.slug}</div>
                      </div>
                      <div className="flex items-center gap-2">
                        {tenant.stripe_acct ? (
                          <>
                            <span className="text-xs text-green-400">{t('integrations.connected')}</span>
                            <button
                              onClick={() => document.getElementById('stripe-product-catalog')?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
                              className={ecommerceActionButtonClass}
                            >
                              Administrar productos
                            </button>
                            <button
                              onClick={() => window.open(`${API_BASE}/v1/admin/stripe/dashboard?tenant_slug=${tenant.slug}&token=${token}`, '_blank')}
                              className={ecommerceActionButtonClass}
                            >
                              Dashboard Stripe
                            </button>
                          </>
                        ) : (
                          <button
                            onClick={async () => {
                              // Redirigir con token en la URL ya que es una redirección de Stripe
                              window.location.href = `${API_BASE}/v1/admin/stripe/onboard?tenant_slug=${tenant.slug}&token=${token}`;
                            }}
                            className={ecommerceActionButtonClass}
                          >
                            {t('integrations.connect')}
                          </button>
                        )}
                      </div>
                    </div>
                  ))
                ) : (
                  <div className="text-xs text-gray-500 text-center py-2">
                    {t('integrations.no_brands')}
                  </div>
                )}
              </div>
            </div>

            <div className="border-t border-white/10"></div>

            {/* Mercado Libre */}
            {canUseEcommerce && (onboardingEcommerce ? <div className="space-y-3 rounded-xl border border-white/10 bg-white/[0.03] p-4">
              <div>
                <h4 className="text-sm font-semibold text-white">Mercado Libre</h4>
                <p className="mt-1 text-xs text-gray-400">La conexión con Mercado Libre estará disponible próximamente.</p>
              </div>
              <button type="button" disabled className="cursor-not-allowed rounded-lg border border-white/10 bg-white/5 px-4 py-2 text-xs text-gray-500">Próximamente</button>
            </div> : <div className="space-y-3 rounded-xl border border-white/10 bg-white/[0.03] p-4">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <h4 className="text-sm font-semibold text-white">Mercado Libre</h4>
                  <p className="text-xs text-gray-400 mt-1">Conecta tu cuenta, prepara respuestas y apruébalas desde el WhatsApp de notificaciones antes de publicarlas.</p>
                </div>
                <span className={`text-xs ${mercadoLibreStatus?.connected ? 'text-green-400' : 'text-gray-500'}`}>{mercadoLibreStatus?.connected ? `Conectado · ${mercadoLibreStatus.nickname || 'Cuenta vinculada'}` : 'Sin conectar'}</span>
              </div>
              {mercadoLibreFeedback && <p className="text-xs text-[#04d9b5]">{mercadoLibreFeedback}</p>}
              {!mercadoLibreStatus?.connected ? (
                <button onClick={connectMercadoLibre} disabled={mercadoLibreLoading} className={ecommerceActionButtonClass}>{mercadoLibreLoading ? 'Conectando...' : 'Conectar Mercado Libre'}</button>
              ) : (
                <div className="space-y-3">
                  <div className="flex gap-2">
                    <button onClick={fetchMercadoLibreQuestions} disabled={mercadoLibreLoading} className="px-3 py-2 rounded-lg bg-white/10 border border-white/15 text-white text-xs disabled:opacity-50">{mercadoLibreLoading ? 'Cargando...' : 'Consultar preguntas pendientes'}</button>
                    <button onClick={disconnectMercadoLibre} disabled={mercadoLibreLoading} className="px-3 py-2 rounded-lg border border-red-400/30 text-red-300 text-xs disabled:opacity-50">Desconectar</button>
                  </div>
                  {mercadoLibreQuestions.map((question: any) => (
                    <div key={question.id} className="rounded-lg border border-white/10 p-3 space-y-2">
                      <p className="text-xs text-gray-300">{question.text}</p>
                      <textarea rows={2} value={mercadoLibreDrafts[String(question.id)] || ''} onChange={e => setMercadoLibreDrafts(prev => ({ ...prev, [String(question.id)]: e.target.value }))} placeholder="Escribe una respuesta..." className="w-full px-3 py-2 rounded-lg bg-black/20 border border-white/10 text-white text-xs" />
                      <button onClick={() => requestMercadoLibreApproval(question)} disabled={mercadoLibreLoading || !(mercadoLibreDrafts[String(question.id)] || '').trim()} className="px-3 py-2 rounded-lg bg-[#04d9b5]/15 border border-[#04d9b5]/30 text-[#04d9b5] text-xs disabled:opacity-40">Enviar a WhatsApp para aprobar</button>
                    </div>
                  ))}
                  {mercadoLibreQuestions.length === 0 && <p className="text-xs text-gray-500">No hay preguntas cargadas. Consulta para revisar las pendientes.</p>}
                </div>
              )}
            </div>)}

            {canUseEcommerce && <div className="border-t border-white/10"></div>}


            {/* Catálogo de productos: Stripe o Shopify */}
            <div id="stripe-product-catalog" className="space-y-4">
              <div>
                <h4 className="text-sm font-medium text-white">{t('integrations.product_catalog')}</h4>
                <p className="text-xs text-gray-400 mt-1">{t('integrations.catalog_desc')}</p>
              </div>

              {catalogFeedback && (
                <div className={`p-3 rounded-lg text-xs ${catalogFeedback.type === 'success' ? 'bg-green-500/10 border border-green-500/30 text-green-300' : 'bg-red-500/10 border border-red-500/30 text-red-300'}`}>
                  {catalogFeedback.text}
                </div>
              )}

              {canUseEcommerce && catalogAvailability.stripe_available && catalogAvailability.shopify_available ? (
                <label className="block space-y-2">
                  <span className="text-xs text-gray-300">{t('integrations.catalog_source')}</span>
                  <select
                    value={catalogSource}
                    onChange={(e) => handleCatalogSourceChange(e.target.value as 'stripe' | 'shopify')}
                    disabled={catalogSaving}
                    className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-sm focus:outline-none focus:ring-1 focus:ring-[#04d9b5]"
                  >
                    <option value="stripe" className="bg-gray-900">Stripe — {t('integrations.internal_catalog')}</option>
                    <option value="shopify" className="bg-gray-900">Shopify — {t('integrations.shopify_catalog')}</option>
                  </select>
                  <span className="text-xs text-gray-500">{t('integrations.catalog_source_hint')}</span>
                </label>
              ) : (
                <p className="text-xs text-gray-400">
                  {catalogAvailability.stripe_available
                    ? t('integrations.catalog_using_stripe')
                    : catalogAvailability.shopify_available
                      ? t('integrations.catalog_using_shopify')
                      : t('integrations.catalog_connect_hint')}
                </p>
              )}

              {catalogAvailability.stripe_available && (
                <div className="space-y-3 rounded-xl border border-white/10 bg-white/[0.03] p-4">
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <h5 className="text-sm font-medium text-white">{t('integrations.internal_catalog')}</h5>
                      <p className="text-xs text-gray-500 mt-1">{t('integrations.catalog_limit', { count: stripeProducts.length, max: maxCatalogProducts })}</p>
                    </div>
                    <button
                      onClick={() => { setCatalogProductForm(emptyCatalogProductForm); setEditingCatalogProduct(null); setShowCatalogForm(true); }}
                      disabled={stripeProducts.length >= maxCatalogProducts || catalogSaving}
                      className="px-3 py-2 rounded-lg bg-[#04d9b5]/15 border border-[#04d9b5]/30 text-[#04d9b5] text-xs disabled:opacity-40"
                    >
                      + {t('integrations.add_product')}
                    </button>
                  </div>

                  {showCatalogForm && (
                    <form onSubmit={handleSaveCatalogProduct} className="space-y-3 rounded-lg border border-white/10 bg-black/20 p-3">
                      <h6 className="text-xs font-semibold text-white">{t(editingCatalogProduct ? 'integrations.edit_product' : 'integrations.new_product')}</h6>
                      <input required value={catalogProductForm.name} onChange={(e) => setCatalogProductForm(p => ({ ...p, name: e.target.value }))} placeholder={t('integrations.product_name')} className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-xs" />
                      <textarea value={catalogProductForm.description} onChange={(e) => setCatalogProductForm(p => ({ ...p, description: e.target.value }))} placeholder={t('integrations.product_description')} rows={3} className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-xs" />
                      <div className="grid grid-cols-2 gap-2">
                        <input required type="number" min="0.01" step="0.01" value={catalogProductForm.amount} onChange={(e) => setCatalogProductForm(p => ({ ...p, amount: e.target.value }))} placeholder={t('integrations.product_price')} className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-xs" />
                        <select value={catalogProductForm.currency} onChange={(e) => setCatalogProductForm(p => ({ ...p, currency: e.target.value }))} className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-xs">
                          <option value="mxn" className="bg-gray-900">MXN</option>
                          <option value="usd" className="bg-gray-900">USD</option>
                          <option value="eur" className="bg-gray-900">EUR</option>
                        </select>
                      </div>
                      <input type="url" value={catalogProductForm.image} onChange={(e) => setCatalogProductForm(p => ({ ...p, image: e.target.value }))} placeholder={t('integrations.product_image_url')} className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/10 text-white text-xs" />
                      <label className="flex items-center justify-between gap-3 rounded-lg border border-white/10 bg-white/[0.03] p-3">
                        <span>
                          <span className="block text-sm font-medium text-white">Este producto es una cita</span>
                          <span className="mt-1 block text-xs text-gray-400">Se solicitará un horario y el pago antes de confirmar en Google Calendar.</span>
                        </span>
                        <input type="checkbox" checked={catalogProductForm.appointmentEnabled} onChange={e => setCatalogProductForm(p => ({ ...p, appointmentEnabled: e.target.checked }))} className="h-4 w-4 accent-[#04d9b5]" />
                      </label>
                      {catalogProductForm.appointmentEnabled && <div className="space-y-3 rounded-lg border border-[#04d9b5]/20 bg-[#04d9b5]/5 p-3">
                        <input required value={catalogProductForm.appointmentType} onChange={e => setCatalogProductForm(p => ({ ...p, appointmentType: e.target.value }))} placeholder="Tipo de cita (ej. Consulta inicial)" className="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white" />
                        <label className="block text-xs text-gray-300">Duración
                          <select value={catalogProductForm.appointmentDurationMinutes} onChange={e => setCatalogProductForm(p => ({ ...p, appointmentDurationMinutes: e.target.value }))} className="mt-1 w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white">
                            {[15, 30, 45, 60, 90, 120].map(minutes => <option key={minutes} value={minutes} className="bg-gray-900">{minutes} minutos</option>)}
                          </select>
                        </label>
                        <fieldset className="space-y-2">
                          <legend className="text-xs text-gray-300">Datos que pediremos antes del pago</legend>
                          {CALENDAR_FIELD_OPTIONS.filter(field => !['date', 'time', 'service'].includes(field.key)).map(field => <label key={field.key} className="flex items-center gap-2 text-xs text-gray-300">
                            <input type="checkbox" checked={field.key === 'name' || catalogProductForm.appointmentCollectFields.includes(field.key)} disabled={field.key === 'name'} onChange={e => setCatalogProductForm(p => ({ ...p, appointmentCollectFields: e.target.checked ? [...p.appointmentCollectFields, field.key] : p.appointmentCollectFields.filter(key => key !== field.key) }))} className="accent-[#04d9b5]" />
                            {field.key === 'name' ? 'Nombre (requerido)' : t(field.labelKey)}
                          </label>)}
                        </fieldset>
                        <p className="text-xs text-gray-400">Los horarios se consultan según la disponibilidad y zona horaria configuradas en Google Calendar. Stripe debe confirmar el pago para crear la cita.</p>
                      </div>}
                      <div className="flex justify-end gap-2">
                        <button type="button" onClick={resetCatalogForm} className="px-3 py-2 text-xs text-gray-400">{t('integrations.cancel')}</button>
                        <button type="submit" disabled={catalogSaving} className="px-3 py-2 rounded-lg bg-[#04d9b5]/20 border border-[#04d9b5]/40 text-[#04d9b5] text-xs disabled:opacity-50">{catalogSaving ? t('integrations.saving') : t('integrations.save_product')}</button>
                      </div>
                    </form>
                  )}

                  {stripeProductsLoading ? (
                    <p className="text-xs text-gray-500">{t('integrations.loading_catalog')}</p>
                  ) : stripeProducts.length ? (
                    <div className="space-y-2">
                      {stripeProducts.map((product) => (
                        <div key={product.id} className="flex items-center gap-3 rounded-lg border border-white/10 bg-white/[0.03] p-3">
                          {product.image ? <img src={product.image} alt="" className="h-12 w-12 rounded-md object-cover bg-white/5" /> : <div className="h-12 w-12 rounded-md bg-white/5 flex items-center justify-center text-gray-600 text-xs">—</div>}
                          <div className="min-w-0 flex-1">
                            <p className="text-xs font-medium text-white truncate">{product.name}{product.appointment?.enabled ? <span className="ml-2 rounded-full border border-[#04d9b5]/30 bg-[#04d9b5]/10 px-2 py-0.5 text-[10px] text-[#04d9b5]">Cita · {product.appointment.type}</span> : null}</p>
                            <p className="text-xs text-[#04d9b5] mt-1">{product.price_display}</p>
                          </div>
                          <button onClick={() => startEditCatalogProduct(product)} disabled={catalogSaving} className="text-xs text-gray-300 hover:text-white">{t('integrations.edit')}</button>
                          <button onClick={() => handleArchiveCatalogProduct(product)} disabled={catalogSaving} className="text-xs text-red-400 hover:text-red-300">{t('integrations.archive')}</button>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-xs text-gray-500">{t('integrations.catalog_empty')}</p>
                  )}
                </div>
              )}
            </div>

      {/* ── Shopify: solo E-commerce ── */}
      {canUseEcommerce && <div className="border border-white/10 rounded-xl overflow-hidden bg-white/5">
        <button
          onClick={() => {
            const nextExpanded = !shopifyExpanded;
            setShopifyExpanded(nextExpanded);
            if (nextExpanded && shopifyStatus?.connected) void handleShopifyPreview();
          }}
          aria-expanded={shopifyExpanded}
          className="w-full px-6 py-5 flex items-center justify-between hover:bg-white/5 transition group"
        >
          <div className="flex items-center space-x-4">
            <h3 className="text-base font-medium text-white group-hover:text-[#04d9b5] transition">
              Shopify
            </h3>
            <span className="text-xs text-gray-400">{t('integrations.shopify_subtitle')}</span>
          </div>
          <div className="flex items-center space-x-3">
            {shopifyStatus?.connected
              ? <span className="text-xs text-green-400">● {t('integrations.connected')}</span>
              : <span className="text-xs text-gray-500">{t('integrations.not_connected')}</span>}
            <svg
              className={`w-4 h-4 text-[#04d9b5] transition-transform ${shopifyExpanded ? 'rotate-180' : ''}`}
              fill="none" viewBox="0 0 24 24" stroke="currentColor"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
            </svg>
          </div>
        </button>

        {shopifyExpanded && (
          <div className="px-6 py-5 border-t border-white/10 bg-black/20 space-y-5">

            {shopifyFeedback && (
              <div className={`p-3 rounded-lg text-sm ${shopifyFeedback.type === 'success' ? 'bg-green-500/20 border border-green-500/40 text-green-300' : 'bg-red-500/20 border border-red-500/40 text-red-300'}`}>
                {shopifyFeedback.text}
              </div>
            )}

            {shopifyStatus?.connected ? (
              <div className="space-y-4">
                <div className="flex items-center justify-between p-4 rounded-xl bg-green-500/10 border border-green-500/20">
                  <div>
                    <p className="text-white font-medium text-sm">{shopifyStatus.shopName || shopifyStatus.domain}</p>
                    <p className="text-gray-400 text-xs mt-0.5">{shopifyStatus.domain}</p>
                  </div>
                  <button
                    onClick={handleShopifyDisconnect}
                    disabled={shopifyLoading}
                    className="text-red-400 hover:text-red-300 text-xs disabled:opacity-50"
                  >
                    {t('integrations.disconnect')}
                  </button>
                </div>

                {shopifyProductsLoading && <p className="text-xs text-gray-400">Cargando catálogo de Shopify…</p>}
                {shopifyProducts.length > 0 && (
                  <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
                    {shopifyProducts.map((p, i) => (
                      <div key={p.id || i} className="flex items-center gap-3 p-2 rounded-lg bg-white/5 border border-white/10">
                        {p.image && <img src={p.image} alt={p.name} className="w-10 h-10 rounded object-cover flex-shrink-0" />}
                        <div className="min-w-0">
                          <p className="text-white text-xs font-medium truncate">{p.name}</p>
                          <p className="text-[#04d9b5] text-xs">{p.price || '—'}</p>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
                {!shopifyProductsLoading && shopifyProducts.length === 0 && <p className="text-xs text-gray-500">No hay productos sincronizados para mostrar.</p>}
              </div>
            ) : (
              <div className="space-y-4">
                <p className="text-gray-400 text-xs">
                  {t('integrations.shopify_connect_desc')}
                </p>

                {/* Opción principal: OAuth (un clic) */}
                <form onSubmit={handleShopifyOAuth} className="space-y-3 p-4 rounded-xl bg-[#04d9b5]/5 border border-[#04d9b5]/20">
                  <p className="text-[#04d9b5] text-xs font-semibold">{t('integrations.recommended_oauth')}</p>
                  <div>
                    <input
                      type="text"
                      required
                      placeholder="mi-tienda.myshopify.com"
                      value={shopifyForm.domain}
                      onChange={e => setShopifyForm(prev => ({ ...prev, domain: e.target.value }))}
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/15 text-white text-sm placeholder-gray-500 focus:outline-none focus:border-[#04d9b5]/60"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={shopifyLoading}
                    className={`${ecommerceActionButtonClass} w-full`}
                  >
                    {shopifyLoading ? t('integrations.redirecting') : t('integrations.authorize_shopify')}
                  </button>
                  <p className="text-gray-500 text-xs">{t('integrations.shopify_oauth_hint')}</p>
                </form>

                {/* Opción avanzada: token manual */}
                <details className="group">
                  <summary className="text-gray-500 text-xs cursor-pointer hover:text-gray-300">
                    {t('integrations.advanced_token')}
                  </summary>
                  <form onSubmit={handleShopifyConnect} className="space-y-3 mt-3">
                    <div className="flex gap-2">
                      <button type="button" onClick={() => setShopifyForm(prev => ({ ...prev, tokenType: 'admin' }))}
                        className={`flex-1 py-1.5 rounded text-xs border ${shopifyForm.tokenType === 'admin' ? 'bg-[#04d9b5]/20 border-[#04d9b5]/50 text-[#04d9b5]' : 'bg-white/5 border-white/10 text-gray-500'}`}>
                        Admin Token
                      </button>
                      <button type="button" onClick={() => setShopifyForm(prev => ({ ...prev, tokenType: 'storefront' }))}
                        className={`flex-1 py-1.5 rounded text-xs border ${shopifyForm.tokenType === 'storefront' ? 'bg-[#04d9b5]/20 border-[#04d9b5]/50 text-[#04d9b5]' : 'bg-white/5 border-white/10 text-gray-500'}`}>
                        Storefront Token
                      </button>
                    </div>
                    <input type="password" required
                      placeholder={shopifyForm.tokenType === 'admin' ? 'shpat_...' : t('integrations.storefront_token_placeholder')}
                      value={shopifyForm.tokenType === 'admin' ? shopifyForm.adminToken : shopifyForm.storefrontToken}
                      onChange={e => setShopifyForm(prev => shopifyForm.tokenType === 'admin'
                        ? { ...prev, adminToken: e.target.value }
                        : { ...prev, storefrontToken: e.target.value })}
                      className="w-full px-3 py-2 rounded-lg bg-white/5 border border-white/15 text-white text-sm placeholder-gray-500 focus:outline-none focus:border-[#04d9b5]/60"
                    />
                    <button type="submit" disabled={shopifyLoading}
                      className="w-full py-2 rounded-lg bg-white/10 border border-white/20 text-white text-sm hover:bg-white/15 transition disabled:opacity-50">
                      {shopifyLoading ? t('integrations.saving') : t('integrations.save_token')}
                    </button>
                  </form>
                </details>
              </div>
            )}
          </div>
        )}
      </div>}
          </div>
        )}
      </div>

      {!onboardingEcommerce && <>
      {/* Web */}
      <div className="bg-black/40 backdrop-blur border border-white/10 rounded-xl overflow-hidden">
        <button
          onClick={() => toggleSection('web')}
          className="w-full px-6 py-5 flex items-center justify-between hover:bg-white/5 transition group"
        >
          <div className="flex items-center space-x-4">
            <h3 className="text-base font-medium text-white group-hover:text-[#04d9b5] transition">
              {t('integrations.web_pages')}
            </h3>
            <span className="text-xs text-gray-400">{t('integrations.web_subtitle')}</span>
          </div>
          <div className="flex items-center space-x-3">
            <span className="text-xs text-green-400">{t('integrations.one_site')}</span>
            <svg
              className={`w-4 h-4 text-[#04d9b5] transition-transform ${activeSection === 'web' ? 'rotate-180' : ''}`}
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
          </div>
        </button>

        {activeSection === 'web' && (
          <div className="px-6 py-4 border-t border-white/10 bg-black/20 space-y-4">
            <p className="text-gray-300 text-xs">
              {t('integrations.web_desc')}
            </p>
            <div className="space-y-2">
              <div className="flex items-center justify-between p-3 rounded-lg bg-white/5 border border-white/10">
                <span className="text-white text-sm">acidia.app</span>
                <button className="text-red-400 hover:text-red-300 text-xs">{t('integrations.delete')}</button>
              </div>
            </div>
            <button className="px-4 py-2 rounded-lg bg-[#04d9b5]/20 border border-[#04d9b5]/40 text-[#04d9b5] hover:bg-[#04d9b5]/30 transition text-sm">
              {t('integrations.add_website')}
            </button>
          </div>
        )}
      </div>
      </>}


    </div>
  );
}
