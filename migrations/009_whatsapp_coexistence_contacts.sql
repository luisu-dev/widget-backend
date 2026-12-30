-- Persist WhatsApp Business App contacts synchronized through coexistence webhooks.
CREATE TABLE IF NOT EXISTS whatsapp_contacts (
    tenant_slug VARCHAR(100) NOT NULL REFERENCES tenants(slug) ON DELETE CASCADE,
    phone_number_id VARCHAR(100) NOT NULL,
    user_id VARCHAR(255) NOT NULL,
    phone_number VARCHAR(50),
    full_name VARCHAR(255),
    first_name VARCHAR(255),
    username VARCHAR(255),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_slug, phone_number_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_whatsapp_contacts_tenant_phone
    ON whatsapp_contacts (tenant_slug, phone_number_id);
