-- Тайный Санта: схема Supabase
-- Запустите весь файл в SQL Editor вашего проекта Supabase.
create extension if not exists pgcrypto;

create table if not exists public.ts_games (
 id uuid primary key default gen_random_uuid(),
 code text unique not null,
 title text not null,
 admin_token uuid not null default gen_random_uuid(),
 drawn boolean not null default false,
 created_at timestamptz not null default now()
);
create table if not exists public.ts_players (
 id uuid primary key default gen_random_uuid(),
 game_id uuid not null references public.ts_games(id) on delete cascade,
 name text not null,
 wishlist text not null default '',
 player_token uuid not null unique default gen_random_uuid(),
 recipient_id uuid references public.ts_players(id),
 created_at timestamptz not null default now()
);
create index if not exists ts_players_game_id_idx on public.ts_players(game_id);
alter table public.ts_games enable row level security;
alter table public.ts_players enable row level security;
revoke all on public.ts_games, public.ts_players from anon, authenticated;

create or replace function public.ts_create_game(p_title text)
returns json language plpgsql security definer set search_path=public,pg_temp set row_security=off as $$
declare g public.ts_games;
begin
 insert into public.ts_games(code,title) values (upper(substr(encode(gen_random_bytes(5),'hex'),1,8)),left(coalesce(nullif(trim(p_title),''),'Тайный Санта'),80))
 returning * into g;
 return json_build_object('code',g.code,'admin_token',g.admin_token);
end; $$;

create or replace function public.ts_join_game(p_code text,p_name text,p_wishlist text default '')
returns json language plpgsql security definer set search_path=public,pg_temp set row_security=off as $$
declare g public.ts_games; p public.ts_players;
begin
 select * into g from public.ts_games where code=upper(trim(p_code)) for update;
 if not found then raise exception 'Комната не найдена. Проверьте код.'; end if;
 if g.drawn then raise exception 'Жеребьёвка уже проведена, вступить нельзя.'; end if;
 if trim(coalesce(p_name,''))='' then raise exception 'Введите имя.'; end if;
 if (select count(*) from public.ts_players where game_id=g.id)>=50 then raise exception 'В комнате максимум 50 участников.'; end if;
 insert into public.ts_players(game_id,name,wishlist) values(g.id,left(trim(p_name),80),left(coalesce(p_wishlist,''),2000)) returning * into p;
 return json_build_object('player_token',p.player_token);
end; $$;

create or replace function public.ts_my_status(p_player_token uuid)
returns json language plpgsql security definer set search_path=public,pg_temp set row_security=off as $$
declare p public.ts_players; g public.ts_games; recipient public.ts_players;
begin
 select * into p from public.ts_players where player_token=p_player_token;
 if not found then raise exception 'Личный код участника не найден.'; end if;
 select * into g from public.ts_games where id=p.game_id;
 if p.recipient_id is not null then select * into recipient from public.ts_players where id=p.recipient_id; end if;
 return json_build_object('title',g.title,'name',p.name,'wishlist',p.wishlist,'recipient_name',recipient.name,'recipient_wishlist',recipient.wishlist);
end; $$;

create or replace function public.ts_update_wishlist(p_player_token uuid,p_wishlist text)
returns boolean language plpgsql security definer set search_path=public,pg_temp set row_security=off as $$
begin
 update public.ts_players set wishlist=left(coalesce(p_wishlist,''),2000) where player_token=p_player_token;
 if not found then raise exception 'Личный код участника не найден.'; end if;
 return true;
end; $$;

create or replace function public.ts_admin_status(p_admin_token uuid)
returns json language plpgsql security definer set search_path=public,pg_temp set row_security=off as $$
declare g public.ts_games;
begin
 select * into g from public.ts_games where admin_token=p_admin_token;
 if not found then raise exception 'Неверный код организатора.'; end if;
 return json_build_object('title',g.title,'players',(select count(*) from public.ts_players where game_id=g.id),'drawn',g.drawn);
end; $$;

create or replace function public.ts_draw(p_admin_token uuid)
returns boolean language plpgsql security definer set search_path=public,pg_temp set row_security=off as $$
declare g public.ts_games; ids uuid[]; shuffled uuid[]; n int; i int;
begin
 select * into g from public.ts_games where admin_token=p_admin_token for update;
 if not found then raise exception 'Неверный код организатора.'; end if;
 if g.drawn then raise exception 'Жеребьёвка уже проведена.'; end if;
 select array_agg(id order by random()) into ids from public.ts_players where game_id=g.id;
 n=coalesce(array_length(ids,1),0);
 if n<2 then raise exception 'Нужно минимум два участника.'; end if;
 -- Случайная перестановка по кругу гарантирует отсутствие пары самому себе.
 for i in 1..n loop
   update public.ts_players set recipient_id=ids[case when i=n then 1 else i+1 end] where id=ids[i];
 end loop;
 update public.ts_games set drawn=true where id=g.id;
 return true;
end; $$;

revoke all on function public.ts_create_game(text) from public;
revoke all on function public.ts_join_game(text,text,text) from public;
revoke all on function public.ts_my_status(uuid) from public;
revoke all on function public.ts_update_wishlist(uuid,text) from public;
revoke all on function public.ts_admin_status(uuid) from public;
revoke all on function public.ts_draw(uuid) from public;
grant execute on function public.ts_create_game(text) to anon,authenticated;
grant execute on function public.ts_join_game(text,text,text) to anon,authenticated;
grant execute on function public.ts_my_status(uuid) to anon,authenticated;
grant execute on function public.ts_update_wishlist(uuid,text) to anon,authenticated;
grant execute on function public.ts_admin_status(uuid) to anon,authenticated;
grant execute on function public.ts_draw(uuid) to anon,authenticated;
