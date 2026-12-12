BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001_taxonomy_tag_history

CREATE TABLE taxonomy_tag (
    id UUID NOT NULL, 
    org_id UUID NOT NULL, 
    site_id UUID NOT NULL, 
    name VARCHAR(120) NOT NULL, 
    definition TEXT NOT NULL, 
    parent_id UUID, 
    aliases JSONB NOT NULL, 
    version INTEGER DEFAULT 1 NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL, 
    created_by VARCHAR(64) NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL, 
    deleted_at TIMESTAMP WITH TIME ZONE, 
    CONSTRAINT pk_taxonomy_tag PRIMARY KEY (id), 
    CONSTRAINT fk_taxonomy_tag_parent_id FOREIGN KEY(parent_id) REFERENCES taxonomy_tag (id) ON DELETE SET NULL, 
    CONSTRAINT ck_taxonomy_tag_version_positive CHECK (version >= 1), 
    CONSTRAINT ck_taxonomy_tag_name_not_empty CHECK (name <> '')
);

CREATE INDEX ix_taxonomy_tag_org_site ON taxonomy_tag (org_id, site_id);

CREATE INDEX ix_taxonomy_tag_parent_id ON taxonomy_tag (parent_id);

CREATE UNIQUE INDEX uq_taxonomy_tag_org_site_name_active ON taxonomy_tag (org_id, site_id, name) WHERE deleted_at IS NULL;

CREATE TABLE taxonomy_tag_history (
    id UUID NOT NULL, 
    tag_id UUID NOT NULL, 
    org_id UUID NOT NULL, 
    site_id UUID NOT NULL, 
    version INTEGER NOT NULL, 
    name VARCHAR(120) NOT NULL, 
    definition TEXT NOT NULL, 
    parent_id UUID, 
    aliases JSONB NOT NULL, 
    before_name VARCHAR(120) NOT NULL, 
    before_definition TEXT NOT NULL, 
    before_parent_id UUID, 
    before_aliases JSONB NOT NULL, 
    changed_fields JSONB NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL, 
    created_by VARCHAR(64) NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL, 
    deleted_at TIMESTAMP WITH TIME ZONE, 
    CONSTRAINT pk_taxonomy_tag_history PRIMARY KEY (id), 
    CONSTRAINT fk_taxonomy_tag_history_tag_id FOREIGN KEY(tag_id) REFERENCES taxonomy_tag (id) ON DELETE CASCADE, 
    CONSTRAINT uq_taxonomy_tag_history_tag_version UNIQUE (tag_id, version)
);

CREATE INDEX ix_taxonomy_tag_history_tag_created_at ON taxonomy_tag_history (tag_id, created_at);

CREATE INDEX ix_taxonomy_tag_history_org_site ON taxonomy_tag_history (org_id, site_id);

INSERT INTO alembic_version (version_num) VALUES ('0001_taxonomy_tag_history') RETURNING alembic_version.version_num;

COMMIT;

