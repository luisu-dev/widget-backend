import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import BrandConfig from '../components/dashboard/BrandConfig';
import Integrations from '../components/Integrations';
import { API_BASE } from '../config'

interface User {
  id: number;
  email: string;
  tenant: string;
  role: string;
}

interface Tenant {
  slug: string;
  name: string;
  whatsapp?: string;
  settings?: {
    bot_enabled?: boolean;
    whatsapp_link?: string;
    orders_notify_phone?: string;
    widget_chips?: string[];
    bot_off_message?: string;
    fb_page_id?: string;
    fb_page_token?: string;
    fb_page_name?: string;
    ig_user_id?: string;
    ig_user_ids?: string[];
  };
}

interface Profile {
  user: User;
  tenant: Tenant;
  plan?: string;
  plan_origin?: string;
}

// ─── Helpers ───────────────────────────────────────────────────────────────

function MdSwitch({
  checked,
  onChange,
  disabled,
}: {
  checked: boolean;
  onChange: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      role="switch"
      aria-checked={checked}
      onClick={onChange}
      disabled={disabled}
      className="relative inline-flex items-center transition-all"
      style={{
        width: 52,
        height: 32,
        borderRadius: 16,
        background: checked ? 'var(--md-primary)' : 'var(--md-outline)',
        opacity: disabled ? 0.38 : 1,
        cursor: disabled ? 'not-allowed' : 'pointer',
        border: 'none',
        outline: 'none',
        flexShrink: 0,
      }}
    >
      <span
        style={{
          position: 'absolute',
          left: checked ? 24 : 4,
          width: 24,
          height: 24,
          borderRadius: '50%',
          background: checked ? 'var(--md-on-primary)' : 'var(--md-surface-container-high)',
          boxShadow: 'var(--md-elevation-1)',
          transition: 'left .2s, background .2s',
        }}
      />
    </button>
  );
}

function MetricCard({ label, value }: { label: string; value: string | number }) {
  return (
    <div
      className="rounded-[16px] p-5"
      style={{
        background: 'var(--md-surface-container)',
        boxShadow: 'var(--md-elevation-1)',
      }}
    >
      <p className="text-[12px] font-medium uppercase tracking-[.08em] mb-2" style={{ color: 'var(--md-on-surface-variant)' }}>
        {label}
      </p>
      <p className="text-[32px] font-bold leading-none" style={{ color: 'var(--md-on-surface)' }}>
        {value}
      </p>
    </div>
  );
}

interface ConversationContact {
  id: string;
  name: string;
  avatar?: string;
  username?: string;
}

function messagePayload(msg: any) {
  if (!msg?.payload) return {};
  if (typeof msg.payload === 'string') {
    try {
      return JSON.parse(msg.payload);
    } catch {
      return {};
    }
  }
  return msg.payload;
}

function profileFromMessage(msg: any) {
  const payload = messagePayload(msg);
  if (payload.participant_profile || payload.sender_profile || payload.contact_profile) {
    return payload.participant_profile || payload.sender_profile || payload.contact_profile;
  }
  if (payload.author_name) {
    return {
      id: payload.author_id || payload.participant_id || msg.author,
      name: payload.author_name,
      username: payload.username,
    };
  }
  return null;
}

function contactFromSession(sessionId: string): ConversationContact {
  const parts = sessionId.split(':');
  const id = parts.length >= 3 ? parts.slice(2).join(':') : sessionId;
  if (parts[2] === 'comment') {
    return {
      id,
      name: parts[0] === 'ig' ? 'Comentario de Instagram' : 'Comentario de Facebook',
    };
  }
  return { id, name: 'Cliente' };
}

function contactFromConversation(conv: any, profileOverride?: any): ConversationContact {
  const inbound = conv.messages.find((msg: any) => msg.direction === 'in' && profileFromMessage(msg));
  const profile = profileOverride || (inbound ? profileFromMessage(inbound) : null);
  const fallback = contactFromSession(conv.sessionId);
  return {
    id: profile?.id || fallback.id,
    name: profile?.name || profile?.username || fallback.name,
    username: profile?.username,
    avatar: profile?.profile_pic || profile?.profile_picture_url,
  };
}

function initialsFor(name: string) {
  const clean = name.trim();
  if (!clean) return '?';
  const parts = clean.split(/\s+/).slice(0, 2);
  return parts.map(part => part[0]?.toUpperCase()).join('') || clean[0].toUpperCase();
}

function ContactAvatar({ contact, size = 40 }: { contact: ConversationContact; size?: number }) {
  return (
    <div
      className="shrink-0 overflow-hidden rounded-full flex items-center justify-center text-[13px] font-semibold"
      style={{
        width: size,
        height: size,
        background: 'var(--md-primary-container)',
        color: 'var(--md-on-primary-container)',
        border: '1px solid var(--md-outline-variant)',
      }}
    >
      {contact.avatar ? (
        <img
          src={contact.avatar}
          alt=""
          className="w-full h-full object-cover"
          referrerPolicy="no-referrer"
        />
      ) : (
        initialsFor(contact.name)
      )}
    </div>
  );
}

function isCommentChannel(channel?: string) {
  return channel === 'facebook_comment' || channel === 'instagram_comment';
}

function isMessageChannel(channel?: string) {
  return !isCommentChannel(channel);
}

function conversationUrl(conv: any) {
  for (const msg of conv?.messages || []) {
    const payload = messagePayload(msg);
    const url = payload.post_url || payload.permalink_url || payload.media_url;
    if (url) return url;
  }
  return '';
}

function conversationLabel(channel?: string) {
  if (channel === 'instagram_dm') return 'Instagram';
  if (channel === 'facebook_dm') return 'Messenger';
  if (channel === 'facebook_comment') return 'Facebook comment';
  if (channel === 'instagram_comment') return 'Instagram comment';
  return channel || 'Conversation';
}

// ─── Main Component ─────────────────────────────────────────────────────────

