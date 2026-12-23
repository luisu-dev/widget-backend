-- Idempotently repair runtime schema for staging and older databases.
-- Keep each statement terminated by its own semicolon so the admin migration runner can apply it.

CREATE TABLE IF NOT EXISTS facebook_pages (
    id SERIAL PRIMARY KEY,
    tenant_slug VARCHAR(100) NOT NULL REFERENCES tenants(slug) ON DELETE CASCADE,
    page_id VARCHAR(100) NOT NULL,
    page_name VARCHAR(255),
    page_token TEXT NOT NULL,
    ig_user_id VARCHAR(100),
    fb_user_id VARCHAR(100),
    is_active BOOLEAN DEFAULT true,
    page_settings JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_page_per_tenant UNIQUE (tenant_slug, page_id)
);

ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS page_name VARCHAR(255);
ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS page_token TEXT;
ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS ig_user_id VARCHAR(100);
ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS fb_user_id VARCHAR(100);
ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT true;
ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS page_settings JSONB DEFAULT '{}'::jsonb;
ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();
ALTER TABLE facebook_pages ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();

CREATE INDEX IF NOT EXISTS idx_facebook_pages_tenant ON facebook_pages(tenant_slug);
CREATE INDEX IF NOT EXISTS idx_facebook_pages_page_id ON facebook_pages(page_id);
CREATE INDEX IF NOT EXISTS idx_facebook_pages_active ON facebook_pages(tenant_slug, is_active);
CREATE INDEX IF NOT EXISTS idx_facebook_pages_fb_user_id ON facebook_pages(fb_user_id);
CREATE INDEX IF NOT EXISTS idx_facebook_pages_tenant_fb_user ON facebook_pages(tenant_slug, fb_user_id);

ALTER TABLE messages ADD COLUMN IF NOT EXISTS page_id VARCHAR(100);
CREATE INDEX IF NOT EXISTS idx_messages_page_id ON messages(page_id);
CREATE INDEX IF NOT EXISTS idx_messages_tenant_page ON messages(tenant_slug, page_id);

ALTER TABLE tenants ADD COLUMN IF NOT EXISTS stripe_acct VARCHAR(255);
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS catalog_url TEXT;
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS web_domains JSONB DEFAULT '[]'::jsonb;
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS owner_user_id INTEGER;
CREATE INDEX IF NOT EXISTS idx_tenants_stripe_acct ON tenants(stripe_acct);
CREATE INDEX IF NOT EXISTS idx_tenants_owner_user_id ON tenants(owner_user_id);
