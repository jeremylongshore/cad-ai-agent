import { LOCAL_WORKSPACE } from './authMode';

const API_BASE = import.meta.env.VITE_API_URL || '';
const DEFAULT_TIMEOUT_MS = 60_000;   // 60s for most requests
const UPLOAD_TIMEOUT_MS = 300_000;   // 5min for large PDF uploads

async function getToken() {
  // The single-user backend supplies the local identity.
  if (LOCAL_WORKSPACE) return 'dev-token';
  const { auth } = await import('./firebase');
  const user = auth.currentUser;
  if (!user) throw new Error('Not authenticated');
  return user.getIdToken();
}

/** Turn network-level errors into user-friendly messages */
function friendlyError(err) {
  if (err.name === 'AbortError') {
    return 'Request timed out — the server took too long to respond. Please try again.';
  }
  if (err instanceof TypeError && /fetch|network/i.test(err.message)) {
    return 'Unable to reach the server. Check your internet connection and try again.';
  }
  return err.message;
}

async function request(path, options = {}) {
  const token = await getToken();
  const url = `${API_BASE}${path}`;
  const { _timeout: timeoutMs = DEFAULT_TIMEOUT_MS, ...fetchOptions } = options;

  const controller = new AbortController();
  const timer = timeoutMs > 0 ? setTimeout(() => controller.abort(), timeoutMs) : null;

  let res;
  try {
    res = await fetch(url, {
      ...fetchOptions,
      signal: controller.signal,
      headers: {
        ...options.headers,
        Authorization: `Bearer ${token}`,
      },
    });
  } catch (err) {
    // Network-level failure (timeout, offline, DNS, etc.)
    throw new Error(friendlyError(err));
  } finally {
    clearTimeout(timer);
  }

  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const libraryRequest = path.startsWith('/api/ifc/') || path.startsWith('/api/quantity-packets/') || path === '/api/pdf/changes' || path.startsWith('/api/xrefs') || path.endsWith('/drawing-set') || path === '/api/sheet-matches' || path.startsWith('/api/documents/quantities') || path.split('?')[0] === '/api/documents/compare' || path === '/api/session/reconnect' || /^\/api\/documents\/[^/]+\/load$/.test(path);
    const bundleUnavailable = path.startsWith('/api/revision/download?') && typeof body.detail === 'string' && body.detail.startsWith('No bundle available');
    const missingSession = !bundleUnavailable && !libraryRequest && (res.status === 404 || /not found/i.test(body.detail || ''));
    const detail = Array.isArray(body.detail) ? body.detail.map(item => item.msg).join(' · ') : body.detail?.message || body.detail;
    const error = new Error(missingSession
      ? "Your session has expired. Please click 'New File' and re-upload your drawing."
      : (detail || `API error: ${res.status}`));
    error.status = res.status;
    if (body.detail?.code) error.code = body.detail.code;
    if (body.detail && Object.hasOwn(body.detail, 'current_review')) error.currentReview = body.detail.current_review;
    throw error;
  }

  return res;
}

export async function healthCheck() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 10_000);
  try {
    const res = await fetch(`${API_BASE}/api/health`, { signal: controller.signal });
    return res.json();
  } catch (err) {
    throw new Error(friendlyError(err));
  } finally {
    clearTimeout(timer);
  }
}

export async function uploadFile(file) {
  const formData = new FormData();
  formData.append('file', file);

  const res = await request('/api/upload', {
    method: 'POST',
    body: formData,
    _timeout: UPLOAD_TIMEOUT_MS,
  });
  return res.json();
}

export async function openOfficeExample() {
  const res = await request('/api/examples/office', { method: 'POST', _timeout: UPLOAD_TIMEOUT_MS });
  return res.json();
}

export async function planEdit(sessionId, prompt) {
  const res = await request('/api/plan', {
    _timeout: 0, // The API enforces the configured planner deadline.
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, prompt }),
  });
  return res.json();
}

