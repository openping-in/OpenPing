
CREATE TABLE public.api_tokens (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    name character varying NOT NULL,
    token_hash character varying NOT NULL,
    hint character varying NOT NULL,
    scopes jsonb NOT NULL,
    expires_at timestamp with time zone,
    last_used_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.broadcasts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    owner_id uuid NOT NULL,
    waba_id character varying,
    name character varying NOT NULL,
    template_id uuid NOT NULL,
    template_name character varying NOT NULL,
    language character varying NOT NULL,
    category character varying NOT NULL,
    upload_id uuid,
    variables jsonb NOT NULL,
    status character varying NOT NULL,
    status_reason character varying,
    pause_code integer,
    run_after timestamp with time zone NOT NULL,
    phone_number_id character varying,
    on_limit character varying NOT NULL,
    retry_held_back boolean NOT NULL,
    total integer NOT NULL,
    taken_through character varying NOT NULL,
    in_flight jsonb DEFAULT '[]'::jsonb NOT NULL,
    retry jsonb DEFAULT '[]'::jsonb NOT NULL,
    request_key character varying,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    completed_at timestamp with time zone
);

CREATE TABLE public.contacts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name character varying NOT NULL,
    phone jsonb NOT NULL,
    phone_digits character varying GENERATED ALWAYS AS ((regexp_replace(COALESCE((phone ->> 'country_code'::text), ''::text), '\D'::text, ''::text, 'g'::text) || regexp_replace(COALESCE((phone ->> 'number'::text), ''::text), '\D'::text, ''::text, 'g'::text))) STORED,
    waba_id character varying,
    instagram_username character varying,
    facebook_user_id character varying,
    created_by uuid NOT NULL
);

