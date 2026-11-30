-- Cambios de Información de Producto (FT/SmPC + prospecto) de medicamentos
-- centralizados, desde los JSON data files de la web de la EMA.
-- Lo alimenta scripts/ema_pi_monitor.py (workflow ema_pi_monitor.yml).
-- Equivalente EMA de public.cima_cambios (AEMPS) en Alertas-analyzer.

create table if not exists public.ema_pi_cambios (
    id                     uuid primary key default gen_random_uuid(),
    ema_product_number     text not null,            -- EMEA/H/C/002782
    nombre_medicamento     text not null,
    inn                    text,
    principio_activo       text,
    titular                text,
    atc                    text,
    area_terapeutica       text,
    estado_medicamento     text,                     -- Authorised, Withdrawn…
    generico               boolean not null default false,
    biosimilar             boolean not null default false,
    seguimiento_adicional  boolean not null default false,
    fecha_cambio           date not null,            -- fecha de la nueva versión del PDF
    pi_actualizado_en      timestamptz not null,     -- last_updated_date del PDF de PI
    procedimiento          text,                     -- latest_procedure_affecting_product_information
    revision               text,                     -- revision_number de la página del medicamento
    fecha_decision_ce      date,
    url_pi_en              text,
    url_pi_es              text,
    url_pi_cambios         text,                     -- PI con control de cambios (si la EMA la publica)
    url_medicamento        text,
    creado_en              timestamptz not null default now(),
    unique (ema_product_number, pi_actualizado_en)
);

create index if not exists idx_ema_pi_cambios_fecha on public.ema_pi_cambios (fecha_cambio desc);

alter table public.ema_pi_cambios enable row level security;

drop policy if exists "lectura publica ema_pi_cambios" on public.ema_pi_cambios;
create policy "lectura publica ema_pi_cambios"
    on public.ema_pi_cambios for select
    using (true);