export async function cancelPlanning(sessionId, planningId) {
  const res = await request('/api/plan/cancel', {
    _timeout: 10000,
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, planning_id: planningId }),
  });
  return res.json();
}

export async function v2Prompt(sessionId, prompt, selectedRegions = null, clientMetadata = null, planningId = null) {
  const body = { session_id: sessionId, prompt };
  if (selectedRegions) body.selected_regions = selectedRegions;
  if (clientMetadata) body.client_metadata = clientMetadata;
  if (planningId) body.planning_id = planningId;
  const res = await request('/api/v2/prompt', {
    _timeout: 0, // The API enforces the configured planner deadline.
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return res.json();
}

export async function applyChanges(sessionId, selectedOps = null) {
  const res = await request('/api/apply', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, selected_ops: selectedOps }),
  });
  return res.json();
}

export async function getEditHistory(sessionId) {
  return (await request(`/api/history?session_id=${encodeURIComponent(sessionId)}`)).json();
}

export async function restoreEdit(sessionId, direction) {
  const res = await request(direction === 'undo' ? '/api/undo' : '/api/redo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId }),
  });
  return res.json();
}

export async function clearHistory(sessionId) {
  const res = await request('/api/clear-history', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId }),
  });
  return res.json();
}

export function getRenderUrl(sessionId, type = 'original') {
  return `${API_BASE}/api/render?session_id=${sessionId}&type=${type}`;
}

export async function getRenderBlob(sessionId, type = 'original') {
  const res = await request(`/api/render?session_id=${sessionId}&type=${type}`);
  return res.blob();
}

export async function getDxfBlob(sessionId, type = 'original') {
  const res = await request(`/api/dxf?plan_view=true&session_id=${sessionId}&type=${type}`);
  return res.blob();
}

export async function fetchProfiles() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), DEFAULT_TIMEOUT_MS);
  try {
    const res = await fetch(`${API_BASE}/api/profiles`, { signal: controller.signal });
    if (!res.ok) {
      throw new Error(`Failed to fetch profiles: ${res.status}`);
    }
    return res.json();
  } catch (err) {
    throw new Error(friendlyError(err));
  } finally {
    clearTimeout(timer);
  }
}

export async function compareFiles(sessionId, revisionFile, profile = null) {
  const formData = new FormData();
  formData.append('file', revisionFile);

  let url = `/api/compare?session_id=${sessionId}`;
  if (profile) {
    url += `&profile=${encodeURIComponent(profile)}`;
  }

  const res = await request(url, {
    method: 'POST',
    body: formData,
  });
  return res.json();
}

export async function downloadFile(sessionId, format = 'dxf') {
  const params = new URLSearchParams({ session_id: sessionId, format });
  const res = await request(`/api/download?${params}`);
  const blob = await res.blob();

  const disposition = res.headers.get('Content-Disposition') || '';
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  const quoted = disposition.match(/filename="([^"]+)"/i);
  const filename = encoded ? decodeURIComponent(encoded[1]) : quoted?.[1] || `edited.${format}`;
  saveBlob(blob, filename);
}

export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export async function revisionUpload(sessionId, file) {
  const formData = new FormData();
  formData.append('file', file);

  const res = await request(`/api/revision/upload?session_id=${sessionId}`, {
    method: 'POST',
    body: formData,
    _timeout: UPLOAD_TIMEOUT_MS,
  });
  return res.json();
}

export async function revisionAlign(sessionId, controlPoints = null) {
  const res = await request('/api/revision/align', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, control_points: controlPoints }),
  });
  return res.json();
}

export async function revisionDiff(sessionId, profile = null) {
  const res = await request('/api/revision/diff', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, profile }),
  });
  return res.json();
}

export async function revisionApprove(sessionId, approvals, reviewToken) {
  const res = await request('/api/revision/approve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, approvals, review_token: reviewToken }),
  });
  return res.json();
}

