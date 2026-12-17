'use strict';
const $ = (id) => document.getElementById(id);
const API = '';
let uploaded = false;
let poller = null;
let mapFeatures = [];
let selectedCountries = ['LKA'];
let latestOutputs = [];
let sourceVideoUrl = null;
let previewedOutputName = null;
let comparisonVisible = false;
let pollCount = 0;
let renderActive = false;
let lastJobsRefresh = 0;
let currentTheme = 'dark';

const MAP_URL = 'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/ca96624a56bd078437bca8184e78163e5039ad19/geojson/ne_110m_admin_0_countries.geojson';

window.addEventListener('beforeunload', (event) => {
  if (!renderActive) return;
  event.preventDefault();
  event.returnValue = '';
});

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function prettyBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1073741824) return `${(n / 1048576).toFixed(1)} MB`;
  return `${(n / 1073741824).toFixed(2)} GB`;
}
function prettyTime(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) return '—';
  const s = Math.max(0, Math.round(Number(seconds)));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}
function setStatus(status) {
  const el = $('status');
  el.className = `status ${status || 'idle'}`;
  el.innerHTML = `<i></i> ${escapeHtml((status || 'idle').toUpperCase())}`;
}
function setMessage(title, message) {
  $('activityTitle').textContent = title;
  $('activityMessage').textContent = message;
}
async function api(path, options = {}) {
  const response = await fetch(API + path, options);
  let data = {};
  try { data = await response.json(); } catch (_) { /* non-JSON error */ }
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
}

function sourceReady(data) {
  uploaded = true;
  $('fileName').textContent = data.filename;
  $('uploadState').textContent = data.size ? `${prettyBytes(data.size)} · ready for rendering` : 'Stored on this PC · ready for rendering';
  $('sourceEmpty').hidden = true;
  const video = $('sourceVideo');
  video.hidden = false;
  video.src = `${data.preview_url || '/api/input/video'}?v=${Date.now()}`;
  video.load();
  $('renderBtn').disabled = false;
  $('queueBtn').disabled = false;
}
async function chooseFile(file) {
  if (!file) return;
  if (!file.type.startsWith('video/') && !/\.(mp4|mov|mkv|avi|webm|m4v)$/i.test(file.name)) {
    $('uploadState').textContent = 'That file does not appear to be a supported video.';
    return;
  }
  $('fileName').textContent = file.name;
  $('uploadState').textContent = `Uploading ${file.name}…`;
  $('renderBtn').disabled = true;
  $('queueBtn').disabled = true;
  const progress = $('uploadProgress');
  progress.hidden = false;
  progress.classList.add('indeterminate');
  const form = new FormData();
  form.append('file', file);
  try {
    const data = await api('/api/upload', {method:'POST', body:form});
    sourceReady(data);
  } catch (error) {
    uploaded = false;
    $('uploadState').textContent = `Upload failed: ${error.message}`;
  } finally {
    progress.hidden = true;
    progress.classList.remove('indeterminate');
    $('queueBtn').disabled = !uploaded;
  }
}

