-- ===========================================================================
-- neuroagi-core — the whole brain is TWO tables.
--   memory      : the append-only log. Store ANY information. Forgetting is a
--                 function of salience + time, computed in app code (memory.py).
--   capability  : the registry of agents/skills the brain can call or be fed by.
-- Idiomatic Postgres; JSONB for arbitrary payloads; pgvector optional.
-- ===========================================================================

create extension if not exists pgcrypto;
do $$ begin
  create extension if not exists vector;        -- optional: semantic recall later
exception when others then null; end $$;

-- --------------------------------------------------------------------------- the log
create table if not exists memory (
  id            bigint generated always as identity primary key,
  subject       text        not null,                       -- whose brain
  kind          text        not null default 'note',        -- note|observation|todo|intent|...
  body          jsonb       not null default '{}'::jsonb,    -- ANY information
  tags          text[]      not null default '{}',
  audience      text[]      not null default '{}',           -- extra reader scopes ("*" = public)
  source        text        not null default 'self',         -- which agent/skill wrote it
  salience      real        not null default 0.5 check (salience between 0 and 1),
  happened_at   timestamptz not null default now(),          -- event time
  created_at    timestamptz not null default now(),          -- record time
  last_seen_at  timestamptz not null default now(),          -- last recalled/reinforced
  forgotten_at  timestamptz,                                 -- soft-forgotten (kept for audit)
  idem          text                                          -- idempotent re-ingest (per subject)
);
-- idempotency is per owner: user B reusing user A's idem string must NOT collide.
create unique index if not exists uq_memory_subject_idem on memory (subject, idem);

create index if not exists idx_memory_live
  on memory (subject, kind, last_seen_at desc) where forgotten_at is null;
create index if not exists idx_memory_tags on memory using gin (tags);
create index if not exists idx_memory_audience on memory using gin (audience);   -- shared reads
create index if not exists idx_memory_body on memory using gin (body jsonb_path_ops);

-- forgetting at scale (P1-2): the wall-clock time at which this memory's effective
-- salience crosses FLOOR (0.05). Decay is monotonic, so the crossing is a single
-- time fixed by (salience, last_seen_at). Materialising it as a STORED generated
-- column (auto-maintained, never drifts) turns the sweep into an indexed range scan
-- + set UPDATE instead of pulling every row into app code. Half-life = 14 days
-- (LAMBDA = ln(2)/14), matching brain/memory.py.forget_due_at exactly.
-- NB: a STORED generated column must be IMMUTABLE. Two traps make the "obvious"
-- form illegal: greatest()/least() are not immutable, and `timestamptz + interval`
-- is only STABLE (its result is TimeZone/DST-dependent). So we pivot through UTC,
-- where there is no DST: `at time zone 'UTC'` turns the instant into a plain
-- timestamp, `timestamp + interval` IS immutable, and the final `at time zone 'UTC'`
-- turns it back — adding N*'1 day' to a UTC wall-clock adds exactly N*86400s. The
-- CASE mirrors brain/memory.py.forget_due_at: at/below FLOOR (0.05) the due time is
-- last_seen_at itself (and CASE short-circuits, so ln() never sees a non-positive
-- argument); above it, age_days = ln(salience/FLOOR)/LAMBDA with LAMBDA = ln(2)/14.
alter table memory add column if not exists forget_due_at timestamptz
  generated always as (
    (
      (last_seen_at at time zone 'UTC')
      + (case when salience <= 0.05 then 0
              else ln(salience::double precision / 0.05) / (ln(2) / 14.0) end)
        * interval '1 day'
    ) at time zone 'UTC'
  ) stored;
create index if not exists idx_memory_forget_due
  on memory (forget_due_at) where forgotten_at is null;

-- semantic recall (P1-1): a DERIVED embedding column + ANN index. Guarded so the
-- core schema still loads where pgvector is absent (the column simply stays off and
-- recall falls back to the lexical/decay path). dim 256 matches the zero-dep
-- HashEmbedder; swap the embedder => match this dimension.
do $$ begin
  alter table memory add column if not exists embedding vector(256);
  create index if not exists idx_memory_embedding
    on memory using ivfflat (embedding vector_cosine_ops) with (lists = 100);
exception when others then null; end $$;

-- --------------------------------------------------------------------------- registry
create table if not exists capability (
  name          text        primary key,                     -- 'todo', 'notify', 'my-agent'
  kind          text        not null default 'http',         -- local | http | mcp
  endpoint      text,                                         -- url for http/mcp
  manifest      jsonb       not null default '{}'::jsonb,     -- {description, actions, triggers}
  key_hash      text,                                         -- sha256 of scoped key (optional)
  status        text        not null default 'active',
  registered_at timestamptz not null default now(),
  last_seen_at  timestamptz
);

-- --------------------------------------------------------------------------- spaces
-- A shared space (subject = the space id, e.g. 'room:psyc201') is GOVERNED by a
-- membership table: who may write, who is admin. Reads still flow through
-- audience/grants + Brain(reads=[...]); this table gates WRITES (P0-3) so that
-- knowing a space name is no longer enough to write into it.
create table if not exists space_member (
  space         text        not null,
  subject       text        not null,
  role          text        not null default 'writer',         -- reader | writer | admin
  added_at      timestamptz not null default now(),
  primary key (space, subject)
);
create index if not exists idx_space_member_subject on space_member (subject);

-- --------------------------------------------------------------------------- grants
-- Targeted sharing as a REVOCABLE, auditable授权 row instead of an inline
-- audience value: grant memory M to grantee G, optionally projecting only some
-- body fields (P2-3 field-level consent). visible() unions these in; revoking a
-- grant (revoked_at) removes that one reader without touching anyone else (P0-4).
create table if not exists memory_grant (
  memory_id     bigint      not null references memory(id) on delete cascade,
  grantee       text        not null,                          -- a subject or "*"
  fields        text[],                                        -- null = whole body
  granted_at    timestamptz not null default now(),
  revoked_at    timestamptz,
  primary key (memory_id, grantee)
);
create index if not exists idx_grant_grantee on memory_grant (grantee) where revoked_at is null;