export async function revisionApply(sessionId, reviewToken, key) {
  const res = await request('/api/revision/apply', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
    body: JSON.stringify({ session_id: sessionId, review_token: reviewToken }),
  });
  return res.json();
}

export async function revisionDownloadBlob(sessionId, runId) {
  const query = new URLSearchParams({ session_id: sessionId });
  if (runId) query.set('run_id', runId);
  const res = await request(`/api/revision/download?${query}`);
  return res.blob();
}

// --- Document Library (EPIC-CAD-15) ---

export async function listDocuments() {
  const res = await request('/api/documents');
  return res.json();
}

export async function uploadDocument(file) {
  const formData = new FormData();
  formData.append('file', file);
  const res = await request('/api/documents', {
    method: 'POST',
    body: formData,
    _timeout: UPLOAD_TIMEOUT_MS,
  });
  return res.json();
}

export async function getDocumentInfo(docId) {
  const res = await request(`/api/documents/${docId}`);
  return res.json();
}

export async function deleteDocument(docId) {
  const res = await request(`/api/documents/${docId}`, { method: 'DELETE' });
  return res.json();
}

export async function loadDocument(docId) {
  const res = await request(`/api/documents/${docId}/load`, { method: 'POST' });
  return res.json();
}

export async function listActiveSessions() {
  const res = await request('/api/sessions/active');
  return res.json();
}

export async function reconnectSession(documentId) {
  const res = await request('/api/session/reconnect', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ document_id: documentId }),
  });
  return res.json();
}

export async function getStorageUsage() {
  const res = await request('/api/documents/usage');
  return res.json();
}

