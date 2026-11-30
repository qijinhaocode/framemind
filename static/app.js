const TOKEN = document.querySelector('meta[name="framemind-token"]')?.content || '';
const $ = (s) => document.querySelector(s);
let currentRoot = '';
let currentVideo = null;
let plans = [];
let searchMode = 'video';
let analyzeTimer = null;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function api(path, options = {}) {
  const opt = { ...options, headers: { ...(options.headers || {}) } };
  if (opt.body) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(opt.body);
  }
  opt.headers['x-framemind-token'] = TOKEN;
  const res = await fetch(path, opt);
  let data;
  try { data = await res.json(); } catch (e) { data = { error: `HTTP ${res.status}` }; }
  if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  return data;
}

function msg(text, kind = 'ok') {
  const box = $('#msg');
  if (!box) return;
  box.textContent = text;
  box.className = `msg show ${kind}`;
}

function fmtDur(sec) {
  if (!sec && sec !== 0) return '—';
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

async function loadStatus() {
  try {
    const s = await api('/api/status');
    $('#chipFfprobe').textContent = s.ffprobe.slice(0, 42);
    $('#chipDb').textContent = s.db_path;
    $('#chipTotal').textContent = `${s.total_videos} 个视频`;
    renderRoots(s.roots);
  } catch (e) { msg('状态加载失败：' + e.message, 'err'); }
}

function renderRoots(roots) {
  const box = $('#roots');
  if (!roots.length) { box.innerHTML = '<div class="muted">尚无扫描记录</div>'; return; }
  box.innerHTML = roots.map(r =>
    `<div class="root-item ${r.root_path === currentRoot ? 'active' : ''}" data-root="${esc(r.root_path)}">${esc(r.root_path)}<div class="muted tiny">${esc(r.last_scan_at || '未扫描')}</div></div>`
  ).join('');
  box.querySelectorAll('.root-item').forEach(el => el.onclick = () => {
    currentRoot = el.dataset.root;
    $('#folder').value = currentRoot;
    loadStatus();
    loadVideos();
  });
}

async function loadVideos(q = '') {
  const params = new URLSearchParams();
  if (currentRoot && searchMode === 'video') params.set('root', currentRoot);
  if (q) params.set('q', q);
  const isScene = searchMode === 'scene';
  const isDialogue = searchMode === 'dialogue';
  const endpoint = isScene ? '/api/scenes/search'
    : isDialogue ? (q ? '/api/timeline/search' : '/api/timeline') : '/api/videos';
  const data = await api(endpoint + '?' + params.toString());
  const results = data.results || [];
  $('#listTitle').textContent = isScene
    ? `片段搜索 · ${data.count ?? results.length}`
    : isDialogue ? `对话时间线 · ${data.count ?? results.length}`
    : (q ? `搜索结果 · ${data.count}` : `素材列表 · ${data.total ?? results.length}`);
  $('#listHead').innerHTML = isScene
    ? '<tr><th>时间码</th><th>画面描述</th><th>情绪</th><th>视频</th></tr>'
    : isDialogue ? '<tr><th>时间码</th><th>对白内容</th><th>视频</th></tr>'
    : '<tr><th>文件</th><th>拍摄时间</th><th>来源</th><th>时长</th><th>分辨率</th></tr>';
  const tbody = $('#rows');
  if (!results.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="muted">${
      isScene ? '没有匹配的片段（先对视频分析画面）'
      : isDialogue ? '没有对白（先批量转录）' : '没有匹配的视频'}</td></tr>`;
    return;
  }
  if (isScene) {
    tbody.innerHTML = results.map((s, i) => `
      <tr data-id="${esc(s.video_id)}" data-seg="${i}">
        <td class="t">${fmtDur(s.start)}–${fmtDur(s.end)}</td>
        <td>${esc(s.objective || '')}<div class="muted tiny">${esc(s.edit_hint || '')}</div></td>
        <td>${(s.mood || []).map(m => `<span class="mood-pill">${esc(m)}</span>`).join('')}</td>
        <td>${esc(s.current_name)}</td>
      </tr>`).join('');
  } else if (isDialogue) {
    tbody.innerHTML = results.map((s, i) => `
      <tr data-id="${esc(s.video_id)}" data-seg="${i}">
        <td class="t">${fmtDur(s.start)}–${fmtDur(s.end)}</td>
        <td>${esc(s.text || '')}</td>
        <td>${esc(s.current_name)}</td>
      </tr>`).join('');
  } else {
    tbody.innerHTML = results.map(v => `
      <tr data-id="${esc(v.video_id)}" class="${currentVideo?.video_id === v.video_id ? 'active' : ''}">
        <td>${esc(v.current_name)}<div class="muted tiny">${v.media_kind === 'image' ? '🖼 图片' : '🎬 视频'}${v.content_text ? ' · ' + esc(v.content_text.slice(0, 45)) : ''}</div></td>
        <td>${esc((v.recorded_at || '').slice(0, 19).replace('T', ' ')) || '—'}</td>
        <td><span class="tiny">${esc(v.time_source || '—')}</span></td>
        <td>${v.media_kind === 'image' ? '—' : fmtDur(v.duration_sec)}</td>
        <td>${v.width && v.height ? `${v.width}×${v.height}` : '—'}</td>
      </tr>`).join('');
  }
  tbody.querySelectorAll('tr[data-id]').forEach(tr => tr.onclick = async () => {
    const seg = tr.dataset.seg !== undefined ? results[+tr.dataset.seg] : null;
    await selectVideo(tr.dataset.id, seg ? seg.start : null);
    document.querySelectorAll('#rows tr').forEach(x => x.classList.toggle('active', x === tr));
  });
  if (q && data.note) msg(`搜索模式：${data.note}`, 'ok');
}

async function selectVideo(id, highlightStart = null) {
  const v = await api('/api/video/' + encodeURIComponent(id));
  currentVideo = v;
  renderDetail(v);
  document.querySelectorAll('#rows tr[data-id]').forEach(tr =>
    tr.classList.toggle('active', tr.dataset.id === id));
  await loadTimeline(id, highlightStart);
  await refreshAnalyzeStatus();
}

function renderDetail(v) {
  const kv = [
    ['原始文件名', v.original_name], ['当前文件名', v.current_name],
    ['video_id', v.video_id], ['拍摄时间', v.recorded_at || '—'],
    ['时间来源', v.time_source || '—'], ['时长', fmtDur(v.duration_sec)],
    ['分辨率', v.width && v.height ? `${v.width}×${v.height}` : '—'],
    ['帧率', v.fps ?? '—'], ['编码', v.codec || '—'],
    ['设备', v.device_model || '—'], ['方向', v.orientation || '—'],
    ['路径', v.abs_path], ['SHA256', v.sha256 || '未计算'],
  ];
  $('#detail').innerHTML = `
    <div id="msg" class="msg"></div>
    <div class="kv">${kv.map(([k, val]) => `<div class="k">${esc(k)}</div><div class="v">${esc(val)}</div>`).join('')}</div>
    <div class="field"><label>人工备注（格式：地点|内容摘要）</label><textarea id="notes">${esc(v.manual_notes || '')}</textarea></div>
    <div class="field"><label>人工标签（逗号分隔）</label><input type="text" id="tags" value="${esc(v.manual_tags || '')}"></div>
    <div class="row"><button id="btnSaveNotes">保存标注</button><button id="btnSha">计算完整 SHA256</button></div>
    <hr style="border:0;border-top:1px solid var(--line);margin:14px 0">
    <div class="row"><button id="btnPreview">重命名预览</button><button id="btnPreviewAi">AI 生成摘要预览</button><button id="btnApply" class="primary" disabled>应用选中</button></div>
    <div class="hint">命名格式：YYYYMMDD_NNN_地点_内容摘要。AI 摘要用本地模型读画面+对白生成（需先分析画面或转录）；人工备注优先。预览不写文件，应用后可撤销。</div>
    <div id="plans" style="margin-top:10px"></div>
    <hr style="border:0;border-top:1px solid var(--line);margin:14px 0">
    <div class="field"><label>视觉分析 · Qwen2.5VL 本地画面理解</label>
      <div class="row"><button id="btnAnalyze">分析画面</button><button id="btnAnalyzeForce">强制重分析</button>
        <span id="analyzeStatus" class="tiny muted"><span class="status-dot"></span>状态查询中…</span></div>
      <div class="hint">不修改原视频；代表帧缓存在本地。分析在后台进行，刷新页面后可继续查看。</div>
    </div>
    <div id="timeline" style="margin-top:10px"><div class="muted tiny">加载场景时间线…</div></div>`;

  $('#btnSaveNotes').onclick = async () => {
    try {
      const updated = await api(`/api/video/${encodeURIComponent(v.video_id)}/notes`, {
        method: 'POST', body: { notes: $('#notes').value, tags: $('#tags').value },
      });
      currentVideo = updated; msg('标注已保存，旁路 JSON 已同步'); await loadVideos($('#search').value.trim());
    } catch (e) { msg('保存失败：' + e.message, 'err'); }
  };
  $('#btnSha').onclick = async () => {
    try {
      const r = await api('/api/sha256', { method: 'POST', body: { videoId: v.video_id } });
      msg('SHA256: ' + r.sha256); await selectVideo(v.video_id);
    } catch (e) { msg('计算失败：' + e.message, 'err'); }
  };
  $('#btnPreview').onclick = () => previewRename(currentRoot || v.root_path, false);
  $('#btnPreviewAi').onclick = () => previewRename(currentRoot || v.root_path, true);
  $('#btnApply').onclick = () => applyRename();
  $('#btnAnalyze').onclick = () => startAnalyze(false);
  $('#btnAnalyzeForce').onclick = () => startAnalyze(true);
}

// ---------- V0.3 视觉分析 UI ----------

async function loadTimeline(videoId, highlightStart = null) {
  const box = $('#timeline');
  if (!box) return;
  try {
    const scenes = await api(`/api/video/${encodeURIComponent(videoId)}/scenes`);
    if (!scenes.length) {
      box.innerHTML = '<div class="muted tiny">尚无视觉场景。点上方「分析画面」生成。</div>';
      return;
    }
    box.innerHTML = '<div class="field"><label>场景时间线（' + scenes.length + ' 段）</label></div>' +
      scenes.map((s, i) => `
        <div class="seg" data-start="${s.start}" id="seg-${i}">
          <img src="/api/frame?video_id=${encodeURIComponent(videoId)}&segment_id=${s.segment_id}" alt="代表帧">
          <div style="flex:1">
            <div class="t">${fmtDur(s.start)} – ${fmtDur(s.end)} <span class="muted tiny">${esc(s.model || '')}</span></div>
            <div class="desc">${esc(s.objective || '')}</div>
            <div>${(s.mood || []).map(m => `<span class="mood-pill">${esc(m)}</span>`).join('')}</div>
            <div class="hintline">剪辑建议：${esc(s.edit_hint || '—')}</div>
          </div>
        </div>`).join('');
    if (highlightStart != null) highlightScene(highlightStart);
  } catch (e) {
    box.innerHTML = '<div class="muted tiny">时间线加载失败：' + esc(e.message) + '</div>';
  }
}

function highlightScene(start) {
  const segs = Array.from(document.querySelectorAll('#timeline .seg'));
  if (!segs.length) return;
  let best = segs[0], diff = Infinity;
  for (const el of segs) {
    const d = Math.abs(parseFloat(el.dataset.start) - start);
    if (d < diff) { diff = d; best = el; }
  }
  segs.forEach(el => el.classList.toggle('active', el === best));
  best.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

const STATUS_TEXT = { running: '分析中', done: '已完成', partial: '部分失败', failed: '失败', none: '未分析' };

function setStatusHtml(st) {
  const label = $('#analyzeStatus');
  if (!label) return;
  const status = st.status || 'none';
  label.innerHTML = `<span class="status-dot ${esc(status)}"></span>${STATUS_TEXT[status] || esc(status)} · ${st.segment_count || 0} 段${st.model ? ' · ' + esc(st.model) : ''}`;
}

async function refreshAnalyzeStatus() {
  if (!currentVideo) return;
  try {
    const st = await api(`/api/video/${encodeURIComponent(currentVideo.video_id)}/analyze/status`);
    setStatusHtml(st);
    if (st.status === 'running') pollAnalyze();
  } catch (e) {
    const label = $('#analyzeStatus');
    if (label) label.textContent = '状态查询失败';
  }
}

async function startAnalyze(force) {
  if (!currentVideo) return;
  try {
    await api(`/api/video/${encodeURIComponent(currentVideo.video_id)}/analyze`, {
      method: 'POST', body: { force }
    });
    msg('已加入分析队列（每帧约需 10–20 秒）', 'ok');
    pollAnalyze();
  } catch (e) { msg('启动分析失败：' + e.message, 'err'); }
}

function pollAnalyze() {
  if (analyzeTimer) clearInterval(analyzeTimer);
  const id = currentVideo?.video_id;
  if (!id) return;
  let ticks = 0;
  analyzeTimer = setInterval(async () => {
    if (!currentVideo || currentVideo.video_id !== id) {
      clearInterval(analyzeTimer); analyzeTimer = null; return;
    }
    try {
      const st = await api(`/api/video/${encodeURIComponent(id)}/analyze/status`);
      setStatusHtml(st);
      if (st.status !== 'running' && st.status !== 'none') {
        clearInterval(analyzeTimer); analyzeTimer = null;
        await loadTimeline(id);
        msg(`分析结束：${STATUS_TEXT[st.status] || st.status}，共 ${st.segment_count || 0} 段`,
            st.status === 'done' ? 'ok' : 'err');
      }
    } catch (e) { /* 轮询失败静默重试 */ }
    if (++ticks > 600) { clearInterval(analyzeTimer); analyzeTimer = null; }
  }, 1500);
}

async function previewRename(root, useAi = false) {
  if (useAi) msg('正在用本地模型生成摘要（每条几秒），请稍候…', 'ok');
  try {
    const data = await api('/api/rename/preview', { method: 'POST', body: { root, useAi } });
    plans = data.plans;
    const box = $('#plans');
    if (!box) return;
    const tag = (s) => `<span class="src-tag ${esc(s)}">${s === 'ai' ? 'AI' : s === 'manual' ? '人工' : '兜底'}</span>`;
    box.innerHTML = plans.map((p, i) => `
      <div class="plan">
        <div class="old">${esc(p.old_path.split('/').pop())}</div>
        <div class="new">${esc(p.new_name)} ${tag(p.name_source || 'fallback')}</div>
        <div class="muted tiny">${esc(p.recorded_at || '')} · ${esc(p.time_source || '')}</div>
        <div class="row" style="margin-top:5px">
          <label class="chk tiny"><input type="checkbox" class="planChk" data-i="${i}" checked> 选中</label>
          <button class="danger tiny" data-undo="${p.plan_id}">撤销</button>
        </div>
      </div>`).join('') || '<div class="muted">根目录没有视频</div>';
    box.querySelectorAll('[data-undo]').forEach(btn => btn.onclick = () => undoByName(btn.dataset.undo));
    $('#btnApply').disabled = false;
    const aiCount = plans.filter(p => p.name_source === 'ai').length;
    msg(`预览生成 ${data.count} 条建议${useAi ? `（AI 摘要 ${aiCount} 条）` : ''}，尚未改动任何文件`);
  } catch (e) { msg('预览失败：' + e.message, 'err'); }
}

async function applyRename() {
  const ids = Array.from(document.querySelectorAll('.planChk:checked')).map(c => plans[+c.dataset.i].plan_id);
  if (!ids.length) { msg('没有选中的计划', 'err'); return; }
  try {
    const r = await api('/api/rename/apply', { method: 'POST', body: { planIds: ids } });
    msg(`已应用 ${r.applied.length} 条${r.failed.length ? '，失败 ' + r.failed.length + ' 条：' + JSON.stringify(r.failed) : ''}`, r.failed.length ? 'err' : 'ok');
    await loadVideos(); if (currentVideo) await selectVideo(currentVideo.video_id);
  } catch (e) { msg('应用失败：' + e.message, 'err'); }
}

async function undoByName(planId) {
  try {
    const r = await api('/api/rename/undo', { method: 'POST', body: { planId: Number(planId) } });
    msg(r.ok ? `已撤销：${r.restored}` : `撤销失败：${r.error}`, r.ok ? 'ok' : 'err');
    await loadVideos(); if (currentVideo) await selectVideo(currentVideo.video_id);
  } catch (e) { msg('撤销失败：' + e.message, 'err'); }
}

$('#btnPick').onclick = async () => {
  try {
    const r = await api('/api/picker', { method: 'POST' });
    if (r.ok) { $('#folder').value = r.path; currentRoot = r.path; }
    else if (!r.cancelled) msg(r.error || '选择失败', 'err');
  } catch (e) { msg('选择失败：' + e.message, 'err'); }
};

$('#btnScan').onclick = async () => {
  const root = $('#folder').value.trim();
  if (!root) { msg('请先选择或输入文件夹', 'err'); return; }
  $('#btnScan').disabled = true;
  try {
    const r = await api('/api/scan', { method: 'POST', body: { root, writeJson: $('#writeJson').checked } });
    currentRoot = root;
    msg(r.status === 'done'
      ? `扫描完成：发现 ${r.files_found}，新增 ${r.files_new}，变更 ${r.files_changed}，删除 ${r.files_deleted}`
      : `扫描失败：${r.error}`, r.status === 'done' ? 'ok' : 'err');
    await loadStatus(); await loadVideos();
  } catch (e) { msg('扫描失败：' + e.message, 'err'); }
  finally { $('#btnScan').disabled = false; }
};

$('#btnSearch').onclick = async () => {
  try { await loadVideos($('#search').value.trim()); }
  catch (e) { msg('搜索失败：' + e.message, 'err'); }
};
$('#search').addEventListener('keydown', e => { if (e.key === 'Enter') $('#btnSearch').click(); });
$('#btnClear').onclick = () => { $('#search').value = ''; loadVideos(); };
$('#searchMode').onchange = () => loadVideos($('#search').value.trim());

// ---------- 语音转录 UI ----------
let asrJobId = null;
let asrTimer = null;
let asrLastResult = null;

function asrProgress(text, pct = null) {
  const label = $('#asrProgress');
  const bar = $('#asrBar');
  if (label) label.textContent = text || '';
  if (!bar) return;
  if (pct == null) {
    // 不确定进度：清除状态色，宽度不动（保留上一次的真实进度）
    bar.classList.remove('done', 'failed');
    return;
  }
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  const fill = bar.querySelector('i');
  if (fill) fill.style.width = p + '%';
  bar.classList.toggle('done', p >= 100);
  bar.classList.remove('failed');
}

function asrReset() {
  const bar = $('#asrBar');
  if (!bar) return;
  bar.classList.remove('done', 'failed');
  const fill = bar.querySelector('i');
  if (fill) fill.style.width = '0%';
}

function downloadText(text, filename) {
  const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.click();
  URL.revokeObjectURL(url);
}

$('#btnOpenAsr').onclick = () => $('#asrModal').classList.add('show');
$('#asrClose').onclick = () => $('#asrModal').classList.remove('show');
$('#asrModal').onclick = (e) => { if (e.target.id === 'asrModal') $('#asrModal').classList.remove('show'); };

$('#asrPick').onclick = async () => {
  try {
    const r = await api('/api/picker/file', { method: 'POST' });
    if (r.ok) $('#asrPath').value = r.path;
    else if (!r.cancelled) asrProgress('选择失败：' + (r.error || '未知错误'));
  } catch (e) { asrProgress('选择失败：' + e.message); }
};

$('#asrStart').onclick = async () => {
  const path = $('#asrPath').value.trim();
  if (!path) { asrProgress('请先选择或粘贴文件路径'); return; }
  if (asrTimer) { clearInterval(asrTimer); asrTimer = null; }
  asrLastResult = null;
  $('#asrDownloadSrt').disabled = true;
  $('#asrDownloadTxt').disabled = true;
  $('#asrTranscript').textContent = '准备中…';
  $('#asrStart').disabled = true;
  asrReset();
  asrProgress('任务已提交，处理中…', 0);
  try {
    const r = await api('/api/transcribe', {
      method: 'POST',
      body: {
        path,
        model: $('#asrModel').value,
        lang: $('#asrLang').value,
        force: $('#asrForce').checked,
      },
    });
    asrJobId = r.jobId;
    asrTimer = setInterval(async () => {
      try {
        const st = await api('/api/transcribe/status?jobId=' + encodeURIComponent(asrJobId));
        const pct = st.progress_pct ?? (st.status === 'done' ? 100 : null);
        asrProgress(st.progress || st.status, pct);
        if (st.status === 'done' || st.status === 'failed') {
          clearInterval(asrTimer); asrTimer = null;
          $('#asrStart').disabled = false;
          if (st.status === 'failed') {
            const bar = $('#asrBar'); if (bar) bar.classList.add('failed');
            asrProgress('失败：' + (st.error || '未知错误'), null);
            $('#asrTranscript').textContent = '转录失败，请检查文件是否有音轨、路径是否正确。';
            return;
          }
          const result = await api('/api/transcribe/result?jobId=' + encodeURIComponent(asrJobId));
          // 更新统一内容层（让命名/搜索用上这次转录的可信对白）
          try { await api('/api/content/build', { method: 'POST', body: { path: st.path } }); } catch (_) {}
          asrLastResult = result;
          $('#asrTranscript').textContent = result.text;
          $('#asrDownloadSrt').disabled = false;
          $('#asrDownloadTxt').disabled = false;
          const base = (result.video || 'transcript').split('/').pop().replace(/\.[^.]+$/, '');
          $('#asrDownloadSrt').dataset.name = base + '.srt';
          $('#asrDownloadTxt').dataset.name = base + '.txt';
          asrProgress(result.cached ? '已有文字稿，直接载入（模型/语言一致）' : '完成 · 已保存到视频旁边', 100);
        }
      } catch (e) { asrProgress('状态查询失败：' + e.message); }
    }, 1500);
  } catch (e) {
    asrProgress('启动失败：' + e.message);
    $('#asrStart').disabled = false;
  }
};

$('#asrDownloadSrt').onclick = () => {
  if (asrLastResult) downloadText(asrLastResult.srt, $('#asrDownloadSrt').dataset.name || 'transcript.srt');
};
$('#asrDownloadTxt').onclick = () => {
  if (asrLastResult) downloadText(asrLastResult.text, $('#asrDownloadTxt').dataset.name || 'transcript.txt');
};

// ---------- V0.4 批量转录 ----------
let batchJobId = null;
let batchTimer = null;

function batchSetProgress(pct, text) {
  const bar = $('#batchBar'), fill = bar?.querySelector('i');
  if (fill) fill.style.width = Math.max(0, Math.min(100, pct || 0)) + '%';
  bar?.classList.toggle('done', pct >= 100);
  $('#batchProgress').textContent = text || '';
}

// ---------- V0.5 自动理解（图片+视频→统一内容层，可中断/续跑）----------
let understandJobId = null;
let understandTimer = null;

const U_LABEL = { queued: '排队中', running: '运行中', done: '已完成',
                  cancelled: '已停止', interrupted: '已中断' };

function uShow(st) {
  const panel = $('#understandPanel');
  panel.classList.add('show');
  panel.classList.remove('st-cancelled', 'st-interrupted');
  if (st.status === 'cancelled') panel.classList.add('st-cancelled');
  if (st.status === 'interrupted') panel.classList.add('st-interrupted');
  $('#uStatus').textContent = U_LABEL[st.status] || st.status;
  $('#uStatus').className = 'chip' + (st.status === 'done' ? '' : ' gray');
  const pct = Math.max(0, Math.min(100, st.progress_pct || 0));
  const fill = $('#uBar').querySelector('i');
  fill.style.width = pct + '%';
  $('#uBar').classList.toggle('done', st.status === 'done');
  $('#uProgress').textContent = `${st.done || 0}/${st.total || 0} · ${pct}% · ${st.progress || ''}`;
  $('#btnUnderstandStop').disabled = !['queued', 'running'].includes(st.status);
  const canResume = ['done', 'cancelled', 'interrupted'].includes(st.status)
    && (st.total || 0) > (st.done || 0);
  $('#btnUnderstandResume').disabled = !canResume;
}

async function uPoll(jobId, { notify = false } = {}) {
  try {
    const st = await api('/api/understand/status?jobId=' + encodeURIComponent(jobId));
    uShow(st);
    if (st.status === 'done') {
      if (understandTimer) { clearInterval(understandTimer); understandTimer = null; }
      $('#btnUnderstand').disabled = false;
      const fails = (st.failed || []).length;
      if (notify) msg(`自动理解完成：成功 ${st.done}，失败 ${fails}。刷新列表可看到内容摘要`, fails ? 'err' : 'ok');
      await loadVideos($('#search').value.trim());
    } else if (st.status === 'cancelled' || st.status === 'interrupted') {
      if (understandTimer) { clearInterval(understandTimer); understandTimer = null; }
      $('#btnUnderstand').disabled = false;
      if (notify) msg('自动理解已停止，点「继续上次」从断点续跑', 'ok');
      await loadVideos($('#search').value.trim());
    }
    return st;
  } catch (e) { msg('状态查询失败：' + e.message, 'err'); return null; }
}

function uStartPolling(jobId) {
  understandJobId = jobId;
  if (understandTimer) clearInterval(understandTimer);
  understandTimer = setInterval(() => uPoll(jobId, { notify: true }), 2000);
}

$('#btnUnderstand').onclick = async () => {
  const root = currentRoot || $('#folder').value.trim();
  if (!root) { msg('请先选择并扫描一个文件夹', 'err'); return; }
  try {
    const pv = await api('/api/understand/preview?root=' + encodeURIComponent(root));
    const text = `将自动理解 ${pv.total} 个素材：${pv.images} 张图片（画面描述）+ ${pv.videos} 个视频（${pv.todo_vision} 个待理解画面）\n`
      + `本次待处理：画面 ${pv.todo_vision} 个 / 转录 ${pv.todo_asr} 个（已理解的自动跳过）\n`
      + `无清晰人声的素材会靠画面命名，可信对白会并入内容层。\n\n后台运行，可随时「停止」，刷新页面也能续看进度。开始吗？`;
    if (!confirm(text)) return;
    const r = await api('/api/understand/start', { method: 'POST', body: { root } });
    if (!r.ok) { msg('启动失败：' + (r.error || '未知'), 'err'); return; }
    $('#btnUnderstand').disabled = true;
    $('#understandPanel').dataset.root = root;
    msg('自动理解已启动，后台运行中…', 'ok');
    uStartPolling(r.jobId);
  } catch (e) { msg('启动自动理解失败：' + e.message, 'err'); }
};

$('#btnUnderstandStop').onclick = async () => {
  if (!understandJobId) return;
  if (!confirm('停止后当前素材跑完即止，未完成的下次可「继续上次」从断点续跑。确认停止？')) return;
  try {
    await api('/api/understand/stop', { method: 'POST', body: { jobId: understandJobId } });
    msg('已请求停止，当前素材完成后即止…', 'ok');
  } catch (e) { msg('停止失败：' + e.message, 'err'); }
};

$('#btnUnderstandResume').onclick = async () => {
  if (!understandJobId) return;
  try {
    const r = await api('/api/understand/resume', { method: 'POST', body: { jobId: understandJobId } });
    if (!r.ok) { msg('续跑失败：' + (r.error || '未知'), 'err'); return; }
    $('#btnUnderstand').disabled = true;
    msg('已从断点续跑，已理解的素材自动跳过', 'ok');
    uStartPolling(r.jobId);
  } catch (e) { msg('续跑失败：' + e.message, 'err'); }
};

$('#btnUnderstandDismiss').onclick = () => {
  $('#understandPanel').classList.remove('show');
};

// 页面加载后恢复：有活跃 job 就续显进度，有中断/停止 job 就提示可续跑
async function restoreUnderstand() {
  try {
    const st = await api('/api/understand/latest' + (currentRoot ? '?root=' + encodeURIComponent(currentRoot) : ''));
    if (!st) return;
    uShow(st);
    if (st.status === 'queued' || st.status === 'running') {
      $('#btnUnderstand').disabled = true;
      uStartPolling(st.job_id);
    }
  } catch (_) {}
}

$('#btnOpenBatch').onclick = () => {
  if (!$('#batchRoot').value && currentRoot) $('#batchRoot').value = currentRoot;
  $('#batchModal').classList.add('show');
};
$('#batchClose').onclick = () => $('#batchModal').classList.remove('show');
$('#batchModal').onclick = (e) => { if (e.target.id === 'batchModal') $('#batchModal').classList.remove('show'); };

$('#batchPreview').onclick = async () => {
  const root = $('#batchRoot').value.trim() || currentRoot;
  if (!root) { $('#batchPreviewBox').textContent = '请先选择文件夹或输入路径'; return; }
  try {
    const r = await api('/api/batch/preview?root=' + encodeURIComponent(root)
      + '&model=' + $('#batchModel').value + '&lang=' + $('#batchLang').value
      + '&force=' + $('#batchForce').checked);
    $('#batchPreviewBox').innerHTML = `共 <b>${r.total}</b> 个视频：待转录 <b style="color:var(--accent)">${r.todo}</b>，跳过 ${r.skipped}（已有对白）。`
      + (r.todo ? '<br>前几个：' + r.files.slice(0, 5).map(f => esc(f.name)).join('、') : '');
  } catch (e) { $('#batchPreviewBox').textContent = '预览失败：' + e.message; }
};

$('#batchStart').onclick = async () => {
  const root = $('#batchRoot').value.trim() || currentRoot;
  if (!root) { batchSetProgress(0, '请先选择文件夹'); return; }
  if (batchTimer) { clearInterval(batchTimer); batchTimer = null; }
  $('#batchStart').disabled = true;
  $('#batchLog').textContent = '';
  batchSetProgress(0, '提交任务中…');
  try {
    const r = await api('/api/batch/start', { method: 'POST', body: {
      root, model: $('#batchModel').value, lang: $('#batchLang').value,
      force: $('#batchForce').checked,
    }});
    batchJobId = r.jobId;
    batchTimer = setInterval(async () => {
      try {
        const st = await api('/api/batch/status?jobId=' + encodeURIComponent(batchJobId));
        batchSetProgress(st.progress_pct || 0, st.progress || st.status);
        $('#batchLog').textContent = (st.failed || []).map(f => `${f.name}: ${f.error}`).join('\n');
        if (st.status === 'done') {
          clearInterval(batchTimer); batchTimer = null;
          $('#batchStart').disabled = false;
          msg(`批量转录完成：成功 ${st.done}，失败 ${(st.failed||[]).length}。现在可以用「搜对话」或「对话时间线」查对白`, 'ok');
          if (searchMode === 'dialogue') loadVideos($('#search').value.trim());
        }
      } catch (e) { batchSetProgress(0, '状态查询失败：' + e.message); }
    }, 1500);
  } catch (e) {
    batchSetProgress(0, '启动失败：' + e.message);
    $('#batchStart').disabled = false;
  }
};

// ---------- V0.4 对话时间线 ----------
function renderTimeline(results) {
  const box = $('#timelineList');
  if (!results.length) { box.innerHTML = '<div class="muted">暂无对白。先「批量转录」整个素材库。</div>'; return; }
  box.innerHTML = results.map((s, i) => `
    <div class="tl-item" data-id="${esc(s.video_id)}" data-start="${s.start}" data-i="${i}">
      <div class="tc">${fmtDur(s.start)}–${fmtDur(s.end)} · ${esc(s.recorded_at || '').slice(0,10)}</div>
      <div class="tx">${esc(s.text || '')}</div>
      <div class="muted tiny">${esc(s.current_name || '')}</div>
    </div>`).join('');
  box.querySelectorAll('.tl-item').forEach(el => el.onclick = async () => {
    $('#timelineModal').classList.remove('show');
    await selectVideo(el.dataset.id, parseFloat(el.dataset.start));
  });
}

async function loadTimelineView(q = '') {
  try {
    const st = await api('/api/timeline/stats' + (currentRoot ? '?root=' + encodeURIComponent(currentRoot) : ''));
    $('#timelineStats').innerHTML = `
      <div class="stat"><div class="n">${st.total_videos}</div><div class="l">素材总数</div></div>
      <div class="stat"><div class="n">${st.videos_with_dialogue}</div><div class="l">有对白</div></div>
      <div class="stat"><div class="n">${st.dialogue_segments}</div><div class="l">对白片段</div></div>`;
    const data = q
      ? await api('/api/timeline/search?q=' + encodeURIComponent(q) + (currentRoot ? '&root=' + encodeURIComponent(currentRoot) : ''))
      : await api('/api/timeline' + (currentRoot ? '?root=' + encodeURIComponent(currentRoot) : ''));
    renderTimeline(data.results || []);
  } catch (e) { $('#timelineList').textContent = '加载失败：' + e.message; }
}

$('#btnOpenTimeline').onclick = () => { $('#timelineModal').classList.add('show'); loadTimelineView(); };
$('#timelineClose').onclick = () => $('#timelineModal').classList.remove('show');
$('#timelineModal').onclick = (e) => { if (e.target.id === 'timelineModal') $('#timelineModal').classList.remove('show'); };
$('#timelineSearchBtn').onclick = () => loadTimelineView($('#timelineSearch').value.trim());
$('#timelineClear').onclick = () => { $('#timelineSearch').value = ''; loadTimelineView(); };
$('#timelineSearch').addEventListener('keydown', e => { if (e.key === 'Enter') $('#timelineSearchBtn').click(); });

loadStatus();
restoreUnderstand();  // 恢复上次任务进度条（含中断/停止后的「继续上次」）
