-- RONB Gear: advance bookings
-- Run once in the Supabase SQL editor (after schema.sql). Safe to re-run.
--
-- A booking reserves one or more units for a future window (start_at -> end_at).
-- Anyone on the site can book (same open model as taking gear); cancelling needs the
-- secret token handed back at booking time (kept on the booker's phone) or a Manager+ login.

create table if not exists public.bookings (
  id uuid primary key default gen_random_uuid(),
  borrower_name text not null check (length(trim(borrower_name)) > 0),
  purpose text not null default '',
  start_at timestamptz not null,
  end_at timestamptz not null,
  status text not null default 'active' check (status in ('active', 'cancelled')),
  cancel_token text not null default replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''),
  created_at timestamptz not null default now(),
  constraint bookings_window check (end_at > start_at)
);

create table if not exists public.booking_units (
  booking_id uuid not null references public.bookings(id) on delete cascade,
  unit_id uuid not null references public.equipment_units(id) on delete cascade,
  primary key (booking_id, unit_id)
);

create index if not exists idx_bookings_active_window on public.bookings (start_at, end_at) where status = 'active';
create index if not exists idx_booking_units_unit on public.booking_units (unit_id);

alter table public.bookings enable row level security;
alter table public.booking_units enable row level security;

drop policy if exists "bookings_select_all" on public.bookings;
create policy "bookings_select_all" on public.bookings
  for select to anon, authenticated using (true);

drop policy if exists "booking_units_select_all" on public.booking_units;
create policy "booking_units_select_all" on public.booking_units
  for select to anon, authenticated using (true);

-- Readers may see everything except the cancel token. All writes go through the functions below.
revoke all on public.bookings from anon, authenticated;
revoke all on public.booking_units from anon, authenticated;
grant select (id, borrower_name, purpose, start_at, end_at, status, created_at) on public.bookings to anon, authenticated;
grant select on public.booking_units to anon, authenticated;

create or replace function public.create_booking(
  p_unit_ids uuid[],
  p_borrower_name text,
  p_purpose text,
  p_start_at timestamptz,
  p_end_at timestamptz
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ids uuid[];
  v_booking public.bookings%rowtype;
  v_clash text;
begin
  select coalesce(array_agg(distinct x), '{}') into v_ids from unnest(coalesce(p_unit_ids, '{}')) as x;

  if coalesce(array_length(v_ids, 1), 0) = 0 then
    raise exception 'Pick at least one item to book.';
  end if;
  if array_length(v_ids, 1) > 30 then
    raise exception 'You can book at most 30 items at once.';
  end if;
  if length(trim(coalesce(p_borrower_name, ''))) < 2 then
    raise exception 'Your name is required.';
  end if;
  if p_start_at is null or p_end_at is null or p_end_at <= p_start_at then
    raise exception 'The return time must be after the start time.';
  end if;
  if p_start_at < now() - interval '10 minutes' then
    raise exception 'The start time is in the past.';
  end if;
  if p_start_at > now() + interval '90 days' or p_end_at - p_start_at > interval '30 days' then
    raise exception 'Bookings can start up to 90 days ahead and last up to 30 days.';
  end if;

  -- Lock the units so two people cannot book the same item at the same moment.
  perform 1 from public.equipment_units where id = any(v_ids) order by id for update;

  if (select count(*) from public.equipment_units where id = any(v_ids)) <> array_length(v_ids, 1) then
    raise exception 'One of the selected items no longer exists.';
  end if;

  select e.name || ' ' || u.unit_label into v_clash
  from public.equipment_units u
  join public.equipment e on e.id = u.equipment_id
  where u.id = any(v_ids) and u.status = 'maintenance'
  limit 1;
  if v_clash is not null then
    raise exception '% needs repair and cannot be booked.', v_clash;
  end if;

  select e.name || ' ' || u.unit_label into v_clash
  from public.booking_units bu
  join public.bookings b on b.id = bu.booking_id and b.status = 'active'
  join public.equipment_units u on u.id = bu.unit_id
  join public.equipment e on e.id = u.equipment_id
  where bu.unit_id = any(v_ids) and b.start_at < p_end_at and b.end_at > p_start_at
  limit 1;
  if v_clash is not null then
    raise exception '% is already booked for part of that time.', v_clash;
  end if;

  select e.name || ' ' || u.unit_label into v_clash
  from public.checkouts c
  join public.equipment_units u on u.id = c.unit_id
  join public.equipment e on e.id = u.equipment_id
  where c.unit_id = any(v_ids) and c.returned_at is null
    and (c.expected_return_at is null or c.expected_return_at > p_start_at)
  limit 1;
  if v_clash is not null then
    raise exception '% is taken out and not due back before that time.', v_clash;
  end if;

  insert into public.bookings (borrower_name, purpose, start_at, end_at)
  values (trim(p_borrower_name), trim(coalesce(p_purpose, '')), p_start_at, p_end_at)
  returning * into v_booking;

  insert into public.booking_units (booking_id, unit_id)
  select v_booking.id, unnest(v_ids);

  return jsonb_build_object('id', v_booking.id, 'cancel_token', v_booking.cancel_token);
end;
$$;

create or replace function public.cancel_booking(p_booking_id uuid, p_token text default null)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_booking public.bookings%rowtype;
begin
  select * into v_booking from public.bookings where id = p_booking_id for update;
  if not found then
    raise exception 'Booking not found.';
  end if;

  if not (
    (p_token is not null and p_token = v_booking.cancel_token)
    or private.current_role() in ('main_admin', 'admin', 'manager')
  ) then
    raise exception 'Only the person who booked, or a Manager/Admin, can cancel this booking.';
  end if;

  update public.bookings set status = 'cancelled' where id = p_booking_id;
end;
$$;

revoke all on function public.create_booking(uuid[], text, text, timestamptz, timestamptz) from public;
revoke all on function public.cancel_booking(uuid, text) from public;
grant execute on function public.create_booking(uuid[], text, text, timestamptz, timestamptz) to anon, authenticated;
grant execute on function public.cancel_booking(uuid, text) to anon, authenticated;