function featureCode(feature) {
  const p = feature.properties || {};
  const code = p.ADM0_A3 || p.ISO_A3_EH || p.ISO_A3 || p.SOV_A3 || '';
  return String(code).toUpperCase();
}
function featureName(feature) {
  const p = feature.properties || {};
  return p.ADMIN || p.NAME || p.NAME_EN || p.SOVEREIGNT || featureCode(feature);
}
function projectPoint(lon, lat, width, height) {
  const x = (lon + 180) / 360 * width;
  const clamped = Math.max(-85, Math.min(85, lat));
  const y = (90 - clamped) / 180 * height;
  return [x, y];
}
function ringToPath(ring, width, height) {
  if (!ring || ring.length < 3) return '';
  let d = '';
  let previousLon = null;
  for (let i = 0; i < ring.length; i++) {
    const [lon, lat] = ring[i];
    const [x, y] = projectPoint(lon, lat, width, height);
    if (i === 0 || Math.abs(lon - previousLon) > 180) d += `M${x.toFixed(2)},${y.toFixed(2)}`;
    else d += `L${x.toFixed(2)},${y.toFixed(2)}`;
    previousLon = lon;
  }
  return d + 'Z';
}
function featurePath(feature, width, height) {
  const geometry = feature.geometry;
  if (!geometry) return '';
  const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.type === 'MultiPolygon' ? geometry.coordinates : [];
  return polygons.map(poly => poly.map(ring => ringToPath(ring, width, height)).join(' ')).join(' ');
}
function renderMap(features) {
  const host = $('worldMap');
  const width = 720, height = 330;
  const paths = features.map(feature => {
    const code = featureCode(feature);
    if (!code || code === '-99') return '';
    const name = featureName(feature);
    const d = featurePath(feature, width, height);
    if (!d) return '';
    return `<path class="country-shape" data-code="${escapeHtml(code)}" data-name="${escapeHtml(name)}" d="${d}" tabindex="0" role="button" aria-label="Select ${escapeHtml(name)} (${escapeHtml(code)})"><title>${escapeHtml(name)} · ${escapeHtml(code)}</title></path>`;
  }).join('');
  host.innerHTML = `<svg class="world-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="World map. Select a country to add its satellite tiles."><defs><pattern id="mapGrid" width="36" height="36" patternUnits="userSpaceOnUse"><path d="M36 0H0V36" fill="none" stroke="#263830" stroke-width=".8"/></pattern></defs><rect width="100%" height="100%" fill="url(#mapGrid)"/>${paths}</svg>`;
  host.querySelectorAll('.country-shape').forEach(path => {
    path.addEventListener('click', () => toggleCountry(path.dataset.code, path.dataset.name));
    path.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggleCountry(path.dataset.code, path.dataset.name); }
    });
  });
  updateCountryUI();
  $('mapSourceStatus').textContent = `${features.length.toLocaleString()} COUNTRY FEATURES`;
}
async function loadMap() {
  try {
    const cached = localStorage.getItem('geoSilhouetteWorldGeoJSON');
    if (cached) {
      const data = JSON.parse(cached);
      mapFeatures = data.features || [];
      renderMap(mapFeatures);
      return;
    }
    const response = await fetch(MAP_URL, {cache:'force-cache'});
    if (!response.ok) throw new Error(`Map download returned ${response.status}`);
    const data = await response.json();
    mapFeatures = data.features || [];
    try { localStorage.setItem('geoSilhouetteWorldGeoJSON', JSON.stringify(data)); } catch (_) { /* storage quota */ }
    renderMap(mapFeatures);
  } catch (error) {
    $('worldMap').innerHTML = `<div class="map-fallback"><b>Country outlines could not be loaded.</b><span>Internet is needed for the first map load. You can still add a country using its ISO-3 code below.</span><small>${escapeHtml(error.message)}</small></div>`;
    $('mapSourceStatus').textContent = 'MAP OFFLINE';
  }
}
function toggleCountry(code, name) {
  if ($('worldwideMode').checked) return;
  if (!code || code.length !== 3 || code === '-99') return;
  const index = selectedCountries.indexOf(code);
  if (index >= 0) {
    if (selectedCountries.length === 1) {
      $('countryHint').textContent = 'At least one country must remain selected.';
      return;
    }
    selectedCountries.splice(index, 1);
  } else {
    if (selectedCountries.length >= 4) {
      $('countryHint').textContent = 'The current build limits combined country banks to four to control memory consumption.';
      return;
    }
    selectedCountries.push(code);
  }
  updateCountryUI();
  saveSettingsQuietly();
  $('countryHint').textContent = `${name || code} ${index >= 0 ? 'removed from' : 'added to'} the tile source selection.`;
}
function updateCountryUI() {
  if ($('worldwideMode')?.checked) {
    $('selectedCountries').innerHTML = '<span class="empty-selection">WORLDWIDE TERRAIN · GLOBAL TILE INDEX</span>';
    $('countryHint').textContent = 'The renderer samples tile shapes around the world and fetches the winning Esri imagery tiles as needed. Initial global-index creation takes longer than a single-country bank.';
    syncGeographyMode();
    return;
  }
  $('selectedCountries').innerHTML = selectedCountries.map(code => {
    const feature = mapFeatures.find(item => featureCode(item) === code);
    const name = feature ? featureName(feature) : code;
    return `<button type="button" class="country-chip" data-code="${code}" title="Remove ${escapeHtml(name)}"><span>${escapeHtml(code)}</span><b>${escapeHtml(name)}</b><i>×</i></button>`;
  }).join('');
  $('selectedCountries').querySelectorAll('button').forEach(button => button.addEventListener('click', () => toggleCountry(button.dataset.code)));
  document.querySelectorAll('.country-shape').forEach(path => path.classList.toggle('selected', selectedCountries.includes(path.dataset.code)));
  syncGeographyMode();
}
function syncGeographyMode() {
  const worldwide = $('worldwideMode').checked;
  const mode = $('mode');
  const singleOption = mode ? [...mode.options].find(option => option.value === 'single') : null;
  if (singleOption) singleOption.disabled = worldwide;
  if (worldwide && mode && mode.value === 'single') mode.value = 'grid';
  const wrap = $('countryMapWrap');
  if (wrap) {
    wrap.style.opacity = worldwide ? '0.38' : '1';
    wrap.style.pointerEvents = worldwide ? 'none' : '';
    wrap.setAttribute('aria-disabled', worldwide ? 'true' : 'false');
  }
  ['countrySearch','addCountryBtn'].forEach(id => { if ($(id)) $(id).disabled = worldwide; });
  $('selectedCountries').classList.toggle('global-selected', worldwide);
}
function addCountryFromSearch() {
  const raw = $('countrySearch').value.trim();
  if (!raw) return;
  let feature = mapFeatures.find(item => featureCode(item) === raw.toUpperCase());
  if (!feature) feature = mapFeatures.find(item => featureName(item).toLowerCase() === raw.toLowerCase());
  if (!feature) feature = mapFeatures.find(item => featureName(item).toLowerCase().includes(raw.toLowerCase()));
  const code = feature ? featureCode(feature) : raw.toUpperCase();
  if (!/^[A-Z]{3}$/.test(code)) {
    $('countryHint').textContent = 'No country found. Enter a three-letter ISO-3 code or country name.';
    return;
  }
  if (!selectedCountries.includes(code)) toggleCountry(code, feature ? featureName(feature) : code);
  $('countrySearch').value = '';
}

