(function () {
  'use strict';

  const $ = function (sel, root) { return (root || document).querySelector(sel); };
  const spin = {};

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
  }

  function toast(message) {
    const box = $('#toast');
    if (!box) return;
    window.clearTimeout(spin.toast);
    box.textContent = message;
    box.classList.add('show');
    spin.toast = window.setTimeout(function () { box.classList.remove('show'); }, 2400);
  }

  async function request(url, options) {
    const response = await fetch(url, options || {});
    let data = null;
    try { data = await response.json(); } catch (e) { data = null; }
    if (!response.ok || !data || data.ok === false) {
      throw new Error((data && data.error) || ('请求失败（HTTP ' + response.status + '）'));
    }
    return data;
  }

  let stories = [];
  let jobs = [];
  let token = '';
  let editingId = null;

  const storyFields = {
    title: 'sf-title',
    tags: 'sf-tags',
    situation: 'sf-situation',
    task: 'sf-task',
    action: 'sf-action',
    result: 'sf-result',
    reflection: 'sf-reflection',
    evidence: 'sf-evidence'
  };

  function showStoriesError(message) {
    $('#story-list').innerHTML = '<div class="placeholder">故事库读取失败：' + esc(message) + '</div>';
  }

  function showJobsError(message) {
    $('#interview-jobs').innerHTML = '<div class="placeholder">岗位读取失败：' + esc(message) + '</div>';
  }

  function renderStories() {
    const box = $('#story-list');
    if (!stories.length) {
      box.innerHTML = '<div class="placeholder">还没有故事。点右上角「＋ 新增故事」，先写一个你最有把握、最能讲清楚的案例。' +
        '<br>建议准备 5–8 个，覆盖：投放增长、直播运营、团队管理、跨部门协作、危机处理、数据复盘。</div>';
      return;
    }

    box.innerHTML = stories.map(function (story) {
      const tags = (story.tags || []).map(function (tag) {
        return '<span class="tag">' + esc(tag) + '</span>';
      }).join('');
      const parts = [
        ['S', '情景', story.situation],
        ['T', '任务', story.task],
        ['A', '行动', story.action],
        ['R', '结果', story.result],
        ['复盘', '复盘', story.reflection],
        ['证据', '证据 / 数字来源', story.evidence]
      ];
      const star = parts.filter(function (part) {
        return part[2] && String(part[2]).trim();
      }).map(function (part) {
        return '<dt>' + esc(part[0]) + '</dt><dd>' + esc(part[2]) + '</dd>';
      }).join('');

      return '<article class="story-card" data-id="' + esc(story.id) + '">' +
        '<div class="story-top"><h3>' + esc(story.title) + '</h3>' +
        '<div class="story-actions">' +
          '<button class="copy-btn" type="button" data-action="edit">编辑</button>' +
          '<button class="copy-btn danger" type="button" data-action="delete">删除</button>' +
        '</div></div>' +
        (tags ? '<div class="story-tags">' + tags + '</div>' : '') +
        (star ? '<dl class="story-star">' + star + '</dl>' : '') +
      '</article>';
    }).join('');
  }

  function renderJobs() {
    const box = $('#interview-jobs');
    const relevant = jobs.filter(function (job) {
      return job.has_interview || ['已投递', '已回复', '面试中', 'Offer'].indexOf(job.status) !== -1;
    });

    if (!relevant.length) {
      box.innerHTML = '<div class="placeholder">还没有需要面试准备的岗位。先在「全部岗位」收一个岗位、评估并投递，再回来准备面试。</div>';
      return;
    }

    box.innerHTML = relevant.map(function (job) {
      const score = job.score == null ? '' : '<span class="story-score">' + esc(job.score) + ' 分</span>';
      const state = job.has_interview ? '<span class="story-ready">已备面试题</span>' : '<span class="story-todo">待准备</span>';
      return '<a class="interview-job-row" href="/job/' + encodeURIComponent(job.id) + '">' +
        '<div class="interview-job-main"><b>' + esc(job.title) + '</b>' +
          '<span>' + esc(job.company || '公司未填') + (job.city ? ' · ' + esc(job.city) : '') + '</span></div>' +
        '<div class="interview-job-side">' + score +
          '<span class="pill" data-status="' + esc(job.status) + '">' + esc(job.status) + '</span>' + state +
          '<span class="interview-arrow" aria-hidden="true">→</span>' +
        '</div></a>';
    }).join('');
  }

  function clearStoryError() {
    const box = $('#story-error');
    box.textContent = '';
    box.classList.remove('show');
  }

  function setStoryError(message) {
    const box = $('#story-error');
    box.textContent = message;
    box.classList.add('show');
  }

  function openStoryDialog(story) {
    editingId = story ? story.id : null;
    clearStoryError();
    const fields = Object.keys(storyFields);
    fields.forEach(function (name) {
      const input = $('#' + storyFields[name]);
      if (story) {
        input.value = name === 'tags' ? (story.tags || []).join(', ') : (story[name] || '');
      } else {
        input.value = '';
      }
    });
    $('#story-dialog-title').textContent = story ? '编辑面试故事' : '新增面试故事';
    $('#story-save').textContent = story ? '保存修改' : '保存故事';
    const dialog = $('#story-dialog');
    dialog.showModal();
    window.setTimeout(function () { $('#sf-title').focus(); }, 40);
  }

  function valueOf(id) {
    return $('#' + id).value.trim();
  }

  function storyFromForm() {
    return {
      id: editingId,
      title: valueOf('sf-title'),
      tags: valueOf('sf-tags').split(/[,，]/).map(function (tag) { return tag.trim(); }).filter(Boolean),
      situation: valueOf('sf-situation'),
      task: valueOf('sf-task'),
      action: valueOf('sf-action'),
      result: valueOf('sf-result'),
      reflection: valueOf('sf-reflection'),
      evidence: valueOf('sf-evidence')
    };
  }

  async function saveStory(event) {
    event.preventDefault();
    clearStoryError();
    const story = storyFromForm();
    if (!story.title) {
      setStoryError('先写一个故事标题。');
      $('#sf-title').focus();
      return;
    }
    if (!story.situation && !story.task && !story.action && !story.result && !story.reflection) {
      setStoryError('至少写清一个部分：情景、任务、行动、结果或复盘。先别为了填满而编。');
      return;
    }
    const saveButton = $('#story-save');
    saveButton.disabled = true;
    try {
      const result = await request('/api/stories', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': token },
        body: JSON.stringify({ action: 'save', story: story })
      });
      stories = result.stories || [];
      renderStories();
      $('#story-dialog').close();
      toast(story.id ? '故事已更新' : '已加入故事库');
    } catch (error) {
      setStoryError(error.message || '保存失败');
    } finally {
      saveButton.disabled = false;
    }
  }

  async function removeStory(id) {
    const story = stories.filter(function (item) { return item.id === id; })[0];
    if (!story) return;
    if (!window.confirm('删除「' + story.title + '」？删除后无法恢复。')) return;
    try {
      const result = await request('/api/stories', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': token },
        body: JSON.stringify({ action: 'delete', id: id })
      });
      stories = result.stories || [];
      renderStories();
      toast('故事已删除');
    } catch (error) {
      toast(error.message || '删除失败');
    }
  }

  function wireEvents() {
    $('#story-new').addEventListener('click', function () { openStoryDialog(null); });
    $('#story-close').addEventListener('click', function () { $('#story-dialog').close(); });
    $('#story-cancel').addEventListener('click', function () { $('#story-dialog').close(); });
    $('#story-dialog').addEventListener('click', function (event) {
      if (event.target === event.currentTarget) event.currentTarget.close();
    });
    $('#story-form').addEventListener('submit', saveStory);
    $('#story-list').addEventListener('click', function (event) {
      const button = event.target.closest ? event.target.closest('button[data-action]') : null;
      if (!button) return;
      const card = button.closest('.story-card');
      if (!card) return;
      const id = card.dataset.id;
      if (button.dataset.action === 'edit') {
        const story = stories.filter(function (item) { return item.id === id; })[0];
        if (story) openStoryDialog(story);
      } else if (button.dataset.action === 'delete') {
        removeStory(id);
      }
    });
  }

  async function init() {
    wireEvents();
    try {
      const config = await request('/api/config');
      token = config.capture_token || '';
    } catch (error) {
      showStoriesError(error.message);
      showJobsError(error.message);
      return;
    }
    try {
      const result = await request('/api/stories');
      stories = result.stories || [];
      renderStories();
    } catch (error) {
      showStoriesError(error.message);
    }
    try {
      const result = await request('/api/jobs');
      jobs = result.jobs || [];
      renderJobs();
    } catch (error) {
      showJobsError(error.message);
    }
  }

  init();
}());
