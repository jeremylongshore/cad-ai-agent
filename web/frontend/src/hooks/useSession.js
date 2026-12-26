import { useState, useCallback, useRef } from 'react';
import {
  uploadFile, openOfficeExample, v2Prompt, cancelPlanning, applyChanges, downloadFile, getRenderBlob, getDxfBlob,
  clearHistory, getEditHistory, restoreEdit, compareFiles, revisionUpload, revisionAlign, revisionDiff,
  revisionApprove, revisionApply, revisionDownloadBlob,
  v2Preview, v2Approve, v2Apply,
} from '../lib/api';


const LIBRARY_SAVE_WARNING = 'Library save failed. Download the current DXF before closing this session.';
const NO_CHANGES_MESSAGE = "I couldn't plan any changes. Try being more specific about which element to edit.";

/** Create a message object with a unique ID and timestamp */
function msg(role, text, extra = {}) {
  return { id: crypto.randomUUID(), role, text, ts: Date.now(), ...extra };
}

/** Revoke a blob URL if it exists, preventing memory leaks. */
function revokeIfBlob(url) {
  if (url && url.startsWith('blob:')) URL.revokeObjectURL(url);
}

export function useSession() {
  const [sessionId, setSessionId] = useState(null);
  const [documentId, setDocumentId] = useState(null);
  const [fileInfo, setFileInfo] = useState(null);
  const [messages, setMessages] = useState([]);
  const [operations, setOperations] = useState([]);
  const [selectedOps, setSelectedOps] = useState([]);
  const [validation, setValidation] = useState(null);
  const [previewUrls, setPreviewUrls] = useState({ original: null, edited: null });
  const [dxfUrls, setDxfUrls] = useState({ original: null, edited: null, comparison: null });
  const [comparisonResult, setComparisonResult] = useState(null);
  const applyReview = useRef(null);
  const [savingComparison, setSavingComparison] = useState(null);
  const [revisionOps, setRevisionOps] = useState(null);
  const [revisionApplyResult, setRevisionApplyResult] = useState(null);
  const activePrompt = useRef(null);
  const [promptPhase, setPromptPhase] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadingStartTime, setLoadingStartTime] = useState(null);
  const [error, setError] = useState(null);

  // Structured edit plan preview/apply state (EPIC-CAD-08)
  const [editPreview, setEditPreview] = useState(null);
  const [editApproval, setEditApproval] = useState(null);
  const [editApplyResult, setEditApplyResult] = useState(null);
  const [currentPlanId, setCurrentPlanId] = useState(null);

  // Precision controls state (EPIC-CAD-14)
  const [precisionControls, setPrecisionControls] = useState(null);
  const [ambiguityCandidates, setAmbiguityCandidates] = useState([]);
  const [precisionActions, setPrecisionActions] = useState([]);

  // Revision pipeline state
  const [revisionFile, setRevisionFile] = useState(null);
  const [alignmentResult, setAlignmentResult] = useState(null);
  const [diffSummary, setDiffSummary] = useState(null);
  const [wizardStep, setWizardStep] = useState(1);

  const clearError = useCallback(() => setError(null), []);

  const [history, setHistory] = useState(null);
  const refreshEdited = useCallback(async (id, fileInfo) => {
    if (fileInfo) setFileInfo(fileInfo);
    const [render, dxf, timeline] = await Promise.allSettled([
      getRenderBlob(id, 'edited'), getDxfBlob(id, 'edited'), getEditHistory(id),
    ]);
    for (const [result, setter] of [[render, setPreviewUrls], [dxf, setDxfUrls]]) {
      const edited = result.status === 'fulfilled' ? URL.createObjectURL(result.value) : null;
      setter(prev => {
        revokeIfBlob(prev.edited);
        return { ...prev, edited };
      });
    }
    setHistory(timeline.status === 'fulfilled' ? timeline.value : null);
    if (render.status === 'rejected' && dxf.status === 'rejected') {
      setMessages(prev => [...prev, msg('system', 'Preview unavailable. Download the current DXF to view it.')]);
    }
  }, []);

  const detachPrompt = useCallback(() => {
    const job = activePrompt.current;
    if (!job) return;
    activePrompt.current = null;
    setPromptPhase(null);
    // Switching drawings must never display a late proposal in the new drawing.
    cancelPlanning(job.sessionId, job.id).catch(() => {});
  }, []);

  const loadDrawing = useCallback(async (data) => {
    detachPrompt();
    const [render, dxf] = await Promise.allSettled([
      getRenderBlob(data.session_id, 'original'),
      getDxfBlob(data.session_id, 'original'),
    ]);
    const replaceUrls = (result, setter) => {
      const original = result.status === 'fulfilled' ? URL.createObjectURL(result.value) : null;
      setter((previous) => {
        Object.values(previous).forEach(revokeIfBlob);
        return { original, edited: null, comparison: null };
      });
    };
    replaceUrls(render, setPreviewUrls);
    replaceUrls(dxf, setDxfUrls);
    setHistory(null);
    setRevisionApplyResult(null);
    setRevisionFile(null);
    applyReview.current = null;
    setRevisionOps(null);
    setComparisonResult(null);
    setAlignmentResult(null);
    setDiffSummary(null);
    setWizardStep(1);
    if (data.has_edited) await refreshEdited(data.session_id);
    setSessionId(data.session_id);
    setFileInfo({ ...data.file_info, page_classifications: data.page_classifications || data.file_info.page_classifications || null });
  }, [refreshEdited, detachPrompt]);

  const openTemporaryDrawing = useCallback(async (startSession, hint = '') => {
    setLoading(true);
    setLoadingStartTime(Date.now());
    setError(null);
    try {
      const data = await startSession();
      await loadDrawing(data);
      setDocumentId(null);
      localStorage.removeItem('intentcad_active_document_id');
      const loaded = `Loaded ${data.file_info.filename} (${data.file_info.entity_count} entities, ${data.file_info.layer_count} layers)`;
      const review = data.page_classifications?.some((page) => page.review?.length);
      setMessages([msg('system', review ? `${loaded}. Review PDF import limits in Info.` : loaded + hint)]);
      setOperations([]);
      setSelectedOps([]);
      setValidation(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
      setLoadingStartTime(null);
    }
  }, [loadDrawing]);

  const upload = useCallback((file) => openTemporaryDrawing(() => uploadFile(file)), [openTemporaryDrawing]);
  const openExample = useCallback(() => openTemporaryDrawing(
    openOfficeExample, '. Try “Summarize this drawing” to see what the plan contains.',
  ), [openTemporaryDrawing]);

  // The cancellation acknowledgement and original response can arrive in either order.
  const finishPrompt = useCallback((job, stopped = false) => {
    if (activePrompt.current !== job) return;
    activePrompt.current = null;
    setPromptPhase(null);
    setLoading(false);
    setLoadingStartTime(null);
    if (stopped) {
      setMessages(prev => [...prev, msg('system', 'Planning stopped. No edit was made.')]);
    }
  }, []);

  const stopPlanning = useCallback(async () => {
    const job = activePrompt.current;
    if (!job || job.stopping) return;
    job.stopping = true;
    setPromptPhase('stopping');
    try {
      const result = await cancelPlanning(job.sessionId, job.id);
      if (result.cancelled) {
        finishPrompt(job, true);
        return;
      }
      if (activePrompt.current === job) {
        setMessages(prev => [...prev, msg('system', 'No active edit plan to stop. Waiting for the response.')]);
      }
    } catch {
      if (activePrompt.current === job) {
        setMessages(prev => [...prev, msg('warning', 'Could not confirm the stop. Try again or wait for the response.')]);
      }
    }
    if (activePrompt.current === job) {
      job.stopping = false;
      setPromptPhase('waiting');
    }
  }, [finishPrompt]);

  const sendPrompt = useCallback(async (prompt, selectedRegions = null) => {
    if (!sessionId || activePrompt.current) return;
    const job = { id: crypto.randomUUID(), sessionId, stopping: false };
    activePrompt.current = job;
    setPromptPhase('waiting');
    setValidation(null);
    const startTime = Date.now();
    setLoading(true);
    setLoadingStartTime(startTime);
    setError(null);
    setEditPreview(null);
    setEditApplyResult(null);
    setCurrentPlanId(null);
    setEditApproval(null);
    setOperations([]);
    setSelectedOps([]);
    setMessages((prev) => [...prev, msg('user', prompt, { selectedRegions })]);

    try {
      // Build client metadata from precision controls if set (EPIC-CAD-14)
      const clientMetadata = precisionControls ? precisionControls : null;

      // Route through v2 endpoint first for intent classification
      const v2Data = await v2Prompt(sessionId, prompt, selectedRegions, clientMetadata, job.id);
      if (activePrompt.current !== job) return;
      const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);

      // Extract precision-specific response data (EPIC-CAD-14)
      if (v2Data.ambiguity_candidates) setAmbiguityCandidates(v2Data.ambiguity_candidates);
      if (v2Data.precision_actions) setPrecisionActions(v2Data.precision_actions);

      // Handle Q&A responses directly (no operations)
      if (v2Data.response_type === 'answer_only' || v2Data.task_family === 'qna') {
        setOperations([]);
        setSelectedOps([]);
        setValidation(null);
        setMessages((prev) => [...prev, msg('ai', v2Data.message, { elapsed, qnaData: v2Data })]);
        return;
      }

      // Handle needs_clarification from v2
      if (v2Data.response_type === 'needs_clarification') {
        setOperations([]);
        setSelectedOps([]);
        setValidation(null);
        setMessages((prev) => [...prev, msg('ai', v2Data.message, { elapsed })]);
        return;
      }

      // Handle unsupported_operation from v2
      if (v2Data.response_type === 'unsupported_operation') {
        setOperations([]);
        setSelectedOps([]);
        setValidation(null);
        setMessages((prev) => [...prev, msg('ai', v2Data.message, { elapsed })]);
        return;
      }

      // For edit_plan: v2 returns plan_only — use v2 response directly
      const data = v2Data;
      const ops = data.operations || [];
      setOperations(ops);
      setSelectedOps(ops.map((_, i) => i));

      const val = data.validation || null;
      setValidation(val);

      // Build enriched AI response text (H3)
      let aiText;
      if (ops.length === 0 && data.message) {
        aiText = data.message;
      } else if (ops.length === 0) {
        aiText = NO_CHANGES_MESSAGE;
      } else {
        const opLines = ops.map((op, i) =>
          `${i + 1}. ${op.description || op.summary || op.op_type}`
        );
        aiText = `${ops.length} operation(s) planned:\n${opLines.join('\n')}`;
        if (data.summary && data.summary !== 'No operations planned.') {
          aiText += `\n\nSummary: ${data.summary}`;
        }
      }
      setMessages((prev) => [...prev, msg('ai', aiText, { elapsed, tokenUsage: data.audit?.token_usage })]);

      // Surface validation blockers as error messages (C2)
      if (val && val.blockers && val.blockers.length > 0) {
        const blockerText = val.blockers.map((b) => b.message).join('\n');
        setMessages((prev) => [...prev,
          msg('error', `Blocked: ${blockerText}`)
        ]);
      }

      // Surface validation warnings as warning messages (C2)
      if (val && val.warnings && val.warnings.length > 0) {
        const warnText = val.warnings.map((w) => w.message).join('\n');
        setMessages((prev) => [...prev,
          msg('warning', `Warning: ${warnText}`)
        ]);
      }

      if (data.preview_url) {
        setPreviewUrls((prev) => ({ ...prev, edited: data.preview_url }));
      }
    } catch (err) {
      if (activePrompt.current !== job) return;
      if (err.code === 'planning_cancelled') {
        finishPrompt(job, true);
        return;
      }
      setError(err.message);
      setMessages((prev) => [...prev, msg('error', `Error: ${err.message}`)]);
    } finally {
      finishPrompt(job);
    }
  }, [sessionId, precisionControls, finishPrompt]);

  const retryLastAi = useCallback((messageId) => {
    const index = messages.findIndex(message => message.id === messageId);
    const request = messages[index - 1];
    if (loading || request?.role !== 'user') return;
    setMessages(messages.slice(0, index - 1));
    sendPrompt(request.text, request.selectedRegions);
  }, [loading, messages, sendPrompt]);

  const toggleOp = useCallback((index) => {
    setEditPreview(null);
    setEditApproval(null);
    setCurrentPlanId(null);
    setSelectedOps((prev) =>
      prev.includes(index) ? prev.filter((i) => i !== index) : [...prev, index]
    );
  }, []);

  const apply = useCallback(async () => {
    if (!sessionId) return;
    const startTime = Date.now();
    setLoading(true);
    setLoadingStartTime(startTime);
    setError(null);
    try {
      const data = await applyChanges(sessionId, selectedOps);
      if (data.library_warning) setError(data.library_warning);
      else if (data.library_saved === false) setError(LIBRARY_SAVE_WARNING);

      // Build detailed post-apply summary from results array (H1)
      let summaryText = data.message || 'Changes applied.';
      if (data.results && data.results.length > 0) {
        const details = data.results
          .map((r, i) => {
            const op = operations[selectedOps[i]];
            const desc = op ? (op.description || op.summary || op.op_type) : `Operation ${i + 1}`;
            return r.success ? `  ${desc}` : `  ${desc} (failed${r.message ? ': ' + r.message : ''})`;
          })
          .join('\n');
        summaryText += `\n${details}`;
      }

      setMessages((prev) => [...prev, msg('system', summaryText)]);

      // Fetch PNG render and DXF blob in parallel
      setOperations([]);
      setSelectedOps([]);
      await refreshEdited(sessionId, data.file_info);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
      setLoadingStartTime(null);
    }
  }, [sessionId, selectedOps, operations, refreshEdited]);

  const moveInHistory = useCallback(async (direction) => {
    if (!sessionId) return;
    setLoading(true);
    setError(null);
    try {
      const state = await restoreEdit(sessionId, direction);
      if (state.library_warning) setError(state.library_warning);
      else if (state.library_saved === false) setError(LIBRARY_SAVE_WARNING);
      if (state.undone || state.redone) {
        setEditPreview(null);
        setEditApproval(null);
        setEditApplyResult(null);
        setCurrentPlanId(null);
        setOperations([]);
        setSelectedOps([]);
        setValidation(null);
        await refreshEdited(sessionId, state.file_info);
      }
      setHistory(state);
      setMessages(prev => [...prev, msg('system', state.message)]);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [sessionId, refreshEdited]);

  const download = useCallback(async (format = 'dxf') => {
    if (!sessionId) return;
    setLoading(true);
    setError(null);
    try {
      await downloadFile(sessionId, format);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [sessionId]);

  const clearConversation = useCallback(async () => {
    if (!sessionId) return;
    try {
      await clearHistory(sessionId);
    } catch (err) {
      console.warn('[cad] Clear history API failed:', err.message);
    }
    setMessages([]);
    setOperations([]);
    setSelectedOps([]);
    setValidation(null);
  }, [sessionId]);

  const compareRevision = useCallback(async (file, profile = null) => {
    if (!sessionId) return;
    setLoading(true);
    setLoadingStartTime(Date.now());
    setError(null);
    try {
      const data = await compareFiles(sessionId, file, profile);
      setRevisionApplyResult(null);
      setComparisonResult(data);
      setMessages((prev) => [...prev,
        msg('system', `Comparison complete: ${data.total_changes} change(s) found — ${data.summary.added || 0} added, ${data.summary.removed || 0} removed, ${data.summary.modified || 0} modified, ${data.summary.moved || 0} moved.`),
      ]);

      // Fetch comparison render
      if (data.render_available) {
        try {
          const blob = await getRenderBlob(sessionId, 'comparison');
          setPreviewUrls((prev) => {
            revokeIfBlob(prev.comparison);
            return { ...prev, comparison: URL.createObjectURL(blob) };
          });
        } catch (renderErr) {
          console.warn('[cad] Comparison render fetch failed:', renderErr.message);
        }
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
      setLoadingStartTime(null);
    }
  }, [sessionId]);

  // --- Revision pipeline handlers (wizard flow) ---

  const loadRevisionForPicking = useCallback(async () => {
    if (!sessionId) return false;
    setLoading(true);
    setError(null);
    try {
      const blob = await getDxfBlob(sessionId, 'revision');
      const revision = URL.createObjectURL(blob);
      setDxfUrls(prev => {
        revokeIfBlob(prev.revision);
        return { ...prev, revision };
      });
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    } finally {
      setLoading(false);
    }
  }, [sessionId]);

  const handleRevisionUpload = useCallback(async (file, profile = null) => {
    if (!sessionId) return;
    setLoading(true);
    setLoadingStartTime(Date.now());
    setError(null);
    try {
      await revisionUpload(sessionId, file);
      setRevisionFile(file.name);
      setRevisionApplyResult(null);
      applyReview.current = null;
      setRevisionOps(null);
      setComparisonResult(null);
      setAlignmentResult(null);
      setDiffSummary(null);
      setWizardStep(1);
      setDxfUrls(prev => {
        revokeIfBlob(prev.revision);
        revokeIfBlob(prev.comparison);
        return { ...prev, revision: null, comparison: null };
      });
      setMessages((prev) => [...prev,
        msg('system', `Revision file uploaded: ${file.name}`),
      ]);

      // Auto-run alignment
      const alignData = await revisionAlign(sessionId);
      setAlignmentResult(alignData);
      setWizardStep(2);
      setMessages((prev) => [...prev,
        msg('system', `Alignment: ${alignData.method} (${(alignData.confidence * 100).toFixed(0)}% confidence)`),
      ]);

      // Auto-run diff with profile
      const diffData = await revisionDiff(sessionId, profile);
      setComparisonResult(diffData);
      applyReview.current = { sessionId, token: diffData.review_token, comparison: diffData.review_token, key: null };
      setRevisionOps(diffData.ops || []);
      setDiffSummary(diffData.diff_summary || null);
      setWizardStep(3);
      setMessages((prev) => [...prev,
        msg('system', diffData.diff_summary?.headline || `${diffData.total_changes} change(s) found`),
      ]);

      // Fetch comparison DXF for interactive viewer
      try {
        const compBlob = await getDxfBlob(sessionId, 'comparison');
        setDxfUrls((prev) => {
          revokeIfBlob(prev.comparison);
          return { ...prev, comparison: URL.createObjectURL(compBlob) };
        });
      } catch (dxfErr) {
        console.warn('[cad] Comparison DXF fetch failed:', dxfErr.message);
      }

      // Show warnings
      if (diffData.warnings && diffData.warnings.length > 0) {
        setMessages((prev) => [...prev,
          msg('warning', diffData.warnings.join('\n')),
        ]);
      }
      if (diffData.diff_summary?.warnings?.length > 0) {
        setMessages((prev) => [...prev,
          msg('warning', diffData.diff_summary.warnings.join('\n')),
        ]);
      }
    } catch (err) {
      setError(err.message);
      setMessages((prev) => [...prev, msg('error', `Revision failed: ${err.message}`)]);
    } finally {
      setLoading(false);
      setLoadingStartTime(null);
    }
  }, [sessionId]);

  const submitRevisionDecisions = useCallback(async (approvals) => {
    const review = applyReview.current;
    if (!approvals.length || !review || review.sessionId !== sessionId || review.saving) return;
    // Auto-approved rows already allow Apply. Keep this review locked until
    // the approval response replaces its token, even for an unchanged count.
    review.saving = true;
    setSavingComparison(review.comparison);
    setError(null);
    let data;
    try {
      data = await revisionApprove(sessionId, approvals, review.token);
    } catch (err) {
      if (applyReview.current !== review) return;
      if (!Object.hasOwn(err, 'currentReview')) {
        setError(err.status ? err.message : `Decision response unavailable. Repeat the same decision to recover it. ${err.message}`);
        return;
      }
      data = err.currentReview;
      if (!data || data.comparison_token !== review.comparison) {
        applyReview.current = null;
        setRevisionOps(null);
        setRevisionApplyResult(null);
        setComparisonResult(null);
        setAlignmentResult(null);
        setRevisionFile(null);
        setDiffSummary(null);
        setWizardStep(1);
        setDxfUrls(prev => {
          revokeIfBlob(prev.revision);
          revokeIfBlob(prev.comparison);
          return { ...prev, revision: null, comparison: null };
        });
        setError('The comparison was replaced. Upload the intended revision to start a new review.');
        return;
      }
      setError('The review changed. Current decisions are shown. Check them before continuing.');
    } finally {
      review.saving = false;
      setSavingComparison(current => current === review.comparison ? null : current);
    }
    if (applyReview.current !== review) return;
    applyReview.current = { ...review, token: data.review_token, key: null };
    setRevisionApplyResult(null);
    const statuses = new Map(data.ops.map(op => [op.op_id, op.status]));
    setRevisionOps(prev => prev.map(op => ({ ...op, status: statuses.get(op.op_id) })));
  }, [sessionId]);

  const handleRevisionApproveOp = useCallback((opId, action) =>
    submitRevisionDecisions([{ op_id: opId, action }]), [submitRevisionDecisions]);

  const handleRevisionBulkApprove = useCallback((action) => {
    if (!revisionOps) return;
    const approvals = revisionOps.filter(op => action === 'approve'
      ? !op.requires_force && op.status !== 'approved' && op.status !== 'force_approved'
      : op.status !== 'rejected'
    ).map(op => ({ op_id: op.op_id, action }));
    return submitRevisionDecisions(approvals);
  }, [revisionOps, submitRevisionDecisions]);

  const handleRevisionApply = useCallback(async () => {
    const review = applyReview.current;
    if (!review || review.sessionId !== sessionId || review.saving) return;
    review.key ??= crypto.randomUUID();
    setLoading(true);
    setError(null);
    try {
      const data = await revisionApply(sessionId, review.token, review.key);
      if (applyReview.current !== review) return;
      review.key = null;
      setRevisionApplyResult(data);
      const failMsg = data.failure_count > 0 ? ` (${data.failure_count} failed)` : '';
      setMessages((prev) => [...prev,
        msg('system', `Revision run ${data.run_id}: ${data.success_count} applied${failMsg}.`),
      ]);
    } catch (err) {
      if (applyReview.current !== review) return;
      if (err.status === 409) review.key = null;
      const message = !err.status && review.token
        ? `Apply response unavailable. Click Apply again to recover this run. ${err.message}`
        : err.message;
      setError(message);
      setMessages((prev) => [...prev, msg('error', message)]);
    } finally {
      setLoading(false);
    }
  }, [sessionId]);

  const handleRealign = useCallback(async (controlPointStrings) => {
    if (!sessionId) return false;
    setLoading(true);
    setError(null);
    try {
      const alignData = await revisionAlign(sessionId, controlPointStrings);
      setRevisionApplyResult(null);
      applyReview.current = null;
      setRevisionOps(null);
      setComparisonResult(null);
      setWizardStep(2);
      setAlignmentResult(alignData);
      setMessages((prev) => [...prev,
        msg('system', `Re-aligned with ${alignData.diagnostics.match_count} distinct control point(s): ${alignData.method} (${(alignData.confidence * 100).toFixed(0)}% confidence)`),
      ]);

      // Re-run diff with new alignment
      const diffData = await revisionDiff(sessionId);
      setComparisonResult(diffData);
      applyReview.current = { sessionId, token: diffData.review_token, comparison: diffData.review_token, key: null };
      setRevisionOps(diffData.ops || []);
      setDiffSummary(diffData.diff_summary || null);
      setWizardStep(3);

      // Re-fetch comparison DXF
      try {
        const compBlob = await getDxfBlob(sessionId, 'comparison');
        setDxfUrls((prev) => {
          if (prev.comparison) URL.revokeObjectURL(prev.comparison);
          return { ...prev, comparison: URL.createObjectURL(compBlob) };
        });
      } catch (dxfErr) {
        console.warn('[cad] Comparison DXF re-fetch failed:', dxfErr.message);
      }
      return true;
    } catch (err) {
      setError(err.message);
      setMessages((prev) => [...prev, msg('error', `Re-alignment failed: ${err.message}`)]);
      return false;
    } finally {
      setLoading(false);
    }
  }, [sessionId]);

  const handleBundleDownload = useCallback(async () => {
    if (!sessionId || !revisionApplyResult) return;
    try {
      const blob = await revisionDownloadBlob(sessionId, revisionApplyResult.run_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `revision-${revisionApplyResult.run_id}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message);
    }
  }, [sessionId, revisionApplyResult]);

  // --- Structured edit plan preview/approve/apply (EPIC-CAD-08) ---

  const previewPlan = useCallback(async () => {
    if (!sessionId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await v2Preview(sessionId, selectedOps);
      setEditPreview(data);
      if (data.data?.plan_id) setCurrentPlanId(data.data.plan_id);
      setMessages((prev) => [...prev, msg('system', `Preview ready: ${data.data?.total_actions || 0} action(s)`)]);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [sessionId, selectedOps]);

  const approvePlan = useCallback(async (approved, notes = '') => {
    if (!sessionId || !currentPlanId) return;
    setError(null);
    try {
      const data = await v2Approve(sessionId, currentPlanId, approved, notes);
      setEditApproval(data);
      if (!approved) {
        setEditPreview(null);
        setCurrentPlanId(null);
      }
      setMessages((prev) => [...prev, msg('system', approved ? 'Plan approved.' : 'Plan rejected.')]);
    } catch (err) {
      setError(err.message);
    }
  }, [sessionId, currentPlanId]);

  const approveAndApplyPlan = useCallback(async (notes = '') => {
    if (!sessionId || !currentPlanId) return;
    setLoading(true);
    setError(null);
    try {
      await v2Approve(sessionId, currentPlanId, true, notes);
      setEditApproval({ approved: true, plan_id: currentPlanId });
      setMessages((prev) => [...prev, msg('system', 'Plan approved.')]);

      const data = await v2Apply(sessionId, currentPlanId);
      setEditApplyResult(data);
      const status = data.data?.status || 'unknown';
      const successCount = data.data?.success_count || 0;
      const failCount = data.data?.failure_count || 0;
      setMessages((prev) => [...prev, msg('system', `Apply ${status}: ${successCount} succeeded, ${failCount} failed`)]);

      if (status !== 'success') {
        setError(data.message);
        return;
      }

      setOperations([]);
      setSelectedOps([]);
      await refreshEdited(sessionId, data.data?.file_info);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [sessionId, currentPlanId, refreshEdited]);

  const applyPlan = useCallback(async () => {
    if (!sessionId || !currentPlanId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await v2Apply(sessionId, currentPlanId);
      setEditApplyResult(data);
      const status = data.data?.status || 'unknown';
      const successCount = data.data?.success_count || 0;
      const failCount = data.data?.failure_count || 0;
      setMessages((prev) => [...prev, msg('system', `Apply ${status}: ${successCount} succeeded, ${failCount} failed`)]);

      // Fetch edited render and DXF
      if (status !== 'success') {
        setError(data.message);
        return;
      }

      setOperations([]);
      setSelectedOps([]);
      await refreshEdited(sessionId, data.data?.file_info);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [sessionId, currentPlanId, refreshEdited]);

  /**
   * Hydrate session state from a library load response.
   * Called when a document is loaded from the document library.
   * The backend returns a session_id and file_info just like /api/upload,
   * so we reuse the same fetch pattern.
   */
  const loadFromLibraryData = useCallback(async (data, docId) => {
    setLoading(true);
    setLoadingStartTime(Date.now());
    setError(null);
    try {
      setDocumentId(docId);
      await loadDrawing(data);
      const filename = data.file_info?.filename || 'document';
      setMessages([
        msg('system', `Loaded ${filename} (${data.file_info?.entity_count ?? '?'} entities, ${data.file_info?.layer_count ?? '?'} layers) from library`),
      ]);
      setOperations([]);
      setSelectedOps([]);
      setValidation(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
      setLoadingStartTime(null);
    }
  }, [loadDrawing]);

  const reset = useCallback(() => {
    detachPrompt();
    setLoading(false);
    // Revoke blob URLs to free memory
    Object.values(previewUrls).forEach((url) => {
      if (url) URL.revokeObjectURL(url);
    });
    Object.values(dxfUrls).forEach((url) => {
      if (url) URL.revokeObjectURL(url);
    });
    setHistory(null);
    setSessionId(null);
    setDocumentId(null);
    localStorage.removeItem('intentcad_active_document_id');
    setFileInfo(null);
    setMessages([]);
    setOperations([]);
    setSelectedOps([]);
    setValidation(null);
    setPreviewUrls({ original: null, edited: null, comparison: null });
    setDxfUrls({ original: null, edited: null, comparison: null });
    setComparisonResult(null);
    applyReview.current = null;
    setRevisionOps(null);
    setRevisionApplyResult(null);
    setError(null);
    setLoadingStartTime(null);
    setRevisionFile(null);
    setAlignmentResult(null);
    setDiffSummary(null);
    setWizardStep(1);
    setEditPreview(null);
    setEditApproval(null);
    setEditApplyResult(null);
    setCurrentPlanId(null);
    setPrecisionControls(null);
    setAmbiguityCandidates([]);
    setPrecisionActions([]);
  }, [previewUrls, dxfUrls, detachPrompt]);

  return {
    sessionId,
    documentId,
    setDocumentId,
    loadFromLibraryData,
    fileInfo,
    messages,
    operations,
    selectedOps,
    validation,
    previewUrls,
    dxfUrls,
    comparisonResult,
    loading,
    loadingStartTime,
    error,
    clearError,
    upload,
    openExample,
    sendPrompt,
    promptPhase,
    stopPlanning,
    retryLastAi,
    toggleOp,
    history,
    moveInHistory,
    apply,
    download,
    compareRevision,
    clearConversation,
    revisionOps,
    savingDecision: savingComparison !== null && savingComparison === comparisonResult?.review_token,
    revisionFile,
    alignmentResult,
    diffSummary,
    wizardStep,
    revisionApplyResult,
    bundleReady: Boolean(revisionApplyResult),
    handleRevisionUpload,
    loadRevisionForPicking,
    handleRevisionApproveOp,
    handleRevisionBulkApprove,
    handleRevisionApply,
    handleBundleDownload,
    handleRealign,
    editPreview,
    editApproval,
    editApplyResult,
    currentPlanId,
    previewPlan,
    approvePlan,
    approveAndApplyPlan,
    applyPlan,
    precisionControls,
    setPrecisionControls,
    ambiguityCandidates,
    precisionActions,
    reset,
  };
}