function collectSettings() {
  const worldwide = $('worldwideMode').checked;
  return {
    country: worldwide ? 'WORLD' : (selectedCountries[0] || 'LKA'),
    countries: worldwide ? [] : [...selectedCountries], worldwide,
    layout: $('layoutMode').value, rotation_mode: $('rotationMode').value,
    binarize: $('binarize').value, mode: $('mode').value,
    grid_style: $('gridStyle').value, performance: $('performance').value,
    grid_size: Number($('gridSize').value), max_depth: Number($('depth').value),
    split_accuracy: Number($('splitAccuracy').value), split_edge_accuracy: Number($('splitEdgeAccuracy').value),
    uniform_contour: $('uniformContour').checked,
    edge_weight: Number($('edgeWeight').value), frame: Number($('startFrame').value || 0),
    num_frames: Number($('frameCount').value || 150), title: $('titleText').value,
    single_frame: $('singleFrame').checked, no_audio: $('noAudio').checked,
    video_codec: $('videoCodec').value, video_crf: Number($('videoCrf').value),
    video_preset: $('videoPreset').value, audio_bitrate: $('audioBitrate').value,
    audio_offset_ms: Number($('audioOffset').value || 0),
    sample_fps: Number($('sampleFps').value), export_fps: Number($('exportFps').value),
  };
}
function applySettings(s) {
  if (!s || typeof s !== 'object') return;
  if (Array.isArray(s.countries) && s.countries.length) selectedCountries = s.countries.slice(0, 4);
  else if (s.country && String(s.country).toUpperCase() !== 'WORLD') selectedCountries = [String(s.country).toUpperCase()];
  $('worldwideMode').checked = !!(s.worldwide || String(s.country || '').toUpperCase() === 'WORLD');
  const mapping = {layout:'layoutMode', rotation_mode:'rotationMode', binarize:'binarize', mode:'mode', grid_style:'gridStyle', performance:'performance', max_depth:'depth', split_accuracy:'splitAccuracy', split_edge_accuracy:'splitEdgeAccuracy', edge_weight:'edgeWeight', frame:'startFrame', num_frames:'frameCount', title:'titleText', video_codec:'videoCodec', video_crf:'videoCrf', video_preset:'videoPreset', audio_bitrate:'audioBitrate', audio_offset_ms:'audioOffset', sample_fps:'sampleFps', export_fps:'exportFps'};
  Object.entries(mapping).forEach(([key, id]) => {
    if (s[key] === undefined || !$(id)) return;
    const value = key === 'title' && String(s[key]).trim().toUpperCase() === 'GEO SILHOUETTE'
      ? 'GEO SILHOUETTE BY BUMPERCASE' : s[key];
    $(id).value = value;
  });
  if (s.grid_size !== undefined) $('gridSize').value = String(s.grid_size);
  if (s.single_frame !== undefined) $('singleFrame').checked = !!s.single_frame;
  $('frameCount').disabled = $('singleFrame').checked;
  if (s.no_audio !== undefined) $('noAudio').checked = !!s.no_audio;
  if (s.uniform_contour !== undefined) $('uniformContour').checked = !!s.uniform_contour;
  syncGridControls();
  $('splitAccOut').textContent = Number($('splitAccuracy').value).toFixed(3);
  $('splitEdgeOut').textContent = Number($('splitEdgeAccuracy').value).toFixed(3);
  $('edgeOut').textContent = Number($('edgeWeight').value).toFixed(1);
  updateCountryUI();
}
function syncGridControls() {
  const adaptive = $('gridStyle').value === 'adaptive';
  $('normalGridOptions').hidden = adaptive;
  $('adaptiveOptions').hidden = !adaptive;
  document.querySelectorAll('.density-choice').forEach(button => button.classList.toggle('active', Number(button.dataset.grid) === Number($('gridSize').value)));
}
function validateBeforeRender(settings) {
  if (!uploaded) throw new Error('Upload a source video first.');
  if (!settings.worldwide && !settings.countries.length) throw new Error('Select at least one tile-source country, or enable worldwide terrain.');
  if (settings.frame < 0 || !Number.isInteger(settings.frame)) throw new Error('Start frame must be a non-negative whole number.');
  if (!settings.single_frame && (!Number.isInteger(settings.num_frames) || settings.num_frames < 1 || settings.num_frames > 10000)) throw new Error('Frame count must be between 1 and 10,000.');
  if (settings.video_crf < 14 || settings.video_crf > 35) throw new Error('CRF must be between 14 and 35.');
}
async function startRender() {
  const settings = collectSettings();
  try {
    validateBeforeRender(settings);
    $('renderBtn').disabled = true;
    const data = await api('/api/render', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(settings)});
    setStatus('starting');
    setMessage('Render starting', 'The engine is preparing satellite imagery and matching parameters.');
    $('jobId').textContent = data.job_id || '—';
    $('cancelBtn').hidden = false;
    beginPolling();
    saveSettingsQuietly();
  } catch (error) {
    setMessage('Could not start render', error.message);
    $('renderBtn').disabled = !uploaded;
  }
}
async function queueRender() {
  const settings = collectSettings();
  try {
    validateBeforeRender(settings);
    $('queueBtn').disabled = true;
    const data = await api('/api/render', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(settings)});
    if (data.queued) {
      $('activityMessage').textContent = `Render added to queue at position ${data.position}. Its source video has been snapshotted.`;
    } else {
      $('activityMessage').textContent = 'No render was active, so this job started immediately.';
      setStatus('starting');
      setMessage('Render starting', 'The engine is preparing satellite imagery and matching parameters.');
    }
    $('jobId').textContent = data.job_id || '—';
    $('cancelBtn').hidden = !data.started;
    beginPolling();
    saveSettingsQuietly();
  } catch (error) {
    $('activityMessage').textContent = `Could not queue render: ${error.message}`;
  } finally {
    $('queueBtn').disabled = !uploaded;
  }
}
async function clearQueue() {
  try {
    const result = await api('/api/queue', {method:'DELETE'});
    $('activityMessage').textContent = result.message || 'Waiting render jobs cleared.';
    await poll();
  } catch (error) {
    $('activityMessage').textContent = `Could not clear queue: ${error.message}`;
  }
}
async function togglePause() {
  const paused = $('pauseBtn').dataset.paused === 'true';
  try {
    await api(paused ? '/api/resume' : '/api/pause', {method:'POST'});
    $('pauseBtn').dataset.paused = paused ? 'false' : 'true';
    $('pauseBtn').textContent = paused ? 'PAUSE' : 'RESUME';
    $('activityMessage').textContent = paused ? 'Render resumed.' : 'Pause requested; the current frame will finish first.';
    await poll();
  } catch (error) {
    $('activityMessage').textContent = `Pause control failed: ${error.message}`;
  }
}
async function cancelRender() {
  try { await api('/api/cancel', {method:'POST'}); $('activityMessage').textContent = 'Cancellation requested…'; }
  catch (error) { $('activityMessage').textContent = error.message; }
}
function renderResults(items) {
  latestOutputs = items || [];
  $('resultCount').textContent = `${latestOutputs.length} FILE${latestOutputs.length === 1 ? '' : 'S'}`;
  const root = $('results');
  if (!latestOutputs.length) {
    root.className = 'results-empty';
    root.innerHTML = '<span class="result-glyph">▧</span><b>Nothing rendered yet</b><p>Completed videos and preview images will be listed here.</p>';
    updateCompareSelects();
    previewedOutputName = null;
    return;
  }
  root.className = 'result-list';
  root.innerHTML = latestOutputs.map((item, index) => `<article class="result-item"><div class="result-info"><b title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</b><small>${escapeHtml(item.type.replace('.','').toUpperCase())} · ${prettyBytes(item.size)}</small></div><div class="result-actions">${['.mp4','.png','.jpg','.jpeg','.webp'].includes(item.type) ? `<button type="button" data-preview="${index}" class="text-button">PREVIEW</button>` : ''}${item.type === '.mp4' ? `<button type="button" data-reencode="${index}" class="text-button">RE-ENCODE</button>` : ''}${item.type === '.zip' && item.name.endsWith('_frames.zip') ? `<button type="button" data-rebuild="${index}" class="text-button">REBUILD MP4</button>` : ''}<a href="${escapeHtml(item.url || `/api/output/${encodeURIComponent(item.name)}`)}" download>DOWNLOAD ↓</a></div></article>`).join('');
  root.querySelectorAll('[data-preview]').forEach(button => button.addEventListener('click', () => previewOutput(latestOutputs[Number(button.dataset.preview)])));
  root.querySelectorAll('[data-reencode]').forEach(button => button.addEventListener('click', () => reencodeOutput(latestOutputs[Number(button.dataset.reencode)])));
  root.querySelectorAll('[data-rebuild]').forEach(button => button.addEventListener('click', () => rebuildFromFrames(latestOutputs[Number(button.dataset.rebuild)])));
  const firstPreview = latestOutputs.find(item => ['.mp4','.png','.jpg','.jpeg','.webp'].includes(item.type));
  if (firstPreview && (!previewedOutputName || !latestOutputs.some(item => item.name === previewedOutputName))) {
    previewOutput(firstPreview);
  }
  updateCompareSelects();
}
function previewOutput(item) {
  if (!item) return;
  previewedOutputName = item.name;
  const host = $('outputPreview');
  $('outputState').textContent = item.type === '.mp4' ? 'VIDEO READY' : 'IMAGE READY';
  if (item.type === '.mp4') {
    host.innerHTML = `<video id="renderedVideo" controls playsinline preload="metadata" src="/api/output-stream/${encodeURIComponent(item.name)}"></video>`;
  } else {
    host.innerHTML = `<img class="rendered-image" src="/api/output/${encodeURIComponent(item.name)}" alt="Rendered Geo-Silhouette output">`;
  }
}
async function reencodeOutput(item) {
  if (!item) return;
  const settings = collectSettings();
  try {
    await api('/api/reencode', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({filename:item.name, video_codec:settings.video_codec, video_crf:settings.video_crf, video_preset:settings.video_preset})});
    setStatus('starting');
    setMessage('Re-encoding existing render', 'The current satellite frames are not being rendered again. FFmpeg is changing the video encoding.');
    $('cancelBtn').hidden = false;
    beginPolling();
  } catch (error) {
    $('activityMessage').textContent = `Could not start re-encode: ${error.message}`;
  }
}
async function rebuildFromFrames(item) {
  if (!item) return;
  const settings = collectSettings();
  try {
    await api('/api/rebuild', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({filename:item.name, video_codec:settings.video_codec, video_crf:settings.video_crf,
        video_preset:settings.video_preset, no_audio:settings.no_audio, audio_offset_ms:settings.audio_offset_ms})});
    setStatus('starting');
    setMessage('Rebuilding video from saved frames', 'The existing PNG frames are being encoded. Satellite matching will not run again.');
    $('cancelBtn').hidden = false;
    beginPolling();
  } catch (error) {
    $('activityMessage').textContent = `Could not rebuild video: ${error.message}`;
  }
}

