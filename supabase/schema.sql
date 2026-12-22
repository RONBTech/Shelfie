-- RONB Office Equipment Inventory Schema
-- 3-tier RBAC: main_admin (admin@example.com) > admin > manager > staff

create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

-- 1. Tables
create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text not null unique,
  full_name text not null default '',
  phone text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint profiles_email_lower check (email = lower(trim(email)))
);

create table public.role_assignments (
  email text primary key,
  role text not null check (role in ('main_admin', 'admin', 'manager')),
  added_by text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint role_assignments_email_lower check (email = lower(trim(email)))
);

create table public.equipment (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) > 0),
  category text not null default 'Camera',
  description text not null default '',
  photo_url text,
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.equipment_units (
  id uuid primary key default gen_random_uuid(),
  equipment_id uuid not null references public.equipment(id) on delete cascade,
  unit_label text not null check (length(trim(unit_label)) > 0),
  serial_number text not null default '',
  status text not null default 'available' check (status in ('available', 'checked_out', 'maintenance')),
  condition text not null default 'good' check (condition in ('excellent', 'good', 'fair', 'damaged')),
  notes text not null default '',
  active_checkout_id uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (equipment_id, unit_label)
);

create table public.checkouts (
  id uuid primary key default gen_random_uuid(),
  unit_id uuid not null references public.equipment_units(id) on delete cascade,
  equipment_id uuid not null references public.equipment(id) on delete cascade,
  borrower_user_id uuid references auth.users(id) on delete set null,
  borrower_name text not null check (length(trim(borrower_name)) > 0),
  borrower_email text not null check (borrower_email = lower(trim(borrower_email))),
  borrower_phone text not null check (length(trim(borrower_phone)) >= 7),
  purpose text not null default '',
  expected_return_at timestamptz,
  checkout_condition text not null default '' check (length(checkout_condition) <= 300), -- in the person's own words
  checkout_notes text not null default '',
  checkout_photo_url text not null check (length(trim(checkout_photo_url)) > 0),
  checked_out_at timestamptz not null default now(),
  returned_at timestamptz,
  returned_by_user_id uuid references auth.users(id) on delete set null,
  returned_by_email text,
  return_condition text check (length(return_condition) <= 300),
  return_notes text not null default '',
  return_photo_url text,
  created_at timestamptz not null default now()
);

alter table public.equipment_units
  add constraint equipment_units_active_checkout_fk
  foreign key (active_checkout_id) references public.checkouts(id) on delete set null;

-- 2. Indexes
create index idx_equipment_category on public.equipment (category);
create index idx_equipment_units_equipment_id on public.equipment_units (equipment_id);
create index idx_equipment_units_status on public.equipment_units (status);
create index idx_equipment_units_active_checkout on public.equipment_units (active_checkout_id) where active_checkout_id is not null;
create index idx_checkouts_unit_time on public.checkouts (unit_id, checked_out_at desc);
create index idx_checkouts_equipment_time on public.checkouts (equipment_id, checked_out_at desc);
create index idx_checkouts_active on public.checkouts (checked_out_at desc) where returned_at is null;
create index idx_checkouts_borrower_user on public.checkouts (borrower_user_id);

-- 3. Timestamps & Main Admin Protection Triggers
create or replace function private.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

create trigger trg_profiles_updated before update on public.profiles
  for each row execute function private.set_updated_at();
create trigger trg_role_assignments_updated before update on public.role_assignments
  for each row execute function private.set_updated_at();
create trigger trg_equipment_updated before update on public.equipment
  for each row execute function private.set_updated_at();
create trigger trg_equipment_units_updated before update on public.equipment_units
  for each row execute function private.set_updated_at();

create or replace function private.protect_main_admin()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'DELETE' and old.email = 'admin@example.com' then
    raise exception 'Main admin (admin@example.com) cannot be removed.';
  end if;
  if tg_op = 'UPDATE' and old.email = 'admin@example.com' then
    if new.email <> 'admin@example.com' or new.role <> 'main_admin' then
      raise exception 'Main admin (admin@example.com) cannot be changed or demoted.';
    end if;
  end if;
  if tg_op in ('INSERT', 'UPDATE') and new.role = 'main_admin' and new.email <> 'admin@example.com' then
    raise exception 'Only admin@example.com can hold the main_admin role.';
  end if;
  if tg_op = 'DELETE' then
    return old;
  end if;
  return new;
