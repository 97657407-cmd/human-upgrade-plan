(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));

  const TYPE_LABELS = { strength: '力量', run: '跑步', cross: '交叉训练', rest: '休息' };
  const TYPE_MARKS = { strength: '力', run: '跑', cross: '混', rest: '休' };
  const STATUS_META = {
    completed: ['已完成', 'pill-green'],
    partial: ['部分完成', 'pill-amber'],
    cancelled: ['取消', 'pill-gray'],
    pending: ['待训练', 'pill-lime'],
    scheduled: ['计划中', 'pill-gray'],
    unconfirmed: ['未确认', 'pill-amber'],
    rest: ['休息日', 'pill-gray'],
  };
  const PART_LABELS = { warmup: '热身', main: '主课', cooldown: '放松' };
  const WARM_LABELS = { just_right: '刚好', too_breathless: '已喘', still_cold: '仍冷', pain: '痛' };
  const REASON_LABELS = { time: '时间不够', body: '身体不适', venue: '场地受限', schedule: '计划调整', other: '其他' };
  const ENERGY_LABELS = { high: '充足', ok: '一般', low: '疲惫' };
  const STRESS_LABELS = { low: '低', medium: '中', high: '高' };
  const DISCOMFORT_LABELS = { none: '无不适', present: '有不适' };
  const SOURCE_LABELS = { manual: '手动', device: '设备', import: '导入', legacy: '旧版迁移' };
  const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  const CHANGE_META = {
    new: ['新增', 'pill-green'], modified: ['修改', 'pill-amber'],
    duplicate: ['重复', 'pill-gray'], conflict: ['冲突', 'pill-danger'],
  };

  const state = {
    csrf: '', mode: 'personal', tab: 0, selectedDate: null, focusId: null,
    data: null, pendingImport: null, lastFocusBeforeModal: null,
  };

  const main = $('main');
  const modal = $('modal');
  const fileInput = $('import-file');
  let toastTimer = null;

  // ------------------------------------------------------------- date / text
  const dayDate = (value) => new Date(value + 'T00:00:00Z');
  const dayString = (date) => date.toISOString().slice(0, 10);
  const addDays = (value, count) => {
    const d = dayDate(value);
    d.setUTCDate(d.getUTCDate() + count);
    return dayString(d);
  };
  const weekdayIndex = (value) => (dayDate(value).getUTCDay() + 6) % 7;
  const mondayOf = (value) => addDays(value, -weekdayIndex(value));
  const dateRange = (start, count) => Array.from({ length: count }, (_, i) => addDays(start, i));
  const monthOf = (value) => value.slice(0, 7);
  const fmtLong = (value) => `${Number(value.slice(5, 7))}月${Number(value.slice(8, 10))}日`;
  const fmtShort = (value) => `${Number(value.slice(5, 7))}/${Number(value.slice(8, 10))}`;
  const weekdayName = (value) => WEEKDAYS[weekdayIndex(value)];
  const monthTitle = (month) => `${month.slice(0, 4)} 年 ${Number(month.slice(5, 7))} 月`;
  const shiftMonth = (value, delta) => {
    const d = dayDate(value.slice(0, 8) + '01');
    d.setUTCMonth(d.getUTCMonth() + delta);
    return dayString(d);
  };
  const numOrNull = (value) => {
    if (value === null || value === undefined) return null;
    const text = String(value).trim();
    if (text === '') return null;
    const number = Number(text);
    return Number.isFinite(number) ? number : text;
  };
  const fmtNum = (value) => {
    if (value === null || value === undefined) return '—';
    return Number.isInteger(value) ? String(value) : String(Number(Number(value).toFixed(2)));
  };
  const pill = (label, cls = 'pill-gray') => `<span class="pill ${cls}">${esc(label)}</span>`;
  const selected = (value, current) => (String(value) === String(current ?? '') ? ' selected' : '');
  const fmtBytes = (bytes) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  };
  const timeFromIso = (value) => {
    const match = String(value || '').match(/T(\d{2}:\d{2})/);
    return match ? match[1] : '';
  };
  const comparePlans = (a, b) => {
    const ta = a.time || '99:99';
    const tb = b.time || '99:99';
    if (ta !== tb) return ta < tb ? -1 : 1;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  };

  // ------------------------------------------------------------------ lookup
  const getPlan = (id) => state.data?.plans.find((plan) => plan.id === id) || null;
  const getActivity = (id) => state.data?.activities.find((activity) => activity.id === id) || null;
  const getCheckin = (day) => state.data?.checkins.find((item) => item.date === day) || null;
  const plansForDate = (day) => (state.data?.plans || [])
    .filter((plan) => plan.date === day).sort(comparePlans);
  const activityForPlan = (planId) => (state.data?.activities || [])
    .find((activity) => activity.plan_id === planId) || null;
  const extrasForDate = (day) => (state.data?.activities || [])
    .filter((activity) => !activity.plan_id && activity.date === day)
    .sort((a, b) => (a.started_at || '').localeCompare(b.started_at || '') || a.id.localeCompare(b.id));
  const effectiveType = (activity) => activity?.training_type || getPlan(activity?.plan_id)?.type || null;
  const statusKeyForPlan = (plan) => {
    if (plan.type === 'rest') return 'rest';
    const activity = activityForPlan(plan.id);
    if (activity) return activity.status;
    if (plan.date < state.data.today) return 'unconfirmed';
    if (plan.date === state.data.today) return 'pending';
    return 'scheduled';
  };
  const statusForPlan = (plan) => STATUS_META[statusKeyForPlan(plan)] || ['已记录', 'pill-gray'];
  const statusForActivity = (activity) => STATUS_META[activity.status] || ['已记录', 'pill-gray'];

  // ---------------------------------------------------------------- API layer
  async function fetchSession() {
    const response = await fetch('/api/session', { credentials: 'same-origin', cache: 'no-store' });
    if (!response.ok) throw new Error('无法建立本地会话，请刷新页面重试。');
    const data = await response.json();
    state.csrf = data.csrf_token;
  }

  async function parseError(response) {
    let data = null;
    try { data = await response.json(); } catch (_) { /* response may not be JSON */ }
    const error = new Error(data?.error || `操作失败（${response.status}）`);
    error.code = data?.code || '';
    error.details = data?.details || null;
    error.status = response.status;
    return error;
  }

  async function apiPost(path, payload, expect = 'json') {
    if (!state.csrf) await fetchSession();
    const send = () => fetch(path, {
      method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': state.csrf },
      body: JSON.stringify(payload),
    });
    let response = await send();
    if (response.status === 403) {
      await fetchSession();
      response = await send();
    }
    if (!response.ok) throw await parseError(response);
    if (expect === 'response') return response;
    return response.json();
  }

  async function loadState() {
    main.setAttribute('aria-busy', 'true');
    const params = new URLSearchParams({ mode: state.mode });
    if (state.selectedDate) params.set('date', state.selectedDate);
    const response = await fetch('/api/state?' + params.toString(), {
      credentials: 'same-origin', cache: 'no-store',
    });
    if (!response.ok) throw await parseError(response);
    const data = await response.json();
    state.data = data;
    state.selectedDate = data.selected_date;
    const available = plansForDate(state.selectedDate);
    if (!state.focusId || !available.some((plan) => plan.id === state.focusId)) {
      state.focusId = available[0]?.id || null;
    }
    main.setAttribute('aria-busy', 'false');
  }

  function showToast(message, isError = false) {
    const toast = $('toast');
    toast.textContent = message;
    toast.classList.toggle('is-error', Boolean(isError));
    toast.classList.add('is-visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('is-visible'), 4300);
  }

  function showError(error) {
    const message = error?.message || '操作没有完成，请稍后重试。';
    showToast(message, true);
    if (modal.open) {
      const holder = modal.querySelector('[data-form-error]');
      if (holder) {
        holder.textContent = message;
        holder.classList.add('is-visible');
        holder.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    }
  }

  // --------------------------------------------------------------- navigation
  function scrollPageTop() {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduced ? 'auto' : 'smooth' });
  }

  async function goToDate(date, { stayTab = true } = {}) {
    state.selectedDate = date;
    state.focusId = null;
    if (!stayTab) state.tab = 0;
    await loadState();
    render();
  }

  async function switchMode() {
    state.mode = state.mode === 'personal' ? 'demo' : 'personal';
    state.selectedDate = null;
    state.focusId = null;
    state.tab = 0;
    closeModal();
    try {
      await loadState();
      render();
      showToast(state.mode === 'demo' ? '已切换到演示数据（虚构样例，独立存储）' : '已切换到个人记录');
    } catch (error) {
      showError(error);
    }
  }

  function renderHeader() {
    const navLabels = ['今日概览', '训练日历', '周复盘'];
    $('nav').innerHTML = navLabels.map((label, index) => (
      `<button type="button" class="nav-btn${state.tab === index ? ' active' : ''}" ` +
      `data-action="set-tab" data-tab="${index}"${state.tab === index ? ' aria-current="page"' : ''}>${label}</button>`
    )).join('');
    const modePill = $('mode-pill');
    modePill.textContent = state.mode === 'demo' ? '演示数据' : '个人记录';
    modePill.classList.toggle('mode-demo', state.mode === 'demo');
    const now = new Date();
    const exportedMark = state.mode === 'demo' ? '虚构样例 · 固定演示日 2026-10-16' : '手工记录 · 本地 SQLite';
    $('source-status').textContent = `${exportedMark} · 未连接手表 · ${now.getFullYear()} 本地看板`;
  }

  function render() {
    if (!state.data) return;
    renderHeader();
    if (state.tab === 0) main.innerHTML = renderHome();
    else if (state.tab === 1) main.innerHTML = renderCalendar();
    else main.innerHTML = renderReview();
    main.setAttribute('aria-busy', 'false');
  }

  function renderLoadingError(error) {
    main.innerHTML = `
      <div class="card error-card">
        <h2>看板暂时打不开</h2>
        <p>${esc(error?.message || '无法读取本地记录。')}</p>
        <button type="button" class="btn btn-primary" data-action="retry-load">重新读取</button>
      </div>`;
    main.setAttribute('aria-busy', 'false');
  }

  // ----------------------------------------------------------------- artwork
  function trackArt() {
    const lanes = [];
    for (let i = 0; i < 14; i += 1) {
      const strong = i === 4;
      const color = strong ? '#d1ff67' : '#a9e5bb';
      const opacity = strong ? 0.95 : Math.max(0.08, 0.34 - i * 0.018);
      const width = strong ? 2.4 : 1.1;
      const x1 = 452 + i * 10;
      const cx1 = 185 - i * 10;
      const cx2 = 128 - i * 12;
      const x2 = 540 + i * 12;
      lanes.push(`<path d="M${x1} -45 C ${cx1} 50, ${cx2} 345, ${x2} 410" fill="none" stroke="${color}" stroke-width="${width}" opacity="${opacity.toFixed(3)}"/>`);
    }
    return `
      <svg viewBox="0 0 640 420" preserveAspectRatio="xMaxYMid slice" aria-hidden="true">
        <defs>
          <linearGradient id="track-glow" x1="0" x2="1">
            <stop stop-color="#bff58b" stop-opacity="0"/>
            <stop offset="1" stop-color="#bff58b" stop-opacity=".16"/>
          </linearGradient>
          <radialGradient id="runner-halo">
            <stop stop-color="#d1ff67" stop-opacity=".36"/>
            <stop offset="1" stop-color="#d1ff67" stop-opacity="0"/>
          </radialGradient>
        </defs>
        <rect width="640" height="420" fill="url(#track-glow)"/>
        ${lanes.join('')}
        <g fill="none" stroke="#c9f2d4" stroke-width="1.2" opacity=".55"
           transform="rotate(29 326 125)">
          <path d="M286 105h70M286 112h70M286 119h70M286 126h70"/>
        </g>
        <circle cx="397" cy="105" r="34" fill="url(#runner-halo)"/>
        <circle cx="397" cy="105" r="8" fill="#d1ff67" stroke="#0b3d30" stroke-width="2"/>
      </svg>`;
  }

  // ------------------------------------------------------------------ home
  function renderHome() {
    const data = state.data;
    const day = state.selectedDate;
    const dayPlans = plansForDate(day);
    const focusPlan = dayPlans.find((plan) => plan.id === state.focusId) || dayPlans[0] || null;
    const dayAdvice = focusPlan
      ? (data.advice_by_plan[focusPlan.id] || data.day_advice)
      : data.day_advice;
    const isToday = day === data.today;
    const heading = `${fmtLong(day)} · ${weekdayName(day)}`;
    return `
      <div class="page-heading">
        <div>
          <h1>${heading}${isToday ? ' · 今天' : ''}</h1>
          <p>${esc(data.profile.goal)}　/　${esc(data.profile.phase)}</p>
        </div>
        <div class="page-heading-actions">
          <button type="button" class="btn btn-soft" data-action="open-profile">编辑目标</button>
        </div>
      </div>
      <section class="hero-wrap">
        ${renderHero(dayPlans, focusPlan, dayAdvice)}
        ${renderWell(day, dayAdvice, focusPlan)}
      </section>
      ${renderWeekStrip()}
      ${renderSummaryCards(data.week, data.four_weeks)}
    `;
  }

  function heroStatus(plan, activity) {
    if (plan.type === 'rest') return '休息';
    if (activity) {
      if (activity.status === 'cancelled') return '已取消';
      return `${activity.minutes ?? '—'}<em> 分钟</em>`;
    }
    return esc(statusForPlan(plan)[0]);
  }

  function renderHero(dayPlans, plan, advice) {
    const data = state.data;
    const day = state.selectedDate;
    const isToday = day === data.today;
    const activity = plan ? activityForPlan(plan.id) : null;
    const tabs = dayPlans.length > 1 ? `
      <div class="session-tabs" role="tablist" aria-label="当日课次">
        ${dayPlans.map((item) => `
          <button type="button" role="tab" aria-selected="${item.id === plan?.id}" class="session-tab${item.id === plan?.id ? ' active' : ''}"
            data-action="focus-plan" data-plan-id="${esc(item.id)}">
            ${item.time ? esc(item.time) + ' · ' : ''}${esc(item.title)}
          </button>`).join('')}
      </div>` : '';
    if (!plan) {
      return `
        <article class="hero-card">
          <div class="track-art">${trackArt()}</div>
          <div class="hero-content">
            <span class="hero-eyebrow">${isToday ? '今日' : '当日'}计划　/　待安排</span>
            <h2>留一点空白</h2>
            <p class="hero-desc">${day > data.today
              ? '这一天还没有安排。可以提前排一堂课，也可以把它留作恢复。'
              : '今天还没有安排。添加训练，或把这一天留作恢复；练完也可以补录一次加练。'}</p>
            <div class="hero-actions">
              ${day >= data.today ? `<button type="button" class="btn btn-lime" data-action="open-plan-form" data-date="${esc(day)}">＋ 添加计划</button>` : ''}
              ${day <= data.today ? `<button type="button" class="btn btn-clear" data-action="open-feedback" data-date="${esc(day)}">记录加练</button>` : ''}
            </div>
          </div>
        </article>`;
    }
    const isRest = plan.type === 'rest';
    const recorded = Boolean(activity);
    let primaryAction = '';
    if (!isRest) {
      if (recorded) {
        primaryAction = `<button type="button" class="btn btn-lime" data-action="open-feedback" data-plan-id="${esc(plan.id)}">编辑反馈</button>`;
      } else if (day <= data.today) {
        primaryAction = `<button type="button" class="btn btn-lime" data-action="open-feedback" data-plan-id="${esc(plan.id)}">记录完成</button>`;
      }
    }
    const title = esc(plan.title);
    const desc = isRest
      ? '今天安排为计划休息，不计入训练完成率。留出恢复时间，或查看当天其他安排。'
      : (plan.purpose || '按计划完成今天的训练，练完后记录实际完成情况。');
    return `
      <article class="hero-card">
        <div class="track-art">${trackArt()}</div>
        <div class="hero-content">
          ${tabs}
          <span class="hero-eyebrow">${isToday ? '今日' : '当日'}计划　/　${esc(TYPE_LABELS[plan.type] || plan.type)}　·　v${plan.revision}</span>
          <h2>${title}</h2>
          <p class="hero-desc">${esc(desc)}</p>
          <div class="hero-kpis">
            <div class="hero-kpi"><small>计划时长</small><strong>${isRest ? '—' : `${plan.minutes}<em> 分钟</em>`}</strong></div>
            <div class="hero-kpi"><small>开始时间</small><strong>${esc(plan.time || '—')}</strong></div>
            <div class="hero-kpi"><small>实际完成</small><strong>${heroStatus(plan, activity)}</strong></div>
          </div>
          <div class="hero-actions">
            <button type="button" class="btn btn-lime" data-action="open-detail" data-plan-id="${esc(plan.id)}">查看课表　↗</button>
            ${primaryAction}
            ${day >= data.today ? `<button type="button" class="hero-more-link" data-action="open-plan-form" data-date="${esc(day)}">＋ 添加课程</button>` : ''}
          </div>
        </div>
      </article>`;
  }

  function renderBasis(list) {
    if (!list || !list.length) return '';
    return `<ul class="basis-list">${list.map((item) => `<li>${esc(item)}</li>`).join('')}</ul>`;
  }

  function observationText(checkin) {
    if (!checkin) return '';
    const lines = [];
    if (checkin.resting_hr !== null && checkin.resting_hr !== undefined) {
      const source = checkin.hr_source ? `来源：${esc(checkin.hr_source)}` : '来源未填';
      const date = checkin.resting_hr_sampled_on ? ` · 采样 ${esc(checkin.resting_hr_sampled_on)}` : '';
      lines.push(`静息心率 ${esc(checkin.resting_hr)} bpm（${source}${date}）`);
    }
    if (checkin.hrv_ms !== null && checkin.hrv_ms !== undefined) {
      const source = checkin.hrv_source ? `来源：${esc(checkin.hrv_source)}` : '来源未填';
      const date = checkin.hrv_sampled_on ? ` · 采样 ${esc(checkin.hrv_sampled_on)}` : '';
      lines.push(`HRV ${esc(fmtNum(checkin.hrv_ms))} ms（${source}${date}）`);
    }
    if (checkin.hrv_note && (checkin.hrv_ms === null || checkin.hrv_ms === undefined)) {
      const legacy = checkin.hrv_source === 'legacy-self-report';
      const date = checkin.hrv_sampled_on ? ` · ${esc(checkin.hrv_sampled_on)}` : '';
      lines.push(`${legacy ? '旧版自述' : 'HRV 备注'}：${esc(checkin.hrv_note)}${date}`);
    }
    return lines.join('<br>');
  }

  function renderWell(day, advice, focusPlan) {
    const data = state.data;
    const checkin = getCheckin(day);
    const canEdit = day <= data.today;
    const activity = focusPlan ? activityForPlan(focusPlan.id) : null;
    const selfLine = checkin
      ? [checkin.stress ? `压力 ${STRESS_LABELS[checkin.stress] || checkin.stress}` : '压力未填',
         checkin.available_minutes !== null && checkin.available_minutes !== undefined ? `可用 ${checkin.available_minutes} 分钟` : '可用时间未填']
        .join(' · ')
      : '未填写';
    const deviceHtml = observationText(checkin);
    const options = advice.options || [];
    return `
      <article class="card well-card" aria-labelledby="well-title">
        <div class="section-head">
          <h2 class="section-title" id="well-title">身体状态</h2>
          ${canEdit ? `<button type="button" class="btn-link" data-action="open-checkin" data-date="${esc(day)}">${checkin ? '更新自评 ↗' : '＋ 填写自评'}</button>` : ''}
        </div>
        <div class="well-metrics">
          <div class="well-metric"><small>睡眠</small><strong class="${checkin?.sleep_hours == null ? 'is-empty' : ''}">${checkin?.sleep_hours != null ? `${esc(fmtNum(checkin.sleep_hours))}<span class="unit"> 小时</span>` : '—'}</strong></div>
          <div class="well-metric"><small>精力</small><strong class="${checkin ? '' : 'is-empty'}">${checkin ? esc(ENERGY_LABELS[checkin.energy] || checkin.energy) : '—'}</strong></div>
          <div class="well-metric"><small>身体感受</small><strong class="${checkin ? '' : 'is-empty'}">${checkin ? esc(DISCOMFORT_LABELS[checkin.discomfort] || checkin.discomfort) : '—'}</strong></div>
        </div>
        <div class="advice-note tone-${esc(advice.tone || 'neutral')}">
          <strong>${esc(advice.title)}</strong>
          <p>${esc(advice.text)}</p>
          ${renderBasis(advice.basis)}
          ${options.filter((option) => option !== 'add_checkin').length ? `
            <div class="advice-options">
              <button type="button" class="advice-option" data-action="open-adapt" data-plan-id="${esc(focusPlan?.id || '')}">查看可调整选项</button>
            </div>` : ''}
          ${options.includes('add_checkin') ? `
            <div class="advice-options">
              <button type="button" class="advice-option" data-action="open-checkin" data-date="${esc(day)}">填写身体自评</button>
            </div>` : ''}
        </div>
        <div class="obs-grid">
          <div class="obs-block">
            <span class="obs-kicker">身体自评</span>
            <span class="obs-main">${esc(selfLine)}</span>
            ${canEdit ? `<button type="button" class="link-btn" data-action="open-checkin" data-date="${esc(day)}">${checkin ? '查看原始自评' : '补充今日自评'} →</button>` : ''}
          </div>
          <div class="obs-block">
            <span class="obs-kicker">设备观测</span>
            <span class="obs-main">${deviceHtml || '暂无设备数据 · 未接入高驰 / 佳明'}</span>
          </div>
        </div>
      </article>`;
  }

  function renderWeekStrip() {
    const week = state.data.week;
    const days = dateRange(week.start, 7);
    const heading = `${fmtShort(week.start)} – ${fmtShort(week.end)}`;
    return `
      <section class="week-card" aria-labelledby="week-title">
        <div class="section-head">
          <div class="section-title-wrap">
            <h2 class="section-title" id="week-title">一周安排</h2>
            <span class="section-sub">${heading}</span>
          </div>
          <div class="section-actions week-arrows">
            <button type="button" class="btn icon-btn week-arrow" data-action="prev-week" aria-label="上一周">‹</button>
            <button type="button" class="btn btn-small week-today" data-action="this-week">今天</button>
            <button type="button" class="btn icon-btn week-arrow" data-action="next-week" aria-label="下一周">›</button>
          </div>
        </div>
        <div class="week-grid">${days.map(renderDayCard).join('')}</div>
      </section>`;
  }

  function renderDayCard(day) {
    const data = state.data;
    const plans = plansForDate(day);
    const extras = extrasForDate(day);
    const selectedDay = day === state.selectedDate;
    const today = day === data.today;
    const body = [];
    plans.forEach((plan) => {
      const [label, cls] = statusForPlan(plan);
      if (plan.type === 'rest') {
        body.push(`<div class="session-mini is-rest"><div class="session-mini-top"><span class="session-mini-time">留白</span>${pill('休息日', 'pill-gray')}</div><strong>休息</strong></div>`);
      } else {
        body.push(`
          <button type="button" class="session-mini" data-action="open-detail" data-plan-id="${esc(plan.id)}">
            <div class="session-mini-top"><span class="session-mini-time">${esc(plan.time || '时间待定')}</span>${pill(label, cls)}</div>
            <strong>${esc(plan.title)}</strong><span class="mini-meta">${plan.minutes} 分钟</span>
          </button>`);
      }
    });
    extras.forEach((activity) => {
      const [label, cls] = statusForActivity(activity);
      body.push(`
        <button type="button" class="session-mini extra" data-action="open-feedback" data-activity-id="${esc(activity.id)}">
          <div class="session-mini-top"><span class="session-mini-time">计划外</span>${pill(label, cls)}</div>
          <strong>加练 · ${esc(TYPE_LABELS[effectiveType(activity)] || '训练')}</strong><span class="mini-meta">${activity.minutes ?? 0} 分钟</span>
        </button>`);
    });
    if (!body.length) body.push('<div class="day-empty">未安排</div>');
    const addButton = day < data.today
      ? `<button type="button" class="day-add" data-action="open-feedback" data-date="${esc(day)}">＋ 补录加练</button>`
      : `<button type="button" class="day-add" data-action="open-plan-form" data-date="${esc(day)}">＋ 排课</button>`;
    return `
      <div class="day-card${selectedDay ? ' is-selected' : ''}">
        <button type="button" class="day-head" data-action="pick-date" data-date="${esc(day)}" aria-label="查看${fmtLong(day)} ${weekdayName(day)}">
          <span class="day-number">${day.slice(8, 10)}</span>
          <span class="day-weekday">${weekdayName(day)}</span>
          ${today ? '<span class="day-today-flag">今天</span>' : ''}
        </button>
        <div class="day-body">${body.join('')}${addButton}</div>
      </div>`;
  }

  function renderSummaryCards(week, fourWeeks) {
    return `<div class="two-col">${renderProgressCard(week)}${renderBarsCard(fourWeeks)}</div>`;
  }

  function renderProgressCard(week) {
    const hasPlan = week.planned_count > 0;
    const planned = week.sessions.filter((session) => session.type !== 'rest');
    const segments = planned.map((session) => `<span class="progress-segment ${esc(session.status)}"></span>`).join('');
    return `
      <article class="card summary-card" aria-labelledby="progress-title">
        <div class="section-head">
          <h2 class="section-title" id="progress-title">整周进度</h2>
          <button type="button" class="btn-link" data-action="view-review">复盘明细 ↗</button>
        </div>
        <div class="big-progress">
          ${hasPlan
            ? `<strong>${week.completed_count}</strong><span>/ ${week.planned_count} 堂完成</span>${week.completion_pct !== null ? `<span class="pct">· ${week.completion_pct}%</span>` : ''}`
            : '<strong>暂无</strong><span>本周还没有有效计划课</span>'}
        </div>
        ${hasPlan ? `<div class="progress-track" role="img" aria-label="本周计划完成情况">${segments}</div>` : '<div class="progress-track is-empty" aria-hidden="true"></div>'}
        <div class="progress-counts">
          <span>部分完成 ${week.partial_count}　未确认 ${week.unconfirmed_count}</span>
          <span>取消 ${week.cancelled_count}　待训练 ${week.pending_count + week.scheduled_count}</span>
        </div>
        <div class="progress-due">
          <span>已到期</span>
          <strong>${week.due_total ? `${week.due_completed} / ${week.due_total}` : '暂无'}</strong>
          <span>${week.pending_count ? '今天反馈后计入' : '按已完成计划课计'}</span>
        </div>
        <div class="progress-caption">已记时长 <strong>${week.has_actual ? week.actual_minutes : '—'} / ${hasPlan ? week.target_minutes : '—'} 分钟</strong>，含部分完成和计划外加练。</div>
      </article>`;
  }

  function renderBarsCard(fourWeeks) {
    const values = fourWeeks.flatMap((week) => [
      week.has_plan ? week.target_minutes : 0,
      week.has_actual ? week.actual_minutes : 0,
    ]);
    const max = Math.max(1, ...values);
    const columns = fourWeeks.map((week) => {
      const planValue = week.has_plan ? week.target_minutes : null;
      const actualValue = week.has_actual ? week.actual_minutes : null;
      const planHeight = planValue !== null ? Math.max(4, Math.round(planValue / max * 100)) : null;
      const actualHeight = actualValue !== null ? Math.max(4, Math.round(actualValue / max * 100)) : null;
      const planBar = planHeight !== null
        ? `<div class="bar" style="height:${planHeight}%" title="计划 ${planValue} 分钟"><span class="bar-value">${planValue}</span></div>`
        : '<div class="bar empty" title="没有计划记录"><span class="bar-value">—</span></div>';
      const actualBar = actualHeight !== null
        ? `<div class="bar actual" style="height:${actualHeight}%" title="实际 ${actualValue} 分钟"><span class="bar-value">${actualValue}</span></div>`
        : '<div class="bar empty actual" title="没有实际记录"><span class="bar-value">—</span></div>';
      return `
        <div class="bar-col">
          ${week.is_current ? '<span class="bar-current-flag">本周进行中</span>' : '<span class="bar-current-placeholder" aria-hidden="true"></span>'}
          <div class="bar-pair">${planBar}${actualBar}</div>
          <span class="bar-label">${fmtShort(week.start)}</span>
        </div>`;
    }).join('');
    const aria = fourWeeks.map((week) => (
      `${fmtShort(week.start)}周：计划${week.has_plan ? week.target_minutes + '分钟' : '无记录'}，实际${week.has_actual ? week.actual_minutes + '分钟' : '无记录'}${week.is_current ? '，本周进行中' : ''}`
    )).join('；');
    return `
      <article class="card summary-card" aria-labelledby="bars-title">
        <div class="section-head">
          <h2 class="section-title" id="bars-title">四周训练时长</h2>
          <div class="bars-legend" aria-hidden="true"><span><i class="legend-dot"></i>计划</span><span><i class="legend-dot actual"></i>实际</span></div>
        </div>
        <div class="bars-chart" role="img" aria-label="${esc(aria)}">${columns}</div>
        <div class="bars-caption">按周一起始日排列，单位分钟；“—”表示没有对应记录。本周仍在进行，不能据此判定下降。</div>
      </article>`;
  }

  // --------------------------------------------------------------- calendar
  function renderCalendar() {
    const data = state.data;
    const month = monthOf(state.selectedDate);
    const first = month + '-01';
    const gridStart = mondayOf(first);
    const cells = dateRange(gridStart, 42);
    const monthDayCount = dateRange(first, 31).filter((day) => day.startsWith(month)).length;
    const monthLabel = monthTitle(month);
    return `
      <div class="page-heading">
        <div>
          <h1>训练日历</h1>
          <p>${esc(data.profile.goal)}　/　${esc(data.profile.phase)}</p>
        </div>
        <div class="page-heading-actions"><button type="button" class="btn btn-soft" data-action="open-profile">编辑目标</button></div>
      </div>
      <section class="card calendar-card" aria-labelledby="calendar-title">
        <div class="calendar-head">
          <h2 class="calendar-month" id="calendar-title">${monthLabel}</h2>
          <div class="section-actions week-arrows">
            <button type="button" class="btn icon-btn week-arrow" data-action="prev-month" aria-label="上一月">‹</button>
            <button type="button" class="btn btn-small week-today" data-action="this-week">回到今天</button>
            <button type="button" class="btn icon-btn week-arrow" data-action="next-month" aria-label="下一月">›</button>
          </div>
        </div>
        <div class="calendar-grid" role="grid" aria-label="${esc(monthLabel)}训练日历">
          ${WEEKDAYS.map((label) => `<div class="calendar-weekday" role="columnheader">${label}</div>`).join('')}
          ${cells.map((day) => renderCalendarCell(day, month)).join('')}
        </div>
        <div class="calendar-note">
          <span><i class="cal-dot"></i> 已完成 / 待训练</span>
          <span><i class="cal-dot partial"></i> 部分完成</span>
          <span><i class="cal-dot unconfirmed"></i> 未确认 / 取消</span>
          <span><i class="cal-dot extra"></i> 加练</span>
          <span>点日期查看当日安排；支持同日多课、调课与补录。</span>
        </div>
      </section>
      ${renderAgenda()}
    `;
  }

  function renderCalendarCell(day, month) {
    const today = day === state.data.today;
    const plans = plansForDate(day);
    const extras = extrasForDate(day).filter((activity) => activity.status !== 'cancelled');
    const entries = [];
    plans.forEach((plan) => {
      const [label, cls] = statusForPlan(plan);
      const statusKey = statusKeyForPlan(plan);
      const dot = statusKey === 'rest' ? 'rest' : ({
        completed: '', pending: '', scheduled: '', partial: 'partial',
        cancelled: 'unconfirmed', unconfirmed: 'unconfirmed',
      }[statusKey] ?? 'unconfirmed');
      entries.push({ title: plan.type === 'rest' ? '休息' : plan.title, time: plan.time || '', dot, label });
    });
    extras.forEach((activity) => {
      entries.push({
        title: `加练 · ${TYPE_LABELS[effectiveType(activity)] || '训练'}`,
        time: timeFromIso(activity.started_at), dot: 'extra', label: statusForActivity(activity)[0],
      });
    });
    const displayed = entries.slice(0, 3);
    const more = entries.length - displayed.length;
    const entryHtml = displayed.map((entry) => `
      <span class="cal-session"><i class="cal-dot ${entry.dot}"></i>${entry.time ? `<span class="cal-session-time">${esc(entry.time)}</span>` : ''}<strong>${esc(entry.title)}</strong></span>
    `).join('') + (more > 0 ? `<span class="cal-more">还有 ${more} 项</span>` : '');
    const aria = `${fmtLong(day)} ${weekdayName(day)}，${entries.length ? entries.map((entry) => `${entry.label} ${entry.title}`).join('；') : '未安排'}`;
    return `
      <button type="button" role="gridcell" class="cal-cell${day === state.selectedDate ? ' is-selected' : ''}${day.startsWith(month) ? '' : ' is-outside'}${today ? ' is-today' : ''}"
        data-action="pick-date" data-date="${esc(day)}" aria-label="${esc(aria)}"${day === state.selectedDate ? ' aria-selected="true"' : ''}>
        <span class="cal-cell-top"><span class="cal-num">${day.slice(8, 10)}</span>${today ? '<span class="cal-today-text">今天</span>' : ''}</span>
        <span class="cal-sessions">${entryHtml || ''}</span>
      </button>`;
  }

  function renderAgenda() {
    const data = state.data;
    const day = state.selectedDate;
    const plans = plansForDate(day);
    const extras = extrasForDate(day);
    const rows = [];
    plans.forEach((plan) => rows.push(renderAgendaPlan(plan)));
    extras.forEach((activity) => rows.push(renderAgendaExtra(activity)));
    const canPlan = day >= data.today;
    const canExtra = day <= data.today;
    return `
      <section class="card agenda-card" aria-labelledby="agenda-title">
        <div class="agenda-heading">
          <div>
            <h2 id="agenda-title">${fmtLong(day)} · ${weekdayName(day)}${day === data.today ? ' · 今天' : ''}</h2>
            <p>${day > data.today ? '未来安排：可提前排课；到训练当天再填写身体自评和反馈。' : '查看课表、补录反馈，或直接在这里调整当天安排。'}</p>
          </div>
          <div class="agenda-actions">
            ${canExtra ? `<button type="button" class="btn btn-small" data-action="open-feedback" data-date="${esc(day)}">＋ 记录加练</button>` : ''}
            ${canPlan ? `<button type="button" class="btn btn-small btn-primary" data-action="open-plan-form" data-date="${esc(day)}">＋ 添加计划</button>` : ''}
          </div>
        </div>
        <div class="agenda-list">
          ${rows.length ? rows.join('') : `<div class="empty-panel"><strong>这一天还没有安排</strong><p>${canPlan ? '添加一堂训练，或者把这一天留作恢复。' : '过去日期可以补录一次计划外加练。'}</p></div>`}
        </div>
      </section>`;
  }

  function renderAgendaPlan(plan) {
    const data = state.data;
    const activity = activityForPlan(plan.id);
    const [label, cls] = statusForPlan(plan);
    const isRest = plan.type === 'rest';
    const meta = [
      plan.time || '时间待定',
      isRest ? '计划休息' : `计划 ${plan.minutes} 分钟`,
      activity && !isRest ? `实际 ${activity.minutes ?? 0} 分钟` : '',
      activity && activity.rpe !== null && activity.rpe !== undefined ? `RPE ${fmtNum(activity.rpe)}` : '',
    ].filter(Boolean).join(' · ');
    return `
      <div class="agenda-row">
        <div class="agenda-main">
          <span class="type-mark ${esc(plan.type)}" aria-hidden="true">${TYPE_MARKS[plan.type] || '练'}</span>
          <div class="agenda-copy">
            <div class="agenda-title-line"><strong>${esc(plan.title)}</strong>${pill(label, cls)}${plan.revision > 1 ? pill(`v${plan.revision}`, 'pill-gray') : ''}</div>
            <div class="agenda-meta">${esc(meta)}</div>
          </div>
        </div>
        <div class="agenda-actions-row">
          <button type="button" class="btn btn-small" data-action="open-detail" data-plan-id="${esc(plan.id)}">查看课表</button>
          ${!isRest && plan.date <= data.today ? `<button type="button" class="btn btn-small btn-primary" data-action="open-feedback" data-plan-id="${esc(plan.id)}">${activity ? '编辑反馈' : '记录反馈'}</button>` : ''}
          ${!activity ? `<button type="button" class="btn btn-small" data-action="open-plan-form" data-plan-id="${esc(plan.id)}">编辑计划</button>` : ''}
          ${!activity && !isRest ? `<button type="button" class="btn btn-small" data-action="move-plan" data-plan-id="${esc(plan.id)}">调课</button>` : ''}
        </div>
      </div>`;
  }

  function renderAgendaExtra(activity) {
    const [label, cls] = statusForActivity(activity);
    const type = TYPE_LABELS[effectiveType(activity)] || '训练';
    const meta = [
      '计划外加练',
      `${activity.minutes ?? 0} 分钟`,
      activity.distance_km !== null && activity.distance_km !== undefined ? `${fmtNum(activity.distance_km)} km` : '',
      activity.rpe !== null && activity.rpe !== undefined ? `RPE ${fmtNum(activity.rpe)}` : '',
    ].filter(Boolean).join(' · ');
    return `
      <div class="agenda-row">
        <div class="agenda-main">
          <span class="type-mark extra" aria-hidden="true">＋</span>
          <div class="agenda-copy">
            <div class="agenda-title-line"><strong>加练 · ${esc(type)}</strong>${pill(label, cls)}</div>
            <div class="agenda-meta">${esc(meta)}</div>
          </div>
        </div>
        <div class="agenda-actions-row">
          <button type="button" class="btn btn-small btn-primary" data-action="open-feedback" data-activity-id="${esc(activity.id)}">编辑反馈</button>
        </div>
      </div>`;
  }

  // ----------------------------------------------------------------- review
  function renderReview() {
    const data = state.data;
    const week = data.week;
    const review = week.review;
    const days = dateRange(week.start, 7);
    const pct = week.completion_pct === null ? '暂无' : `${week.completion_pct}%`;
    const deviation = week.planned_count
      ? (week.deviation_minutes > 0 ? '+' : '') + week.deviation_minutes + ' 分钟'
      : '—';
    return `
      <div class="page-heading">
        <div>
          <h1>一周复盘</h1>
          <p>${esc(data.profile.goal)}　/　${esc(data.profile.phase)}</p>
        </div>
        <div class="page-heading-actions">
          <button type="button" class="btn btn-soft" data-action="open-profile">编辑目标</button>
        </div>
      </div>
      <section class="card review-card" aria-labelledby="review-title">
        <div class="section-head">
          <div class="section-title-wrap">
            <h2 class="section-title" id="review-title">${fmtShort(week.start)} – ${fmtShort(week.end)}</h2>
            ${week.is_current ? pill('本周进行中', 'pill-lime') : ''}
          </div>
          <div class="section-actions week-arrows">
            <button type="button" class="btn icon-btn week-arrow" data-action="prev-week" aria-label="上一周">‹</button>
            <button type="button" class="btn btn-small week-today" data-action="this-week">今天</button>
            <button type="button" class="btn icon-btn week-arrow" data-action="next-week" aria-label="下一周">›</button>
          </div>
        </div>
        <div class="review-metrics">
          <div class="review-metric"><small>整周完成</small><strong>${week.completed_count} / ${week.planned_count} 堂</strong><span>${pct} · 完整完成的计划课</span></div>
          <div class="review-metric"><small>实际训练</small><strong>${week.has_actual ? `${week.actual_minutes} 分钟` : '—'}</strong><span>计划 ${week.planned_count ? week.target_minutes + ' 分钟' : '—'}</span></div>
          <div class="review-metric"><small>已记跑量</small><strong>${week.actual_km !== null ? `${fmtNum(week.actual_km)} km` : '—'}</strong><span>仅累加已填写的实际距离</span></div>
          <div class="review-metric"><small>力量训练</small><strong>${week.strength_sessions} 堂</strong><span>计划 ${week.planned_strength_sessions} 堂 · 含已完成与部分完成</span></div>
        </div>
        <div class="review-suggestion tone-${esc(review.tone || 'neutral')}">
          <span class="suggestion-kicker">下周调整建议 · 只根据记录</span>
          <h3>${esc(review.title)}</h3>
          <p>${esc(review.text)}</p>
          ${review.evidence?.length ? `<ul class="evidence-list">${review.evidence.map((item) => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}
          <div class="review-suggestion-actions">
            ${[...new Set(review.plan_ids || [])].slice(0, 3).map((planId) => {
              const plan = getPlan(planId);
              return plan ? `<button type="button" class="btn btn-small" data-action="open-detail" data-plan-id="${esc(planId)}">查看 ${esc(fmtShort(plan.date))} ${esc(plan.title)}</button>` : '';
            }).join('')}
          </div>
          <div class="review-note">${esc(review.note || '')} 确认前不会自动改课。</div>
        </div>
        <div class="review-days">
          ${days.map((day) => renderReviewDay(day)).join('')}
        </div>
        <div class="review-note">训练量差额（实际 − 计划）：<strong>${deviation}</strong>${week.unconfirmed_count ? `；另有 ${week.unconfirmed_count} 堂未确认，未计入实际时长。` : '。'}</div>
      </section>
      ${renderSummaryCards(week, data.four_weeks)}
    `;
  }

  function renderReviewDay(day) {
    const plans = plansForDate(day);
    const extras = extrasForDate(day).filter((activity) => activity.status !== 'cancelled');
    const items = [];
    plans.forEach((plan) => {
      const [label, cls] = statusForPlan(plan);
      const activity = activityForPlan(plan.id);
      const metaParts = [plan.type === 'rest' ? '不计入完成率' : `计划 ${plan.minutes} 分钟`];
      if (activity && plan.type !== 'rest') {
        metaParts.push(`实际 ${activity.minutes ?? 0} 分钟`);
        if (activity.rpe !== null && activity.rpe !== undefined) metaParts.push(`RPE ${fmtNum(activity.rpe)}`);
      }
      const action = plan.type === 'rest' ? 'open-detail' : 'open-detail';
      items.push(`
        <div class="review-item">
          <button type="button" class="review-item-main" data-action="${action}" data-plan-id="${esc(plan.id)}">
            ${esc(plan.title)} ${pill(label, cls)}
          </button>
          <span class="review-item-meta">${esc(metaParts.join(' · '))}</span>
        </div>`);
    });
    extras.forEach((activity) => {
      const [label, cls] = statusForActivity(activity);
      items.push(`
        <div class="review-item">
          <button type="button" class="review-item-main" data-action="open-feedback" data-activity-id="${esc(activity.id)}">
            加练 · ${esc(TYPE_LABELS[effectiveType(activity)] || '训练')} ${pill(label, cls)}
          </button>
          <span class="review-item-meta">计划外 · ${activity.minutes ?? 0} 分钟</span>
        </div>`);
    });
    const current = day === state.data.today;
    return `
      <div class="review-day-row">
        <div class="review-day-label">
          <span class="review-day-date">${fmtShort(day)}</span>
          <span class="review-day-weekday">${weekdayName(day)}${current ? ' · 今天' : ''}</span>
        </div>
        <div class="review-day-items">
          ${items.length ? items.join('') : '<span class="review-empty">未安排</span>'}
        </div>
      </div>`;
  }

  // ------------------------------------------------------------ modal basics
  function openModal({ title, eyebrow = '', body, wide = false, narrow = false }) {
    state.lastFocusBeforeModal = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    modal.className = 'modal' + (wide ? ' modal-wide' : '') + (narrow ? ' modal-narrow' : '');
    modal.innerHTML = `
      <div class="modal-head">
        <div class="modal-head-copy">
          ${eyebrow ? `<span class="modal-eyebrow">${esc(eyebrow)}</span>` : ''}
          <h2 id="modal-title">${esc(title)}</h2>
        </div>
        <button type="button" class="icon-btn" data-action="close-modal" aria-label="关闭对话框">×</button>
      </div>
      <div class="modal-body">${body}</div>`;
    if (!modal.open) modal.showModal();
    modal.querySelector('.modal-body').scrollTop = 0;
  }

  function closeModal() {
    if (modal.open) modal.close();
  }

  modal.addEventListener('click', (event) => {
    if (event.target === modal) closeModal();
  });
  modal.addEventListener('close', () => {
    const previous = state.lastFocusBeforeModal;
    state.lastFocusBeforeModal = null;
    state.pendingImport = null;
    setTimeout(() => {
      // Never steal focus if the user has already opened another dialog.
      if (!modal.open && previous && document.contains(previous)) {
        previous.focus?.({ preventScroll: true });
      }
    }, 0);
  });

  function showFormError(form, error) {
    const holder = form.querySelector('[data-form-error]') || modal.querySelector('[data-form-error]');
    if (holder) {
      holder.textContent = error?.message || '保存失败，请稍后重试。';
      holder.classList.add('is-visible');
      holder.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    } else showToast(error?.message || '保存失败，请稍后重试。', true);
  }

  function setFormBusy(form, busy, label = '保存中…') {
    form.dataset.busy = busy ? '1' : '0';
    const button = form.querySelector('button[type="submit"]');
    if (!button) return;
    if (busy) {
      button.dataset.label = button.textContent;
      button.textContent = label;
      button.disabled = true;
    } else {
      button.disabled = false;
      if (button.dataset.label) button.textContent = button.dataset.label;
    }
  }

  function showErrorModal(title, message) {
    openModal({
      title, eyebrow: '未完成', narrow: true,
      body: `<div class="notice danger">${esc(message)}</div>
        <div class="form-actions"><button type="button" class="btn btn-primary" data-action="close-modal">知道了</button></div>`,
    });
  }

  // -------------------------------------------------------------- profile form
  function openProfileForm() {
    const p = state.data.profile;
    openModal({
      title: '训练目标与档案', eyebrow: '个人设置', narrow: true,
      body: `
        <p class="modal-intro">目标与阶段会显示在三页顶部；其余信息用于本地记录和后续训练助手制定计划。不会上传。</p>
        <form data-form="profile" novalidate>
          <div class="form-grid">
            <label class="field full"><span>主目标与次目标</span><input name="goal" maxlength="160" value="${esc(p.goal)}" autocomplete="off"></label>
            <label class="field full"><span>当前阶段</span><input name="phase" maxlength="120" value="${esc(p.phase)}" autocomplete="off"></label>
            <label class="field full"><span>常练场地 <span class="optional">选填</span></span><input name="venues" maxlength="300" value="${esc(p.venues || '')}" placeholder="如：操场、社区健身角"></label>
            <label class="field full"><span>可用器材 <span class="optional">选填</span></span><input name="equipment" maxlength="300" value="${esc(p.equipment || '')}" placeholder="如：哑铃、弹力带、单杠"></label>
            <label class="field full"><span>可用时间 <span class="optional">选填</span></span><textarea name="availability" maxlength="300" placeholder="如：工作日 18:30 后 45–60 分钟">${esc(p.availability || '')}</textarea></label>
            <label class="field full"><span>伤病或训练限制 <span class="optional">选填</span></span><textarea name="limitations" maxlength="500" placeholder="如有不适，请写明部位与限制；没有可留空">${esc(p.limitations || '')}</textarea></label>
            <label class="field full"><span>时区</span><input value="${esc(p.timezone)}" readonly><span class="hint">本地匿名 ID：${esc(p.local_uid || '—')}。时区保持档案当前设置。</span></label>
          </div>
          <div class="form-error" data-form-error role="alert"></div>
          <div class="form-actions">
            <button type="button" class="btn" data-action="close-modal">取消</button>
            <button type="submit" class="btn btn-primary">保存目标与档案</button>
          </div>
        </form>`,
    });
    modal.querySelector('input[name="goal"]')?.focus({ preventScroll: true });
  }

  async function submitProfile(form) {
    const fd = new FormData(form);
    await apiPost('/api/profile', {
      mode: state.mode, goal: fd.get('goal'), phase: fd.get('phase'),
      venues: fd.get('venues'), equipment: fd.get('equipment'),
      availability: fd.get('availability'), limitations: fd.get('limitations'),
    });
    closeModal();
    await loadState();
    render();
    showToast('目标与档案已保存到本地');
  }

  // ---------------------------------------------------------------- plan form
  const emptyBlock = (part) => ({ part, minutes: null, notes: '', exercises: [] });

  function exercisePlanRow(exercise = {}) {
    return `
      <div class="ex-card" data-plan-ex-row>
        <div class="ex-card-head">
          <label class="ex-field"><span>动作名称</span><input name="ex_name" maxlength="80" value="${esc(exercise.name || '')}" placeholder="如：哑铃卧推" aria-label="动作名称"></label>
          <button type="button" class="icon-btn" data-action="remove-row" aria-label="删除这个动作">×</button>
        </div>
        <div class="ex-fields">
          <label class="ex-field"><span>组数</span><input name="ex_sets" type="number" min="1" max="100" step="1" value="${exercise.sets ?? ''}" placeholder="3"></label>
          <label class="ex-field"><span>次数</span><input name="ex_reps" type="number" min="1" max="10000" step="1" value="${exercise.reps ?? ''}" placeholder="10"></label>
          <label class="ex-field"><span>重量 kg</span><input name="ex_kg" type="number" min="0" max="2000" step="0.5" value="${exercise.kg ?? ''}" placeholder="待定"></label>
          <label class="ex-field"><span>单侧 / 合计</span><select name="ex_mode">
            <option value="total"${selected('total', exercise.load_mode || 'total')}>合计</option>
            <option value="per_side"${selected('per_side', exercise.load_mode || 'total')}>单侧</option>
          </select></label>
          <label class="ex-field"><span>余力 RIR</span><input name="ex_rir" type="number" min="0" max="10" step="1" value="${exercise.rir ?? ''}" placeholder="2"></label>
          <label class="ex-field"><span>组间休息 秒</span><input name="ex_rest" type="number" min="0" max="7200" step="5" value="${exercise.rest_sec ?? ''}" placeholder="90"></label>
        </div>
      </div>`;
  }

  function planBlockField(part, block) {
    return `
      <div class="field">
        <span>${PART_LABELS[part]}分钟 <span class="optional">选填</span></span>
        <input type="number" name="block_${part}_minutes" min="0" max="1440" step="1" value="${block?.minutes ?? ''}" placeholder="${part === 'main' ? '32' : part === 'warmup' ? '8' : '5'}" aria-label="${PART_LABELS[part]}分钟">
      </div>
      <label class="field full"><span>${PART_LABELS[part]}内容 <span class="optional">选填</span></span>
        <textarea name="block_${part}_notes" maxlength="2000" placeholder="${part === 'main' ? '动作、强度、组次、组间休息等；没有固定动作也可以只写强度。' : '记录热身或放松内容。'}">${esc(block?.notes || '')}</textarea>
      </label>`;
  }

  function openPlanForm({ planId = null, date = null } = {}) {
    const editing = planId ? getPlan(planId) : null;
    if (planId && !editing) {
      showToast('没有找到要编辑的课次，请刷新后重试。', true);
      return;
    }
    if (editing && activityForPlan(editing.id)) {
      showToast('已记录反馈的课表保留原计划，请编辑反馈或另建新课。', true);
      return;
    }
    const defaultDate = date || editing?.date || (state.selectedDate >= state.data.today ? state.selectedDate : state.data.today);
    const plan = editing || {
      date: defaultDate, time: '', type: 'strength', title: '', purpose: '', minutes: null,
      blocks: [emptyBlock('warmup'), emptyBlock('main'), emptyBlock('cooldown')],
    };
    const blockOf = (part) => plan.blocks.find((block) => block.part === part) || emptyBlock(part);
    const mainBlock = blockOf('main');
    const exercises = mainBlock.exercises || [];
    const isRest = plan.type === 'rest';
    openModal({
      title: editing ? '编辑计划课表' : '添加训练计划', eyebrow: editing ? `生成 v${plan.revision + 1} · 保留旧版本` : '安排一堂课', wide: true,
      body: `
        ${editing ? `<div class="notice">保存后生成 <strong>v${plan.revision + 1}</strong>，旧版本仍保留在历史中。${activityForPlan(plan.id) ? '' : '已有反馈的课次不能编辑课表。'}</div>` : ''}
        <form id="plan-form" data-form="plan" data-plan-id="${esc(planId || '')}" novalidate>
          <div class="form-grid" style="margin-top:${editing ? '14px' : '0'}">
            <label class="field"><span>课名</span><input name="title" maxlength="100" value="${esc(plan.title)}" placeholder="${isRest ? '休息' : '如：上肢推拉'}"></label>
            <label class="field"><span>课型</span><select name="type">
              ${Object.entries(TYPE_LABELS).map(([value, label]) => `<option value="${value}"${selected(value, plan.type)}>${label}</option>`).join('')}
            </select></label>
            <label class="field"><span>计划日期</span><input name="date" type="date" value="${esc(plan.date)}"></label>
            <label class="field only-nonrest"><span>开始时间 <span class="optional">选填</span></span><input name="time" type="time" value="${esc(plan.time || '')}"></label>
            <label class="field only-nonrest"><span>计划时长（分钟）</span><input name="minutes" type="number" min="1" max="1440" step="1" value="${plan.minutes ?? ''}" placeholder="如：45"></label>
            <label class="field full only-nonrest"><span>训练目的 <span class="optional">选填</span></span><textarea name="purpose" maxlength="1000" placeholder="这堂课最想完成什么？">${esc(plan.purpose || '')}</textarea></label>
            ${editing ? `<label class="field full"><span>本次修改原因 <span class="optional">选填，默认“手动编辑课表”</span></span><input name="change_reason" maxlength="500" placeholder="如：本周加班，调整课表结构"></label>` : ''}
          </div>
          <div class="form-section only-nonrest">
            <div class="form-section-title"><span>课表分段</span><small>三段时间之和不能超过整堂时长</small></div>
            <div class="form-grid">
              ${planBlockField('warmup', blockOf('warmup'))}
              ${planBlockField('main', blockOf('main'))}
              ${planBlockField('cooldown', blockOf('cooldown'))}
            </div>
          </div>
          <div class="form-section only-nonrest">
            <div class="form-section-title"><span>主课动作</span><small>结构化记录组次、重量、余力和休息；跑步可留空</small></div>
            <div class="ex-list" id="plan-exercise-list">${exercises.map(exercisePlanRow).join('')}</div>
            <button type="button" class="btn btn-small" style="margin-top:10px" data-action="add-plan-exercise">＋ 添加动作</button>
          </div>
          <div class="form-error" data-form-error role="alert"></div>
          <div class="form-actions">
            <button type="button" class="btn" data-action="close-modal">取消</button>
            <button type="submit" class="btn btn-primary">${editing ? '保存为新版本' : '保存计划'}</button>
          </div>
        </form>`,
    });
    togglePlanTypeFields(modal.querySelector('#plan-form'));
    modal.querySelector('input[name="title"]')?.focus({ preventScroll: true });
  }

  function togglePlanTypeFields(form) {
    if (!form) return;
    const rest = form.elements.type?.value === 'rest';
    form.querySelectorAll('.only-nonrest').forEach((element) => element.classList.toggle('is-hidden', rest));
    const title = form.elements.title;
    if (rest && title && (!title.value.trim() || title.value.trim() === '休息')) title.value = '休息';
    if (!rest && title && title.value.trim() === '休息') title.value = '';
  }

  function collectPlanExercises(form) {
    return Array.from(form.querySelectorAll('[data-plan-ex-row]')).map((row) => {
      const field = (name) => row.querySelector(`[name="${name}"]`);
      return {
        name: field('ex_name')?.value.trim() || '',
        sets: numOrNull(field('ex_sets')?.value),
        reps: numOrNull(field('ex_reps')?.value),
        kg: numOrNull(field('ex_kg')?.value),
        load_mode: field('ex_mode')?.value || 'total',
        rir: numOrNull(field('ex_rir')?.value),
        rest_sec: numOrNull(field('ex_rest')?.value),
      };
    }).filter((exercise) => (
      exercise.name || exercise.sets !== null || exercise.reps !== null || exercise.kg !== null ||
      exercise.rir !== null || exercise.rest_sec !== null
    ));
  }

  async function submitPlan(form) {
    const fd = new FormData(form);
    const type = fd.get('type');
    const planId = form.dataset.planId || null;
    let plan;
    if (type === 'rest') {
      plan = { date: fd.get('date'), type: 'rest', title: (fd.get('title') || '').trim() || '休息', minutes: 0, purpose: '', blocks: [] };
    } else {
      plan = {
        date: fd.get('date'), time: fd.get('time') || null, type, title: fd.get('title'),
        purpose: fd.get('purpose') || '', minutes: numOrNull(fd.get('minutes')),
        blocks: ['warmup', 'main', 'cooldown'].map((part) => ({
          part, minutes: numOrNull(fd.get(`block_${part}_minutes`)), notes: fd.get(`block_${part}_notes`) || '',
          exercises: part === 'main' ? collectPlanExercises(form) : [],
        })),
      };
    }
    if (planId) {
      plan.id = planId;
      plan.change_reason = fd.get('change_reason') || '';
    }
    const result = await apiPost('/api/plans/save', { mode: state.mode, plan });
    const savedId = result.plan.id;
    closeModal();
    state.selectedDate = result.plan.date;
    state.focusId = savedId;
    await loadState();
    render();
    showToast(planId ? '计划已保存为新版本，旧版本保留在历史中' : '训练计划已保存到本地');
  }

  // ------------------------------------------------------------ feedback form
  function actualExerciseRow(exercise = {}) {
    const plannedText = [
      exercise.planned_sets ? `计划 ${exercise.planned_sets} 组` : '',
      exercise.planned_reps ? `× ${exercise.planned_reps} 次` : '',
      exercise.planned_kg !== null && exercise.planned_kg !== undefined ? `· ${fmtNum(exercise.planned_kg)} kg` : '· 重量待定',
      exercise.rir !== null && exercise.rir !== undefined ? `· RIR ${exercise.rir}` : '',
      exercise.rest_sec !== null && exercise.rest_sec !== undefined ? `· 休 ${exercise.rest_sec} 秒` : '',
    ].filter(Boolean).join(' ');
    return `
      <div class="ex-card" data-actual-row>
        <div class="ex-card-head">
          <label class="ex-field"><span>实际动作名称</span><input name="act_name" maxlength="80" value="${esc(exercise.name || '')}" placeholder="如：哑铃卧推"></label>
          <button type="button" class="icon-btn" data-action="remove-row" aria-label="删除这个实际动作">×</button>
        </div>
        <span class="ex-plan-hint">${plannedText || '计划中未填写动作细节'}</span>
        <div class="ex-actual-fields">
          <label class="ex-field"><span>实际组数</span><input name="act_sets" type="number" min="1" max="100" step="1" value="${exercise.actual_sets ?? ''}" placeholder="如：3"></label>
          <label class="ex-field"><span>实际次数</span><input name="act_reps" type="number" min="1" max="10000" step="1" value="${exercise.actual_reps ?? ''}" placeholder="如：10"></label>
          <label class="ex-field"><span>实际重量 kg</span><input name="act_kg" type="number" min="0" max="2000" step="0.5" value="${exercise.actual_kg ?? ''}" placeholder="待定可留空"></label>
          <label class="ex-field"><span>单侧 / 合计</span><select name="load_mode">
            <option value="total"${selected('total', exercise.load_mode || 'total')}>合计</option>
            <option value="per_side"${selected('per_side', exercise.load_mode || 'total')}>单侧</option>
          </select></label>
          <label class="ex-field"><span>实际余力 RIR</span><input name="rir" type="number" min="0" max="10" step="1" value="${exercise.rir ?? ''}" placeholder="如：2"></label>
          <label class="ex-field"><span>实际组间休息 秒</span><input name="rest_sec" type="number" min="0" max="7200" step="5" value="${exercise.rest_sec ?? ''}" placeholder="如：90"></label>
        </div>
        <input type="hidden" name="planned_sets" value="${exercise.planned_sets ?? ''}">
        <input type="hidden" name="planned_reps" value="${exercise.planned_reps ?? ''}">
        <input type="hidden" name="planned_kg" value="${exercise.planned_kg ?? ''}">
      </div>`;
  }

  function feedbackExerciseRows(plan, existing) {
    if (existing) {
      return (existing.exercises || []).map((exercise) => actualExerciseRow(exercise)).join('');
    }
    if (!plan) return '';
    const main = plan.blocks.find((block) => block.part === 'main');
    return (main?.exercises || []).map((exercise) => actualExerciseRow({
      name: exercise.name, planned_sets: exercise.sets, actual_sets: exercise.sets,
      planned_reps: exercise.reps, actual_reps: exercise.reps,
      planned_kg: exercise.kg, actual_kg: exercise.kg, load_mode: exercise.load_mode,
      rir: exercise.rir, rest_sec: exercise.rest_sec,
    })).join('');
  }

  function openFeedback({ planId = null, activityId = null, date = null } = {}) {
    const plan = planId ? getPlan(planId) : null;
    if (planId && !plan) {
      showToast('没有找到这堂课，请刷新后重试。', true);
      return;
    }
    if (plan?.type === 'rest') {
      showToast('计划休息不需要填写训练反馈。', true);
      return;
    }
    if (plan && plan.date > state.data.today) {
      showToast('还不能为未来日期的计划填写反馈。', true);
      return;
    }
    const existing = activityId ? getActivity(activityId) : (plan ? activityForPlan(plan.id) : null);
    if (activityId && !existing) {
      showToast('没有找到这条训练记录，请刷新后重试。', true);
      return;
    }
    if (existing?.plan_id && !planId) planId = existing.plan_id;
    const linkedPlan = planId ? getPlan(planId) : null;
    if (linkedPlan && linkedPlan.type === 'rest') {
      showToast('计划休息不需要填写训练反馈。', true);
      return;
    }
    const isExtra = !planId;
    let targetDate = existing?.date || (linkedPlan ? linkedPlan.date : (date || state.selectedDate || state.data.today));
    if (targetDate > state.data.today) targetDate = state.data.today;
    const status = existing?.status || 'completed';
    const isCancel = status === 'cancelled';
    const defaultMinutes = existing?.minutes ?? (linkedPlan?.minutes ?? '');
    const showDistance = linkedPlan?.type === 'run' || linkedPlan?.type === 'cross' ||
      (isExtra && ['run', 'cross'].includes(existing?.training_type || ''));
    const title = existing ? `编辑反馈 · ${linkedPlan?.title || (existing.training_type ? `加练 · ${TYPE_LABELS[existing.training_type]}` : '计划外加练')}`
      : `记录反馈 · ${linkedPlan?.title || '计划外加练'}`;
    const exerciseRows = feedbackExerciseRows(linkedPlan, existing);
    openModal({
      title, eyebrow: `${fmtLong(targetDate)} · ${weekdayName(targetDate)} · RPE 0–10`, wide: true,
      body: `
        <p class="modal-intro">先选完成情况并填写实际分钟即可保存；RPE、热身反馈、距离、动作细节和备注选填。${isExtra ? '计划外加练会计入实际训练量和已记跑量。' : ''}</p>
        <form id="activity-form" data-form="activity" data-plan-id="${esc(planId || '')}" data-activity-id="${esc(existing?.id || '')}" novalidate>
          <div class="form-grid">
            <label class="field"><span>完成情况</span><select name="status">
              ${Object.entries({ completed: '已完成', partial: '部分完成', cancelled: '取消' }).map(([value, label]) => `<option value="${value}"${selected(value, status)}>${label}</option>`).join('')}
            </select></label>
            ${isExtra ? `<label class="field"><span>加练课型</span><select name="training_type">
              <option value="">请选择</option>
              ${Object.entries({ strength: '力量', run: '跑步', cross: '交叉训练' }).map(([value, label]) => `<option value="${value}"${selected(value, existing?.training_type || '')}>${label}</option>`).join('')}
            </select></label>` : ''}
            <label class="field"><span>实际训练日期</span><input name="date" type="date" value="${esc(targetDate)}"${isExtra ? ` max="${esc(state.data.today)}"` : ' readonly'}><span class="hint">${isExtra ? '补录请保留实际训练日期。' : '计划课保留原计划日期；改期请先调课。'}</span></label>
            <label class="field"><span>实际开始时间 <span class="optional">选填</span></span><input name="start_time" type="time" value="${esc(timeFromIso(existing?.started_at))}"></label>
            <label class="field"><span>实际训练分钟</span><input name="minutes" type="number" min="0" max="1440" step="1" value="${isCancel ? 0 : defaultMinutes}" data-default-minutes="${esc(defaultMinutes)}"${isCancel ? ' readonly' : ''}></label>
            <label class="field"><span>主观强度 RPE <span class="optional">0–10，选填</span></span><input name="rpe" type="number" min="0" max="10" step="0.5" value="${existing?.rpe ?? ''}" placeholder="如：6"></label>
            <label class="field"><span>热身反馈 <span class="optional">选填</span></span><select name="warm_feedback">
              <option value="">未填写</option>
              ${Object.entries(WARM_LABELS).map(([value, label]) => `<option value="${value}"${selected(value, existing?.warm_feedback || '')}>${label}</option>`).join('')}
            </select></label>
            <label class="field${showDistance ? '' : ''}"><span>实际距离（公里） <span class="optional">选填</span></span><input name="distance_km" type="number" min="0" max="2000" step="0.01" value="${existing?.distance_km ?? ''}" placeholder="跑步 / 骑行可填"></label>
            <label class="field"><span>未完整完成的原因 <span class="optional">选填</span></span><select name="reason">
              <option value="">未填写</option>
              ${Object.entries(REASON_LABELS).map(([value, label]) => `<option value="${value}"${selected(value, existing?.reason || '')}>${label}</option>`).join('')}
            </select></label>
            <label class="field full"><span>训练感受、动作变化或不适 <span class="optional">选填</span></span><textarea name="notes" maxlength="2000" placeholder="例如：最后一组还剩 2 次余力；临时加班，只完成了深蹲。">${esc(existing?.notes || '')}</textarea></label>
          </div>
          <div class="form-section">
            <div class="form-section-title"><span>实际动作</span><small>可沿用计划值再按实际修改；不是力量课可留空</small></div>
            <div class="ex-list" id="actual-exercise-list">${exerciseRows}</div>
            <button type="button" class="btn btn-small" style="margin-top:10px" data-action="add-actual-exercise">＋ 添加实际动作</button>
          </div>
          <div class="form-error" data-form-error role="alert"></div>
          <div class="form-actions">
            <span class="form-note" data-status-hint>${isCancel ? '取消记录不计入实际训练量。' : '无需把每个选填项都填完。'}</span>
            <button type="button" class="btn" data-action="close-modal">取消</button>
            <button type="submit" class="btn btn-primary">保存反馈</button>
          </div>
        </form>`,
    });
    modal.querySelector('[name="status"]')?.focus({ preventScroll: true });
  }

  function handleActivityStatusChange(select) {
    const form = select.form;
    const minutes = form.elements.minutes;
    const hint = form.querySelector('[data-status-hint]');
    if (select.value === 'cancelled') {
      if (minutes.value !== '0') minutes.dataset.preCancel = minutes.value;
      minutes.value = '0';
      minutes.readOnly = true;
      if (hint) hint.textContent = '取消记录不计入实际训练量。';
    } else {
      minutes.readOnly = false;
      if (minutes.value === '0' || minutes.value === '') {
        minutes.value = minutes.dataset.preCancel || minutes.dataset.defaultMinutes || '';
      }
      if (hint) hint.textContent = '无需把每个选填项都填完。';
    }
  }

  function collectActualExercises(form) {
    return Array.from(form.querySelectorAll('[data-actual-row]')).map((row) => {
      const field = (name) => row.querySelector(`[name="${name}"]`);
      return {
        name: field('act_name')?.value.trim() || '',
        planned_sets: numOrNull(field('planned_sets')?.value),
        actual_sets: numOrNull(field('act_sets')?.value),
        planned_reps: numOrNull(field('planned_reps')?.value),
        actual_reps: numOrNull(field('act_reps')?.value),
        planned_kg: numOrNull(field('planned_kg')?.value),
        actual_kg: numOrNull(field('act_kg')?.value),
        load_mode: field('load_mode')?.value || 'total',
        rir: numOrNull(field('rir')?.value),
        rest_sec: numOrNull(field('rest_sec')?.value),
      };
    }).filter((exercise) => (
      exercise.name || exercise.actual_sets !== null || exercise.actual_reps !== null || exercise.actual_kg !== null
    ));
  }

  async function submitActivity(form) {
    const fd = new FormData(form);
    const status = fd.get('status');
    const planId = form.dataset.planId || null;
    const activityId = form.dataset.activityId || null;
    const payload = {
      mode: state.mode, id: activityId || undefined, plan_id: planId, date: fd.get('date'),
      start_time: fd.get('start_time') || null, status, minutes: status === 'cancelled' ? 0 : numOrNull(fd.get('minutes')),
      training_type: planId ? undefined : (fd.get('training_type') || null),
      distance_km: numOrNull(fd.get('distance_km')), rpe: numOrNull(fd.get('rpe')),
      warm_feedback: fd.get('warm_feedback') || null, reason: fd.get('reason') || null,
      notes: fd.get('notes') || '', exercises: status === 'cancelled' ? [] : collectActualExercises(form),
    };
    if (!planId && !activityId) delete payload.id;
    const wasEdit = Boolean(activityId || (planId && activityForPlan(planId)));
    await apiPost('/api/activities/save', payload);
    closeModal();
    await loadState();
    render();
    showToast(wasEdit ? '训练反馈已更新' : '训练反馈已保存到本地');
  }

  // ------------------------------------------------------------- checkin form
  function openCheckinForm(day = null) {
    const targetDay = day || state.selectedDate;
    if (targetDay > state.data.today) {
      showToast('未来日期不能填写身体自评。', true);
      return;
    }
    const c = getCheckin(targetDay) || {};
    const device = observationText(c);
    openModal({
      title: `身体自评 · ${fmtLong(targetDay)}`, eyebrow: `${weekdayName(targetDay)} · 本地记录`, narrow: true,
      body: `
        <p class="modal-intro">只需填写<strong>精力</strong>和<strong>身体感受</strong>两项即可保存。睡眠、压力、疲劳部位、可用时间选填；不会生成恢复分数。</p>
        <form data-form="checkin" data-date="${esc(targetDay)}" novalidate>
          <div class="form-grid">
            <label class="field"><span>今天精力</span><select name="energy">
              <option value="">请选择</option>
              ${Object.entries(ENERGY_LABELS).map(([value, label]) => `<option value="${value}"${selected(value, c.energy || '')}>${label}</option>`).join('')}
            </select></label>
            <label class="field"><span>当前身体感受</span><select name="discomfort">
              <option value="">请选择</option>
              ${Object.entries(DISCOMFORT_LABELS).map(([value, label]) => `<option value="${value}"${selected(value, c.discomfort || '')}>${label}</option>`).join('')}
            </select></label>
            <label class="field"><span>昨晚睡眠（小时） <span class="optional">选填</span></span><input name="sleep_hours" type="number" min="0" max="24" step="0.1" value="${c.sleep_hours ?? ''}" placeholder="如：7.5"></label>
            <label class="field"><span>工作 / 生活压力 <span class="optional">选填</span></span><select name="stress">
              <option value="">未填写</option>
              ${Object.entries(STRESS_LABELS).map(([value, label]) => `<option value="${value}"${selected(value, c.stress || '')}>${label}</option>`).join('')}
            </select></label>
            <label class="field"><span>今天可用训练时间（分钟） <span class="optional">选填</span></span><input name="available_minutes" type="number" min="0" max="1440" step="5" value="${c.available_minutes ?? ''}" placeholder="如：40"></label>
            <label class="field full"><span>不适部位 <span class="optional">选填，有不适时建议填写</span></span><input name="discomfort_parts" maxlength="200" value="${esc(c.discomfort_parts || '')}" placeholder="如：右膝外侧、下背"></label>
            <label class="field full"><span>疲劳、睡眠或身体备注 <span class="optional">选填</span></span><textarea name="fatigue_note" maxlength="1000" placeholder="如：腿部略酸，昨晚睡了 6 小时。">${esc(c.fatigue_note || '')}</textarea></label>
          </div>
          ${device ? `<div class="form-section"><div class="form-section-title"><span>设备观测（只读）</span><small>与自评分栏</small></div><div class="notice">${device}</div><p class="small-muted" style="margin-top:6px">单日 HRV 不直接决定训练强度；没有个人基线时不做高低推断。</p></div>` : ''}
          <div class="form-error" data-form-error role="alert"></div>
          <div class="form-actions">
            <button type="button" class="btn" data-action="close-modal">取消</button>
            <button type="submit" class="btn btn-primary">保存身体自评</button>
          </div>
        </form>`,
    });
    modal.querySelector('select[name="energy"]')?.focus({ preventScroll: true });
  }

  async function submitCheckin(form) {
    const fd = new FormData(form);
    const day = form.dataset.date;
    await apiPost('/api/checkins/save', {
      mode: state.mode, date: day, sleep_hours: numOrNull(fd.get('sleep_hours')),
      energy: fd.get('energy') || '', stress: fd.get('stress') || null,
      discomfort: fd.get('discomfort') || '', discomfort_parts: fd.get('discomfort_parts') || '',
      fatigue_note: fd.get('fatigue_note') || '', available_minutes: numOrNull(fd.get('available_minutes')),
    });
    closeModal();
    await loadState();
    render();
    showToast('身体自评已保存到本地');
  }

  // ---------------------------------------------------------------- adapt / move
  function openAdaptModal(planId) {
    const plan = getPlan(planId);
    const advice = state.data.advice_by_plan[planId];
    if (!plan || !advice) {
      showToast('没有找到可选调整的课次。', true);
      return;
    }
    const hasFeedback = Boolean(activityForPlan(plan.id));
    openModal({
      title: `调整选项 · ${plan.title}`, eyebrow: '你来决定，看板不自动改课', narrow: true,
      body: `
        <div class="notice warn">${esc(advice.text)}</div>
        <div class="option-grid">
          <button type="button" class="option-card primary-option" data-action="close-modal">
            <span class="option-tag">原计划</span><strong>保留原计划</strong>
            <p>${esc(plan.time || '时间待定')} · ${plan.minutes} 分钟。按原安排执行，热身后再确认体感。</p>
          </button>
          <button type="button" class="option-card" disabled>
            <span class="option-tag">缩短版</span><strong>暂无明确来源</strong>
            <p>没有经确认的缩短课表时，不凭空生成。可请训练助手提供，或手动编辑一份新的课表。</p>
          </button>
          <button type="button" class="option-card" data-action="move-plan" data-plan-id="${esc(plan.id)}"${hasFeedback ? ' disabled' : ''}>
            <span class="option-tag">改期</span><strong>调整日期或时间</strong>
            <p>${hasFeedback ? '这堂课已经反馈，保留原计划与原因记录。' : '保留旧版本和调课原因，原日期不再重复计入。'}</p>
          </button>
        </div>
        <div class="review-note" style="margin-top:12px">依据会保留在身体状态和课表版本历史中；当前没有自动缩短或自动加量。</div>`,
    });
  }

  function openMoveForm(planId) {
    const plan = getPlan(planId);
    if (!plan) {
      showToast('没有找到要调整的课次。', true);
      return;
    }
    if (plan.type === 'rest') {
      showToast('休息日不需要调课，可以编辑计划或另建训练。', true);
      return;
    }
    if (activityForPlan(plan.id)) {
      showToast('已记录反馈的课次没有调课，请保留原计划或另建新课。', true);
      return;
    }
    openModal({
      title: `调课 · ${plan.title}`, eyebrow: `${plan.date} ${plan.time || '时间待定'} → 新安排`, narrow: true,
      body: `
        <div class="notice">调课保留原日期与原因，旧版本不再计入或显示在原日期；这堂课只出现在新的日期。已反馈的课次不能调课。</div>
        <form data-form="move" data-plan-id="${esc(plan.id)}" novalidate style="margin-top:14px">
          <div class="form-grid">
            <label class="field"><span>新的日期</span><input type="date" name="new_date" value="${esc(plan.date)}"></label>
            <label class="field"><span>新的开始时间 <span class="optional">选填</span></span><input type="time" name="new_time" value="${esc(plan.time || '')}"></label>
            <label class="field full"><span>调课原因</span><textarea name="reason" maxlength="500" placeholder="如：临时加班，改到周末同一时段。" required></textarea><span class="hint">原因会随新版本保存，并出现在课表历史里。</span></label>
          </div>
          <div class="form-error" data-form-error role="alert"></div>
          <div class="form-actions">
            <button type="button" class="btn" data-action="close-modal">取消</button>
            <button type="submit" class="btn btn-primary">确认调课</button>
          </div>
        </form>`,
    });
    modal.querySelector('textarea[name="reason"]')?.focus({ preventScroll: true });
  }

  async function submitMove(form) {
    const fd = new FormData(form);
    const planId = form.dataset.planId;
    await apiPost('/api/plans/move', {
      mode: state.mode, plan_id: planId, new_date: fd.get('new_date'),
      new_time: fd.get('new_time') || null, reason: fd.get('reason'),
    });
    closeModal();
    const moved = getPlan(planId);
    const sourceDate = moved ? moved.date : state.selectedDate;
    // Let the next state read tell us the new selected week.  Select the new
    // plan's date after refreshing if it differs from the current one.
    await loadState();
    const updated = getPlan(planId);
    if (updated && state.selectedDate !== updated.date) {
      state.selectedDate = updated.date;
      state.focusId = updated.id;
      state.tab = 0;
      await loadState();
    } else if (updated) {
      state.focusId = updated.id;
    }
    render();
    showToast(`已调课至 ${fmtLong(updated?.date || sourceDate)}${updated?.time ? ' ' + updated.time : ''}，旧版本已保留`);
  }

  // ----------------------------------------------------------- plan detail view
  function exercisePlanText(ex) {
    const parts = [];
    const volume = [];
    if (ex.sets) volume.push(`${ex.sets} 组`);
    if (ex.reps) volume.push(`× ${ex.reps} 次`);
    if (volume.length) parts.push(volume.join(' '));
    if (ex.kg !== null && ex.kg !== undefined) parts.push(`${ex.load_mode === 'per_side' ? '单侧 ' : ''}${fmtNum(ex.kg)} kg`);
    else parts.push(ex.load_mode === 'per_side' ? '单侧重量待定' : '重量待定');
    if (ex.rir !== null && ex.rir !== undefined) parts.push(`留 ${ex.rir} 次余力`);
    else parts.push('余力未填');
    if (ex.rest_sec !== null && ex.rest_sec !== undefined) parts.push(`间歇 ${ex.rest_sec} 秒`);
    else parts.push('间歇未填');
    return parts.join(' · ');
  }

  function actualExerciseText(ex) {
    const actual = [];
    const actualVolume = [];
    if (ex.actual_sets !== null && ex.actual_sets !== undefined) actualVolume.push(`${ex.actual_sets} 组`);
    if (ex.actual_reps !== null && ex.actual_reps !== undefined) actualVolume.push(`× ${ex.actual_reps} 次`);
    if (actualVolume.length) actual.push(actualVolume.join(' '));
    if (ex.actual_kg !== null && ex.actual_kg !== undefined) actual.push(`${ex.load_mode === 'per_side' ? '单侧 ' : ''}${fmtNum(ex.actual_kg)} kg`);
    else actual.push('重量待定');
    if (ex.rir !== null && ex.rir !== undefined) actual.push(`余力 ${ex.rir}`);
    if (ex.rest_sec !== null && ex.rest_sec !== undefined) actual.push(`休 ${ex.rest_sec} 秒`);
    const planned = [];
    const plannedVolume = [];
    if (ex.planned_sets) plannedVolume.push(`${ex.planned_sets} 组`);
    if (ex.planned_reps) plannedVolume.push(`× ${ex.planned_reps} 次`);
    if (plannedVolume.length) planned.push(plannedVolume.join(' '));
    planned.push(ex.planned_kg !== null && ex.planned_kg !== undefined ? `${fmtNum(ex.planned_kg)} kg` : '重量待定');
    return `<strong>${esc(ex.name)}</strong><span>实际 ${esc(actual.join(' '))}　/　计划 ${esc(planned.join(' '))}</span>`;
  }

  function openPlanDetail(planId) {
    const plan = getPlan(planId);
    if (!plan) {
      showToast('没有找到这堂课，请刷新后重试。', true);
      return;
    }
    const data = state.data;
    const activity = activityForPlan(plan.id);
    const [label, cls] = statusForPlan(plan);
    const isRest = plan.type === 'rest';
    const blocks = plan.blocks || [];
    const blockHtml = blocks.length ? blocks.map((block, index) => {
      const exercises = block.exercises || [];
      return `
        <div class="detail-block">
          <div class="detail-block-head">
            <h3>${String(index + 1).padStart(2, '0')}　${esc(PART_LABELS[block.part] || block.part)}</h3>
            <span>${block.minutes !== null && block.minutes !== undefined ? `${block.minutes} 分钟` : '分钟未填'}</span>
          </div>
          <p>${esc(block.notes || '未填写这一段内容。')}</p>
          ${exercises.length ? `<ul class="exercise-list">${exercises.map((ex) => `<li><strong>${esc(ex.name)}</strong><span>${esc(exercisePlanText(ex))}</span>${ex.notes ? `<span>备注：${esc(ex.notes)}</span>` : ''}</li>`).join('')}</ul>` : ''}
        </div>`;
    }).join('') : `<div class="detail-block"><p>${isRest ? '这一天安排为计划休息，不计入训练完成率。' : '还没有填写分段课表，可以编辑计划补充热身、主课和放松。'}</p></div>`;
    let feedbackHtml = '';
    if (activity) {
      const [actLabel, actCls] = statusForActivity(activity);
      const kpis = [
        pill(actLabel, actCls),
        activity.minutes !== null && activity.minutes !== undefined ? pill(`实际 ${activity.minutes} 分钟`, 'pill-gray') : '',
        activity.rpe !== null && activity.rpe !== undefined ? pill(`RPE ${fmtNum(activity.rpe)}`, 'pill-gray') : '',
        activity.warm_feedback ? pill(`热身 ${WARM_LABELS[activity.warm_feedback] || activity.warm_feedback}`, activity.warm_feedback === 'pain' ? 'pill-danger' : 'pill-gray') : '',
        activity.distance_km !== null && activity.distance_km !== undefined ? pill(`${fmtNum(activity.distance_km)} km`, 'pill-gray') : '',
        activity.reason ? pill(REASON_LABELS[activity.reason] || activity.reason, 'pill-amber') : '',
      ].filter(Boolean).join('');
      feedbackHtml = `
        <div class="feedback-summary">
          <h3>已记录反馈</h3>
          <div class="feedback-kpis">${kpis}</div>
          ${activity.started_at ? `<p class="small-muted">实际开始：${esc(activity.started_at.replace('T', ' ').slice(0, 16))}</p>` : ''}
          ${activity.notes ? `<p>${esc(activity.notes)}</p>` : '<p class="small-muted">未填写训练备注。</p>'}
          ${(activity.exercises || []).length ? `<ul class="exercise-list">${activity.exercises.map((ex) => `<li>${actualExerciseText(ex)}</li>`).join('')}</ul>` : ''}
        </div>`;
    } else if (!isRest) {
      feedbackHtml = `<div class="notice">尚未反馈。${plan.date > data.today ? '到训练当天再记录完成情况。' : '练完后记录实际完成；未反馈的计划课不会被当成已完成。'}</div>`;
    }
    const history = plan.history || [];
    const historyHtml = history.length > 1 ? `
      <details class="form-section" open>
        <summary class="form-section-title" style="cursor:pointer">版本与调课记录 <small>共 ${history.length} 个版本</small></summary>
        <ul class="history-list">${history.map((item) => `
          <li>v${item.revision} · ${esc(item.date)}${item.time ? ' ' + esc(item.time) : ' 时间待定'} · ${esc(item.change_reason || '未填写原因')}${item.revision === plan.revision ? '（当前）' : ''}</li>`).join('')}
        </ul>
      </details>` : '';
    const a = activity;
    openModal({
      title: plan.title, eyebrow: `课表详情 · ${TYPE_LABELS[plan.type] || plan.type}`, wide: true,
      body: `
        <div class="detail-meta">
          ${pill(`${fmtLong(plan.date)} ${weekdayName(plan.date)}`, 'pill-green')}
          ${pill(plan.time || '时间待定', 'pill-gray')}
          ${isRest ? pill('计划休息', 'pill-gray') : pill(`计划 ${plan.minutes} 分钟`, 'pill-gray')}
          ${pill(`v${plan.revision}`, 'pill-gray')}
          ${pill(label, cls)}
        </div>
        ${plan.purpose && !isRest ? `<div class="detail-purpose"><strong>训练目的</strong>　${esc(plan.purpose)}</div>` : ''}
        ${blockHtml}
        ${feedbackHtml}
        ${historyHtml}
        <div class="detail-actions">
          ${!isRest && plan.date <= data.today ? `<button type="button" class="btn btn-primary" data-action="open-feedback" data-plan-id="${esc(plan.id)}">${activity ? '编辑反馈' : '记录反馈'}</button>` : ''}
          ${!activity ? `<button type="button" class="btn" data-action="open-plan-form" data-plan-id="${esc(plan.id)}">编辑计划</button>` : ''}
          ${!activity && !isRest ? `<button type="button" class="btn" data-action="move-plan" data-plan-id="${esc(plan.id)}">调课</button>` : ''}
          <button type="button" class="btn" data-action="close-modal">关闭</button>
        </div>`,
    });
  }

  // -------------------------------------------------------------- data manager
  function openDataModal() {
    const data = state.data;
    const isDemo = state.mode === 'demo';
    const sourceRows = data.sources.map((source) => `
      <li><span><strong>${esc(source.label)}</strong> · ${esc(SOURCE_LABELS[source.kind] || source.kind)} · 最近成功 ${source.last_success_at ? esc(source.last_success_at.replace('T', ' ').slice(0, 16)) : '—'} · 覆盖至 ${esc(source.covers_through || '—')}${source.missing_fields ? `<br>${esc(source.missing_fields)}` : ''}</span></li>`).join('');
    const snapshots = (data.snapshots || []).slice(0, 5).map((snap) => `
      <li><span><strong>${esc(snap.filename)}</strong></span><span>${esc(snap.created_at.replace('T', ' ').slice(0, 19))} · ${fmtBytes(snap.size_bytes)} · ${esc(snap.reason)}</span></li>`).join('');
    openModal({
      title: '本地数据管理', eyebrow: '离线 · 仅 127.0.0.1 · 不接真实账号', wide: true,
      body: `
        <div class="data-current">
          <div>
            <strong>当前空间：${isDemo ? '演示数据（虚构样例）' : '个人记录'}</strong>
            <p>${isDemo
              ? '演示空间使用固定演示日 2026-10-16，记录和反馈都是虚构样例，与个人库分开存放。你可以在这里修改它，不影响个人记录。'
              : '个人空间默认使用北京时间，数据保存在本机 %LOCALAPPDATA%\\EnduranceBoard\\personal。这里保存的计划、反馈、自评不会上传。'}</p>
          </div>
          <button type="button" class="btn btn-primary btn-small" data-action="switch-mode">${isDemo ? '切换到个人记录' : '查看演示数据'}</button>
        </div>
        <div class="data-section">
          <h3>本地计划交换</h3>
          <p>导入 Skill 生成的计划 JSON，先核对每堂课的变化，再确认写入。训练完成后按原有流程录入实际反馈，选择一周导出摘要，供下一次计划参考。</p>
          <div class="data-actions">
            <button type="button" class="btn btn-primary" data-action="pick-plan-file">导入训练计划 JSON</button>
            <button type="button" class="btn" data-action="open-week-summary">导出周摘要 JSON</button>
          </div>
          <p class="small-muted">摘要默认仅含训练数据；自评、详细力量记录及备注需要主动选择。仅保存在本机，不自动发送给任何 AI。</p>
        </div>
        <div class="data-section">
          <h3>备份与恢复</h3>
          <p>导出完整备份（schema v1）后可离线保存；恢复时选择备份 JSON，先预览新增、修改、重复与冲突，再确认事务写入。导入为<strong>合并模式</strong>：不会删除当前库中未出现在备份里的记录。需要干净恢复时，请先删除个人记录（会自动留快照），再导入备份。</p>
          <div class="data-actions">
            <button type="button" class="btn btn-primary" data-action="export-backup">导出完整备份 JSON</button>
            <button type="button" class="btn" data-action="pick-import-file">导入备份 / 迁移原型 JSON</button>
          </div>
          <p class="small-muted" style="margin-top:8px">导出文件包含个人训练、身体自评与档案，请私下保存。原型旧格式可独立迁移；旧版演示文件只能进入演示区，个人旧文件只能进入个人区，原始动作文字保留，重量/组次不会从文字猜测。</p>
        </div>
        <div class="data-section">
          <h3>自动安全快照</h3>
          <p>每次确认导入或删除/重置前，系统先用 SQLite 在线备份在本机 backups 目录留一份快照。主恢复方式是上面的导出 JSON；快照供误操作排查和手动恢复。</p>
          ${snapshots ? `<ul class="data-list">${snapshots}</ul>` : '<p class="small-muted">当前空间还没有快照。</p>'}
        </div>
        <div class="data-section">
          <h3>数据来源</h3>
          <ul class="data-list">${sourceRows || '<li>暂无来源记录</li>'}</ul>
          <p class="small-muted" style="margin-top:8px">设备中心（高驰 / 佳明）属于后续阶段；当前只显示来源与缺失字段，不连接真实账号、不读取真实手表。</p>
        </div>
        <div class="danger-zone">
          <h3>${isDemo ? '重置演示数据' : '删除个人记录'}</h3>
          <p>${isDemo ? '清空当前演示空间的修改并恢复虚构样例，需要二次确认；个人记录不受影响。' : '删除本机的计划、反馈、身体自评、档案和来源，需要输入二次确认文字；删除前自动保留快照。'}</p>
          <button type="button" class="btn btn-danger" data-action="open-reset">${isDemo ? '重置演示数据…' : '删除个人记录…'}</button>
        </div>`,
    });
  }

  function openExportConfirm() {
    const isDemo = state.mode === 'demo';
    openModal({
      title: '导出完整备份', eyebrow: '导出前请确认', narrow: true,
      body: `
        <div class="notice warn"><strong>文件包含个人信息。</strong> 新备份包含：${isDemo ? '虚构演示' : '你的'}训练目标与档案、全部计划版本、训练反馈（含 RPE、热身感受、备注）、身体自评和来源同步信息。请保存在只有你能访问的位置，不要直接发到公开群聊或仓库。</div>
        <p class="modal-intro" style="margin-top:12px">文件名：endurance-${esc(state.mode)}-${esc(state.data.today)}.json（UTF-8 JSON，schema v1）。导出不会上传，也不会清空当前记录。</p>
        <div class="form-actions">
          <button type="button" class="btn" data-action="close-modal">取消</button>
          <button type="button" class="btn btn-primary" data-action="confirm-export">继续导出</button>
        </div>`,
    });
  }

  async function downloadExport(button) {
    if (button) button.disabled = true;
    try {
      if (!state.csrf) await fetchSession();
      const response = await apiPost('/api/export', { mode: state.mode }, 'response');
      const blob = await response.blob();
      const disposition = response.headers.get('Content-Disposition') || '';
      const match = disposition.match(/filename="([^"]+)"/);
      const filename = match ? match[1] : `endurance-${state.mode}-${state.data.today}.json`;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      closeModal();
      showToast(`备份已导出：${filename}。请私下保存。`);
    } catch (error) {
      if (button) button.disabled = false;
      throw error;
    }
  }

  function openWeekSummary() {
    openModal({
      title: '导出周摘要', eyebrow: '本地计划交换 · 周一至周日', wide: true,
      body: `
        <div class="form-section">
          <label for="summary-date">选择周内任意日期</label>
          <input id="summary-date" type="date" value="${esc(state.selectedDate || state.data.today)}" required>
          <p class="small-muted">始终导出所选日期所在自然周；统计口径与看板一致。</p>
        </div>
        <div class="form-section exchange-fields">
          <strong>选择详细字段（总计始终导出）</strong>
          <label><input type="checkbox" name="summary-field" value="training" checked> 训练计划和实际反馈</label>
          <label><input type="checkbox" name="summary-field" value="strength"> 力量动作、组次、重量</label>
          <label><input type="checkbox" name="summary-field" value="checkins"> 睡眠、精力与身体自评</label>
          <label><input type="checkbox" name="summary-field" value="notes"> 自由文本备注（可能含个人信息）</label>
          <label><input type="checkbox" name="summary-field" value="sources"> 数据来源状态</label>
        </div>
        <div class="notice warn">请先检查导出的 JSON，再自行决定是否交给 Skill。摘要不含完整个人档案或设备凭据；已选内容仍可能属于个人敏感信息。</div>
        <div class="form-actions">
          <button type="button" class="btn" data-action="close-modal">取消</button>
          <button type="button" class="btn btn-primary" data-action="confirm-week-summary">确认导出周摘要</button>
        </div>`,
    });
  }

  async function downloadWeekSummary(button) {
    const date = document.getElementById('summary-date');
    if (!date.reportValidity()) return;
    const fields = Array.from(document.querySelectorAll('input[name="summary-field"]:checked'), e => e.value);
    button.disabled = true;
    try {
      const response = await apiPost('/api/export/week-summary', {mode: state.mode, date: date.value, fields}, 'response');
      const blob = await response.blob();
      const match = (response.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/);
      const filename = match ? match[1] : 'endurance-week.json';
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      closeModal();
      showToast('周摘要已导出，请核对后私下保存。');
    } catch (error) {
      button.disabled = false;
      throw error;
    }
  }

  async function handleImportFile(file) {
    let payload;
    try {
      if (file.size > 8 * 1024 * 1024) throw new Error('文件超过 8 MB，看板无法导入。');
      const text = await file.text();
      payload = JSON.parse(text);
      const isPlan = payload?.kind === 'endurance-board-plan';
      if (fileInput.dataset.importKind === 'plan' && !isPlan) throw new Error('请选择训练计划交换 JSON。');
      if (fileInput.dataset.importKind === 'backup' && isPlan) throw new Error('请通过“导入训练计划 JSON”选择此文件。');
    } catch (error) {
      showErrorModal('无法读取这个文件', error.message.includes('JSON') ? '文件不是有效的 JSON，请确认选择的是看板导出的 .json 文件。' : error.message);
      return;
    }
    try {
      const preview = await apiPost('/api/import/preview', { mode: state.mode, payload, filename: file.name });
      state.pendingImport = { preview, filename: file.name };
      openImportPreview(preview);
    } catch (error) {
      showErrorModal('无法导入这个文件', error.message);
    }
  }

  function planExchangeDetails(plan) {
    if (!plan) return '<p>无原计划</p>';
    const blocks = (plan.blocks || []).map(block => {
      const part = {warmup: '热身', main: '主课', cooldown: '放松'}[block.part] || block.part;
      const exercises = (block.exercises || []).map(ex => `<li>${esc(ex.name)} · ${ex.sets ?? '—'} 组 × ${ex.reps ?? '—'} 次 · ${ex.kg == null ? '重量待定' : esc(ex.kg) + ' kg'}（${ex.load_mode === 'per_side' ? '单侧' : '合计'}） · RIR ${ex.rir ?? '—'} · 间歇 ${ex.rest_sec ?? '—'} 秒${ex.notes ? ` · ${esc(ex.notes)}` : ''}</li>`).join('');
      return `<div class="exchange-block"><strong>${esc(part)} · ${block.minutes ?? '—'} 分钟</strong><p>${esc(block.notes || '')}</p>${exercises ? `<ul>${exercises}</ul>` : ''}</div>`;
    }).join('');
    return `<strong>${esc(plan.title)}</strong><p>${esc(plan.date)} · ${esc(plan.time || '未指定时间')} · ${esc({strength:'力量',run:'跑步',cross:'交叉训练',rest:'休息'}[plan.type] || plan.type)} · ${plan.minutes} 分钟 · v${plan.revision}</p>
      ${plan.purpose ? `<p>目的：${esc(plan.purpose)}</p>` : ''}${plan.change_reason ? `<p>修改原因：${esc(plan.change_reason)}</p>` : ''}${blocks}
      <details><summary>技术字段（JSON）</summary><pre>${esc(JSON.stringify(plan, null, 2))}</pre></details>`;
  }

  function openImportPreview(preview) {
    const s = preview.summary;
    const isPlan = preview.kind === 'plan';
    const important = preview.items.filter((item) => item.change !== 'duplicate').slice(0, isPlan ? 200 : 32);
    const list = important.map((item) => {
      const [label, cls] = CHANGE_META[item.change] || ['记录', 'pill-gray'];
      return `<li class="preview-item">${pill(label, cls)}<div class="preview-item-copy"><strong>${esc(item.label)}</strong>${item.note ? `<small>${esc(item.note)}</small>` : ''}${isPlan ? `<details class="exchange-diff" ${item.change === 'modified' ? 'open' : ''}><summary>查看计划前后明细</summary><div class="exchange-pair"><div><small>原计划</small>${planExchangeDetails(item.before)}</div><div><small>导入后</small>${planExchangeDetails(item.after)}</div></div></details>` : ''}</div></li>`;
    }).join('');
    let message;
    if (s.conflict > 0) {
      message = `<div class="notice danger"><strong>发现 ${s.conflict} 个冲突。</strong> 冲突没有写入；请先核对文件来源、相同 ID 的记录内容，或先在空白空间恢复备份后再导入。存在冲突时不能确认导入。</div>`;
    } else if (s.new + s.modified === 0) {
      message = `<div class="notice">没有需要写入的变化：全部记录都已存在且内容相同。重复导入不会增加计划、活动或训练量。</div>`;
    } else {
      message = `<div class="notice">确认后会在一个 SQLite 事务内写入新增与修改记录；写入前自动创建本机安全快照。若任一步失败会整体回滚。导入不会删除未出现在备份中的现有记录。</div>`;
    }
    openModal({
      title: '导入预览', eyebrow: `${preview.mode === 'demo' ? '演示区' : '个人区'} · ${preview.source_hint || '本地 JSON'}`, wide: true,
      body: `
        <p class="modal-intro">文件类型：${isPlan ? '训练计划交换 v1' : preview.kind === 'legacy' ? '原型旧版 JSON 迁移' : '完整备份 v1'}。请先核对以下数量与明细，再决定是否写入；预览本身不改记录。</p>
        <div class="summary-grid">
          <div class="summary-stat new"><small>新增</small><strong>${s.new}</strong></div>
          <div class="summary-stat modified"><small>修改</small><strong>${s.modified}</strong></div>
          <div class="summary-stat duplicate"><small>重复</small><strong>${s.duplicate}</strong></div>
          <div class="summary-stat conflict"><small>冲突</small><strong>${s.conflict}</strong></div>
        </div>
        ${message}
        ${list ? `<div class="form-section"><div class="form-section-title"><span>将发生变化的内容</span><small>${isPlan ? "全部变化" : "最多显示 32 项"}</small></div><ul class="preview-list">${list}</ul>${preview.items_truncated ? '<p class="preview-more">明细较多，仅显示前一部分；数量统计包含全部记录。</p>' : ''}</div>` : ''}
        <div class="form-error" data-form-error role="alert"></div>
        <div class="form-actions">
          <button type="button" class="btn" data-action="discard-preview" data-preview-id="${esc(preview.preview_id)}">取消</button>
          <button type="button" class="btn btn-primary" data-action="confirm-import" data-preview-id="${esc(preview.preview_id)}"${preview.can_confirm ? '' : ' disabled'}>${s.conflict > 0 ? '有冲突，无法导入' : preview.can_confirm ? `确认导入 ${s.new + s.modified} 项变化` : '无需导入'}</button>
        </div>`,
    });
  }

  async function confirmImport(button) {
    const previewId = button.dataset.previewId;
    button.disabled = true;
    const original = button.textContent;
    button.textContent = '导入中…';
    try {
      const result = await apiPost('/api/import/confirm', { mode: state.mode, preview_id: previewId });
      closeModal();
      await loadState();
      render();
      showToast(result.applied > 0 ? `已导入 ${result.applied} 项变化；导入前快照已保留` : '没有需要写入的变化');
    } catch (error) {
      button.disabled = false;
      button.textContent = original;
      throw error;
    }
  }

  function openResetConfirm() {
    const isDemo = state.mode === 'demo';
    const phrase = isDemo ? '重置演示' : '删除个人记录';
    openModal({
      title: isDemo ? '重置演示数据' : '删除个人记录', eyebrow: '二次确认', narrow: true,
      body: `
        <div class="notice danger"><strong>${isDemo ? '恢复虚构演示样例' : '删除后不会自动恢复'}。</strong> ${isDemo
          ? '演示空间中的修改、反馈和导入记录会被重置为固定样例；个人记录不受影响。'
          : '个人空间中的档案、全部计划版本、反馈、自评、来源和导入预览会从个人库删除。删除前会自动保存本机 SQLite 安全快照；你仍然可以用之前导出的完整备份重新导入。'}</div>
        <form data-form="reset" novalidate style="margin-top:14px">
          <label class="field"><span>请输入“${phrase}”以确认</span><input name="confirmation" autocomplete="off" placeholder="${phrase}"><span class="hint">不匹配时服务端会拒绝操作，不会删除任何记录。</span></label>
          <div class="form-error" data-form-error role="alert"></div>
          <div class="form-actions">
            <button type="button" class="btn" data-action="close-modal">取消</button>
            <button type="submit" class="btn btn-danger-solid">${isDemo ? '确认重置演示' : '确认删除个人记录'}</button>
          </div>
        </form>`,
    });
    modal.querySelector('input[name="confirmation"]')?.focus({ preventScroll: true });
  }

  async function submitReset(form) {
    const fd = new FormData(form);
    const result = await apiPost('/api/reset', { mode: state.mode, confirmation: fd.get('confirmation') || '' });
    closeModal();
    state.selectedDate = null;
    state.focusId = null;
    state.tab = 0;
    await loadState();
    render();
    showToast(state.mode === 'demo' ? '演示数据已重置，个人记录未改动' : '个人记录已删除；自动安全快照已保留');
  }

  // --------------------------------------------------------------- event wiring
  async function handleAction(action, element) {
    switch (action) {
      case 'retry-load':
        await boot();
        return;
      case 'set-tab': {
        const tab = Number(element.dataset.tab);
        state.tab = tab;
        if (tab === 0) {
          state.selectedDate = state.data.today;
          state.focusId = null;
          await loadState();
        }
        render();
        scrollPageTop();
        return;
      }
      case 'view-review':
        state.tab = 2;
        render();
        scrollPageTop();
        return;
      case 'focus-plan':
        if (element.dataset.planId) {
          state.focusId = element.dataset.planId;
          render();
          const tab = document.querySelector('.session-tab.active');
          tab?.focus({ preventScroll: true });
        }
        return;
      case 'pick-date':
        await goToDate(element.dataset.date, { stayTab: true });
        if (state.tab === 0) {
          document.querySelector('.page-heading')?.scrollIntoView({ block: 'start', behavior: 'smooth' });
        }
        return;
      case 'prev-week':
        await goToDate(addDays(state.selectedDate, -7), { stayTab: true });
        return;
      case 'next-week':
        await goToDate(addDays(state.selectedDate, 7), { stayTab: true });
        return;
      case 'this-week': {
        const currentWeek = mondayOf(state.data.today);
        const shownWeek = mondayOf(state.selectedDate);
        if (state.tab === 1 && monthOf(state.selectedDate) !== monthOf(state.data.today)) {
          await goToDate(state.data.today, { stayTab: true });
        } else if (shownWeek !== currentWeek || state.selectedDate !== state.data.today) {
          await goToDate(state.data.today, { stayTab: true });
        }
        return;
      }
      case 'prev-month':
        await goToDate(shiftMonth(state.selectedDate, -1), { stayTab: true });
        return;
      case 'next-month':
        await goToDate(shiftMonth(state.selectedDate, 1), { stayTab: true });
        return;
      case 'close-modal':
        closeModal();
        return;
      case 'open-profile':
        openProfileForm();
        return;
      case 'open-data':
        openDataModal();
        return;
      case 'switch-mode':
        await switchMode();
        return;
      case 'open-plan-form':
        openPlanForm({ planId: element.dataset.planId || null, date: element.dataset.date || null });
        return;
      case 'open-detail':
        openPlanDetail(element.dataset.planId);
        return;
      case 'open-feedback':
        openFeedback({
          planId: element.dataset.planId || null, activityId: element.dataset.activityId || null,
          date: element.dataset.date || null,
        });
        return;
      case 'open-checkin':
        openCheckinForm(element.dataset.date || state.selectedDate);
        return;
      case 'open-adapt':
        openAdaptModal(element.dataset.planId);
        return;
      case 'move-plan':
        openMoveForm(element.dataset.planId);
        return;
      case 'add-plan-exercise': {
        const list = modal.querySelector('#plan-exercise-list');
        if (list) {
          list.insertAdjacentHTML('beforeend', exercisePlanRow());
          list.lastElementChild?.querySelector('input')?.focus();
        }
        return;
      }
      case 'add-actual-exercise': {
        const list = modal.querySelector('#actual-exercise-list');
        if (list) {
          list.insertAdjacentHTML('beforeend', actualExerciseRow());
          list.lastElementChild?.querySelector('input')?.focus();
        }
        return;
      }
      case 'remove-row': {
        const row = element.closest('[data-plan-ex-row], [data-actual-row]');
        row?.remove();
        return;
      }
      case 'export-backup':
        openExportConfirm();
        return;
      case 'confirm-export':
        await downloadExport(element);
        return;
      case 'open-week-summary':
        openWeekSummary();
        return;
      case 'confirm-week-summary':
        await downloadWeekSummary(element);
        return;
      case 'discard-preview':
        await apiPost('/api/import/discard', {mode: state.mode, preview_id: element.dataset.previewId});
        closeModal();
        return;
      case 'pick-plan-file':
      case 'pick-import-file':
        fileInput.dataset.importKind = element.dataset.action === 'pick-plan-file' ? 'plan' : 'backup';
        fileInput.value = '';
        fileInput.click();
        return;
      case 'confirm-import':
        await confirmImport(element);
        return;
      case 'open-reset':
        openResetConfirm();
        return;
      default:
        return;
    }
  }

  document.addEventListener('click', async (event) => {
    const target = event.target.closest('[data-action]');
    if (!target || target.disabled) return;
    event.preventDefault();
    try {
      await handleAction(target.dataset.action, target);
    } catch (error) {
      showError(error);
    }
  });

  document.addEventListener('change', (event) => {
    const target = event.target;
    if (target.matches('#plan-form select[name="type"]')) {
      togglePlanTypeFields(target.form);
    }
    if (target.matches('#activity-form select[name="status"]')) {
      handleActivityStatusChange(target);
    }
  });

  document.addEventListener('submit', async (event) => {
    const form = event.target.closest('form[data-form]');
    if (!form) return;
    event.preventDefault();
    if (form.dataset.busy === '1') return;
    setFormBusy(form, true);
    try {
      switch (form.dataset.form) {
        case 'profile': await submitProfile(form); break;
        case 'plan': await submitPlan(form); break;
        case 'activity': await submitActivity(form); break;
        case 'checkin': await submitCheckin(form); break;
        case 'move': await submitMove(form); break;
        case 'reset': await submitReset(form); break;
        default: break;
      }
    } catch (error) {
      showFormError(form, error);
    } finally {
      if (document.contains(form)) setFormBusy(form, false);
    }
  });

  fileInput.addEventListener('change', async () => {
    const file = fileInput.files?.[0];
    if (!file) return;
    try {
      await handleImportFile(file);
    } catch (error) {
      showError(error);
    } finally {
      // Allow re-selecting the same backup (for example after fixing a conflict).
      fileInput.value = '';
    }
  });

  async function boot() {
    try {
      await fetchSession();
      await loadState();
      render();
    } catch (error) {
      renderLoadingError(error);
    }
  }

  boot();
})();
