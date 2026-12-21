-- Focus Switch 云端行为分析表结构（适用于 Supabase / PostgreSQL）
-- 在 Supabase SQL Editor 中粘贴执行一次即可完成建表与分析视图创建。

create table if not exists public.focus_behavior_events (
  event_id text primary key,
  ts timestamptz not null,
  event_date date not null,
  hour smallint not null check (hour >= 0 and hour <= 23),
  device_id text not null default 'pc-windows',
  event_type text not null, -- 'snapshot' | 'hiss' | 'feedback' | 'break_session'
  conscious_process text default '',
  conscious_title text default '',
  mobile_app text default '',
  mobile_category text default 'offline',
  probability double precision default 0.0,
  mood text default 'calm',
  feedback text default '', -- 'accurate' | 'inaccurate' | 'neutral'
  context_summary text default '',
  reasons jsonb default '[]'::jsonb,
  features jsonb default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_focus_events_date_hour
  on public.focus_behavior_events (event_date, hour);

create index if not exists idx_focus_events_type
  on public.focus_behavior_events (event_type);

-- 视图 1：每小时高危沉迷热力分布（找出你每天最容易失控的时间段）
create or replace view public.v_hourly_addiction_heatmap as
select
  hour,
  count(*) filter (where event_type = 'snapshot') as total_snapshots,
  count(*) filter (where event_type = 'hiss') as hiss_count,
  round(avg(probability) filter (where event_type = 'snapshot')::numeric, 3) as avg_addiction_prob
from public.focus_behavior_events
group by hour
order by hour;

-- 视图 2：跨屏高频诱因排行（例如 电脑直播 + 手机刷推特）
create or replace view public.v_cross_screen_triggers as
select
  conscious_process,
  coalesce(nullif(mobile_app, ''), '无手机活跃') as mobile_app,
  count(*) as trigger_count,
  round(avg(probability)::numeric, 3) as avg_prob
from public.focus_behavior_events
where event_type in ('hiss', 'feedback')
  and (feedback = '' or feedback = 'accurate')
group by conscious_process, coalesce(nullif(mobile_app, ''), '无手机活跃')
order by trigger_count desc
limit 20;

-- 视图 3：按日模型预测准确率趋势（追踪桌宠越训越准的过程）
create or replace view public.v_model_precision_daily as
select
  event_date,
  count(*) filter (where feedback = 'accurate') as accurate_cnt,
  count(*) filter (where feedback = 'inaccurate') as inaccurate_cnt,
  count(*) filter (where feedback = 'neutral') as neutral_cnt,
  case
    when count(*) filter (where feedback in ('accurate', 'inaccurate')) > 0 then
      round(
        (count(*) filter (where feedback = 'accurate')::numeric /
         count(*) filter (where feedback in ('accurate', 'inaccurate'))::numeric) * 100,
        1
      )
    else null
  end as precision_pct
from public.focus_behavior_events
where event_type = 'feedback'
group by event_date
order by event_date desc;

-- 视图 4：每日预期设定与项目推进轨迹（长期评估项目是否停滞）
create or replace view public.v_project_progress_log as
select
  event_date,
  ts,
  event_type,
  conscious_process as project_or_energy,
  conscious_title as title,
  round((probability * 100)::numeric, 1) as progress_pct,
  context_summary
from public.focus_behavior_events
where event_type in ('daily_plan', 'project_progress')
order by ts desc;

-- 表 2：多端灵感速记同步表（支持手机/电脑双向合并并自动同步至 Obsidian 收件箱）
create table if not exists public.focus_notes (
  id text primary key,
  title text not null,
  content text not null default '',
  project_id text default '',
  tags jsonb default '["inbox","inspiration"]'::jsonb,
  source text default 'pc',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  deleted boolean not null default false
);

create index if not exists idx_focus_notes_updated
  on public.focus_notes (updated_at desc);