end;
$$;

create trigger trg_protect_main_admin
  before insert or update or delete on public.role_assignments
  for each row execute function private.protect_main_admin();

-- Seed Main Admin
insert into public.role_assignments (email, role, added_by)
values ('admin@example.com', 'main_admin', 'system')
on conflict (email) do nothing;

-- 4. Private Auth & Role Helper Functions (non-exposed schema)
create or replace function private.current_email()
returns text
language sql
stable
set search_path = ''
as $$
  select lower(trim(coalesce(auth.jwt() ->> 'email', '')));
$$;

create or replace function private.current_role()
returns text
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_email text;
  v_role text;
begin
  if auth.uid() is null then
    return 'anon';
  end if;
  v_email := lower(trim(coalesce(auth.jwt() ->> 'email', '')));
  if v_email = '' then
    return 'staff';
  end if;
  if v_email = 'admin@example.com' then
    return 'main_admin';
  end if;
  select r.role into v_role
  from public.role_assignments r
  where r.email = v_email;
  return coalesce(v_role, 'staff');
end;
$$;

grant usage on schema private to authenticated;
revoke all on function private.current_email() from public, anon;
revoke all on function private.current_role() from public, anon;
grant execute on function private.current_email() to authenticated;
grant execute on function private.current_role() to authenticated;

-- 5. Enable RLS on all public tables
alter table public.profiles enable row level security;
alter table public.role_assignments enable row level security;
alter table public.equipment enable row level security;
alter table public.equipment_units enable row level security;
alter table public.checkouts enable row level security;

-- Profiles RLS
create policy "profiles_select_authenticated" on public.profiles
  for select to authenticated
  using (
    (select auth.uid()) = id
    or (select private.current_role()) in ('main_admin', 'admin', 'manager')
  );

create policy "profiles_insert_own" on public.profiles
  for insert to authenticated
  with check (
    (select auth.uid()) = id
    and email = (select private.current_email())
  );

create policy "profiles_update_own_or_admin" on public.profiles
  for update to authenticated
  using (
    (select auth.uid()) = id
    or (select private.current_role()) in ('main_admin', 'admin')
  )
  with check (
    ((select auth.uid()) = id and email = (select private.current_email()))
    or (select private.current_role()) in ('main_admin', 'admin')
  );

-- Role Assignments RLS (3-tier hierarchy)
create policy "roles_select" on public.role_assignments
  for select to authenticated
  using (
    email = (select private.current_email())
    or (select private.current_role()) in ('main_admin', 'admin', 'manager')
  );

create policy "roles_insert" on public.role_assignments
  for insert to authenticated
  with check (
    (
      (select private.current_role()) = 'main_admin'
      and role in ('admin', 'manager')
    )
    or (
      (select private.current_role()) = 'admin'
      and role = 'manager'
    )
  );

create policy "roles_update" on public.role_assignments
  for update to authenticated
  using (
    (select private.current_role()) = 'main_admin'
    and role in ('admin', 'manager')
  )
  with check (
    (select private.current_role()) = 'main_admin'
    and role in ('admin', 'manager')
  );

create policy "roles_delete" on public.role_assignments
  for delete to authenticated
  using (
    (
      (select private.current_role()) = 'main_admin'
      and role in ('admin', 'manager')
    )
    or (
      (select private.current_role()) = 'admin'
      and role = 'manager'
    )
  );

-- Equipment RLS
create policy "equipment_select_all" on public.equipment
  for select to anon, authenticated
  using (true);

create policy "equipment_insert_managers" on public.equipment
  for insert to authenticated
  with check ((select private.current_role()) in ('main_admin', 'admin', 'manager'));

create policy "equipment_update_managers" on public.equipment
  for update to authenticated
  using ((select private.current_role()) in ('main_admin', 'admin', 'manager'))
  with check ((select private.current_role()) in ('main_admin', 'admin', 'manager'));

create policy "equipment_delete_admins" on public.equipment
  for delete to authenticated
  using ((select private.current_role()) in ('main_admin', 'admin'));

-- Equipment Units RLS
create policy "units_select_all" on public.equipment_units
  for select to anon, authenticated
  using (true);

