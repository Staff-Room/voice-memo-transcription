create table if not exists public.audio_sources (
  id uuid primary key default gen_random_uuid(),
  sha256 text not null unique,
  filename text not null,
  encoding text not null,
  byte_size bigint not null,
  content_type text,
  storage_path text not null,
  status text not null default 'pending',
  rejection_reason text,
  confidence double precision,
  graph_url text,
  graph_name text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint audio_sources_status_check check (status in ('pending', 'rejected', 'loaded'))
);

create table if not exists public.transcripts (
  id uuid primary key default gen_random_uuid(),
  source_id uuid not null unique references public.audio_sources (id) on delete cascade,
  text text not null,
  language text,
  model text,
  confidence double precision,
  created_at timestamptz not null default now()
);

create table if not exists public.audio_tags (
  id uuid primary key default gen_random_uuid(),
  source_id uuid not null references public.audio_sources (id) on delete cascade,
  kind text not null,
  label text not null,
  constraint audio_tags_kind_check check (kind in ('people', 'ideas', 'projects', 'tasks')),
  constraint audio_tags_source_kind_label_key unique (source_id, kind, label)
);

alter table public.audio_sources enable row level security;
alter table public.transcripts enable row level security;
alter table public.audio_tags enable row level security;

create or replace function public.set_audio_source_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists audio_sources_updated_at on public.audio_sources;
create trigger audio_sources_updated_at
before update on public.audio_sources
for each row execute function public.set_audio_source_updated_at();

alter table public.audio_sources
  add column if not exists graph_url text,
  add column if not exists graph_name text;

alter table public.messages drop constraint if exists messages_channel_check;
alter table public.messages add constraint messages_channel_check
  check (channel = any (array['email'::text, 'sms'::text, 'audio'::text]));

alter table public.messages add column if not exists status text;
update public.messages set status = 'processed' where status is null;
alter table public.messages alter column status set default 'new';
alter table public.messages alter column status set not null;
alter table public.messages drop constraint if exists messages_status_check;
alter table public.messages add constraint messages_status_check
  check (status = any (array['new'::text, 'processed'::text]));
alter table public.messages replica identity full;

create or replace function public.messages_reset_status_on_content_change()
returns trigger
language plpgsql
as $$
begin
  if new.status is distinct from old.status then
    return new;
  end if;
  if (new.body, new.contact_name, new.from_addr, new.subject, new.channel, new.direction, new.contact_email, new.contact_notion_url, new.external_id)
     is distinct from
     (old.body, old.contact_name, old.from_addr, old.subject, old.channel, old.direction, old.contact_email, old.contact_notion_url, old.external_id)
  then
    new.status := 'new';
  end if;
  return new;
end;
$$;

drop trigger if exists messages_reset_status_on_content_change on public.messages;
create trigger messages_reset_status_on_content_change
before update on public.messages
for each row execute function public.messages_reset_status_on_content_change();

do $$
begin
  if not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'messages'
  ) then
    alter publication supabase_realtime add table public.messages;
  end if;
end $$;

create extension if not exists pg_net;

create or replace function public.messages_graph_sync_webhook()
returns trigger
language plpgsql
security definer
set search_path = public, net
as $$
declare
  payload jsonb;
  row_data jsonb;
begin
  if tg_op = 'UPDATE' and new.status is distinct from 'new' then
    return null;
  end if;
  if tg_op = 'DELETE' then
    row_data := to_jsonb(old);
  else
    row_data := to_jsonb(new);
  end if;
  payload := jsonb_build_object(
    'type', tg_op,
    'table', tg_table_name,
    'schema', tg_table_schema,
    'record', row_data,
    'old_record', case when tg_op = 'UPDATE' then to_jsonb(old) else null end
  );
  perform net.http_post(
    url := 'https://ezwalk.app.n8n.cloud/webhook/messages-graph-sync',
    body := payload,
    params := '{}'::jsonb,
    headers := '{"Content-Type": "application/json"}'::jsonb,
    timeout_milliseconds := 5000
  );
  return null;
end;
$$;

drop trigger if exists messages_graph_sync_webhook on public.messages;
create trigger messages_graph_sync_webhook
after insert or update or delete on public.messages
for each row
execute function public.messages_graph_sync_webhook();

insert into storage.buckets (id, name, public, file_size_limit)
values ('audio-ingest', 'audio-ingest', false, 25000000)
on conflict (id) do update
set public = excluded.public,
    file_size_limit = excluded.file_size_limit;