export async function compareLibraryDocuments(masterDocId, revisionDocId, profile = null, output = 'report') {
  const res = await request(`/api/documents/compare?output=${output}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ master_doc_id: masterDocId, revision_doc_id: revisionDocId, profile }),
  });
  return output === 'overlay' ? res.blob() : res.json();
}

export async function measureLibraryPair(masterDocId, revisionDocId, unit, operation = '', { withManifest, ...evidence } = {}) {
  const res = await request('/api/documents/quantities' + operation + (withManifest ? '?with_manifest=true' : ''), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ master_doc_id: masterDocId, revision_doc_id: revisionDocId, unit, ...evidence }),
    _timeout: UPLOAD_TIMEOUT_MS,
  });
  // Preserve the canonical numeric representation when saving and reopening review JSON.
  return operation === '/packet' || operation === '/csv' ? res.blob() : res.text();
}

export async function reviewQuantityPacket(packet, operation, evidence = {}) {
  const data = new FormData();
  data.append('packet', packet);
  if (evidence.review_json) data.append('review_json', new Blob([evidence.review_json], { type: 'application/json' }), 'review.json');
  if (evidence.action) data.append('action', JSON.stringify(evidence.action));
  if (evidence.row_id) data.append('row_id', evidence.row_id);
  const res = await request('/api/quantity-packets' + operation + (evidence.withManifest ? '?with_manifest=true' : ''), {
    method: 'POST', body: data, _timeout: UPLOAD_TIMEOUT_MS,
  });
  return operation === '/packet' || operation === '/csv' ? res.blob() : res.text();
}

// --- Profile + Workspace (EPIC-CAD-30) ---

export async function getProfile() {
  const res = await request('/api/profile');
  return res.json();
}

export async function updateProfile(updates) {
  const res = await request('/api/profile', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(updates),
  });
  return res.json();
}

export async function getWorkspace() {
  const res = await request('/api/workspace');
  return res.json();
}

export async function saveDocumentProgress(docId) {
  const res = await request(`/api/documents/${docId}/save-progress`, { method: 'POST' });
  return res.json();
}

export async function clearDocumentProgress(docId) {
  const res = await request(`/api/documents/${docId}/work-progress`, { method: 'DELETE' });
  return res.json();
}

// --- Entity picking (viewer click → nearest entities) ---

export async function entitiesNear(sessionId, x, y, radius = 50, limit = 5) {
  const res = await request('/api/entities/near', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, x, y, radius, limit }),
  });
  return res.json();
}

// --- v2 Preview / Approve / Apply (EPIC-CAD-08) ---

export async function v2Preview(sessionId, selectedOps) {
  const res = await request('/api/v2/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, selected_ops: selectedOps }),
  });
  return res.json();
}

export async function v2Approve(sessionId, planId, approved, notes = '') {
  const res = await request('/api/v2/approve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, plan_id: planId, approved, notes }),
  });
  return res.json();
}

export async function v2Apply(sessionId, planId) {
  const res = await request('/api/v2/apply', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, plan_id: planId }),
  });
  return res.json();
}

export async function comparePdfQuantities(data) {
  const response = await request('/api/pdf/changes', { method: 'POST', body: data, _timeout: UPLOAD_TIMEOUT_MS });
  const files = await response.json();
  return { ...files, report: JSON.parse(files.change_json) };
}

export async function downloadPdfChangePacket(files, changeJson, withManifest) {
  const body = new FormData();
  for (const key of ['before', 'after', 'before_calibration', 'after_calibration']) {
    body.append(key, files[key]);
  }
  body.append('saved_change', new Blob([changeJson], { type: 'application/json' }), 'change.json');
  const response = await request('/api/pdf/changes/packet' + (withManifest ? '?with_manifest=true' : ''), { method: 'POST', body, _timeout: UPLOAD_TIMEOUT_MS });
  return response.blob();
}

export async function checkReferences(archive, host, remaps, unloaded, geometry, revision) {
  const body = new FormData();
  body.append('archive', archive);
  body.append('host', host);
  body.append('remaps', JSON.stringify(remaps));
  body.append('unloaded', JSON.stringify(unloaded));
  if (geometry) body.append('geometry', 'true');
  if (revision) body.append('revision', revision);
  const response = await request('/api/xrefs', { method: 'POST', body, _timeout: 185000 });
  const file = await response.blob();
  return { file, report: JSON.parse(await file.text()) };
}

export async function matchSheetSets(before, after, pairs, savedReport, beforeLabels = [], afterLabels = []) {
  const body = new FormData();
  body.append('before', before);
  body.append('after', after);
  if (pairs !== undefined) body.append('pairs', JSON.stringify(pairs));
  if (savedReport) body.append('saved_report', savedReport);
  for (const file of beforeLabels) body.append('before_labels', file);
  for (const file of afterLabels) body.append('after_labels', file);
  const response = await request('/api/sheet-matches', { method: 'POST', body, _timeout: UPLOAD_TIMEOUT_MS });
  const file = await response.blob();
  return { file, report: JSON.parse(await file.text()) };
}

export async function reviewNativeRedline(sessionId, drawing, page, slot, handle, approved, locate = false, registered = false, controls = [], registration = null) {
  const body = new FormData();
  body.append('session_id', sessionId);
  body.append('drawing', drawing);
  if (approved) {
    body.append('approved', approved, 'preview.json');
  } else {
    body.append('page', String(page));
    body.append('slot', String(slot));
    if (handle) body.append(registered ? 'registered_handle' : 'handle', handle);
    if (locate) body.append('locate', 'true');
    if (registration) body.append('registration', registration);
    for (const c of controls) body.append('control', c.page.join(',') + ':' + c.model.join(','));
  }
  const res = await request('/api/pdf/redline', { method: 'POST', body, _timeout: UPLOAD_TIMEOUT_MS });
  return res.blob();
}

export async function loadPdfMarkups(sessionId, page) {
  const res = await request(`/api/pdf/markups?session_id=${encodeURIComponent(sessionId)}&page=${page}`);
  return res.json();
}

export async function loadPdfPage(sessionId, page) {
  const res = await request(`/api/pdf/page?session_id=${encodeURIComponent(sessionId)}&page=${page}`);
  return { frame: JSON.parse(res.headers.get('X-PDF-Frame')), count: Number(res.headers.get('X-PDF-Pages')), blob: await res.blob() };
}

export async function reviewPdfMeasurement(sessionId, calibration, measurementJson, marked = false) {
  const res = await request(marked ? '/api/pdf/review?marked=true' : '/api/pdf/review', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, _timeout: UPLOAD_TIMEOUT_MS,
    body: JSON.stringify({ session_id: sessionId, calibration_json: JSON.stringify(calibration), measurement_json: measurementJson }),
  });
  return marked ? res.blob() : res.json();
}

export async function submitPdfEvidence(operation, data) {
  const res = await request(`/api/pdf/${operation}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  });
  return res.json();
}