function Dashboard() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const [token, setToken] = useState(() => localStorage.getItem('zia_token') || '');
  const [profile, setProfile] = useState<Profile | null>(null);
  const [usage, setUsage] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [activeTab, setActiveTab] = useState('integrations');
  const [messages, setMessages] = useState<any[]>([]);
  const [conversationFilter, setConversationFilter] = useState<'all' | 'messages' | 'comments'>('all');
  const [metrics, setMetrics] = useState<any>(null);
  const [botEnabled, setBotEnabled] = useState(true);
  const [savingBotState, setSavingBotState] = useState(false);
  const [selectedSession, setSelectedSession] = useState<string | null>(null);
  const [conversationMessages, setConversationMessages] = useState<any[]>([]);
  const [conversationProfiles, setConversationProfiles] = useState<Record<string, any>>({});
  const profileRequestedSessions = useRef<Set<string>>(new Set());
  const [facebookPages, setFacebookPages] = useState<any[]>([]);
  const [selectedPage, setSelectedPage] = useState<any | null>(null);
  const [replyMessage, setReplyMessage] = useState('');
  const [sendingReply, setSendingReply] = useState(false);
  const [conversationBotEnabled, setConversationBotEnabled] = useState(true);
  const [togglingConversationBot, setTogglingConversationBot] = useState(false);
  const [contactForm, setContactForm] = useState({ whatsapp: '', whatsapp_notifications: '', widget_chips: '' });
  const [savingContact, setSavingContact] = useState(false);
  const [contactSuccess, setContactSuccess] = useState('');

  const fetchProfile = async (showLoading = true) => {
    if (showLoading) setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/auth/me`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) throw new Error('Sesión inválida');
      const data = await res.json();
      setProfile(data);
      const isAcidAdmin = data.is_acidia_admin || data.user?.role === 'admin';
      if (!data.onboarding_complete && !isAcidAdmin) { navigate('/onboarding', { replace: true }); return }
      const usageResponse = await fetch(`${API_BASE}/auth/usage`, { headers: { Authorization: `Bearer ${token}` } });
      if (usageResponse.ok) setUsage(await usageResponse.json());
    } catch (err) {
      console.error(err);
      localStorage.removeItem('zia_token');
      navigate('/login');
    } finally {
      if (showLoading) setLoading(false);
    }
  };

  const fetchFacebookPages = async () => {
    try {
      const res = await fetch(`${API_BASE}/auth/facebook/pages`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) return;
      const data = await res.json();
      const pages = data.pages || [];
      setFacebookPages(pages);

      if (pages.length === 0) {
        setSelectedPage(null);
        setMessages([]);
        setSelectedSession(null);
        setConversationMessages([]);
        return;
      }

      const activePage = pages.find((p: any) => p.is_active);
      if (activePage) {
        setSelectedPage(activePage);
      } else if (pages.length > 0) {
        setSelectedPage(pages[0]);
      }
    } catch (err) {
      console.error('Error loading Facebook pages:', err);
    }
  };

  useEffect(() => {
    if (!token) {
      navigate('/login');
      return;
    }
    fetchProfile();
    fetchFacebookPages();
  }, [token, navigate]);

  useEffect(() => {
    if (activeTab === 'messages' && token) {
      if (facebookPages.length === 0) {
        setMessages([]);
        setSelectedSession(null);
        setConversationMessages([]);
        return;
      }
      fetchMessages();
    }
  }, [activeTab, token, selectedPage, facebookPages.length]);

  useEffect(() => {
    if (activeTab !== 'messages' || !token) return;
    const id = setInterval(() => { fetchMessages(); }, 5000);
    return () => clearInterval(id);
  }, [activeTab, token, selectedPage, facebookPages.length]);

  useEffect(() => {
    if (activeTab === 'metrics' && token) {
      fetchMetrics();
    }
  }, [activeTab, token, selectedPage]);

  useEffect(() => {
    if (profile?.tenant?.settings?.bot_enabled !== undefined) {
      setBotEnabled(profile.tenant.settings.bot_enabled);
    }
    if (profile?.tenant) {
      setContactForm({
        whatsapp: profile.tenant.whatsapp || '',
        whatsapp_notifications: profile.tenant.settings?.orders_notify_phone || '',
        widget_chips: (profile.tenant.settings?.widget_chips || []).join(', '),
      });
    }
  }, [profile]);

  const fetchMessages = async () => {
    try {
      const pageParam = selectedPage ? `&page_id=${selectedPage.page_id}` : '';
      const res = await fetch(`${API_BASE}/v1/admin/messages?limit=200${pageParam}`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) throw new Error('Error al cargar mensajes');
      const data = await res.json();
      setMessages(data.items || []);
    } catch (err) {
      console.error('Error fetching messages:', err);
      setError('Error al cargar mensajes');
    }
  };

  const groupedConversations = () => {
    const groups: { [key: string]: any[] } = {};
    const visibleMessages = messages.filter(msg => {
      if (conversationFilter === 'comments') return isCommentChannel(msg.channel);
      if (conversationFilter === 'messages') return isMessageChannel(msg.channel);
      return true;
    });

    visibleMessages.forEach(msg => {
      if (!groups[msg.session_id]) groups[msg.session_id] = [];
      groups[msg.session_id].push(msg);
    });

    return Object.entries(groups)
      .map(([sessionId, msgs]) => {
        const sorted = msgs.sort((a, b) => {
          if (sessionId.includes(':comment:') && a.direction !== b.direction) {
            return a.direction === 'in' ? -1 : 1;
          }
          return new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
        });
        return {
          sessionId,
          messages: sorted,
          lastMessage: sorted[sorted.length - 1],
          messageCount: sorted.length
        };
      })
      .sort((a, b) =>
        new Date(b.lastMessage.created_at).getTime() - new Date(a.lastMessage.created_at).getTime()
      );
  };

  const fetchConversationProfile = async (sessionId: string) => {
    if (!sessionId || conversationProfiles[sessionId] || profileRequestedSessions.current.has(sessionId)) return;

    const conv = groupedConversations().find(c => c.sessionId === sessionId);
    if (conv?.messages.some((msg: any) => profileFromMessage(msg))) return;

    profileRequestedSessions.current.add(sessionId);
    try {
      const params = new URLSearchParams({ session_id: sessionId });
      if (selectedPage?.page_id) params.set('page_id', selectedPage.page_id);
      const res = await fetch(`${API_BASE}/v1/admin/conversations/profile?${params.toString()}`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data.profile) {
        setConversationProfiles(prev => ({ ...prev, [sessionId]: data.profile }));
      }
    } catch (err) {
      console.error('Error fetching conversation profile:', err);
    }
  };

  const openConversation = (sessionId: string) => {
    setSelectedSession(sessionId);
    setReplyMessage('');
    const conv = groupedConversations().find(c => c.sessionId === sessionId);
    if (conv) setConversationMessages(conv.messages);
    fetchConversationBotState(sessionId);
    fetchConversationProfile(sessionId);
  };

  useEffect(() => {
    if (!selectedSession) return;
    const conv = groupedConversations().find(c => c.sessionId === selectedSession);
    if (conv) setConversationMessages(conv.messages);
  }, [messages, selectedSession]);

  useEffect(() => {
    if (activeTab !== 'messages' || !token || facebookPages.length === 0) return;
    groupedConversations()
      .filter(conv => !conversationProfiles[conv.sessionId])
      .slice(0, 6)
      .forEach(conv => fetchConversationProfile(conv.sessionId));
  }, [messages, activeTab, token, selectedPage?.page_id, facebookPages.length]);

  const sendReply = async () => {
    if (!selectedSession || !replyMessage.trim()) return;
    setSendingReply(true);
    try {
      const res = await fetch(`${API_BASE}/v1/admin/messages/send`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`
        },
        body: JSON.stringify({
          session_id: selectedSession,
          message: replyMessage.trim(),
          page_id: selectedPage?.page_id
        })
      });

      if (!res.ok) {
        const errorData = await res.json();
        throw new Error(errorData.detail || 'Error al enviar mensaje');
      }

      const newMessage = {
        id: Date.now(),
        direction: 'out',
        author: 'Admin',
        content: replyMessage.trim(),
        created_at: new Date().toISOString()
      };
      setConversationMessages([...conversationMessages, newMessage]);
      setReplyMessage('');
      setTimeout(() => fetchMessages(), 1000);
    } catch (err: any) {
      console.error('Error sending reply:', err);
      setError(err.message || 'Error al enviar mensaje');
    } finally {
      setSendingReply(false);
    }
  };

  const fetchMetrics = async () => {
    try {
      const pageParam = selectedPage ? `&page_id=${selectedPage.page_id}` : '';
      const url = `${API_BASE}/v1/admin/metrics/overview?days=7${pageParam}`;
      const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });

      if (!res.ok) throw new Error('Error al cargar métricas');

      const data = await res.json();
      setMetrics(data);
    } catch (err) {
      console.error('Error fetching metrics:', err);
      setError('Error al cargar métricas');
      setMetrics({
        messages: { inbound: 0, outbound: 0, conversations: 0 },
        approxTokens: 0,
        leads: 0,
        actions: {}
      });
    }
  };

  const fetchConversationBotState = async (sessionId: string) => {
    if (!sessionId) return;
    try {
      const res = await fetch(`${API_BASE}/v1/admin/conversations/bot-state?session_id=${encodeURIComponent(sessionId)}`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (!res.ok) throw new Error('Error al consultar estado del bot');
      const data = await res.json();
      setConversationBotEnabled(Boolean(data.bot_enabled));
    } catch (err) {
      console.error('Error fetching conversation bot state:', err);
      setConversationBotEnabled(true);
    }
  };

  const toggleConversationBot = async () => {
    if (!selectedSession) return;
    setTogglingConversationBot(true);
    const nextState = !conversationBotEnabled;
    try {
      const res = await fetch(`${API_BASE}/v1/admin/conversations/bot-toggle`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`
        },
        body: JSON.stringify({ session_id: selectedSession, enabled: nextState })
      });
      if (!res.ok) {
        const errData = await res.json();
        throw new Error(errData.detail || 'Error al cambiar estado del bot');
      }
      setConversationBotEnabled(nextState);
    } catch (err: any) {
      console.error('Error toggling conversation bot:', err);
      setError(err.message || 'Error al cambiar estado del bot');
    } finally {
      setTogglingConversationBot(false);
    }
  };

  const toggleBot = async () => {
    setSavingBotState(true);
    try {
      const newState = !botEnabled;
      const res = await fetch(`${API_BASE}/v1/admin/tenant/settings`, {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`
        },
        body: JSON.stringify({ settings: { bot_enabled: newState } })
      });
      if (!res.ok) throw new Error('Error al actualizar configuración');
      setBotEnabled(newState);
      const profileRes = await fetch(`${API_BASE}/auth/me`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      if (profileRes.ok) setProfile(await profileRes.json());
    } catch (err) {
      console.error('Error toggling bot:', err);
      setError('Error al cambiar estado del bot');
    } finally {
      setSavingBotState(false);
    }
  };

  const saveContactSettings = async () => {
    setSavingContact(true);
    try {
      const chips = contactForm.widget_chips
        .split(',')
        .map(c => c.trim())
        .filter(Boolean);
      const res = await fetch(`${API_BASE}/v1/admin/tenant/settings`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          whatsapp: contactForm.whatsapp.trim() || null,
          settings: {
            orders_notify_phone: contactForm.whatsapp_notifications.trim() || null,
            widget_chips: chips.length ? chips : null,
          }
        })
      });
      if (!res.ok) throw new Error('Error al guardar');
      setContactSuccess('Guardado correctamente');
      setTimeout(() => setContactSuccess(''), 3000);
      const profileRes = await fetch(`${API_BASE}/auth/me`, { headers: { Authorization: `Bearer ${token}` } });
      if (profileRes.ok) setProfile(await profileRes.json());
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSavingContact(false);
    }
  };

  const handleLogout = () => {
    localStorage.removeItem('zia_token');
    setToken('');
    navigate('/login');
  };

  // ─── Loading ────────────────────────────────────────────────────────────────
  if (loading) {
    return (
      <div
        className="min-h-screen flex flex-col items-center justify-center gap-4"
        style={{ background: 'var(--md-background)' }}
      >
        <div
          className="w-10 h-10 rounded-full border-4 border-t-transparent animate-spin"
          style={{ borderColor: 'var(--md-outline-variant)', borderTopColor: 'var(--md-primary)' }}
        />
        <p style={{ color: 'var(--md-on-surface-variant)' }}>{t('dashboard.loading')}</p>
      </div>
    );
  }

  if (!profile) return null;

  const TABS = [
    { id: 'integrations', label: t('dashboard.tabs.integrations') },
    { id: 'catalog',      label: 'Catálogo' },
    { id: 'messages',     label: t('dashboard.tabs.messages') },
    { id: 'metrics',      label: t('dashboard.tabs.metrics') },
    { id: 'settings',     label: t('dashboard.tabs.settings') },
  ];

  const isAdmin =
    ['acid-ia', 'acidia', 'acidium'].includes(profile.tenant.slug) ||
    profile.user.email?.endsWith('@acidia.app');
  const conversations = groupedConversations();
  const selectedConversation = selectedSession
    ? conversations.find(conv => conv.sessionId === selectedSession)
    : null;
  const selectedContact = selectedConversation
    ? contactFromConversation(selectedConversation, selectedSession ? conversationProfiles[selectedSession] : undefined)
    : selectedSession
      ? contactFromSession(selectedSession)
      : null;
  const selectedChannel = selectedConversation?.lastMessage?.channel || '';
  const selectedPlatformLabel = selectedChannel
    ? conversationLabel(selectedChannel)
    : selectedSession?.startsWith('ig:')
      ? 'Instagram'
      : selectedSession?.startsWith('fb:')
        ? 'Messenger'
        : t('dashboard.session');
  const selectedContentUrl = selectedConversation ? conversationUrl(selectedConversation) : '';
  const tokenUsed = Number(usage?.usage?.input_tokens || 0) + Number(usage?.usage?.output_tokens || 0);
  const tokenLimit = Number(usage?.limits?.tokens_total_monthly || 1000000);
  const inputTokenUsed = Number(usage?.usage?.input_tokens || 0);
  const inputTokenLimit = Number(usage?.limits?.tokens_input_monthly || 900000);
  const outputTokenUsed = Number(usage?.usage?.output_tokens || 0);
  const outputTokenLimit = Number(usage?.limits?.tokens_output_monthly || 100000);
  const utilityUsed = Number(usage?.usage?.whatsapp_utility_messages || 0);
  const utilityLimit = Number(usage?.limits?.whatsapp_utility_monthly || (profile?.plan === 'ecommerce' ? 300 : 200));
  const periodEnd = usage?.period_end ? new Date(usage.period_end).toLocaleDateString('es-MX') : null;

  // ─── Render ──────────────────────────────────────────────────────────────────
  return (
    <div className="min-h-screen" style={{ background: 'var(--md-background)' }}>

      {/* ── Top App Bar ── */}
      <header
        className="sticky top-0 z-50 flex items-center justify-between gap-3 px-3 sm:px-6 h-[56px] sm:h-[64px]"
        style={{
          background: 'var(--md-surface-container)',
          boxShadow: 'var(--md-elevation-2)',
        }}
      >
        <div className="min-w-0">
          <h1
            className="text-[17px] sm:text-[20px] font-semibold leading-tight truncate"
            style={{ color: 'var(--md-on-surface)' }}
          >
            {profile.tenant.name || 'Dashboard'}
          </h1>
          <p className="text-[11px] sm:text-[12px] truncate max-w-[46vw] sm:max-w-none" style={{ color: 'var(--md-on-surface-variant)' }}>
            {profile.user.email}
          </p>
        </div>

        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          {isAdmin && (
            <button
              onClick={() => navigate('/admin')}
              className="md-btn-tonal !px-3 !py-1.5 text-[12px] sm:text-[13px]"
            >
              Admin
            </button>
          )}
          <button
            onClick={handleLogout}
            className="md-btn-outlined !px-3 !py-1.5 text-[12px] sm:text-[13px]"
          >
            <span className="sm:hidden">{t('dashboard.logout_short')}</span>
            <span className="hidden sm:inline">{t('dashboard.logout')}</span>
          </button>
        </div>
      </header>

      {/* ── Navigation Tabs ── */}
      <div
        style={{
          background: 'var(--md-surface-container)',
          borderBottom: '1px solid var(--md-outline-variant)',
        }}
      >
        <div className="max-w-7xl mx-auto px-1.5 sm:px-6 lg:px-8">
          <div className="flex items-center gap-1 overflow-x-auto scrollbar-hide">
            {TABS.map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`md-tab${activeTab === tab.id ? ' active' : ''}`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        {/* Facebook page selector */}
        {facebookPages.length > 0 && selectedPage && (
          <div
            className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 pb-2 flex items-center gap-2"
          >
            <span className="text-[12px]" style={{ color: 'var(--md-on-surface-variant)' }}>
              {t('dashboard.page')}
            </span>
            {facebookPages.length === 1 ? (
              <span
                className="text-[12px] sm:text-[13px] font-medium px-3 py-1 rounded-full truncate max-w-[70vw]"
                style={{
                  background: 'var(--md-primary-container)',
                  color: 'var(--md-on-primary-container)',
                }}
              >
                {selectedPage.page_name} {selectedPage.ig_user_id ? '📷' : '👥'}
              </span>
            ) : (
              <select
                value={selectedPage.page_id}
                onChange={(e) => {
                  const page = facebookPages.find(p => p.page_id === e.target.value);
                  if (page) setSelectedPage(page);
                }}
                className="text-[13px] font-medium px-3 py-1 rounded-full border focus:outline-none"
                style={{
                  background: 'var(--md-primary-container)',
                  color: 'var(--md-on-primary-container)',
                  borderColor: 'var(--md-primary)',
                }}
              >
                {facebookPages.map((page) => (
                  <option key={page.page_id} value={page.page_id} style={{ background: 'var(--md-surface-container)' }}>
                    {page.page_name} {page.ig_user_id ? '📷' : '👥'}
                  </option>
                ))}
              </select>
            )}
          </div>
        )}
      </div>

      {/* ── Main Content ── */}
      <main className={`max-w-7xl mx-auto ${selectedSession && activeTab === 'messages' ? 'px-0 sm:px-6 lg:px-8 py-3 sm:py-6' : 'px-3 sm:px-6 lg:px-8 py-4 sm:py-6'}`}>

        <section className="rounded-[16px] p-4 sm:p-5 mb-5 flex flex-wrap items-center justify-between gap-3" style={{ background: 'var(--md-surface-container)', border: '1px solid var(--md-outline-variant)' }}>
          <div>
            <p className="text-[11px] uppercase tracking-[.08em] font-semibold" style={{ color: 'var(--md-on-surface-variant)' }}>Paquete activo</p>
            <p className="text-lg font-semibold mt-1" style={{ color: 'var(--md-on-surface)' }}>{profile.plan === 'ecommerce' ? 'E-commerce' : 'Starter Web'}</p>
            <p className="text-xs mt-1" style={{ color: 'var(--md-on-surface-variant)' }}>{profile.plan === 'ecommerce' ? 'Shopify y Mercado Libre incluidos' : 'Catálogo interno incluido · Shopify y Mercado Libre no incluidos'}</p>
            <div className="text-xs mt-2 space-y-1" style={{ color: 'var(--md-on-surface-variant)' }}>
              <p>Tokens de entrada: {inputTokenUsed.toLocaleString('es-MX')} / {inputTokenLimit.toLocaleString('es-MX')}</p>
              <p>Tokens de salida: {outputTokenUsed.toLocaleString('es-MX')} / {outputTokenLimit.toLocaleString('es-MX')}</p>
              <p>WhatsApp Utility: {utilityUsed} / {utilityLimit}{periodEnd ? ` · Reinicio: ${periodEnd}` : ''}</p>
            </div>
            <div className="h-1.5 rounded-full overflow-hidden mt-2 max-w-[420px]" style={{ background: 'var(--md-outline-variant)' }}>
              <div className="h-full rounded-full" style={{ width: `${Math.min(100, tokenLimit ? tokenUsed / tokenLimit * 100 : 0)}%`, background: 'var(--md-primary)' }} />
            </div>
          </div>
          <span className="text-xs px-3 py-1.5 rounded-full" style={{ background: 'var(--md-primary-container)', color: 'var(--md-on-primary-container)' }}>Integraciones opcionales · puedes conectarlas después</span>
        </section>

        {/* Global error banner */}
        {error && (
          <div
            className="flex items-start gap-3 rounded-[12px] p-4 mb-6"
            style={{
              background: 'rgba(147,0,10,.25)',
              border: '1px solid var(--md-error-container)',
            }}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" className="shrink-0 mt-0.5">
              <circle cx="12" cy="12" r="10" stroke="var(--md-error)" strokeWidth="1.8"/>
              <path d="M12 8v5" stroke="var(--md-error)" strokeWidth="1.8" strokeLinecap="round"/>
              <circle cx="12" cy="16.5" r=".75" fill="var(--md-error)"/>
            </svg>
            <p style={{ color: 'var(--md-error)' }}>{error}</p>
            <button
              onClick={() => setError('')}
              className="ml-auto text-lg leading-none"
              style={{ color: 'var(--md-error)', opacity: 0.7 }}
            >
              ×
            </button>
          </div>
        )}

        {/* ── Tab: Integrations ── */}
        {activeTab === 'integrations' && (
          <Integrations
            token={token}
            planKey={profile.plan || 'starter_web'}
            onConnectionChange={() => {
              fetchProfile(false);
              fetchFacebookPages();
            }}
          />
        )}

        {/* ── Tab: Product catalog ── */}
        {activeTab === 'catalog' && (
          <Integrations
            token={token}
            planKey={profile.plan || 'starter_web'}
            onboardingEcommerce
            initialSection="ecommerce"
            onConnectionChange={() => {
              fetchProfile(false);
              fetchFacebookPages();
            }}
          />
        )}

        {/* ── Tab: Messages ── */}
        {activeTab === 'messages' && (
          <div className={selectedSession ? 'space-y-3 sm:space-y-5' : 'space-y-4 sm:space-y-5'}>
            {/* Header row */}
            <div className="flex items-start sm:items-center justify-between gap-3 px-3 sm:px-0">
              <div className="min-w-0">
                <h2 className="text-[20px] sm:text-[22px] font-semibold leading-tight" style={{ color: 'var(--md-on-surface)' }}>
                  {selectedSession ? t('dashboard.conversation') : t('dashboard.conversations')}
                </h2>
                <p className="text-[13px] sm:text-sm mt-0.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                  {selectedSession
                    ? t('dashboard.session_messages')
                    : t('dashboard.active_conversations', { count: conversations.length })}
                </p>
              </div>
              <div className="flex gap-1.5 sm:gap-2 shrink-0">
                {selectedSession && (
                  <button
                    onClick={() => { setSelectedSession(null); setConversationMessages([]); }}
                    className="md-btn-outlined !px-3 sm:!px-4 !py-2 text-[13px] sm:text-sm"
                    aria-label={t('dashboard.back')}
                  >
                    <span aria-hidden="true">←</span>
                    <span className="hidden min-[420px]:inline ml-1">{t('dashboard.back')}</span>
                  </button>
                  )}
                <button
                  onClick={fetchMessages}
                  className="md-btn-tonal !px-3 sm:!px-4 !py-2 text-[13px] sm:text-sm"
                  aria-label={t('dashboard.refresh')}
                >
                  <span className="sm:hidden" aria-hidden="true">↻</span>
                  <span className="hidden sm:inline">{t('dashboard.refresh')}</span>
                </button>
              </div>
            </div>

            {!selectedSession && (
              <div className="flex gap-2 overflow-x-auto scrollbar-hide px-3 sm:px-0 pb-1">
                {[
                  { id: 'all', label: 'All' },
                  { id: 'messages', label: 'Messages' },
                  { id: 'comments', label: 'Comments' },
                ].map((item) => (
                  <button
                    key={item.id}
                    onClick={() => setConversationFilter(item.id as 'all' | 'messages' | 'comments')}
                    aria-pressed={conversationFilter === item.id}
                    className={`${conversationFilter === item.id ? 'md-btn-filled' : 'md-btn-outlined'} !px-4 !py-2 text-[13px] sm:text-sm shrink-0`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            )}

            {/* Conversation list */}
            {!selectedSession && (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 sm:gap-4 px-3 sm:px-0">
                {conversations.length === 0 ? (
                  <div
                    className="col-span-full rounded-[16px] p-10 text-center"
                    style={{ background: 'var(--md-surface-container)' }}
                  >
                    <p style={{ color: 'var(--md-on-surface-variant)' }}>{t('dashboard.no_conversations')}</p>
                  </div>
                ) : (
                  conversations.map((conv) => {
                    const channel = conv.lastMessage.channel;
                    const isInstagram = channel?.startsWith('instagram');
                    const isFacebook = channel?.startsWith('facebook');
                    const isComment = isCommentChannel(channel);
                    const contact = contactFromConversation(conv, conversationProfiles[conv.sessionId]);
                    const url = conversationUrl(conv);

                    return (
                      <div
                        key={conv.sessionId}
                        onClick={() => openConversation(conv.sessionId)}
                        className="rounded-[16px] p-4 cursor-pointer transition-all hover:brightness-110"
                        style={{
                          background: isInstagram
                            ? 'color-mix(in srgb, #a200ff 12%, var(--md-surface-container))'
                            : isFacebook
                              ? 'color-mix(in srgb, #1877f2 12%, var(--md-surface-container))'
                              : 'var(--md-surface-container)',
                          boxShadow: 'var(--md-elevation-1)',
                          border: isInstagram
                            ? '1px solid rgba(162,0,255,.3)'
                            : isFacebook
                              ? '1px solid rgba(24,119,242,.3)'
                              : '1px solid var(--md-outline-variant)',
                        }}
                      >
                        <div className="flex items-start gap-3 mb-3">
                          <ContactAvatar contact={contact} />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center justify-between gap-2">
                              <p className="text-sm font-semibold truncate" style={{ color: 'var(--md-on-surface)' }}>
                                {contact.name}
                              </p>
                              <span className="text-[11px] shrink-0" style={{ color: 'var(--md-on-surface-variant)' }}>
                                {t('dashboard.messages_count', { count: conv.messageCount })}
                              </span>
                            </div>
                            <div className="flex items-center gap-2 mt-1">
                              <span
                                className="text-[10px] font-semibold uppercase tracking-widest px-2 py-0.5 rounded-full"
                                style={{
                                  background: isInstagram
                                    ? 'rgba(162,0,255,.2)'
                                    : isFacebook
                                      ? 'rgba(24,119,242,.2)'
                                      : 'var(--md-surface-container-high)',
                                  color: isInstagram
                                    ? '#d87eff'
                                    : isFacebook
                                      ? '#78aaff'
                                      : 'var(--md-on-surface-variant)',
                                }}
                              >
                                {conversationLabel(channel)}
                              </span>
                              {contact.username && (
                                <span className="text-[11px] truncate" style={{ color: 'var(--md-on-surface-variant)' }}>
                                  @{contact.username}
                                </span>
                              )}
                            </div>
                          </div>
                        </div>
                        <p className="text-[11px] mb-1 truncate" style={{ color: 'var(--md-on-surface-variant)' }}>
                          {isComment ? 'Post/comment' : 'ID'} {contact.id}
                        </p>
                        <p className="text-sm line-clamp-2 mb-2" style={{ color: 'var(--md-on-surface)' }}>
                          {conv.lastMessage.content}
                        </p>
                        <div className="flex items-center justify-between gap-2">
                          <p className="text-[11px]" style={{ color: 'var(--md-on-surface-variant)' }}>
                            {new Date(conv.lastMessage.created_at).toLocaleString(i18n.language.startsWith('en') ? 'en-US' : 'es-MX')}
                          </p>
                          {url && (
                            <a
                              href={url}
                              target="_blank"
                              rel="noreferrer"
                              onClick={(e) => e.stopPropagation()}
                              className="text-[11px] font-semibold"
                              style={{ color: 'var(--md-primary)' }}
                            >
                              View post
                            </a>
                          )}
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            )}

            {/* Conversation detail */}
            {selectedSession && (
              <div
                className="rounded-none sm:rounded-[16px] overflow-hidden min-h-[calc(100dvh-170px)] sm:min-h-0 flex flex-col"
                style={{ background: 'var(--md-surface-container)', boxShadow: 'var(--md-elevation-1)' }}
              >
                {/* Conversation header */}
                <div
                  className="p-3 sm:p-4"
                  style={{ borderBottom: '1px solid var(--md-outline-variant)' }}
                >
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      {selectedContact && <ContactAvatar contact={selectedContact} size={42} />}
                      <div className="min-w-0">
                        <p className="text-[11px] uppercase tracking-widest font-medium mb-0.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                          {selectedPlatformLabel}
                        </p>
                        <p className="text-[15px] sm:text-[16px] font-semibold truncate" style={{ color: 'var(--md-on-surface)' }}>
                          {selectedContact?.name || selectedSession}
                        </p>
                        <p className="text-[12px] truncate" style={{ color: 'var(--md-on-surface-variant)' }}>
                          {selectedContact?.username ? `@${selectedContact.username} · ` : ''}ID {selectedContact?.id || selectedSession}
                        </p>
                        {selectedContentUrl && (
                          <a
                            href={selectedContentUrl}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex mt-2 text-[12px] font-semibold"
                            style={{ color: 'var(--md-primary)' }}
                          >
                            View post
                          </a>
                        )}
                      </div>
                    </div>
                    <div className="flex items-center justify-between sm:justify-end gap-3 rounded-[12px] px-3 py-2 sm:p-0" style={{ background: 'color-mix(in srgb, var(--md-surface-container-high) 70%, transparent)' }}>
                      <div className="min-w-0">
                        <p className="text-[12px]" style={{ color: 'var(--md-on-surface-variant)' }}>
                          {t('dashboard.bot_in_conversation')}
                        </p>
                        <p
                          className="text-[13px] font-semibold"
                          style={{ color: conversationBotEnabled ? 'var(--md-primary)' : 'var(--md-on-surface-variant)' }}
                        >
                          {conversationBotEnabled ? t('dashboard.active') : t('dashboard.paused')}
                        </p>
                      </div>
                      <MdSwitch
                        checked={conversationBotEnabled}
                        onChange={toggleConversationBot}
                        disabled={togglingConversationBot}
                      />
                    </div>
                  </div>
                </div>

                {/* Messages */}
                <div className="p-3 sm:p-4 space-y-3 max-h-[calc(100dvh-318px)] sm:max-h-[520px] overflow-y-auto flex-1">
                  {conversationMessages.map((msg) => {
                    const msgProfile = profileFromMessage(msg);
                    const authorName = msg.direction === 'in'
                      ? msgProfile?.name || msgProfile?.username || selectedContact?.name || t('dashboard.customer')
                      : String(msg.author || '').toLowerCase() === 'admin'
                        ? 'Admin'
                        : 'Bot';
                    return (
                      <div
                        key={msg.id}
                        className={`flex ${msg.direction === 'in' ? 'justify-start' : 'justify-end'}`}
                      >
                        <div
                          className="max-w-[88%] sm:max-w-[72%] rounded-[16px] px-3.5 sm:px-4 py-2.5 sm:py-3"
                          style={{
                            background: msg.direction === 'in'
                              ? 'var(--md-surface-container-high)'
                              : 'var(--md-primary-container)',
                          }}
                        >
                          <div className="flex items-center gap-2 mb-1">
                            <span
                              className="text-[11px] font-medium"
                              style={{
                                color: msg.direction === 'in'
                                  ? 'var(--md-on-surface-variant)'
                                  : 'var(--md-on-primary-container)',
                              }}
                            >
                              {authorName}
                            </span>
                            <span className="text-[10px]" style={{ color: 'var(--md-outline)' }}>
                              {new Date(msg.created_at).toLocaleTimeString(i18n.language.startsWith('en') ? 'en-US' : 'es-MX')}
                            </span>
                          </div>
                          <p
                            className="text-[13px] sm:text-sm leading-relaxed whitespace-pre-wrap break-words"
                            style={{
                              color: msg.direction === 'in'
                                ? 'var(--md-on-surface)'
                                : 'var(--md-on-primary-container)',
                            }}
                          >
                            {msg.content}
                          </p>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Reply input */}
                {(() => {
                  const platform = selectedSession?.split(':')[0];
                  const replyIsComment = isCommentChannel(selectedChannel) || selectedSession?.includes(':comment:');
                  const canReply = platform === 'fb' || platform === 'ig' || platform === 'wa';
                  const channelLabel = replyIsComment
                    ? (platform === 'ig' ? 'Instagram comment' : 'Facebook comment')
                    : platform === 'wa'
                    ? 'WhatsApp (Twilio)'
                    : platform === 'ig'
                      ? 'Instagram DM'
                      : platform === 'fb'
                        ? 'Facebook Messenger'
                        : null;

                  if (!canReply) {
                    return (
                      <div
                        className="px-4 py-3 text-[12px]"
                        style={{
                          borderTop: '1px solid var(--md-outline-variant)',
                          color: 'var(--md-on-surface-variant)',
                        }}
                      >
                        {t('dashboard.manual_reply_unsupported')}
                      </div>
                    );
                  }

                  return (
                    <div
                      className="p-3 sm:p-4"
                      style={{ borderTop: '1px solid var(--md-outline-variant)' }}
                    >
                      {channelLabel && (
                        <p className="text-[12px] mb-2" style={{ color: 'var(--md-on-surface-variant)' }}>
                          {t('dashboard.replying_by', { channel: channelLabel })}
                        </p>
                      )}
                      <div className="flex gap-2">
                        <input
                          type="text"
                          value={replyMessage}
                          onChange={(e) => setReplyMessage(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendReply(); }
                          }}
                          placeholder={t('dashboard.reply_placeholder')}
                          disabled={sendingReply}
                          className="min-w-0 flex-1 px-3.5 sm:px-4 py-2.5 rounded-[10px] border text-[13px] sm:text-sm focus:outline-none"
                          style={{
                            background: 'var(--md-surface-container-high)',
                            border: '1px solid var(--md-outline-variant)',
                            color: 'var(--md-on-surface)',
                          }}
                        />
                        <button
                          onClick={sendReply}
                          disabled={sendingReply || !replyMessage.trim()}
                          className="md-btn-filled !px-4 !py-2.5 text-[13px] sm:text-sm shrink-0"
                        >
                          {sendingReply ? '…' : t('dashboard.send')}
                        </button>
                      </div>
                      <p className="text-[11px] mt-2" style={{ color: 'var(--md-on-surface-variant)' }}>
                        {replyIsComment ? 'Press Enter to publish the comment.' : t('dashboard.enter_to_send')}
                      </p>
                    </div>
                  );
                })()}
              </div>
            )}
          </div>
        )}

        {/* ── Tab: Metrics ── */}
        {activeTab === 'metrics' && (
          <div className="space-y-5">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-[22px] font-semibold" style={{ color: 'var(--md-on-surface)' }}>
                  {t('dashboard.tabs.metrics')}
                </h2>
                <p className="text-sm mt-0.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                  {t('dashboard.last_7_days')}
                </p>
              </div>
              <button onClick={fetchMetrics} className="md-btn-tonal px-4 py-2 text-sm">
                {t('dashboard.refresh')}
              </button>
            </div>

            {metrics ? (
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <MetricCard label={t('dashboard.metric_conversations')} value={metrics.messages?.conversations || 0} />
                <MetricCard label={t('dashboard.metric_inbound')} value={metrics.messages?.inbound || 0} />
                <MetricCard label={t('dashboard.metric_outbound')} value={metrics.messages?.outbound || 0} />
                <MetricCard label={t('dashboard.metric_tokens')} value={(metrics.approxTokens || 0).toLocaleString()} />
                <MetricCard label={t('dashboard.metric_leads')} value={metrics.leads || 0} />
                {metrics.actions && Object.entries(metrics.actions).map(([type, count]: [string, any]) => (
                  <MetricCard key={type} label={type.replace(/_/g, ' ')} value={count || 0} />
                ))}
              </div>
            ) : (
              <div
                className="rounded-[16px] p-10 text-center"
                style={{ background: 'var(--md-surface-container)' }}
              >
                <div
                  className="inline-block w-8 h-8 rounded-full border-4 border-t-transparent animate-spin mb-3"
                  style={{ borderColor: 'var(--md-outline-variant)', borderTopColor: 'var(--md-primary)' }}
                />
                <p style={{ color: 'var(--md-on-surface-variant)' }}>{t('dashboard.loading_metrics')}</p>
              </div>
            )}
          </div>
        )}

        {/* ── Tab: Settings ── */}
        {activeTab === 'settings' && (
          <div className="space-y-5 max-w-2xl">
            <div>
              <h2 className="text-[22px] font-semibold" style={{ color: 'var(--md-on-surface)' }}>
                {t('dashboard.tabs.settings')}
              </h2>
              <p className="text-sm mt-0.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                {t('dashboard.settings_subtitle')}
              </p>
            </div>

            {/* Info banner */}
            <div
              className="flex items-start gap-3 rounded-[12px] p-4"
              style={{
                background: 'var(--md-primary-container)',
                color: 'var(--md-on-primary-container)',
              }}
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" className="shrink-0 mt-0.5">
                <circle cx="12" cy="12" r="10" stroke="var(--md-primary)" strokeWidth="1.8"/>
                <path d="M12 11v6" stroke="var(--md-primary)" strokeWidth="1.8" strokeLinecap="round"/>
                <circle cx="12" cy="8" r=".75" fill="var(--md-primary)"/>
              </svg>
              <p className="text-[13px]">
                {t('dashboard.settings_applies')}
              </p>
            </div>

            {/* Brand Config */}
            <BrandConfig
              token={token}
              tenant={profile.tenant}
              selectedPage={selectedPage}
              onUpdate={() => {
                fetchProfile(false);
                fetchFacebookPages();
              }}
            />

            {/* Contact & Widget chips */}
            <div
              className="rounded-[16px] p-6 space-y-5"
              style={{ background: 'var(--md-surface-container)', boxShadow: 'var(--md-elevation-1)' }}
            >
              <div>
                <h3 className="text-[17px] font-semibold" style={{ color: 'var(--md-on-surface)' }}>
                  {t('dashboard.contact_widget')}
                </h3>
                <p className="text-[13px] mt-0.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                  {t('dashboard.contact_widget_subtitle')}
                </p>
              </div>

              {contactSuccess && (
                <div
                  className="flex items-center gap-2 rounded-[8px] p-3 text-[13px]"
                  style={{
                    background: 'rgba(0,55,48,.4)',
                    border: '1px solid var(--md-primary-container)',
                    color: 'var(--md-on-primary-container)',
                  }}
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
                    <circle cx="12" cy="12" r="10" stroke="var(--md-primary)" strokeWidth="1.8"/>
                    <path d="M8 12l3 3 5-5" stroke="var(--md-primary)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/>
                  </svg>
                  {contactSuccess}
                </div>
              )}

              <div className="md-field">
                <label>{t('dashboard.whatsapp_redirects')}</label>
                <input
                  type="text"
                  value={contactForm.whatsapp}
                  onChange={e => setContactForm(p => ({ ...p, whatsapp: e.target.value }))}
                  placeholder="525512345678 (sin + ni espacios)"
                />
                <p className="text-[11px] mt-1.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                  {t('dashboard.whatsapp_hint')}
                </p>
              </div>

              <div className="md-field">
                <label>{t('dashboard.whatsapp_notifications')}</label>
                <input
                  type="text"
                  value={contactForm.whatsapp_notifications}
                  onChange={e => setContactForm(p => ({ ...p, whatsapp_notifications: e.target.value }))}
                  placeholder="525512345678 (sin + ni espacios)"
                />
                <p className="text-[11px] mt-1.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                  {t('dashboard.orders_hint')}
                </p>
              </div>

              <div className="md-field">
                <label>{t('dashboard.widget_chips')}</label>
                <input
                  type="text"
                  value={contactForm.widget_chips}
                  onChange={e => setContactForm(p => ({ ...p, widget_chips: e.target.value }))}
                  placeholder={t('dashboard.widget_chips_placeholder')}
                />
                <p className="text-[11px] mt-1.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                  {t('dashboard.widget_chips_hint')}
                </p>
              </div>

              <button
                onClick={saveContactSettings}
                disabled={savingContact}
                className="md-btn-filled w-full py-3 text-[15px]"
              >
                {savingContact ? t('dashboard.saving') : t('dashboard.save_changes')}
              </button>
            </div>

            {/* Bot Control */}
            <div
              className="rounded-[16px] p-6"
              style={{ background: 'var(--md-surface-container)', boxShadow: 'var(--md-elevation-1)' }}
            >
              <h3 className="text-[17px] font-semibold mb-4" style={{ color: 'var(--md-on-surface)' }}>
                {t('dashboard.bot_control')}
              </h3>
              <div className="flex items-center justify-between gap-4">
                <div>
                  <p className="font-medium" style={{ color: 'var(--md-on-surface)' }}>
                    {t('dashboard.ai_bot_status')}
                  </p>
                  <p className="text-[13px] mt-0.5" style={{ color: 'var(--md-on-surface-variant)' }}>
                    {botEnabled
                      ? t('dashboard.bot_auto_reply')
                      : t('dashboard.bot_paused_desc')}
                  </p>
                </div>
                <MdSwitch
                  checked={botEnabled}
                  onChange={toggleBot}
                  disabled={savingBotState}
                />
              </div>
              <div
                className="mt-4 pt-4 text-[12px]"
                style={{
                  borderTop: '1px solid var(--md-outline-variant)',
                  color: 'var(--md-on-surface-variant)',
                }}
              >
                {t('dashboard.bot_control_hint')}
              </div>
            </div>

            {/* Tenant Info */}
            <div
              className="rounded-[16px] p-6"
              style={{ background: 'var(--md-surface-container)', boxShadow: 'var(--md-elevation-1)' }}
            >
              <h3 className="text-[17px] font-semibold mb-4" style={{ color: 'var(--md-on-surface)' }}>
                {t('dashboard.tenant_info')}
              </h3>
              <dl className="space-y-3">
                {[
                  { label: t('dashboard.name'), value: profile.tenant.name },
                  { label: 'Slug', value: profile.tenant.slug },
                  ...(profile.tenant.whatsapp ? [{ label: 'WhatsApp', value: profile.tenant.whatsapp }] : []),
                  { label: t('dashboard.bot'), value: botEnabled ? t('dashboard.active') : t('dashboard.paused'), highlight: botEnabled },
                ].map(({ label, value, highlight }) => (
                  <div key={label} className="flex items-center justify-between">
                    <dt className="text-[13px]" style={{ color: 'var(--md-on-surface-variant)' }}>
                      {label}
                    </dt>
                    <dd
                      className="text-[13px] font-medium"
                      style={{ color: highlight !== undefined ? (highlight ? 'var(--md-primary)' : 'var(--md-on-surface-variant)') : 'var(--md-on-surface)' }}
                    >
                      {value}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default Dashboard;