CREATE TABLE public.flow_media (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    owner_id uuid NOT NULL,
    kind character varying NOT NULL,
    mime character varying NOT NULL,
    filename character varying NOT NULL,
    size integer NOT NULL,
    animated boolean NOT NULL,
    object_key character varying NOT NULL,
    meta_media_id character varying,
    meta_phone_number_id character varying,
    meta_uploaded_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.flow_waits (
    workflow_id character varying NOT NULL,
    phone_number_id character varying NOT NULL,
    contact_phone character varying NOT NULL,
    node_id character varying NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.flow_workflows (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    owner_id uuid NOT NULL,
    name character varying NOT NULL,
    status character varying NOT NULL,
    graph jsonb NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.inbox_conversations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    connection_id uuid,
    waba_id character varying NOT NULL,
    phone_number_id character varying NOT NULL,
    contact_id uuid,
    phone character varying,
    profile_name character varying NOT NULL,
    last_message_id character varying,
    last_activity_at timestamp with time zone NOT NULL,
    last_inbound_at timestamp with time zone,
    next_seq integer NOT NULL,
    read_seq integer NOT NULL,
    unread_count integer NOT NULL,
    revision integer NOT NULL
);

CREATE TABLE public.inbox_media_assets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    waba_id character varying NOT NULL,
    phone_number_id character varying NOT NULL,
    message_id character varying,
    provider_id character varying,
    object_key character varying NOT NULL,
    mime character varying NOT NULL,
    kind character varying NOT NULL,
    filename character varying NOT NULL,
    checksum character varying,
    size integer,
    state character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    attempts integer NOT NULL,
    due_at timestamp with time zone NOT NULL
);

CREATE TABLE public.inbox_message_keys (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    conversation_id uuid NOT NULL,
    waba_id character varying NOT NULL,
    phone_number_id character varying NOT NULL,
    wamid character varying,
    direction character varying NOT NULL,
    seq integer,
    projected boolean NOT NULL,
    expired boolean NOT NULL,
    provider_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.opt_outs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    waba_id character varying,
    phone character varying NOT NULL,
    source character varying NOT NULL,
    suppressed boolean NOT NULL,
    keyword_at timestamp with time zone,
    marketing_stopped boolean NOT NULL,
    marketing_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.templates (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    owner_id uuid,
    channel character varying NOT NULL,
    name character varying NOT NULL,
    category character varying NOT NULL,
    language character varying NOT NULL,
    components jsonb NOT NULL,
    status character varying NOT NULL,
    meta_template_id character varying,
    waba_id character varying,
    rejected_reason character varying,
    quality_score character varying,
    status_updated_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.uploads (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    file_name character varying NOT NULL,
    uploaded_by uuid NOT NULL,
    columns jsonb DEFAULT '[]'::jsonb NOT NULL,
    status character varying NOT NULL,
    rows_done integer NOT NULL,
    batches_done integer[] DEFAULT '{}'::integer[] NOT NULL,
    rows_total integer,
    contacts integer NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

CREATE TABLE public.user_sessions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    device character varying NOT NULL,
    kind character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone NOT NULL
);

CREATE TABLE public.users (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    first_name character varying NOT NULL,
    last_name character varying NOT NULL,
    phone jsonb NOT NULL,
    org_name character varying NOT NULL,
    address jsonb NOT NULL,
    org_website character varying,
    timezone character varying,
    email character varying NOT NULL,
    password character varying NOT NULL,
    password_changed_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL
);

CREATE TABLE public.whatsapp_connections (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    waba_id character varying NOT NULL,
    phone_number_id character varying NOT NULL,
    access_token character varying NOT NULL,
    app_secret character varying NOT NULL,
    webhook_verify_token character varying NOT NULL,
    display_phone_number character varying,
    verified_name character varying,
    connected_by uuid,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);

ALTER TABLE ONLY public.api_tokens
    ADD CONSTRAINT api_tokens_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.broadcasts
    ADD CONSTRAINT broadcasts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT contacts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.flow_media
    ADD CONSTRAINT flow_media_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.flow_waits
    ADD CONSTRAINT flow_waits_pkey PRIMARY KEY (workflow_id);

ALTER TABLE ONLY public.flow_workflows
    ADD CONSTRAINT flow_workflows_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.inbox_conversations
    ADD CONSTRAINT inbox_conversations_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.inbox_media_assets
    ADD CONSTRAINT inbox_media_assets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.inbox_message_keys
    ADD CONSTRAINT inbox_message_keys_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.inbox_message_keys
    ADD CONSTRAINT inbox_message_keys_waba_id_phone_number_id_wamid_key UNIQUE (waba_id, phone_number_id, wamid);

ALTER TABLE ONLY public.opt_outs
    ADD CONSTRAINT opt_outs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.opt_outs
    ADD CONSTRAINT opt_outs_waba_id_phone_key UNIQUE (waba_id, phone);

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.uploads
    ADD CONSTRAINT uploads_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.user_sessions
    ADD CONSTRAINT user_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.whatsapp_connections
    ADD CONSTRAINT whatsapp_connections_pkey PRIMARY KEY (id);

CREATE UNIQUE INDEX ix_api_tokens_token_hash ON public.api_tokens USING btree (token_hash);

CREATE INDEX ix_api_tokens_user_id ON public.api_tokens USING btree (user_id);

CREATE INDEX ix_broadcasts_owner_id ON public.broadcasts USING btree (owner_id);

CREATE INDEX ix_broadcasts_phone_number_id_status ON public.broadcasts USING btree (phone_number_id, status);

CREATE INDEX ix_broadcasts_status ON public.broadcasts USING btree (status);

CREATE INDEX ix_broadcasts_status_run_after ON public.broadcasts USING btree (status, run_after);

CREATE INDEX ix_broadcasts_template_id ON public.broadcasts USING btree (template_id);

CREATE INDEX ix_broadcasts_upload_id ON public.broadcasts USING btree (upload_id);

CREATE INDEX ix_broadcasts_waba_id ON public.broadcasts USING btree (waba_id);

CREATE INDEX ix_contacts_name ON public.contacts USING btree (name);

CREATE INDEX ix_contacts_waba_id ON public.contacts USING btree (waba_id);

CREATE INDEX ix_flow_media_owner_id ON public.flow_media USING btree (owner_id);

CREATE INDEX ix_flow_waits_contact ON public.flow_waits USING btree (phone_number_id, contact_phone, expires_at);

CREATE INDEX ix_flow_workflows_owner_id ON public.flow_workflows USING btree (owner_id);

CREATE INDEX ix_flow_workflows_status ON public.flow_workflows USING btree (status);

CREATE INDEX ix_inbox_conversation_activity ON public.inbox_conversations USING btree (waba_id, phone_number_id, last_activity_at, id);

CREATE INDEX ix_inbox_media_assets_message_id ON public.inbox_media_assets USING btree (message_id);

CREATE INDEX ix_inbox_media_cleanup ON public.inbox_media_assets USING btree (state, created_at);

CREATE INDEX ix_inbox_message_expiry ON public.inbox_message_keys USING btree (expired, created_at);

CREATE INDEX ix_inbox_thread_seq ON public.inbox_message_keys USING btree (conversation_id, seq);

CREATE INDEX ix_opt_outs_phone ON public.opt_outs USING btree (phone);

CREATE INDEX ix_opt_outs_waba_id ON public.opt_outs USING btree (waba_id);

CREATE INDEX ix_templates_channel ON public.templates USING btree (channel);

CREATE INDEX ix_templates_meta_template_id ON public.templates USING btree (meta_template_id);

CREATE INDEX ix_templates_name ON public.templates USING btree (name);

CREATE INDEX ix_templates_status ON public.templates USING btree (status);

CREATE INDEX ix_templates_waba_id ON public.templates USING btree (waba_id);

CREATE INDEX ix_user_sessions_user_id ON public.user_sessions USING btree (user_id);

CREATE UNIQUE INDEX ix_users_email ON public.users USING btree (email);

CREATE UNIQUE INDEX uq_broadcasts_owner_request_key ON public.broadcasts USING btree (owner_id, request_key);

CREATE UNIQUE INDEX uq_contacts_waba_phone_digits ON public.contacts USING btree (waba_id, phone_digits) NULLS NOT DISTINCT WHERE ((phone_digits)::text <> ''::text);

CREATE UNIQUE INDEX uq_templates_meta_template_id ON public.templates USING btree (meta_template_id);

CREATE UNIQUE INDEX uq_whatsapp_connections_phone_number_id ON public.whatsapp_connections USING btree (phone_number_id);

ALTER TABLE ONLY public.api_tokens
    ADD CONSTRAINT api_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.broadcasts
    ADD CONSTRAINT broadcasts_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.broadcasts
    ADD CONSTRAINT broadcasts_template_id_fkey FOREIGN KEY (template_id) REFERENCES public.templates(id);

ALTER TABLE ONLY public.broadcasts
    ADD CONSTRAINT broadcasts_upload_id_fkey FOREIGN KEY (upload_id) REFERENCES public.uploads(id);

ALTER TABLE ONLY public.contacts
    ADD CONSTRAINT contacts_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.flow_media
    ADD CONSTRAINT flow_media_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.flow_workflows
    ADD CONSTRAINT flow_workflows_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.inbox_conversations
    ADD CONSTRAINT inbox_conversations_contact_id_fkey FOREIGN KEY (contact_id) REFERENCES public.contacts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.inbox_message_keys
    ADD CONSTRAINT inbox_message_keys_conversation_id_fkey FOREIGN KEY (conversation_id) REFERENCES public.inbox_conversations(id);

ALTER TABLE ONLY public.templates
    ADD CONSTRAINT templates_owner_id_fkey FOREIGN KEY (owner_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.uploads
    ADD CONSTRAINT uploads_uploaded_by_fkey FOREIGN KEY (uploaded_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.user_sessions
    ADD CONSTRAINT user_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.whatsapp_connections
    ADD CONSTRAINT whatsapp_connections_connected_by_fkey FOREIGN KEY (connected_by) REFERENCES public.users(id);

