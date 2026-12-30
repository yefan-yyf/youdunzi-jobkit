(function () {
  'use strict';

  const $ = function (sel) { return document.querySelector(sel); };

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
  }

  function rateText(rate) {
    if (rate === null || rate === undefined) return '—';
    return Number(rate).toFixed(1) + '%';
  }

  function ratioText(part, whole) {
    if (!whole) return '—';
    return (part * 100 / whole).toFixed(1) + '%';
  }

  function renderSteps(data) {
    const steps = data.steps || [];
    $('#funnel-steps').innerHTML = steps.map(function (step, index) {
      const link = index === 0 ? '' :
        '<div class="funnel-link" aria-hidden="true">' +
          '<span class="funnel-link-rate">' + rateText(step.rate_from_prev) + '</span>' +
          '<span class="funnel-link-arrow">→</span>' +
        '</div>';
      return link +
        '<div class="funnel-step" role="listitem">' +
          '<div class="funnel-step-label">' + esc(step.label) + '</div>' +
          '<div class="funnel-step-count">' + Number(step.count || 0) + '</div>' +
          '<div class="funnel-step-key">' + esc(step.key) + '</div>' +
        '</div>';
    }).join('');
  }

  function renderMetrics(counts) {
    const metrics = [
      ['投递率', counts.applied, counts.evaluated, '已投递 ÷ 已评估'],
      ['回复率', counts.replied, counts.applied, '已回复 ÷ 已投递'],
      ['面试率', counts.interview, counts.applied, '曾进面试 ÷ 已投递'],
      ['Offer 率', counts.offer, counts.applied, 'Offer ÷ 已投递']
    ];
    $('#funnel-metrics').innerHTML = metrics.map(function (item) {
      return '<div class="funnel-metric">' +
        '<div class="funnel-metric-label">' + item[0] + '</div>' +
        '<div class="funnel-metric-value">' + ratioText(item[1], item[2]) + '</div>' +
        '<div class="funnel-metric-hint">' + item[3] + '</div>' +
      '</div>';
    }).join('');
  }

  function renderTable(boxId, rows) {
    const box = $('#' + boxId);
    if (!rows || !rows.length) {
      box.innerHTML = '<div class="placeholder">还没有岗位，等有了数据这里会出现按' +
        (boxId === 'source-table' ? '来源' : '标签') + '的对比。</div>';
      return;
    }
    const columns = [
      ['total', '入库'], ['evaluated', '已评估'], ['applied', '已投递'],
      ['replied', '已回复'], ['interview', '曾进面试'], ['offer', 'Offer']
    ];
    const header = '<tr><th scope="col">' + (boxId === 'source-table' ? '来源' : '标签') + '</th>' +
      columns.map(function (col) { return '<th scope="col" class="num">' + col[1] + '</th>'; }).join('') +
      '<th scope="col" class="num">回复率</th><th scope="col" class="num">面试率</th></tr>';
    const body = rows.map(function (row) {
      return '<tr><td class="name">' + esc(row.name) + '</td>' +
        columns.map(function (col) {
          return '<td class="num">' + Number(row[col[0]] || 0) + '</td>';
        }).join('') +
        '<td class="num">' + rateText(row.reply_rate) + '</td>' +
        '<td class="num">' + rateText(row.interview_rate) + '</td></tr>';
    }).join('');
    box.innerHTML = '<table class="insight-table"><thead>' + header + '</thead><tbody>' + body + '</tbody></table>';
  }

  async function load() {
    let data;
    try {
      const response = await fetch('/api/funnel');
      data = await response.json();
      if (!response.ok || !data || data.ok === false) {
        throw new Error((data && data.error) || ('请求失败（HTTP ' + response.status + '）'));
      }
    } catch (error) {
      $('#funnel-empty').hidden = false;
      $('#funnel-empty').textContent = '漏斗读取失败：' + error.message;
      $('#funnel-steps').innerHTML = '';
      $('#funnel-metrics').innerHTML = '';
      $('#source-table').innerHTML = '';
      $('#tag-table').innerHTML = '';
      return;
    }

    const counts = data.counts || {};
    if (!data.total) {
      $('#funnel-empty').hidden = false;
    }
    $('#funnel-brief').textContent = '共 ' + Number(data.total || 0) + ' 个岗位 · 已拒 ' +
      Number(counts.rejected || 0) + ' · 不投 ' + Number(counts.skipped || 0);
    renderSteps(data);
    renderMetrics(counts);
    renderTable('source-table', data.by_source || []);
    renderTable('tag-table', data.by_tag || []);
  }

  load();
}());
