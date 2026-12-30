/* 求职工作台 · 岗位详情脚本（无依赖） */
(function () {
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const config = { statuses: [], verdicts: [], capture_token: '' };
  const AI_KIND_LABELS = { report: '岗位评估', resume: '定制简历', greeting: '开场白', interview: '面试准备' };
  let job = null;
  let aiConfig = null;
  let aiBusy = false;
  let evidence = null;
  let evidenceSeq = 0;
  let trashBusy = false;
  let trashDone = false;
  let trashOpener = null;

  const esc = (value) =>
    String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
    ));

  function toast(msg, ms) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove('show'), ms || 2400);
  }

  async function copyText(text, btn) {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch (err) { /* fall through */ }
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand('copy');
        ta.remove();
      } catch (err) { /* ignore */ }
    }
    if (ok) {
      if (btn) {
        const old = btn.textContent;
        btn.textContent = '已复制 ●';
        btn.classList.add('copied');
        clearTimeout(btn._copyTimer);
        btn._copyTimer = setTimeout(() => {
          btn.textContent = old;
          btn.classList.remove('copied');
        }, 1500);
      }
      toast('已复制到剪贴板');
    } else {
      toast('复制失败 — 请手动选中文字后复制');
    }
  }

  function shortTime(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(iso || '');
    return m ? m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5] : (iso || '').slice(0, 16);
  }

  function fillSelects() {
    const st = $('#ef-status');
    st.innerHTML = (config.statuses || []).map((s) =>
      '<option value="' + esc(s) + '">' + esc(s) + '</option>').join('');
    const vd = $('#ef-verdict');
    vd.innerHTML = '<option value="">— 还没判断 —</option>' + (config.verdicts || []).map((v) =>
      '<option value="' + esc(v) + '">' + esc(v) + '</option>').join('');
  }

  function fillForm() {
    const form = $('#job-form');
    ['title', 'company', 'location', 'salary', 'source', 'url', 'posted_at', 'notes'].forEach((k) => {
      form.elements[k].value = job[k] == null ? '' : String(job[k]);
    });
    form.elements.score.value = job.score == null ? '' : String(job.score);
    form.elements.status.value = job.status || '待评估';
    form.elements.verdict.value = job.verdict || '';
    form.elements.tags.value = (job.tags || []).join(', ');
    form.elements.rule_override.checked = !!job.rule_override;
  }

  function renderAiControls() {
    const pill = $('#ai-job-pill');
    if (!pill) return;
    const cfg = aiConfig || {};
    const btns = Array.from(document.querySelectorAll('[data-ai-kind]'));
    const hint = $('#ai-job-hint');
    if (!cfg.configured) {
      pill.textContent = '未配置模型';
      pill.className = 'pill ai-pill warn';
      btns.forEach((b) => { b.disabled = true; });
      if (hint) hint.textContent = '还没有配置模型。先到右上角「AI 设置」填 Base URL、模型 ID（需要 Key 的服务再填 API Key），保存后回到这里。';
      return;
    }
    pill.textContent = '已配置 · ' + (cfg.model || '模型');
    pill.className = 'pill ai-pill ok';
    btns.forEach((b) => {
      b.disabled = aiBusy || (b.dataset.aiKind === 'resume' && !cfg.master_resume_ready);
    });
    if (hint) {
      hint.textContent = !cfg.master_resume_ready
        ? '还没有设置当前在线简历：「AI 定制简历」暂时被锁定。到「简历库」上传并设为当前后可用；岗位评估、开场白、面试准备可以先做。'
        : '「AI 定制简历」会用当前在线简历' + (cfg.master_resume_name ? '「' + cfg.master_resume_name + '」' : '')
          + '；只把当前岗位的资料发给你配置的模型，生成写回本页，不会自动投递。请核对后再用。';
    }
  }

  function showAiMessage(html, tone) {
    const box = $('#ai-job-message');
    if (!box) return;
    box.innerHTML = html;
    box.className = 'ai-job-message' + (tone ? ' ' + tone : '');
    box.hidden = false;
  }

  async function runAi(kind, btn) {
    if (aiBusy || !job) return;
    if (!aiConfig || !aiConfig.configured) {
      toast('先到「AI 设置」配置 Base URL、模型 ID（需要 Key 的服务再填 API Key）', 4000);
      return;
    }
    if (kind === 'resume' && !aiConfig.master_resume_ready) {
      toast('还没有当前在线简历，先去「简历库」上传并设为当前', 4000);
      return;
    }
    const label = AI_KIND_LABELS[kind] || kind;
    aiBusy = true;
    const oldText = btn.textContent;
    btn.textContent = 'AI 正在写…';
    renderAiControls();
    showAiMessage(
      '<b>AI 正在写「' + esc(label) + '」…</b> <span id="ai-stream-phase">正在连接模型…</span>' +
      '<pre class="ai-stream-text" id="ai-stream-text" hidden></pre>' +
      '<div class="note">这条消息不会自动消失；文字会边生成边显示，完成后才会写回对应卡片。</div>', '');
    const t0 = Date.now();
    const phase = $('#ai-stream-phase');
    const streamPre = $('#ai-stream-text');
    try {
      const res = await fetch('/api/ai/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': config.capture_token || '' },
        body: JSON.stringify({ id: job.id, kind: kind }),
      });
      const ctype = (res.headers.get('content-type') || '').toLowerCase();
      if (!res.ok || ctype.indexOf('text/event-stream') < 0) {
        let data = null;
        try { data = await res.json(); } catch (err) { /* ignore */ }
        throw new Error((data && data.error) || ('AI 调用失败（HTTP ' + res.status + '）'));
      }
      if (!res.body || !res.body.getReader) throw new Error('这个浏览器不支持流式读取，请用新版 Chrome / Edge。');

      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let streamText = '';
      let finished = null;
      let failed = null;

      const handleBlock = (block) => {
        const payload = block.split('\n')
          .filter((line) => line.indexOf('data:') === 0)
          .map((line) => line.slice(5).trim())
          .join('\n');
        if (!payload) return;
        let ev = null;
        try { ev = JSON.parse(payload); } catch (err) { return; }
        if (!ev || typeof ev !== 'object') return;
        if (ev.type === 'start') {
          if (phase) phase.textContent = '已连接模型 · 开始生成…';
        } else if (ev.type === 'delta') {
          streamText += ev.text || '';
          if (streamPre) {
            streamPre.hidden = false;
            streamPre.textContent = streamText;
            streamPre.scrollTop = streamPre.scrollHeight;
          }
          if (phase) {
            phase.textContent = '正在生成 · 已收到 ' + streamText.length + ' 字 · ' +
              Math.max(0, Math.round((Date.now() - t0) / 1000)) + ' 秒';
          }
        } else if (ev.type === 'done') {
          finished = ev;
        } else if (ev.type === 'error') {
          failed = new Error(ev.error || 'AI 调用失败');
        }
      };

      for (;;) {
        const chunk = await reader.read();
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true });
        let idx = buffer.indexOf('\n\n');
        while (idx >= 0) {
          handleBlock(buffer.slice(0, idx));
          buffer = buffer.slice(idx + 2);
          idx = buffer.indexOf('\n\n');
        }
      }
      buffer += decoder.decode();
      if (buffer.trim()) handleBlock(buffer);
      if (failed) throw failed;
      if (!finished) throw new Error('流式连接结束了，但没有收到完成信号。请重试。');
      const data = finished;
      if (data.job) job = data.job;
      render();
      let msg = '<b>已写回' + esc(label) + '。</b>';
      if (kind === 'report' && data.meta && data.meta.score != null) {
        msg += ' 评分 ' + esc(data.meta.score) + '，结论 ' + esc(data.meta.verdict || '—') + '。';
      } else if (kind === 'resume') {
        msg += ' 已生成 Markdown + HTML，旧 PDF 已清掉；要投递的话请在「定制简历」卡片重新导出 PDF。';
      } else if (kind === 'greeting') {
        msg += ' 请核对后再复制到 BOSS。';
      } else if (kind === 'interview') {
        msg += ' 请对照事实底稿核对每一道题的依据。';
      }
      const warnings = data.warnings || [];
      if (warnings.length) {
        msg += '<ul>' + warnings.map((w) => '<li>' + esc(w) + '</li>').join('') + '</ul>';
      }
      msg += '<br><span class="note">AI 写的只是草稿，数字和经历必须再核对。模型：' +
        esc(data.model || '') + ' · 用时 ' + ((data.latency_ms || 0) / 1000).toFixed(1) + ' 秒。</span>';
      showAiMessage(msg, warnings.length ? '' : 'ok');
      toast('AI 已写回' + label);
    } catch (err) {
      showAiMessage('<b>AI 没写成：</b>' + esc(err.message || err) +
        '<br>检查「AI 设置」里的 Base URL / 模型 ID / Key，或稍后重试。已经写好的内容没有被改动。' +
        '<div class="ai-job-actions"><button class="btn btn-small" type="button" data-ai-retry="' + esc(kind) + '">重试这次生成</button></div>', 'bad');
      toast('AI 调用失败：' + (err.message || err), 4000);
    } finally {
      aiBusy = false;
      btn.textContent = oldText;
      renderAiControls();
    }
  }

  async function fetchFullJd(btn) {
    if (!job || btn.disabled) return;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '正在打开 BOSS 详情页…';
    try {
      const res = await fetch('/api/jobs/' + encodeURIComponent(job.id) + '/fetch-jd', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': config.capture_token || '' },
        body: '{}',
      });
      let data = null;
      try { data = await res.json(); } catch (err) { /* ignore */ }
      if (!res.ok || !data || !data.ok) {
        throw new Error((data && data.error) || ('补全 JD 失败（HTTP ' + res.status + '）'));
      }
      if (data.job) job = data.job;
      render();
      // JD 长度可能变了：重新读一次已保存的证据分析，让「分析可能已过期」的提示及时出现（只读，不调用 AI）
      loadEvidence();
      const jdCard = $('#jd-card');
      if (jdCard) jdCard.open = true;
      showAiMessage('<b>已从 BOSS 补全完整 JD。</b> 现在可以用「AI 岗位评估」按完整 JD 再判断一次。', 'ok');
      toast('完整 JD 已补全');
    } catch (err) {
      showAiMessage('<b>补全完整 JD 失败：</b>' + esc(err.message || err), 'bad');
      toast((err.message || String(err)), 5000);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  function fileUrl(kind, ext) {
    return '/api/file/' + encodeURIComponent(job.id) + '/' + kind + '.' + ext;
  }

  function renderHead() {
    document.title = (job.title || '岗位详情') + ' · 油墩子求职工作台';
    $('#head-source').textContent = job.source || '手动录入';
    $('#head-id').textContent = 'ID ' + job.id;
    $('#head-title').textContent = job.title || '未命名岗位';
    const bits = [job.company, job.location, job.salary].filter(Boolean);
    if (job.posted_at) bits.push('发布 ' + job.posted_at);
    $('#head-meta').textContent = bits.length ? bits.join(' · ') : '公司 / 地点 / 薪资待补 — 可以在下面的表单里补';

    const link = $('#head-link');
    if (/^https?:\/\//i.test(job.url || '')) {
      link.href = job.url;
      link.title = job.url;
      link.hidden = false;
    } else {
      link.hidden = true;
    }

    const status = job.status || '待评估';
    const hs = $('#head-status');
    hs.textContent = status;
    hs.dataset.status = status;
    hs.hidden = false;

    const scoreEl = $('#head-score');
    if (job.score == null) {
      scoreEl.hidden = true;
    } else {
      scoreEl.hidden = false;
      scoreEl.innerHTML = '<span class="head-score-label">原岗位评估分</span>' +
        '<span class="head-score-main">' + esc(job.score) + '<small>分' + (job.verdict ? ' · ' + esc(job.verdict) : '') + '</small></span>';
      scoreEl.title = ((job.jd_quality && job.jd_quality.label) || '') +
        ' · 此分数可手动填写，也可能由岗位评估回写；与「岗位在找什么」的证据重算分不是同一口径。';
    }

    const q = job.jd_quality || {};
    const jdWarn = $('#jd-warning');
    if (jdWarn) {
      const bad = q.level && q.level !== 'ok';
      jdWarn.hidden = !bad;
      if (bad) {
        const note = q.level === 'not_job'
          ? ['这看起来不是岗位详情页', '链接是招聘首页 / 搜索页，不是具体岗位；请删除这条，或从岗位详情页重新采集后再评估。']
          : q.level === 'empty'
            ? ['还没有 JD 正文', '没有 JD 正文，AI 评估 / 证据评分没有依据。先补全完整 JD 再判断。']
            : ['这份 JD 可能不完整', '当前 JD 只有 ' + (q.chars || 0) + ' 字，像只有职位标题；现在的分数 / 结论不能当完整评估。先补全完整 JD，再重新点「AI 岗位评估」。'];
        $('#jd-warning-title').textContent = note[0];
        $('#jd-warning-text').textContent = note[1];
        const warnBtn = $('#jd-warning-btn');
        if (warnBtn) warnBtn.hidden = !/zhipin\.com\/job_detail\//.test(job.url || '');
      }
    }

    const fs = $('#form-status');
    fs.textContent = status;
    fs.dataset.status = status;
    fs.hidden = false;
  }

  function renderArtifacts() {
    const reportMd = (job.report_md || '').trim();
    if (reportMd) {
      $('#report-body').innerHTML = job.report_html || '<div class="placeholder">报告内容为空</div>';
      $('#report-tools').innerHTML =
        '<a class="linklike" href="' + fileUrl('report', 'md') + '" target="_blank" rel="noopener">原始 md ↗</a>';
    } else {
      $('#report-body').innerHTML =
        '<div class="placeholder">还没有评估报告。<br>点上方「AI 岗位评估」生成；它会读 JD、求职画像和事实底稿，把结果写回这里。</div>';
      $('#report-tools').innerHTML = '';
    }

    const resumeMd = (job.resume_md || '').trim();
    if (resumeMd) {
      $('#resume-body').innerHTML = job.resume_html || '<div class="placeholder">简历内容为空</div>';
      const tools = [];
      if (job.has_resume_pdf) {
        tools.push('<a class="btn btn-small btn-primary" href="' + fileUrl('resume', 'pdf') +
          '" target="_blank" rel="noopener">下载 PDF</a>');
      }
      tools.push('<a class="btn btn-small" href="' + fileUrl('resume', 'html') +
        '" target="_blank" rel="noopener">新窗口 / 打印</a>');
      tools.push('<a class="linklike" href="' + fileUrl('resume', 'md') +
        '" target="_blank" rel="noopener">原始 md ↗</a>');
      $('#resume-tools').innerHTML = tools.join('');
    } else {
      $('#resume-body').innerHTML =
        '<div class="placeholder">还没有定制简历。<br>点上方「AI 定制简历」生成；它只会用当前在线简历和事实底稿里的事实，不会替你编数字。</div>';
      $('#resume-tools').innerHTML = '';
    }

    const greetingMd = (job.greeting_md || '').trim();
    if (greetingMd) {
      $('#greeting-body').innerHTML = '<div class="greeting-box" id="greeting-text"></div>';
      $('#greeting-text').textContent = greetingMd;
      $('#greeting-tools').innerHTML =
        '<button class="copy-btn" type="button" data-copy-from="greeting-text">复制整段</button>' +
        '<a class="linklike" href="' + fileUrl('greeting', 'md') +
        '" target="_blank" rel="noopener">原始 md ↗</a>';
    } else {
      $('#greeting-body').innerHTML =
        '<div class="placeholder">还没有开场白。<br>点上方「AI 写开场白」生成。</div>';
      $('#greeting-tools').innerHTML = '';
    }

    const interviewMd = (job.interview_md || '').trim();
    if (interviewMd) {
      $('#interview-body').innerHTML = job.interview_html || '<div class="placeholder">面试准备内容为空</div>';
      $('#interview-tools').innerHTML =
        '<a class="linklike" href="' + fileUrl('interview', 'md') +
        '" target="_blank" rel="noopener">原始 md ↗</a>';
    } else {
      $('#interview-body').innerHTML =
        '<div class="placeholder">还没有面试准备。<br>点上方「AI 出面试准备」生成；它会读这份 JD、评估报告和你的面试故事库。<br><a class="linklike" href="/interview">先整理面试故事库 →</a></div>';
      $('#interview-tools').innerHTML = '';
    }
  }

  function renderPrefilter() {
    const scr = job.screen || { decision: 'pass', reasons: [], warnings: [], hits: [] };
    const decision = scr.decision || 'pass';
    const reasons = scr.reasons || [];
    const warnings = scr.warnings || [];
    const hits = scr.hits || (job.prefilter && job.prefilter.hits) || [];
    const verdict = decision === 'exclude' ? ['bad', '已排除']
      : decision === 'review' ? ['review', '待确认'] : ['good', '粗筛通过'];
    let html = '<div class="screen-verdict ' + verdict[0] + '">' + verdict[1] + '</div>';
    if (scr.overridden) html += '<p class="note">你已手动放行这个岗位；下面是被忽略的规则提示。</p>';
    if (reasons.length) {
      html += '<ul class="warn-list">' + reasons.map((w) => '<li>' + esc(w) + '</li>').join('') + '</ul>';
    }
    if (warnings.length) {
      html += '<p class="note" style="margin:10px 0 6px">提醒（不一定排除）：</p>' +
        '<ul class="warn-list">' + warnings.map((w) => '<li>' + esc(w) + '</li>').join('') + '</ul>';
    }
    if (!reasons.length && !warnings.length) {
      html += '<ul class="warn-list ok"><li>城市 / 薪资 / 关键词的粗筛没有发现问题。</li></ul>';
    }
    if (hits.length) {
      html += '<div class="hit-chips">' + hits.map((h) => '<span class="tag teal">' + esc(h) + '</span>').join('') + '</div>';
    }
    const dups = job.dups || [];
    if (dups.length) {
      html += '<p class="dup-note">疑似重复：' + dups.map((id) =>
        '<a href="/job/' + encodeURIComponent(id) + '">' + esc(id) + '</a>').join('、') +
        '（只是提示，没有自动删）</p>';
    }
    html += '<p class="prefilter-dates">发布 ' + esc(job.posted_at || '未知') +
      ' · 首次采集 ' + esc(shortTime(job.first_seen_at) || '未知') +
      ' · 最近看到 ' + esc(shortTime(job.last_seen_at) || '未知') + '</p>';
    html += '<p class="note">规则在 profile/config.json（城市、薪资、排除词等）；上面表单勾选「人工放行」可以忽略规则。这只是粗筛，不代表值不值得投 — 结论看上面的评估报告。</p>';
    $('#prefilter-body').innerHTML = html;
  }

  function renderEvents() {
    const events = (job.events || []).slice().reverse();
    if (!events.length) {
      $('#events-list').innerHTML = '<li><span class="at">还没有记录。</span></li>';
      return;
    }
    $('#events-list').innerHTML = events.map((e) =>
      '<li><time datetime="' + esc(e.at) + '" title="' + esc(e.at) + '">' + esc(shortTime(e.at)) + '</time>' +
      '<span>' + esc(e.text) + '</span></li>').join('');
  }

  // -------------------------------------------------------------------------
  // 主列 · 证据对照（只读 GET /api/evidence?job=<id> 里已保存的 assessment）
  // 这里不触发任何 AI 调用、不写任何东西；读取失败只影响这张卡，不影响旧详情。
  // 评分 / 结论取 computed（本地规则重算），引文只在 *_verified === true 时展示。
  // -------------------------------------------------------------------------
  const EV_STATUS = {
    met: { label: '已满足', tone: 'met' },
    partial: { label: '部分满足', tone: 'partial' },
    missing: { label: '未满足', tone: 'missing' },
    unknown: { label: '未知', tone: 'unknown' },
  };
  const EV_GATE = {
    pass: { label: '通过', tone: 'pass' },
    fail: { label: '未通过', tone: 'fail' },
    unknown: { label: '未知', tone: 'unknown' },
  };
  const EV_FILE_KIND = { jd: '岗位 JD', facts: '事实底稿', resume: '当前在线简历', report: '已有评估报告' };
  const EV_VERDICT_LEVEL = { '强烈推荐': 'good', '推荐': 'good', '可尝试': 'mid', '机会小': 'low', '不建议': 'low' };
  const EV_REQ_FOLD = 5;

  function evidenceUrl() {
    return '/evidence?job=' + encodeURIComponent(job ? job.id : '');
  }

  function evText(value) {
    return typeof value === 'string' ? value.trim() : '';
  }

  function evNumber(value) {
    return (typeof value === 'number' && isFinite(value)) ? value : null;
  }

  function evTime(value) {
    const s = String(value || '');
    const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(s);
    return m ? m[1] + '-' + m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5] : s.slice(0, 16);
  }

  // 把一条已保存的要求整理成可展示的安全视图：
  // - met / partial 必须有「已核对」的原文证据，否则降为 unknown（待核对），不计入得分；
  // - 未通过原文核对的 JD 引文 / 证据一律不展示成结论依据。
  // - 缺少 text / requirement 时，未核对的 JD 引文也不能拿来顶替要求标题。
  function evReqView(req) {
    const r = (req && typeof req === 'object') ? req : {};
    const invalidStatus = !Object.prototype.hasOwnProperty.call(EV_STATUS, r.status);
    const raw = invalidStatus ? 'unknown' : r.status;
    const evidenceRaw = evText(r.evidence);
    const jdRaw = evText(r.jd_quote);
    const evidenceOk = r.evidence_verified === true && evidenceRaw !== '';
    const jdOk = r.jd_quote_verified === true && jdRaw !== '';
    const unverified = (raw === 'met' || raw === 'partial') && !evidenceOk;
    return {
      raw: raw,
      status: unverified ? 'unknown' : raw,
      badge: unverified ? '待核对' : (EV_STATUS[raw] || EV_STATUS.unknown).label,
      text: evText(r.text) || evText(r.requirement) || (jdOk ? jdRaw : '') || '（这条要求没有文字描述）',
      kind: evText(r.kind),
      weight: evNumber(r.weight),
      match: evNumber(r.match),
      jdQuote: jdOk ? jdRaw : '',
      jdDropped: !jdOk && jdRaw !== '',
      evidenceText: evidenceOk ? evidenceRaw : '',
      evidenceDropped: !evidenceOk && evidenceRaw !== '',
      unverified: unverified,
      invalidStatus: invalidStatus,
      reason: evText(r.reason),
      note: evText(r.note),
      source: evText(r.source),
    };
  }

  function evReqHtml(v, index, extra) {
    const st = EV_STATUS[v.status] || EV_STATUS.unknown;
    const meta = [];
    if (v.kind === 'must') meta.push('必须');
    else if (v.kind === 'nice') meta.push('加分');
    if (v.weight != null) meta.push('权重 ' + v.weight + ' / 5');
    if (v.status !== 'unknown' && v.match != null) meta.push('匹配度 ' + Math.round(v.match * 100) + '%');
    let h = '<article class="req-item' + (extra ? ' is-extra' : '') + '" data-status="' + st.tone + '"' + (extra ? ' hidden' : '') + '>';
    h += '<div class="req-index" aria-hidden="true">' + String(index + 1).padStart(2, '0') + '</div>';
    h += '<div class="req-main">';
    h += '<div class="req-top"><h4 class="req-text">' + esc(v.text) + '</h4><span class="req-badge">' + esc(v.badge) + '</span></div>';
    if (meta.length) h += '<p class="req-meta">' + esc(meta.join(' · ')) + '</p>';
    if (v.jdQuote) {
      h += '<div class="req-jdquote"><span class="req-label">JD 原句</span><span class="req-check">已在 JD 原文核对</span>' +
        '<p>“' + esc(v.jdQuote) + '”</p></div>';
    } else if (v.jdDropped) {
      h += '<p class="req-caution">模型引用了一句 JD，但未能在岗位原文里逐字匹配，已不采信。</p>';
    }
    if (v.evidenceText) {
      h += '<div class="req-evidence"><div><span class="req-label">你的证据</span><span class="req-check">已在资料原文核对</span></div>' +
        '<p class="req-quotep">“' + esc(v.evidenceText) + '”</p>' +
        (v.source ? '<p class="req-source">来源：' + esc(v.source) + '</p>' : '') + '</div>';
    } else if (v.unverified) {
      h += '<p class="req-caution">没有通过原文核对的证据支撑，已按「未知」处理，未计入得分。</p>';
    } else if (v.evidenceDropped) {
      h += '<p class="req-caution">模型给过一段证据，但未能在你的资料原文里逐字匹配，已不采信、未计入得分。</p>';
    }
    if (v.reason) h += '<p class="req-reason"><span>模型说明</span>' + esc(v.reason) + '</p>';
    if (v.note && v.note !== v.reason) h += '<p class="req-reason"><span>备注</span>' + esc(v.note) + '</p>';
    h += '</div></article>';
    return h;
  }

  function evGateHtml(gate) {
    const g = (gate && typeof gate === 'object') ? gate : {};
    const st = EV_GATE[g.status] || EV_GATE.unknown;
    const label = evText(g.label) || evText(g.key) || '门槛';
    const detail = evText(g.detail);
    const rule = evText(g.rule);
    let h = '<div class="gate-item" data-status="' + st.tone + '">';
    h += '<div class="gate-head"><span class="gate-name">' + esc(label) + '</span><span class="gate-badge">' + esc(st.label) + '</span></div>';
    if (detail) h += '<p class="gate-detail">' + esc(detail) + '</p>';
    if (rule && st.tone !== 'pass') h += '<p class="gate-rule">规则：' + esc(rule) + '</p>';
    h += '</div>';
    return h;
  }

  // 只判断保存下来的「总分 / 结论」现在还能不能照原样展示；不重算、不生成新分数。
  // 以下任一情况都返回 ok:false，由渲染层隐藏旧分数与结论并提示重新评估：
  // - 有要求从 met / partial 被降级（evReqView 的 unverified）；
  // - 有要求状态无法识别（invalidStatus）；
  // - 缺少可核对的本地重算结果，或保存的结论 / 判定统计与逐条要求对不上；
  // - 分析时的 JD 字数与当前岗位 JD 不一致（staleJd）。
  function evConclusionTrust(a, reqs, computed, staleJd) {
    const assessment = (a && typeof a === 'object') ? a : {};
    const comp = (computed && typeof computed === 'object') ? computed : {};
    const list = Array.isArray(reqs) ? reqs : [];
    const reasons = [];
    const demoted = list.filter((r) => r && r.unverified === true).length;
    const invalid = list.filter((r) => r && r.invalidStatus === true).length;
    if (demoted) {
      reasons.push('有 ' + demoted + ' 条原本判为「已满足 / 部分满足」的要求没有通过原文核对，已按「未知」处理，旧分数和结论不再成立');
    }
    if (invalid) reasons.push('有 ' + invalid + ' 条要求的状态无法识别，已按「未知」处理，旧分数和结论不再成立');
    const compVerdict = evText(comp.verdict);
    const compScore = evNumber(comp.score);
    if (!compVerdict) {
      reasons.push(compScore == null
        ? '保存的记录没有可核对的本地重算结果（旧版本或数据不完整）'
        : '保存的本地重算结果缺少结论');
    } else if (compVerdict === '信息不足' && compScore != null) {
      reasons.push('保存的结论为「信息不足」却带有分数，不按旧结论展示');
    } else if (compVerdict !== '信息不足' && compScore == null) {
      reasons.push('保存的本地重算结果缺少分数');
    }
    const declared = evText(assessment.verdict);
    if (declared && compVerdict && declared !== compVerdict) {
      reasons.push('保存的结论与本地重算结论不一致');
    }
    const counts = (comp.counts && typeof comp.counts === 'object') ? comp.counts : null;
    if (!counts) {
      reasons.push('保存的记录缺少判定统计，无法核对旧分数是否仍然成立');
    } else {
      const actual = { must: 0, nice: 0, met: 0, partial: 0, missing: 0, unknown: 0 };
      list.forEach((r) => {
        if (r && r.kind === 'nice') actual.nice += 1;
        else actual.must += 1;
        const st = r && r.status;
        if (st === 'met' || st === 'partial' || st === 'missing' || st === 'unknown') actual[st] += 1;
      });
      const keys = ['must', 'nice', 'met', 'partial', 'missing', 'unknown'];
      const bad = keys.filter((k) => evNumber(counts[k]) !== actual[k]);
      if (bad.length) reasons.push('保存的判定统计与逐条要求对不上（' + bad.join('、') + '）');
    }
    const stale = staleJd === true;
    return { ok: reasons.length === 0 && !stale, reasons: reasons, demoted: demoted, invalid: invalid, stale: stale };
  }

  // 只要卡里展示了一份已保存的分析，就始终把「这是旧快照」的边界写清楚：
  // 不能仅凭 JD 字数就宣称资料没变，也不能把「只重评某一条」当成全部要求
  // 或其它岗位都已按当前资料更新。
  function evSnapshotNote() {
    return '这份记录只是分析当时基于旧快照算出的结论，不是按当下的 JD 与个人资料实时计算；' +
      '仅凭 JD 字数无法确认资料未变：同字数替换了 JD 内容、事实底稿或当前在线简历后来有更新，都可能检测不到；' +
      '在证据评分页只重评某一条要求，不代表全部要求都按当前资料重算，也不代表其它岗位的记录已更新。';
  }

  /* ---------- 移入回收站：先确认，只有用户点「确认」才 POST ---------- */
  function trashResult(status, data) {
    const body = (data && typeof data === 'object') ? data : {};
    const code = body.code ? String(body.code) : '';
    const message = body.error ? String(body.error) : '';
    if (status >= 200 && status < 300 && body.ok === true) {
      return { kind: 'success', code: '', message: message || '岗位已移入回收站' };
    }
    if (code === 'already_trashed') {
      return { kind: 'already', code: code, message: message || '这个岗位已经在回收站里' };
    }
    return { kind: 'error', code: code, message: message || ('移入回收站失败（HTTP ' + status + '）') };
  }

  function trashErrorCopy(code) {
    const map = {
      forbidden: {
        title: '未移入：操作令牌不对',
        note: '请刷新工作台页面后再试；岗位和关联资料都没有变化。',
      },
      trash_conflict: {
        title: '未移入：回收站里已有同 ID 岗位',
        note: '岗位库与回收站各有一份同 ID 数据，系统没有覆盖任何一边。请先核对两份数据，再决定怎么处理。',
      },
      not_found: {
        title: '未移入：找不到这个岗位',
        note: '岗位可能已经被移走。请回岗位库或回收站核对；本次没有删除任何资料。',
      },
      corrupt_job: {
        title: '未移入：岗位文件损坏',
        note: '系统没有移动这个岗位，也没有改动任何关联资料。请先核对原始文件或备份。',
      },
      id_mismatch: {
        title: '未移入：岗位文件与 ID 不一致',
        note: '系统拒绝移动；没有删除或改动任何资料，请先核对原始数据。',
      },
      trash_failed: {
        title: '未移入：移动失败',
        note: '岗位文件没有被移走。可以稍后重试，或检查本机数据目录的权限。',
      },
    };
    return map[code] || {
      title: '没有移入回收站',
      note: '岗位与关联资料保持原样。可以重试，或回岗位库核对。',
    };
  }

  function setTrashBusy(busy, label) {
    const confirmBtn = $('#trash-confirm-btn');
    const cancelBtn = $('#trash-cancel-btn');
    if (confirmBtn) {
      confirmBtn.disabled = !!busy;
      confirmBtn.textContent = busy ? (label || '正在移入…') : '确认移入回收站';
      confirmBtn.setAttribute('aria-busy', busy ? 'true' : 'false');
    }
    if (cancelBtn) cancelBtn.disabled = !!busy;
  }

  function hideTrashError() {
    const box = $('#trash-dialog-error');
    if (box) box.hidden = true;
  }

  function showTrashError(code, message, note) {
    const box = $('#trash-dialog-error');
    if (!box) return;
    const copy = trashErrorCopy(code);
    const titleEl = $('#trash-error-title');
    const msgEl = $('#trash-error-message');
    const noteEl = $('#trash-error-note');
    if (titleEl) titleEl.textContent = copy.title;
    if (msgEl) msgEl.textContent = message || '';
    if (noteEl) noteEl.textContent = note || copy.note;
    box.hidden = false;
    try { box.focus({ preventScroll: false }); } catch (err) { /* 旧浏览器忽略 */ }
  }

  function resetTrashState() {
    trashBusy = false;
    trashDone = false;
    hideTrashError();
    setTrashBusy(false);
  }

  function openTrashDialog(event) {
    if (!job || trashBusy || trashDone) return;
    const dlg = $('#trash-dialog');
    if (!dlg || dlg.open) return;
    trashOpener = (event && event.currentTarget) ? event.currentTarget : document.activeElement;
    hideTrashError();
    const jt = $('#trash-job-title');
    const jc = $('#trash-job-company');
    const ji = $('#trash-job-id');
    if (jt) jt.textContent = job.title || '未命名岗位';
    if (jc) jc.textContent = job.company || '未记录';
    if (ji) ji.textContent = job.id || '未记录';
    if (typeof dlg.showModal === 'function') dlg.showModal();
    else dlg.setAttribute('open', '');
    const cancelBtn = $('#trash-cancel-btn');
    if (cancelBtn) cancelBtn.focus();
  }

  function closeTrashDialog() {
    if (trashBusy) return;
    const dlg = $('#trash-dialog');
    if (!dlg) return;
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    else dlg.removeAttribute('open');
    resetTrashState();
    const trigger = trashOpener && document.body.contains(trashOpener) ? trashOpener : $('#trash-job-btn');
    if (trigger) trigger.focus();
  }

  async function confirmTrash() {
    if (!job || trashBusy || trashDone) return;
    trashBusy = true;
    hideTrashError();
    setTrashBusy(true, '正在移入…');
    let res = null;
    let data = null;
    try {
      res = await fetch('/api/jobs/trash', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Jobkit-Token': config.capture_token || '',
        },
        body: JSON.stringify({ id: job.id }),
      });
      try { data = await res.json(); } catch (err) { data = null; }
    } catch (err) {
      trashBusy = false;
      setTrashBusy(false);
      showTrashError('', '网络异常，没有收到服务器的确认。',
        '岗位可能已经移入，也可能没有；请先到回收站核对，或再试一次。已在回收站时重试会直接打开回收站。');
      return;
    }
    const out = trashResult(res.status, data);
    if (out.kind === 'success' || out.kind === 'already') {
      trashDone = true;
      setTrashBusy(true, out.kind === 'success' ? '已移入，正在打开回收站…' : '已在回收站，正在打开回收站…');
      toast(out.kind === 'success' ? '已移入回收站，正在打开回收站…' : '岗位已在回收站，正在打开回收站…');
      window.location.assign('/trash');
      return;
    }
    trashBusy = false;
    setTrashBusy(false);
    showTrashError(out.code, out.message, '');
  }

  function renderEvidence() {
    const body = $('#decision-body');
    if (!body) return;
    const stateEl = $('#decision-state');
    const metaEl = $('#decision-meta');
    const linkEl = $('#decision-full-link');
    const href = evidenceUrl();
    if (linkEl) linkEl.href = href;
    const setState = (state, label) => {
      if (stateEl) {
        stateEl.dataset.state = state;
        stateEl.textContent = label;
      }
    };
    const setLink = (text) => { if (linkEl) linkEl.textContent = text; };

    if (!evidence) {
      setState('loading', '读取中…');
      if (metaEl) metaEl.textContent = '只读这一岗已保存的分析，不会调用 AI；读取失败也不影响上面的岗位信息。';
      setLink('打开证据评分页 ↗');
      body.innerHTML = '<div class="decision-loading"><span class="decision-spinner" aria-hidden="true"></span>' +
        '<div><strong>正在读取证据对照…</strong><p>只读已保存的分析，不会调用 AI。</p></div></div>';
      return;
    }

    if (evidence.error) {
      setState('error', '读取失败');
      if (metaEl) metaEl.textContent = '这里只重试读取；不会调用 AI，也不会改动任何已保存的岗位信息。';
      setLink('打开证据评分页 ↗');
      body.innerHTML = '<div class="decision-empty decision-empty-error">' +
        '<p class="decision-empty-title">证据对照没有取到</p>' +
        '<p class="decision-empty-text">' + esc(evidence.error) + '</p>' +
        '<p class="decision-empty-text">岗位本身的信息和下面的评估报告不受影响。可以只重试读取已保存的数据，不会调用 AI。</p>' +
        '<div class="decision-empty-actions"><button class="btn btn-small btn-primary" type="button" data-evidence-retry>重新读取</button>' +
        '<a class="btn btn-small" href="' + esc(href) + '">打开证据评分页</a></div></div>';
      return;
    }

    const data = evidence;
    const a = (data.assessment && typeof data.assessment === 'object') ? data.assessment : null;
    if (data.assessment_error && !a) {
      setState('invalid', '资料异常');
      if (metaEl) metaEl.textContent = '保存的证据分析读取失败；本页不会用模型的口头结论代替，也不会自动重新分析。';
      setLink('到证据页查看/重新生成 ↗');
      body.innerHTML = '<div class="decision-empty decision-empty-error">' +
        '<p class="decision-empty-title">已保存的证据分析读取失败</p>' +
        '<p class="decision-empty-text">' + esc(evText(data.assessment_error) || '数据格式异常。') + '</p>' +
        '<p class="decision-empty-text">为避免拿不可靠的数据下结论，这里不显示任何评分或证据。可以到证据评分页查看错误，或由你手动重新分析。</p>' +
        '<div class="decision-empty-actions"><a class="btn btn-small btn-primary" href="' + esc(href) + '">打开证据评分页</a></div></div>';
      return;
    }

    if (!a) {
      setState('none', '尚无分析');
      if (metaEl) metaEl.textContent = '还没有已保存的证据对照；本页不会自动分析，也不会编造证据或分数。';
      setLink('去证据页手动生成 →');
      const configured = data.configured === true;
      let h = '<div class="decision-empty"><p class="decision-empty-title">这一岗还没有证据对照</p>';
      h += '<p class="decision-empty-text">还没有保存过 AI 的证据分析。本页不会自动发起分析、不会编造证据或打分；你手动在「证据评分页」点一次分析后，结果才会出现在这里。</p>';
      h += '<p class="decision-empty-text">分析会逐条拆 JD 要求，只有能在岗位原文、事实底稿或当前在线简历里逐字核对到的句子才会作为引文展示；分数和结论由本地规则计算，资料没写的会标为「未知」而不是当成满足。</p>';
      if (!configured) h += '<p class="decision-empty-text">当前还没有配置 AI 接口 —— 需要先到「AI 设置」填好 Base URL 和模型 ID（按服务需要再填 API Key）。</p>';
      h += '<div class="decision-empty-actions"><a class="btn btn-small btn-primary" href="' + esc(href) + '">去证据评分页' +
        (configured ? '手动分析' : '看看') + ' →</a>';
      if (!configured) h += '<a class="btn btn-small" href="/ai">去 AI 设置</a>';
      h += '</div></div>';
      body.innerHTML = h;
      return;
    }

    const computed = (a.computed && typeof a.computed === 'object') ? a.computed : {};
    const reqsRaw = Array.isArray(a.requirements) ? a.requirements : [];
    const reqs = reqsRaw.map(evReqView);
    const gates = Array.isArray(a.gates) ? a.gates : [];
    const unknownsRaw = Array.isArray(a.unknowns) ? a.unknowns : [];
    const warnings = (Array.isArray(a.warnings) ? a.warnings : []).map(evText).filter((w) => w !== '');
    const snap = (a.source_snapshot && typeof a.source_snapshot === 'object') ? a.source_snapshot : {};
    const verdict = evText(computed.verdict) || evText(a.verdict) || '信息不足';
    const score = evNumber(computed.score);
    const covRaw = evNumber(computed.coverage_pct);
    const coveragePct = covRaw != null ? Math.round(covRaw)
      : (evNumber(computed.coverage) != null ? Math.round(evNumber(computed.coverage) * 100) : null);
    const snapJdChars = evNumber(snap.jd_chars);
    const curJdChars = String(job.jd || '').length;
    const staleJd = snapJdChars != null && snapJdChars !== curJdChars;
    const missingFiles = (Array.isArray(snap.missing) ? snap.missing : []).map(evText).filter((x) => x !== '');
    const ct = { must: 0, nice: 0, met: 0, partial: 0, missing: 0, unknown: 0 };
    reqs.forEach((r) => {
      if (r.kind === 'must') ct.must += 1;
      else if (r.kind === 'nice') ct.nice += 1;
      ct[r.status] += 1;
    });
    // 旧分数 / 结论只有在「逐条要求、保存的重算结果、当前 JD」彼此对得上时才展示；
    // 一旦有要求被降级、统计对不上或 JD 字数变了，就隐藏旧总分与旧结论，绝不编新分。
    const trust = evConclusionTrust(a, reqs, computed, staleJd);
    const tone = trust.ok ? (EV_VERDICT_LEVEL[verdict] || (score == null ? 'na' : 'mid')) : 'hold';

    if (trust.ok) {
      setState('ready', '已保存分析');
      if (metaEl) metaEl.textContent = '只读已保存分析，未发起新的 AI 调用。本卡分数是证据侧本地重算，与页头的「原岗位评估分」口径不同；它只代表分析当时的旧快照，不代表现在仍然一致。';
    } else {
      setState('stale', '需重新评估');
      if (metaEl) metaEl.textContent = '只读已保存分析，未发起新的 AI 调用。逐条要求与保存的重算结果对不上，或 JD / 资料已变化：旧分与结论已隐藏，须到证据评分页重新评估。本页不会自动重评，也不会编造新分数。';
    }
    setLink('打开证据评分页 ↗');

    const subBits = ['按已判定项加权计算'];
    if (coveragePct != null) subBits.push('证据覆盖 ' + coveragePct + '%（按权重）');
    if (reqs.length) subBits.push('拆解 ' + reqs.length + ' 条要求');
    if (computed.low_coverage === true) subBits.push('覆盖比例偏低，分数只代表已判定的部分');

    let html = '';
    if (trust.ok) {
      html += '<div class="decision-hero" data-level="' + tone + '">' +
        '<div class="decision-hero-main">' +
          '<p class="decision-hero-eyebrow">证据侧结论 · 本地规则重算</p>' +
          '<p class="decision-hero-verdict">' + esc(verdict) + '</p>' +
          '<p class="decision-hero-sub">' + esc(subBits.join(' · ')) + '</p>' +
        '</div>' +
        '<div class="decision-hero-score">' +
          '<p class="decision-score">' + (score == null ? '—' : esc(score)) + (score == null ? '' : '<small>/100</small>') + '</p>' +
          '<p class="decision-score-label">' + (score == null ? '资料不足，未评分' : '已知项得分') + '</p>' +
        '</div>' +
      '</div>';
    } else {
      html += '<div class="decision-hero" data-level="hold">' +
        '<div class="decision-hero-main">' +
          '<p class="decision-hero-eyebrow">证据侧结论 · 旧分数已隐藏</p>' +
          '<p class="decision-hero-verdict">需重新评估</p>' +
          '<p class="decision-hero-sub">保存时的分数与结论已不能代表当前 JD 与资料；本页不展示旧总分，也不会自动重评或编造新分数。</p>' +
        '</div>' +
        '<div class="decision-hero-score">' +
          '<p class="decision-score">—</p>' +
          '<p class="decision-score-label">旧分已隐藏，未重算</p>' +
        '</div>' +
      '</div>';
    }

    if (staleJd) {
      html += '<div class="decision-alert" role="note"><b>分析可能已过期：</b>保存的分析基于 ' + esc(snapJdChars) +
        ' 字的 JD，当前岗位 JD 是 ' + esc(curJdChars) + ' 字。旧结论没有按当前 JD 重算，旧总分与结论已隐藏；请到证据评分页重新评估后再看。</div>';
    }

    if (!trust.ok) {
      const why = trust.reasons.length ? '原因：' + esc(trust.reasons.join('；')) + '。' : '';
      html += '<div class="decision-alert decision-alert-hold" role="alert"><b>旧总分与结论已隐藏，须重新评估。</b>' +
        why + '请到证据评分页重新评估后再看；本页不会自动重评，也不会编造新分数。</div>';
    }

    html += '<div class="decision-snapshot" role="note"><b>旧快照提醒：</b>' + esc(evSnapshotNote()) + '</div>';

    if (trust.ok && computed.cap_applied) {
      const caps = (Array.isArray(computed.cap_reasons) ? computed.cap_reasons : []).map(evText).filter(Boolean);
      const before = evText(computed.verdict_before_cap);
      let capText = caps.length ? caps.join('；') : '有硬门槛未通过，结论已按本地规则封顶。';
      if (before) capText += '（封顶前：' + before + '，封顶后：' + verdict + '）';
      html += '<div class="decision-cap"><span class="decision-cap-tag">硬门槛封顶</span>' + esc(capText) + '</div>';
    }

    if (trust.ok) {
      const modelVerdict = evText(a.model_verdict);
      const modelScore = evNumber(a.model_score);
      const diffVerdict = modelVerdict !== '' && modelVerdict !== verdict;
      const diffScore = modelScore != null && score != null && modelScore !== score;
      if (diffVerdict || diffScore) {
        html += '<p class="decision-model-note">模型原始建议：' + esc(modelVerdict || '—') +
          (modelScore != null ? '（' + esc(modelScore) + ' 分）' : '') +
          ' · 本地规则重算：' + esc(verdict) + (score != null ? '（' + esc(score) + ' 分）' : '') +
          '。这里以本地重算为准。</p>';
      }

      const summary = evText(a.summary);
      if (summary) {
        html += '<div class="decision-summary"><span class="decision-summary-label">模型摘要</span><p>' + esc(summary) + '</p></div>';
      }
    }

    let countHtml = '<span class="decision-counts-label">已拆解 ' + reqs.length + ' 条要求</span>';
    if (ct.must) countHtml += '<span class="dc" data-tone="must">必须 <b>' + ct.must + '</b></span>';
    if (ct.nice) countHtml += '<span class="dc" data-tone="nice">加分 <b>' + ct.nice + '</b></span>';
    countHtml += '<span class="dc" data-tone="met">已满足 <b>' + ct.met + '</b></span>' +
      '<span class="dc" data-tone="partial">部分满足 <b>' + ct.partial + '</b></span>' +
      '<span class="dc" data-tone="missing">未满足 <b>' + ct.missing + '</b></span>' +
      '<span class="dc" data-tone="unknown">未知 <b>' + ct.unknown + '</b></span>';
    html += '<div class="decision-counts" aria-label="要求判定统计">' + countHtml + '</div>';

    if (gates.length) {
      html += '<section class="decision-section"><div class="decision-section-head">' +
        '<h3 class="decision-section-title">硬门槛 <span>分析时按本地规则计算，不调用 AI</span></h3></div>' +
        '<div class="gate-grid">' + gates.map(evGateHtml).join('') + '</div></section>';
    }

    html += '<section class="decision-section"><div class="decision-section-head">' +
      '<h3 class="decision-section-title">逐条要求与证据</h3><span class="decision-section-note">只展示已通过原文核对的引文</span></div>';
    if (!reqs.length) {
      html += '<div class="placeholder">这份分析没有拆出任何要求条目 —— 可能模型返回了空列表，或数据来自旧版本。可以到证据评分页重新分析。</div>';
    } else {
      html += '<div class="req-list">' + reqs.map((r, i) => evReqHtml(r, i, i >= EV_REQ_FOLD)).join('') + '</div>';
      if (reqs.length > EV_REQ_FOLD) {
        html += '<button class="btn btn-small req-toggle" type="button" data-req-toggle aria-expanded="false">展开其余 ' +
          (reqs.length - EV_REQ_FOLD) + ' 条 ↓</button>';
      }
    }
    html += '</section>';

    const unknownRows = [];
    unknownsRaw.forEach((u) => {
      if (!u || typeof u !== 'object') return;
      const q = evText(u.question) || evText(u.text);
      if (!q) return;
      const rawWho = evText(u.who);
      const who = rawWho === 'HR' ? '问 HR' : (rawWho === '本人' ? '问本人' : '待确认');
      unknownRows.push({ who: who, q: q, from: evText(u.text) });
    });
    if (unknownRows.length) {
      html += '<section class="decision-section decision-unknowns"><div class="decision-section-head">' +
        '<h3 class="decision-section-title">还需要确认 <span>未计入得分</span></h3><span class="decision-section-note">' +
        unknownRows.length + ' 项</span></div><ul class="unknown-list">' +
        unknownRows.map((u) => '<li><span class="unknown-who">' + esc(u.who) + '</span><span class="unknown-q">' + esc(u.q) + '</span>' +
          (u.from && u.from !== u.q ? '<span class="unknown-from">对应：' + esc(u.from) + '</span>' : '') + '</li>').join('') +
        '</ul></section>';
    }

    const notes = ['「未知」只表示资料里没写或 JD 没说清，不等于不满足；「未找到证据」也不等于造假，不要把它当作不满足的结论。'];
    if (!trust.ok) notes.push('旧总分与结论未通过一致性核对或 JD 已变化，本页已隐藏旧结果；这不代表新的评分，也不代表重新分析过。');
    if (missingFiles.length) notes.push('分析时缺少资料：' + missingFiles.join('、') + '。这些资料对应的要求无法核对原文，需要补资料后重新分析。');
    if (data.assessment_error) notes.push('保存的分析数据有一条读取提示：' + data.assessment_error);
    warnings.forEach((w) => notes.push(w));
    html += '<div class="decision-notes" aria-label="分析边界与提醒"><h4>这份分析的边界与提醒</h4><ul>' +
      notes.map((n) => '<li>' + esc(n) + '</li>').join('') + '</ul></div>';

    const files = (Array.isArray(snap.files) ? snap.files : []).filter((f) => f && typeof f === 'object');
    const historyCount = Array.isArray(a.history) ? a.history.length : 0;
    const generatedAt = evText(a.generated_at) || evText(snap.built_at);
    const model = evText(a.model);
    if (generatedAt || model || files.length || missingFiles.length || historyCount || snapJdChars != null) {
      let sh = '<details class="decision-sources"><summary>这份分析的依据与生成信息</summary><dl class="decision-source-list">';
      if (generatedAt) sh += '<div><dt>生成时间</dt><dd>' + esc(evTime(generatedAt)) + '</dd></div>';
      if (model) sh += '<div><dt>模型</dt><dd>' + esc(model) + '</dd></div>';
      if (snapJdChars != null) sh += '<div><dt>分析时 JD</dt><dd>' + esc(snapJdChars) + ' 字</dd></div>';
      if (files.length) {
        sh += '<div><dt>发送的资料</dt><dd><ul>' + files.map((f) => {
          const fname = evText(f.name) || EV_FILE_KIND[f.kind] || evText(f.kind) || '资料';
          const fkind = f.kind ? (EV_FILE_KIND[f.kind] || evText(f.kind)) : '';
          const bits = [];
          if (fkind && fkind !== fname) bits.push(fkind);
          if (evNumber(f.chars) != null) bits.push(evNumber(f.chars) + ' 字');
          if (evNumber(f.sent_chars) != null && evNumber(f.sent_chars) !== evNumber(f.chars)) {
            bits.push('实际发送 ' + evNumber(f.sent_chars) + ' 字');
          }
          return '<li>' + esc(fname) + (bits.length ? ' <span class="muted">' + esc(bits.join(' · ')) + '</span>' : '') + '</li>';
        }).join('') + '</ul></dd></div>';
      }
      if (missingFiles.length) sh += '<div><dt>当时缺少</dt><dd>' + esc(missingFiles.join('、')) + '</dd></div>';
      if (historyCount) sh += '<div><dt>历史记录</dt><dd>已保留 ' + esc(historyCount) + ' 条旧分析</dd></div>';
      sh += '</dl></details>';
      html += sh;
    }

    body.innerHTML = html;
  }

  async function loadEvidence() {
    if (!job) return;
    const seq = ++evidenceSeq;
    evidence = null;
    renderEvidence();
    try {
      const res = await fetch('/api/evidence?job=' + encodeURIComponent(job.id));
      let data = null;
      try { data = await res.json(); } catch (err) { /* ignore */ }
      if (seq !== evidenceSeq) return;
      if (!res.ok || !data || !data.ok) {
        throw new Error((data && data.error) || ('证据接口返回异常（HTTP ' + res.status + '）'));
      }
      evidence = data;
    } catch (err) {
      if (seq !== evidenceSeq) return;
      evidence = { error: (err && err.message) ? err.message : String(err) };
    }
    renderEvidence();
  }

  function toggleRequirements(btn) {
    const body = $('#decision-body');
    if (!body) return;
    const extras = body.querySelectorAll('.req-item.is-extra');
    if (!extras.length) return;
    const open = btn.getAttribute('aria-expanded') !== 'true';
    Array.prototype.forEach.call(extras, (el) => { el.hidden = !open; });
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    btn.textContent = open ? '收起其余 ' + extras.length + ' 条 ↑' : '展开其余 ' + extras.length + ' 条 ↓';
  }

  function renderBrowserReport(rep) {
    const box = $('#browser-result');
    if (!box) return;
    rep = rep || {};
    const page = rep.page || {};
    const filled = rep.filled || [];
    const failed = rep.failed || [];
    const skippedExisting = rep.skipped_existing || [];
    const skippedNoValue = rep.skipped_no_value || [];
    const unmatched = rep.unmatched_empty || [];
    const files = rep.files || {};
    const labels = (list) => list.map((x) => (typeof x === 'string' ? x : (x.label || x.key || ''))).filter(Boolean).join('、');
    let html = '';
    if (page.title || page.url) {
      html += '<p class="browser-report-page">当前标签页：' + esc(page.title || page.url) + '</p>';
    }
    html += '<p><strong>已填 ' + filled.length + ' 项</strong>' +
      (filled.length ? '：' + esc(labels(filled)) : '') + '</p>';
    if (failed.length) {
      html += '<p class="browser-report-bad"><strong>没填上 ' + failed.length + ' 项</strong>：' +
        esc(failed.map((x) => (x.label || x.key || '?') + '（' + (x.reason || '未知原因') + '）').join('；')) + '</p>';
    }
    if (skippedExisting.length) html += '<p class="note">页面已有内容，没覆盖：' + esc(labels(skippedExisting)) + '</p>';
    if (skippedNoValue.length) html += '<p class="note">资料里没填，跳过：' + esc(labels(skippedNoValue)) + '</p>';
    if (unmatched.length) html += '<p class="note">还有 ' + unmatched.length + ' 个空字段没匹配到预填资料 — 请手动补。</p>';
    if (files && files.status === 'uploaded') {
      html += '<p><strong>已挂简历</strong>：' + esc(files.name || 'PDF') + '</p>';
    } else if (files && files.status === 'failed') {
      html += '<p class="browser-report-bad">简历没传上：' + esc(files.reason || '未知原因') + '</p>';
    } else {
      html += '<p class="note">没有传简历 PDF（还没生成，或页面上没找到简历上传框）— 需要的话请手动上传。</p>';
    }
    html += '<p class="note strong-note">只填了内容，<strong>没有点提交 / 发送</strong>。请到 Chrome 里逐项核对，确认后自己按提交。</p>';
    box.innerHTML = html;
    box.hidden = false;
  }

  function browserError(message) {
    const box = $('#browser-result');
    if (!box) return;
    box.innerHTML = '<p class="browser-report-bad">' + esc(message) + '</p>';
    box.hidden = false;
  }

  async function loadBrowserTabs(preferred) {
    const select = $('#browser-tab');
    const pill = $('#browser-state');
    if (!select || !pill) return;
    const keep = preferred || select.value;
    try {
      const res = await fetch('/api/browser');
      const data = await res.json();
      if (!data.ok) throw new Error(data.error || '取不到浏览器状态');
      if (!data.running) {
        pill.textContent = '未启动';
        select.innerHTML = '<option value="">受控浏览器还没启动 — 先点「招聘平台登录」</option>';
        return;
      }
      const tabs = (data.tabs || []).filter((t) => (t.url || '').indexOf(location.origin) !== 0);
      pill.textContent = '运行中 · ' + tabs.length + ' 个标签';
      if (!tabs.length) {
        select.innerHTML = '<option value="">没有可用标签页 — 在 Chrome 里打开申请页后点「刷新标签页」</option>';
        return;
      }
      select.innerHTML = '<option value="">选一个申请页标签…</option>' + tabs.map((t) =>
        '<option value="' + esc(t.id) + '">' + esc(t.title || '（无标题）') + ' — ' + esc(t.url) + '</option>').join('');
      if (keep && tabs.some((t) => t.id === keep)) {
        select.value = keep;
      } else if (job && job.url) {
        const match = tabs.find((t) => t.url === job.url);
        if (match) select.value = match.id;
      }
    } catch (err) {
      pill.textContent = '状态没取到';
      browserError('取不到受控浏览器状态：' + (err.message || err));
    }
  }

  async function fillWithBrowser() {
    const select = $('#browser-tab');
    const tabId = select ? select.value : '';
    if (!tabId) {
      toast('先到「招聘平台登录」启动受控 Chrome，在里面打开申请页，再回来选标签页', 4000);
      return;
    }
    const btn = $('#browser-fill');
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '预填中…';
    try {
      const res = await fetch('/api/browser/fill', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': config.capture_token || '' },
        body: JSON.stringify({ id: job.id, tab_id: tabId }),
      });
      let data = null;
      try { data = await res.json(); } catch (err) { /* ignore */ }
      if (!res.ok || !data || !data.ok) throw new Error((data && data.error) || ('预填失败（HTTP ' + res.status + '）'));
      if (data.job) job = data.job;
      render();
      renderBrowserReport(data.report);
      toast('预填完成 — 请到 Chrome 里核对后自己提交', 4000);
    } catch (err) {
      browserError('预填失败：' + (err.message || err));
      toast('预填失败：' + (err.message || err), 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  function render() {
    fillSelects();
    fillForm();
    renderHead();
    renderArtifacts();
    renderPrefilter();
    renderEvents();
    renderEvidence();
    renderAiControls();

    const id = job.id;
    $('#cmd-eval').textContent = '评估岗位 ' + id;
    $('#cmd-resume').textContent = '给 ' + id + ' 按 JD 定制简历';
    $('#cmd-greeting').textContent = '给 ' + id + ' 写 BOSS 开场白';
    $('#cmd-interview').textContent = '给 ' + id + ' 出面试题和面试准备';
    const browserPageLink = $('#browser-page-link');
    if (browserPageLink) browserPageLink.href = '/browser#job=' + encodeURIComponent(id);

    $('#jd-text').textContent = (job.jd || '').trim() || '（还没有 JD 正文，点右上角表单里的「原链接」或重新采集一次）';
    $('#jd-count').textContent = (job.jd || '').length + ' 字';
    const fetchJdBtn = $('#fetch-jd-btn');
    if (fetchJdBtn) fetchJdBtn.hidden = !/zhipin\.com\/job_detail\//.test(job.url || '');
    if (!(job.report_md || '').trim() || (job.jd_quality && job.jd_quality.level !== 'ok')) $('#jd-card').open = true;
  }

  async function save(e) {
    e.preventDefault();
    const form = $('#job-form');
    const btn = $('#save-btn');
    let score = null;
    const rawScore = form.elements.score.value.trim();
    if (rawScore !== '') {
      score = Number(rawScore);
      if (!Number.isFinite(score) || score < 0 || score > 100) {
        toast('评分要填 0–100 的数字（可以先空着）');
        form.elements.score.focus();
        return;
      }
    }
    const payload = {
      title: form.elements.title.value.trim(),
      company: form.elements.company.value.trim(),
      location: form.elements.location.value.trim(),
      salary: form.elements.salary.value.trim(),
      source: form.elements.source.value.trim(),
      url: form.elements.url.value.trim(),
      posted_at: form.elements.posted_at.value,
      rule_override: form.elements.rule_override.checked,
      status: form.elements.status.value,
      score: score,
      verdict: form.elements.verdict.value,
      tags: form.elements.tags.value,
      notes: form.elements.notes.value,
    };
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '保存中…';
    try {
      const res = await fetch('/api/jobs/' + encodeURIComponent(job.id), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      let data = null;
      try { data = await res.json(); } catch (err) { /* ignore */ }
      if (!res.ok || !data || !data.ok) throw new Error((data && data.error) || ('保存失败（HTTP ' + res.status + '）'));
      job = data.job;
      render();
      toast('已保存');
    } catch (err) {
      toast('没存上：' + (err.message || err), 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  function bind() {
    $('#job-form').addEventListener('submit', save);
    const fetchJdBtn = $('#fetch-jd-btn');
    if (fetchJdBtn) fetchJdBtn.addEventListener('click', () => fetchFullJd(fetchJdBtn));
    const jdWarningBtn = $('#jd-warning-btn');
    if (jdWarningBtn) jdWarningBtn.addEventListener('click', () => fetchFullJd(jdWarningBtn));
    const browserRefresh = $('#browser-refresh');
    if (browserRefresh) browserRefresh.addEventListener('click', () => loadBrowserTabs());
    const browserFill = $('#browser-fill');
    if (browserFill) browserFill.addEventListener('click', fillWithBrowser);

    const trashBtn = $('#trash-job-btn');
    if (trashBtn) trashBtn.addEventListener('click', openTrashDialog);
    const trashTopBtn = $('#trash-job-btn-top');
    if (trashTopBtn) trashTopBtn.addEventListener('click', openTrashDialog);
    const trashDlg = $('#trash-dialog');
    if (trashDlg) {
      const trashCancel = $('#trash-cancel-btn');
      if (trashCancel) trashCancel.addEventListener('click', closeTrashDialog);
      const trashConfirm = $('#trash-confirm-btn');
      if (trashConfirm) trashConfirm.addEventListener('click', confirmTrash);
      trashDlg.addEventListener('cancel', (e) => {
        if (trashBusy) {
          e.preventDefault();
          return;
        }
        resetTrashState();
        const trigger = trashOpener && document.body.contains(trashOpener) ? trashOpener : $('#trash-job-btn');
        if (trigger) trigger.focus();
      });
      // 点遮罩等于取消，不会提交；确认只能由上面那个按钮触发。
      trashDlg.addEventListener('click', (e) => {
        if (e.target === trashDlg && !trashBusy) closeTrashDialog();
      });
    }
    window.addEventListener('pageshow', (e) => {
      if (!e.persisted) return;
      const dlg = $('#trash-dialog');
      if (dlg && dlg.open) {
        if (typeof dlg.close === 'function') dlg.close();
        else dlg.removeAttribute('open');
      }
      resetTrashState();
    });

    document.addEventListener('click', (e) => {
      const evRetry = e.target.closest('[data-evidence-retry]');
      if (evRetry) {
        loadEvidence();
        return;
      }
      const reqToggle = e.target.closest('[data-req-toggle]');
      if (reqToggle) {
        toggleRequirements(reqToggle);
        return;
      }
      const retryBtn = e.target.closest('[data-ai-retry]');
      if (retryBtn) {
        const retryKind = retryBtn.dataset.aiRetry;
        const target = Array.from(document.querySelectorAll('[data-ai-kind]'))
          .find((b) => b.dataset.aiKind === retryKind);
        if (target) runAi(retryKind, target);
        return;
      }
      const aiBtn = e.target.closest('[data-ai-kind]');
      if (aiBtn) {
        runAi(aiBtn.dataset.aiKind, aiBtn);
        return;
      }
      const btn = e.target.closest('[data-copy-from]');
      if (!btn) return;
      const target = document.getElementById(btn.dataset.copyFrom);
      if (target) copyText(target.textContent.trim(), btn);
    });
  }

  async function load() {
    try {
      const jid = decodeURIComponent(location.pathname.replace(/\/+$/, '').split('/').pop() || '');
      const eLink = document.getElementById('evidence-link');
      if (eLink) eLink.href = '/evidence?job=' + encodeURIComponent(jid);
      const fLink = document.getElementById('facts-link');
      if (fLink) fLink.href = '/facts?job=' + encodeURIComponent(jid);
      const rLink = document.getElementById('review-link');
      if (rLink) rLink.href = '/review?job=' + encodeURIComponent(jid);
      const [cfgRes, jobRes, aiRes] = await Promise.all([
        fetch('/api/config'),
        fetch('/api/jobs/' + encodeURIComponent(jid)),
        fetch('/api/ai/config').catch(() => null),
      ]);
      const cfg = await cfgRes.json();
      const data = await jobRes.json();
      if (!jobRes.ok || !data || !data.ok) throw new Error((data && data.error) || '岗位不存在');
      config.statuses = cfg.statuses || [];
      config.verdicts = cfg.verdicts || [];
      config.capture_token = cfg.capture_token || '';
      if (aiRes && aiRes.ok) {
        try {
          const aiData = await aiRes.json();
          aiConfig = (aiData && aiData.config) || null;
        } catch (err) { /* AI 设置读取失败不挡住岗位详情 */ }
      }
      job = data.job;
      render();
      // 证据对照独立加载：只读已保存的分析，失败只影响这一张卡片，不会挡住上面和下面的旧详情
      loadEvidence();
      loadBrowserTabs();
    } catch (err) {
      document.title = '岗位不存在 · 油墩子求职工作台';
      $('#head-title').textContent = '没有找到这个岗位';
      $('#head-meta').textContent = (err.message || String(err)) + ' — 回岗位库看看，或者重新从招聘页采集一次。';
      $('#head-source').textContent = '—';
      $('#head-id').textContent = '';
      const grid = document.querySelector('.detail-grid');
      if (grid) grid.hidden = true;
      toast((err.message || String(err)), 4000);
    }
  }

  bind();
  load();
})();