export async function reviewedDigest(file) {
  const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
}

export async function saveDrawingSet(archive, host, remaps, file) {
  const body = new FormData();
  body.append('archive', archive);
  body.append('host', host);
  body.append('remaps', JSON.stringify(remaps));
  body.append('reviewed', await reviewedDigest(file));
  const response = await request('/api/xrefs/save', { method: 'POST', body, _timeout: UPLOAD_TIMEOUT_MS });
  return (await response.json()).document;
}

export async function reopenDrawingSet(id, original, preview) {
  const body = new FormData();
  body.append('original', String(original));
  if (preview) body.append('reviewed', await reviewedDigest(preview));
  const response = await request('/api/documents/' + encodeURIComponent(id) + '/drawing-set', {
    method: 'POST', body, _timeout: UPLOAD_TIMEOUT_MS,
  });
  const file = await response.blob();
  if (preview) return file;
  return { file, report: JSON.parse(await file.text()), revision: response.headers.get('X-Drawing-Revision') };
}

export async function reviewRevisionTable(sessionId, selection, sourceSha256, run, baseline) {
  const res = await request('/api/revision-table', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, selection, source_sha256: sourceSha256, run, baseline }),
  });
  return res.json();
}

export async function reviewNativeRow(source, { entry, plan, approved, returned, checked }) {
  const body = new FormData();
  body.append('options', JSON.stringify({ ...source, entry, approved }));
  if (plan) body.append('plan', plan, 'plan.json');
  if (returned) body.append('returned', returned);
  if (checked) body.append('checked', checked, 'checked.json');
  const response = await request('/api/revision-table/native-row', {
    method: 'POST', body, _timeout: UPLOAD_TIMEOUT_MS,
  });
  const file = new Blob([await response.arrayBuffer()], { type: 'application/json' });
  return { file, data: JSON.parse(await file.text()) };
}

export async function issueRevisionTable(sessionId, preview, reviewer, run) {
  const preview_json = JSON.stringify(preview, null, 2);
  const approval = { reviewer, preview_sha256: await reviewedDigest(new Blob([preview_json])) };
  const response = await request('/api/revision-table/issue', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, preview_json, approval, run }),
    _timeout: UPLOAD_TIMEOUT_MS,
  });
  const { readIssue } = await import('./issuePacket');
  return readIssue(await response.blob(), preview, approval, run);
}

// Preserve the exact response bytes for replay, including numeric precision.
export async function coordinateIfc(action, { reference, moving, saved, options }) {
  const data = new FormData();
  data.append('reference', reference);
  if (moving) data.append('moving', moving);
  if (saved) data.append('saved', saved, 'review.json');
  if (options !== undefined) data.append('options', JSON.stringify(options));
  const response = await request('/api/ifc/' + action, {
    method: 'POST', body: data, _timeout: UPLOAD_TIMEOUT_MS,
  });
  const file = new Blob([await response.arrayBuffer()], { type: response.headers.get('content-type') });
  return { file, data: action === 'bcf' ? null : JSON.parse(await file.text()) };
}