create policy "units_insert_managers" on public.equipment_units
  for insert to authenticated
  with check ((select private.current_role()) in ('main_admin', 'admin', 'manager'));

create policy "units_update_managers" on public.equipment_units
  for update to authenticated
  using ((select private.current_role()) in ('main_admin', 'admin', 'manager'))
  with check ((select private.current_role()) in ('main_admin', 'admin', 'manager'));

create policy "units_delete_admins" on public.equipment_units
  for delete to authenticated
  using ((select private.current_role()) in ('main_admin', 'admin'));

-- Checkouts RLS (authenticated read only; writes via atomic RPCs, admin edit/delete)
create policy "checkouts_select_authenticated" on public.checkouts
  for select to authenticated
  using (true);

create policy "checkouts_update_admins" on public.checkouts
  for update to authenticated
  using ((select private.current_role()) in ('main_admin', 'admin'))
  with check ((select private.current_role()) in ('main_admin', 'admin'));

create policy "checkouts_delete_admins" on public.checkouts
  for delete to authenticated
  using ((select private.current_role()) in ('main_admin', 'admin'));

-- 6. Public RPCs (atomic checkout, return, role lookup)
create or replace function public.get_my_role()
returns text
language sql
stable
security invoker
set search_path = ''
as $$
  select private.current_role();
$$;

revoke all on function public.get_my_role() from public, anon;
grant execute on function public.get_my_role() to authenticated;

create or replace function public.checkout_unit(
  p_unit_id uuid,
  p_borrower_name text,
  p_borrower_phone text,
  p_checkout_condition text,
  p_checkout_notes text,
  p_checkout_photo_url text,
  p_purpose text default '',
  p_expected_return_at timestamptz default null,
  p_borrower_email text default null
)
returns public.checkouts
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_caller_email text := private.current_email();
  v_role text := private.current_role();
  v_target_email text;
  v_unit public.equipment_units%rowtype;
  v_checkout public.checkouts%rowtype;
begin
  if v_uid is null or v_caller_email = '' then
    raise exception 'Sign in required to check out equipment.';
  end if;

  if length(trim(coalesce(p_borrower_name, ''))) < 2 then
    raise exception 'Full name is required.';
  end if;

  if length(trim(coalesce(p_borrower_phone, ''))) < 7 then
    raise exception 'A valid phone number is required.';
  end if;

  if length(trim(coalesce(p_checkout_photo_url, ''))) < 10 then
    raise exception 'A condition photo is required when taking equipment.';
  end if;

  if length(trim(coalesce(p_checkout_condition, ''))) < 2 then
    raise exception 'Please describe the condition of the gear you are taking.';
  end if;

  -- Staff must use their own verified JWT email; Managers/Admins may log on behalf of someone else
  if p_borrower_email is not null and length(trim(p_borrower_email)) > 0 and v_role in ('main_admin', 'admin', 'manager') then
    v_target_email := lower(trim(p_borrower_email));
  else
    v_target_email := v_caller_email;
  end if;

  select * into v_unit
  from public.equipment_units
  where id = p_unit_id
  for update;

  if not found then
    raise exception 'Equipment unit not found.';
  end if;

  if v_unit.status <> 'available' then
    raise exception 'This unit is currently % and cannot be checked out.', v_unit.status;
  end if;

  insert into public.checkouts (
    unit_id,
    equipment_id,
    borrower_user_id,
    borrower_name,
    borrower_email,
    borrower_phone,
    purpose,
    expected_return_at,
    checkout_condition,
    checkout_notes,
    checkout_photo_url
  ) values (
    v_unit.id,
    v_unit.equipment_id,
    case when v_target_email = v_caller_email then v_uid else null end,
    trim(p_borrower_name),
    v_target_email,
    trim(p_borrower_phone),
    trim(coalesce(p_purpose, '')),
    p_expected_return_at,
    trim(p_checkout_condition),
    trim(coalesce(p_checkout_notes, '')),
    trim(p_checkout_photo_url)
  )
  returning * into v_checkout;

  update public.equipment_units
  set status = 'checked_out',
      active_checkout_id = v_checkout.id
  where id = v_unit.id;

  -- Remember caller's name & phone if checking out for self
  if v_target_email = v_caller_email then
    insert into public.profiles (id, email, full_name, phone)
    values (v_uid, v_caller_email, trim(p_borrower_name), trim(p_borrower_phone))
    on conflict (id) do update
      set full_name = excluded.full_name,
          phone = excluded.phone,
          email = excluded.email;
  end if;

  return v_checkout;
