/* 新手指引：读取 /api/onboarding，展示六个上手步骤。 */
(function () {
  'use strict';

  var state = null;
  var token = '';

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function loadToken() {
    return fetch('/api/config').then(function (r) { return r.json(); }).then(function (j) {
      token = (j && (j.capture_token || j.token)) || '';
    }).catch(function () {});
  }

  function loadState() {
    return fetch('/api/onboarding').then(function (r) { return r.json(); }).then(function (j) {
      if (!j || !j.ok) throw new Error((j && j.error) || '读取失败');
      state = j;
      render();
    });
  }

  function render() {
    if (!state) return;
    document.getElementById('onb-done').textContent = state.done;
    document.getElementById('onb-total').textContent = state.total;
    document.getElementById('onb-bar').style.width = Number(state.percent || 0) + '%';
    var toggle = document.getElementById('onb-toggle');
    if (toggle) {
      toggle.hidden = false;
      toggle.textContent = state.dismissed ? '重新在首页显示提示' : '先不显示首页提示';
      toggle.setAttribute('aria-pressed', state.dismissed ? 'false' : 'true');
    }
    var box = document.getElementById('onb-steps');
    if (state.complete) {
      box.innerHTML = '<div class="onb-tip"><strong>六步都走过了。</strong> ' +
        '接下来就是持续更新：看见合适的岗位就收进来，评估 → 审阅简历 → 跟进。</div>';
      return;
    }
    box.innerHTML = state.steps.map(function (step, i) {
      return '<div class="onb-step' + (step.done ? ' done' : '') + '">' +
        '<div class="onb-step-no">' + (step.done ? '✓' : esc(i + 1)) + '</div>' +
        '<div><h3>' + esc(step.title) + (step.done ? ' <span class="onb-done-label">已完成</span>' : '') + '</h3>' +
        '<p>' + esc(step.hint) + '</p></div>' +
        '<a class="btn' + (step.done ? '' : ' btn-primary') + '" href="' + esc(step.href) + '">' +
          (step.done ? '回看' : '去完成') + '</a>' +
        '</div>';
    }).join('');
  }

  function toggle() {
    if (!state) return;
    var want = !state.dismissed;
    fetch('/api/onboarding/dismiss', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: token, dismissed: want })
    }).then(function (r) { return r.json(); }).then(function (j) {
      if (j && j.ok) { state = j; render(); }
      else alert((j && j.error) || '操作失败');
    }).catch(function (e) { alert('操作失败：' + e.message); });
  }

  loadToken().then(loadState).catch(function (e) {
    document.getElementById('onb-steps').innerHTML =
      '<div class="onb-tip">读取上手进度失败：' + esc(e.message) + '</div>';
  });

  var tg = document.getElementById('onb-toggle');
  if (tg) tg.addEventListener('click', toggle);
})();