function updateCompareSelects() {
  const videos = latestOutputs.filter(item => item.type === '.mp4');
  for (const id of ['compareA','compareB']) {
    const select = $(id);
    if (!select) continue;
    const old = select.value;
    select.innerHTML = videos.map(v => `<option value="${escapeHtml(v.name)}">${escapeHtml(v.name)}</option>`).join('') || '<option value="">No rendered videos</option>';
    if (videos.some(v => v.name === old)) select.value = old;
  }
}
function setCompareSource(videoId, selectId) {
  const name = $(selectId).value;
  const video = $(videoId);
  if (!name) { video.removeAttribute('src'); video.load(); return; }
  video.src = `/api/output-stream/${encodeURIComponent(name)}`;
  compareLeader = videoId;
  video.load();
}
let compareLeader = 'compareVideoA';
let compareSyncing = false;
function syncComparison(event) {
  if (compareSyncing) return;
  const leaderId = event?.currentTarget?.id || compareLeader;
  compareLeader = leaderId;
  const leader = $(leaderId);
  const follower = $(leaderId === 'compareVideoA' ? 'compareVideoB' : 'compareVideoA');
  if (!leader || !follower || !leader.src || !follower.src) return;
  compareSyncing = true;
  try {
    if (Number.isFinite(leader.currentTime) && Math.abs(follower.currentTime - leader.currentTime) > 0.18) {
      try { follower.currentTime = leader.currentTime; } catch (_) { /* metadata not ready */ }
    }
    if (leader.paused && !follower.paused) follower.pause();
    else if (!leader.paused && follower.paused) follower.play().catch(() => {});
  } finally {
    queueMicrotask(() => { compareSyncing = false; });
  }
}
async function refreshCache() {
  try {
    const d = await api('/api/cache');
    $('cacheInfo').textContent = d.exists ? `ENGINE CACHE · ${prettyBytes(d.bytes)} · ${d.files.toLocaleString()} FILES` : 'ENGINE CACHE · NOT CREATED YET';
    $('clearCache').disabled = !!d.running || d.files === 0;
  } catch (error) { $('cacheInfo').textContent = `CACHE STATUS UNAVAILABLE · ${error.message}`; }
}
async function clearCache() {
  if (!confirm('Clear all downloaded satellite tiles, country masks and imagery caches? The next render may need to download and rebuild these files again.')) return;
  try {
    const result = await api('/api/cache', {method:'DELETE'});
    $('activityMessage').textContent = result.message;
    await refreshCache();
  } catch (error) { $('activityMessage').textContent = `Cache clear failed: ${error.message}`; }
}
function setTheme(theme) {
  currentTheme = theme === 'light' ? 'light' : 'dark';
  document.body.classList.toggle('theme-light', currentTheme === 'light');
  document.documentElement.dataset.theme = currentTheme;
  $('themeToggle').textContent = currentTheme === 'light' ? '☾' : '☼';
  $('themeToggle').title = currentTheme === 'light' ? 'Switch to dark theme' : 'Switch to light theme';
  $('themeToggle').setAttribute('aria-label', $('themeToggle').title);
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', currentTheme === 'light' ? '#edf1ed' : '#0b1110');
  try { localStorage.setItem('geoSilhouetteStudioTheme', currentTheme); } catch (_) { /* private mode */ }
}
function setupNavigation() {
  // The workspace and render-settings columns are visible together on desktop.
  // Track one active destination per column instead of making unrelated panels
  // compete for a single global active tab.
  const groups = [...document.querySelectorAll('.nav-group[data-nav-scope]')].map(group => {
    const buttons = [...group.querySelectorAll('.nav-item[data-target]')];
    const targets = buttons
      .map(button => ({button, target:$(button.dataset.target)}))
      .filter(item => item.target);
    return {scope:group.dataset.navScope, buttons, targets};
  });

  const setActive = (scope, targetId) => {
    const group = groups.find(item => item.scope === scope);
    if (!group) return;
    group.buttons.forEach(button => {
      const active = button.dataset.target === targetId;
      button.classList.toggle('active', active);
      button.setAttribute('aria-current', active ? 'location' : 'false');
    });
  };

  groups.forEach(group => group.buttons.forEach(button => {
    button.addEventListener('click', () => {
      const target = $(button.dataset.target);
      if (!target) return;
      setActive(group.scope, button.dataset.target);
      target.scrollIntoView({behavior:'smooth', block:'start'});
    });
  }));

  let scrollScheduled = false;
  const updateActiveFromScroll = () => {
    if (scrollScheduled) return;
    scrollScheduled = true;
    window.requestAnimationFrame(() => {
      scrollScheduled = false;
      const topLine = window.innerWidth <= 760 ? 76 : 24;
      for (const group of groups) {
        const candidates = group.targets.map(item => {
          const rect = item.target.getBoundingClientRect();
          return {...item, rect, distance:Math.abs(rect.top - topLine)};
        }).filter(item => item.rect.bottom > topLine && item.rect.top < window.innerHeight * 0.82);
        if (!candidates.length) continue;
        candidates.sort((a,b) => a.distance - b.distance);
        setActive(group.scope, candidates[0].target.id);
      }
    });
  };

  window.addEventListener('scroll', updateActiveFromScroll, {passive:true});
  window.addEventListener('resize', updateActiveFromScroll);
  updateActiveFromScroll();
}
function renderJobHistory(items) {
  const root = $('jobHistory');
  if (!root) return;
  if (!items || !items.length) {
    root.innerHTML = '<div class="jobs-empty">No saved render jobs yet.</div>';
    return;
  }
  root.innerHTML = items.slice(0, 12).map(job => {
    const label = job.video || job.job_id || 'Render job';
    const status = String(job.status || 'unknown').toLowerCase();
    const date = job.created ? new Date(job.created).toLocaleString() : 'Date unavailable';
    const frames = job.frames_total ? `${job.frames_done || 0}/${job.frames_total} frames` : '';
    const retry = job.retryable ? `<button class="text-button" type="button" data-retry-job="${escapeHtml(job.job_id)}">RETRY</button>` : '';
    const output = job.output_file ? `<a class="text-button" href="/api/output/${encodeURIComponent(job.output_file)}" download>OUTPUT ↓</a>` : '';
    return `<article class="job-card"><div class="job-card-main"><div class="job-card-title" title="${escapeHtml(label)}">${escapeHtml(label)}</div><div class="job-card-meta">${escapeHtml(date)} · ${escapeHtml(frames)} · ${escapeHtml(job.job_id || '')}</div><div class="job-card-message">${escapeHtml(job.message || '')}</div></div><div class="job-card-actions"><span class="job-status ${escapeHtml(status)}">${escapeHtml(status.toUpperCase())}</span>${output}${retry}</div></article>`;
  }).join('');
  root.querySelectorAll('[data-retry-job]').forEach(button => button.addEventListener('click', () => retryJob(button.dataset.retryJob, button)));
}
async function refreshJobs() {
  try {
    const jobs = await api('/api/jobs');
    renderJobHistory(jobs);
    lastJobsRefresh = Date.now();
  } catch (error) {
    $('jobHistory').innerHTML = `<div class="jobs-empty">Job history unavailable: ${escapeHtml(error.message)}</div>`;
  }
}
async function retryJob(jobId, button) {
  if (button) button.disabled = true;
  try {
    const result = await api(`/api/jobs/${encodeURIComponent(jobId)}/retry`, {method:'POST'});
    $('activityMessage').textContent = `Retry ${result.job_id} was ${result.queued ? 'added to the queue' : 'started'}.`;
    beginPolling();
    await refreshJobs();
  } catch (error) {
    $('activityMessage').textContent = `Retry failed: ${error.message}`;
  } finally {
    if (button) button.disabled = false;
  }
}
async function poll() {
  try {
    const d = await api('/api/status');
    renderActive = !!d.running || (d.queued_jobs || []).length > 0;
    setStatus(d.status);
    const title = d.status === 'complete' ? 'Render complete' : d.status === 'error' ? 'Render failed' : d.status === 'paused' ? 'Render paused' : d.running ? 'Processing video' : 'Ready for a render';
    setMessage(title, d.message || '');
    const progress = Number(d.progress || 0);
    $('progressBar').style.width = `${Math.max(0, Math.min(100, progress))}%`;
    $('progressPercent').textContent = `${Math.max(0, Math.min(100, progress))}%`;
    $('progressStage').textContent = String(d.stage || d.status || 'idle').toUpperCase();
    $('progressFrames').textContent = `${d.frames_done || 0} / ${d.frames_total || 0} FRAMES`;
    const timelinePercent = d.frames_total ? Math.max(0, Math.min(100, (Number(d.frames_done || 0) / Number(d.frames_total)) * 100)) : 0;
    $('timelineFill').style.width = `${timelinePercent}%`;
    $('timelineThumb').style.left = `${timelinePercent}%`;
    $('timelineLabel').textContent = `${d.frames_done || 0} / ${d.frames_total || 0}`;
    $('renderRate').textContent = d.render_fps ? `${Number(d.render_fps).toFixed(2)} fps` : '—';
    $('eta').textContent = d.eta_seconds === null || d.eta_seconds === undefined ? '—' : prettyTime(d.eta_seconds);
    $('jobId').textContent = d.job_id || '—';
    $('systemCpu').textContent = d.system_cpu_percent === undefined ? '—' : `${Number(d.system_cpu_percent).toFixed(0)}%`;
    $('systemRam').textContent = d.system_memory_used_gb === undefined ? '—' : `${Number(d.system_memory_used_gb).toFixed(1)} GB`;
    $('log').textContent = (d.logs || []).join('\n') || 'No engine output yet.';
    $('log').scrollTop = $('log').scrollHeight;
    $('cancelBtn').hidden = !d.running;
    $('pauseBtn').hidden = !d.running || !d.can_pause;
    $('queueBtn').disabled = !uploaded;
    $('queueCount').textContent = `QUEUE · ${(d.queued_jobs || []).length}`;
    $('clearQueue').disabled = !(d.queued_jobs || []).length;
    if ((d.queued_jobs || []).length) {
      $('activityMessage').textContent = `${d.message || ''} · ${d.queued_jobs.length} queued job(s).`;
    }
    $('pauseBtn').dataset.paused = d.status === 'paused' ? 'true' : 'false';
    $('pauseBtn').textContent = d.status === 'paused' ? 'RESUME' : 'PAUSE';
    $('renderBtn').disabled = !uploaded || !!d.running;
    renderResults(d.outputs || []);
    if (++pollCount % 8 === 0) refreshCache();
    if (Date.now() - lastJobsRefresh > 5000) refreshJobs();
    if (!d.running && !(d.queued_jobs || []).length && poller) { clearInterval(poller); poller = null; }
  } catch (error) {
    $('activityMessage').textContent = `Cannot reach local server: ${error.message}`;
  }
}
function beginPolling() {
  if (poller) clearInterval(poller);
  poll();
  poller = setInterval(poll, 1500);
}
let settingsSaveTimer = null;
function saveSettingsQuietly() {
  if (settingsSaveTimer) clearTimeout(settingsSaveTimer);
  settingsSaveTimer = setTimeout(() => {
    api('/api/settings', {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(collectSettings())}).catch(() => {});
  }, 300);
}
async function loadSettings() {
  try { applySettings(await api('/api/settings')); } catch (_) { /* defaults */ }
}
async function refreshProjects() {
  try {
    const projects = await api('/api/projects');
    $('projectSelect').innerHTML = projects.map(p => `<option value="${escapeHtml(p.name)}">${escapeHtml(p.name)}</option>`).join('') || '<option value="">No saved projects</option>';
  } catch (_) { /* optional project API */ }
}
async function refreshPresets() {
  try {
    const presets = await api('/api/presets');
    const select = $('presetSelect');
    const builtins = [...select.querySelectorAll('option')].slice(0, 5).map(o => o.outerHTML).join('');
    select.innerHTML = builtins + presets.map(p => `<option value="custom:${escapeHtml(p.name)}">${escapeHtml(p.name)}</option>`).join('');
    select.dataset.custom = JSON.stringify(presets);
  } catch (_) { /* optional */ }
}
async function saveProject() {
  const name = $('projectName').value.trim();
  if (!name) { $('projectName').focus(); return; }
  try {
    await api('/api/projects', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name, settings:collectSettings()})});
    await refreshProjects();
    $('activityMessage').textContent = `Project “${name}” saved.`;
  } catch (error) { $('activityMessage').textContent = `Project save failed: ${error.message}`; }
}
async function loadProject() {
  const name = $('projectSelect').value;
  if (!name) return;
  try { const project = await api(`/api/projects/${encodeURIComponent(name)}`); applySettings(project.settings); saveSettingsQuietly(); }
  catch (error) { $('activityMessage').textContent = `Could not load project: ${error.message}`; }
}
async function savePreset() {
  const name = prompt('Name this render preset:');
  if (!name || !name.trim()) return;
  try {
    await api('/api/presets', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:name.trim(), settings:collectSettings()})});
    await refreshPresets();
  } catch (error) { $('activityMessage').textContent = `Preset save failed: ${error.message}`; }
}
function applyPreset(name) {
  const builtins = {
    fastPreview:{grid_style:'normal',grid_size:4,performance:'fast',num_frames:30,single_frame:false,video_crf:24,video_preset:'ultrafast'},
    balanced:{grid_style:'normal',grid_size:8,performance:'balanced',num_frames:150,video_crf:20,video_preset:'medium'},
    highQuality:{grid_style:'adaptive',max_depth:3,performance:'quality',num_frames:300,video_crf:18,video_preset:'slow'},
    ultraDetail:{grid_style:'adaptive',max_depth:4,performance:'quality',num_frames:600,video_crf:16,video_preset:'slow'},
  };
  if (builtins[name]) applySettings(builtins[name]);
  else if (name.startsWith('custom:')) {
    const list = JSON.parse($('presetSelect').dataset.custom || '[]');
    const found = list.find(p => `custom:${p.name}` === name);
    if (found) applySettings(found.settings);
  }
  saveSettingsQuietly();
}
async function init() {
  let preferredTheme = 'dark';
  try { preferredTheme = localStorage.getItem('geoSilhouetteStudioTheme') || 'dark'; } catch (_) { /* private mode */ }
  setTheme(preferredTheme);
  $('themeToggle').addEventListener('click', () => setTheme(currentTheme === 'dark' ? 'light' : 'dark'));
  setupNavigation();
  window.addEventListener('keydown', event => {
    if (event.altKey || event.metaKey || !event.ctrlKey) return;
    const target = event.target;
    const typing = target && (['INPUT','TEXTAREA','SELECT'].includes(target.tagName) || target.isContentEditable);
    const key = event.key.toLowerCase();

    // Global file/project actions are allowed even while a field has focus.
    if (!event.shiftKey && key === 'o') {
      event.preventDefault();
      $('videoFile').click();
      return;
    }
    if (event.shiftKey && key === 's') {
      event.preventDefault();
      saveProject();
      return;
    }
    if (typing) return;
    if (!event.shiftKey && event.key === 'Enter') { event.preventDefault(); startRender(); }
    if (event.shiftKey && event.code === 'Space') { event.preventDefault(); if (!$('pauseBtn').hidden) togglePause(); }
  });
  $('refreshJobs').addEventListener('click', refreshJobs);
  $('videoFile').addEventListener('change', event => chooseFile(event.target.files[0]));
  $('edgeWeight').addEventListener('input', event => $('edgeOut').textContent = Number(event.target.value).toFixed(1));
  $('splitAccuracy').addEventListener('input', event => $('splitAccOut').textContent = Number(event.target.value).toFixed(3));
  $('splitEdgeAccuracy').addEventListener('input', event => $('splitEdgeOut').textContent = Number(event.target.value).toFixed(3));
  $('gridStyle').addEventListener('change', () => syncGridControls());
  $('singleFrame').addEventListener('change', event => { $('frameCount').disabled = event.target.checked; });
  $('renderBtn').addEventListener('click', startRender);
  $('queueBtn').addEventListener('click', queueRender);
  $('clearQueue').addEventListener('click', clearQueue);
  $('refreshCache').addEventListener('click', refreshCache);
  $('clearCache').addEventListener('click', clearCache);
  $('cancelBtn').addEventListener('click', cancelRender);
  $('pauseBtn').addEventListener('click', togglePause);
  $('clearLog').addEventListener('click', () => $('log').textContent = 'Console cleared.\n');
  $('addCountryBtn').addEventListener('click', addCountryFromSearch);
  $('worldwideMode').addEventListener('change', () => { updateCountryUI(); saveSettingsQuietly(); });
  $('countrySearch').addEventListener('keydown', event => { if (event.key === 'Enter') addCountryFromSearch(); });
  document.querySelectorAll('.density-choice').forEach(button => button.addEventListener('click', () => {
    $('gridSize').value = button.dataset.grid;
    syncGridControls();
    saveSettingsQuietly();
  }));
  const persistentSettingIds = ['worldwideMode','mode','gridStyle','gridSize','depth','splitAccuracy','splitEdgeAccuracy','uniformContour','performance','binarize','edgeWeight','rotationMode','layoutMode','startFrame','frameCount','singleFrame','sampleFps','exportFps','titleText','videoCodec','videoCrf','videoPreset','audioBitrate','audioOffset','noAudio'];
  persistentSettingIds.forEach(id => {
    const element = $(id);
    element.addEventListener('change', saveSettingsQuietly);
    if (element.type === 'range') element.addEventListener('input', saveSettingsQuietly);
  });
  $('saveProject').addEventListener('click', saveProject);
  $('loadProject').addEventListener('click', loadProject);
  $('savePreset').addEventListener('click', savePreset);
  $('presetSelect').addEventListener('change', event => applyPreset(event.target.value));
  $('compareToggle').addEventListener('click', () => {
    comparisonVisible = !comparisonVisible;
    $('comparisonPanel').hidden = !comparisonVisible;
    $('compareToggle').textContent = comparisonVisible ? 'Close comparison mode' : 'Open comparison mode';
  });
  $('compareA').addEventListener('change', () => setCompareSource('compareVideoA','compareA'));
  $('compareB').addEventListener('change', () => setCompareSource('compareVideoB','compareB'));
  $('compareVideoA').addEventListener('timeupdate', syncComparison);
  $('compareVideoB').addEventListener('timeupdate', syncComparison);
  $('compareVideoA').addEventListener('play', syncComparison);
  $('compareVideoB').addEventListener('play', syncComparison);
  $('compareVideoA').addEventListener('pause', syncComparison);
  $('compareVideoB').addEventListener('pause', syncComparison);

  const dropzone = $('sourceEmpty');
  for (const eventName of ['dragenter','dragover']) dropzone.addEventListener(eventName, event => { event.preventDefault(); dropzone.classList.add('drag'); });
  for (const eventName of ['dragleave','drop']) dropzone.addEventListener(eventName, event => { event.preventDefault(); dropzone.classList.remove('drag'); });
  dropzone.addEventListener('drop', event => chooseFile(event.dataTransfer.files[0]));

  await loadSettings();
  loadMap();
  await refreshProjects();
  await refreshPresets();
  await refreshCache();
  await refreshJobs();
  try {
    const health = await api('/api/health');
    const badge = $('engineBadge');
    if (health.engine_installed && health.engine_patched) {
      badge.textContent = `V5 ENGINE READY · ${health.python}`;
      badge.classList.add('ready');
    } else if (health.engine_installed) {
      badge.textContent = 'ENGINE FOUND · SOURCE CHECK FAILED';
      badge.classList.add('warning');
      setMessage('Engine package is incomplete', 'Run SETUP.bat again to restore the bundled engine files.');
    } else {
      badge.textContent = 'ENGINE NOT FOUND';
      badge.classList.add('warning');
      setMessage('Bundled engine not found', 'Close the Studio and run SETUP.bat to verify the engine package.');
    }
    if (health.input_video) sourceReady({filename:health.input_video, size:0, preview_url:'/api/input/video'});
  } catch (error) {
    $('engineBadge').textContent = 'SERVER DISCONNECTED';
    $('engineBadge').classList.add('warning');
  }
  // Start polling on page load too. This reconnects the interface to a render
  // that continued while the browser tab or window was closed.
  beginPolling();
}

init();