end;
$$;

revoke all on function public.checkout_unit(uuid, text, text, text, text, text, text, timestamptz, text) from public, anon;
grant execute on function public.checkout_unit(uuid, text, text, text, text, text, text, timestamptz, text) to authenticated;

create or replace function public.return_unit(
  p_unit_id uuid,
  p_return_condition text,
  p_return_notes text,
  p_return_photo_url text,
  p_mark_maintenance boolean default false
)
returns public.checkouts
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_caller_email text := private.current_email();
  v_role text := private.current_role();
  v_unit public.equipment_units%rowtype;
  v_checkout public.checkouts%rowtype;
begin
  if v_uid is null or v_caller_email = '' then
    raise exception 'Sign in required to return equipment.';
  end if;

  if length(trim(coalesce(p_return_photo_url, ''))) < 10 then
    raise exception 'A condition photo is required when returning equipment.';
  end if;

  if length(trim(coalesce(p_return_condition, ''))) < 2 then
    raise exception 'Please describe the condition of the gear you are returning.';
  end if;

  select * into v_unit
  from public.equipment_units
  where id = p_unit_id
  for update;

  if not found then
    raise exception 'Equipment unit not found.';
  end if;

  if v_unit.status <> 'checked_out' or v_unit.active_checkout_id is null then
    raise exception 'This unit is not currently checked out.';
  end if;

  select * into v_checkout
  from public.checkouts
  where id = v_unit.active_checkout_id
  for update;

  if not found then
    raise exception 'Active checkout record not found.';
  end if;

  if v_checkout.borrower_email <> v_caller_email
     and v_checkout.borrower_user_id is distinct from v_uid
     and v_role not in ('main_admin', 'admin', 'manager') then
    raise exception 'Only the borrower (%) or a Manager/Admin can mark this item returned.', v_checkout.borrower_email;
  end if;

  update public.checkouts
  set returned_at = now(),
      returned_by_user_id = v_uid,
      returned_by_email = v_caller_email,
      return_condition = trim(p_return_condition),
      return_notes = trim(coalesce(p_return_notes, '')),
      return_photo_url = trim(p_return_photo_url)
  where id = v_checkout.id
  returning * into v_checkout;

  update public.equipment_units
  set status = case when p_mark_maintenance then 'maintenance' else 'available' end,
      active_checkout_id = null
  where id = v_unit.id;

  return v_checkout;
end;
$$;

revoke all on function public.return_unit(uuid, text, text, text, boolean) from public, anon;
grant execute on function public.return_unit(uuid, text, text, text, boolean) to authenticated;

-- 7. Storage Bucket & Policies
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'inventory-photos',
  'inventory-photos',
  true,
  5242880,
  array['image/jpeg', 'image/png', 'image/webp']
)
on conflict (id) do update
  set public = excluded.public,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

create policy "inventory_photos_public_read" on storage.objects
  for select to anon, authenticated
  using (bucket_id = 'inventory-photos');

create policy "inventory_photos_checkout_insert" on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'inventory-photos'
    and (
      (storage.foldername(name))[1] = 'checkouts'
      or (
        (storage.foldername(name))[1] = 'equipment'
        and (select private.current_role()) in ('main_admin', 'admin', 'manager')
      )
    )
  );

create policy "inventory_photos_update" on storage.objects
  for update to authenticated
  using (
    bucket_id = 'inventory-photos'
    and (
      owner = (select auth.uid())
      or (select private.current_role()) in ('main_admin', 'admin', 'manager')
    )
  )
  with check (
    bucket_id = 'inventory-photos'
    and (
      (storage.foldername(name))[1] = 'checkouts'
      or (
        (storage.foldername(name))[1] = 'equipment'
        and (select private.current_role()) in ('main_admin', 'admin', 'manager')
      )
    )
  );

create policy "inventory_photos_delete_admins" on storage.objects
  for delete to authenticated
  using (
    bucket_id = 'inventory-photos'
    and (select private.current_role()) in ('main_admin', 'admin')
  );
