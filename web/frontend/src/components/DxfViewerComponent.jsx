import { useEffect, useRef, useState, useCallback, forwardRef, useImperativeHandle } from 'react';
import { DxfViewer } from 'dxf-viewer';
import { Color, Vector3 } from 'three';
import { SELECTION_COLORS } from '../lib/selectionColors';

/**
 * Interactive WebGL DXF viewer powered by dxf-viewer + Three.js.
 *
 * Props:
 *   dxfUrl      — blob URL or direct URL to a DXF file (required)
 *   onPointClick — optional callback ({x, y}) for control point picking
 *   className   — optional container class
 *   pickingMode — when true, show crosshair cursor and emit onPointClick
 *
 * Ref API:
 *   focusOnBounds({ minX, minY, maxX, maxY }) — pan/zoom to bounds with highlight ring
 */
const DxfViewerComponent = forwardRef(function DxfViewerComponent(
  { dxfUrl, onPointClick, onEntityClick, className, pickingMode, selectedEntities, controlPoints, controlSide },
  ref,
) {
  const containerRef = useRef(null);
  const viewerRef = useRef(null);
  const [loading, setLoading] = useState(false);
  const [loadPhase, setLoadPhase] = useState(null);
  const [loadProgress, setLoadProgress] = useState(0);
  const [error, setError] = useState(null);

  // Highlight overlay state
  const [highlightRect, setHighlightRect] = useState(null);
  const highlightTimerRef = useRef(null);

  // Bump this counter on every viewChanged so selection overlays recompute screen positions
  const [, setViewVersion] = useState(0);

  // Detect dark mode
  const isDark = window.matchMedia?.('(prefers-color-scheme: dark)').matches;

  const toPixel = useCallback((x, y) => {
    const viewer = viewerRef.current;
    const cam = viewer?.GetCamera();
    const origin = viewer?.GetOrigin();
    if (!cam || !origin) return null;
    const canvas = viewer.GetCanvas();
    const point = new Vector3(x - origin.x, y - origin.y, 0).project(cam);
    return {
      px: ((point.x + 1) / 2) * canvas.clientWidth,
      py: ((1 - point.y) / 2) * canvas.clientHeight,
    };
  }, []);

  /** Convert model-space bounds to pixel rect relative to the canvas container. */
  const computeScreenRect = useCallback((bounds) => {
    const topLeft = toPixel(bounds.minX, bounds.maxY);
    const bottomRight = toPixel(bounds.maxX, bounds.minY);
    if (!topLeft || !bottomRight) return null;

    const left = Math.min(topLeft.px, bottomRight.px);
    const top = Math.min(topLeft.py, bottomRight.py);
    const width = Math.abs(bottomRight.px - topLeft.px);
    const height = Math.abs(bottomRight.py - topLeft.py);

    // Enforce minimum visible size (at least 20px)
    const minSize = 20;
    const adjWidth = Math.max(width, minSize);
    const adjHeight = Math.max(height, minSize);
    const adjLeft = left - (adjWidth - width) / 2;
    const adjTop = top - (adjHeight - height) / 2;

    return { left: adjLeft, top: adjTop, width: adjWidth, height: adjHeight };
  }, []);

  /** Clear any active highlight. */
  const clearHighlight = useCallback(() => {
    clearTimeout(highlightTimerRef.current);
    setHighlightRect(null);
  }, []);

  useImperativeHandle(ref, () => ({
    /** Expose the underlying camera for viewport-based calculations. */
    GetCamera() {
      return viewerRef.current?.GetCamera?.() ?? null;
    },
    focusOnBounds({ minX, minY, maxX, maxY }) {
      const viewer = viewerRef.current;
      if (!viewer) return;

      const origin = viewer.GetOrigin();
      const padX = Math.max((maxX - minX) * 0.2, 50);
      const padY = Math.max((maxY - minY) * 0.2, 50);

      viewer.FitView(
        minX - origin.x - padX,
        maxX - origin.x + padX,
        minY - origin.y - padY,
        maxY - origin.y + padY,
        0.05,
      );

      // Compute screen rect for the highlight overlay after FitView settles
      requestAnimationFrame(() => {
        const rect = computeScreenRect({ minX, minY, maxX, maxY });
        if (rect) {
          clearHighlight();
          setHighlightRect(rect);
          highlightTimerRef.current = setTimeout(() => setHighlightRect(null), 3000);
        }
      });
    },
  }), [computeScreenRect, clearHighlight]);

  const handleFitView = useCallback(() => {
    const viewer = viewerRef.current;
    if (!viewer) return;
    const bounds = viewer.GetBounds();
    if (bounds) {
      const origin = viewer.GetOrigin();
      viewer.FitView(
        bounds.minX - origin.x,
        bounds.maxX - origin.x,
        bounds.minY - origin.y,
        bounds.maxY - origin.y,
        0.1,
      );
    }
  }, []);

  const zoomAnimRef = useRef(null);

  const animateZoom = useCallback((targetZoom) => {
    const viewer = viewerRef.current;
    const cam = viewer?.GetCamera?.();
    if (!cam) return;

    if (zoomAnimRef.current) cancelAnimationFrame(zoomAnimRef.current);

    const startZoom = cam.zoom;
    const startTime = performance.now();
    const duration = 200; // ms

    const step = (now) => {
      const t = Math.min((now - startTime) / duration, 1);
      // ease-out cubic
      const ease = 1 - (1 - t) ** 3;
      cam.zoom = startZoom + (targetZoom - startZoom) * ease;
      cam.updateProjectionMatrix();
      viewer.Render();
      if (t < 1) {
        zoomAnimRef.current = requestAnimationFrame(step);
      } else {
        zoomAnimRef.current = null;
      }
    };
    zoomAnimRef.current = requestAnimationFrame(step);
  }, []);

  const handleZoomIn = useCallback(() => {
    const cam = viewerRef.current?.GetCamera?.();
    if (cam) animateZoom(cam.zoom * 1.3);
  }, [animateZoom]);

  const handleZoomOut = useCallback(() => {
    const cam = viewerRef.current?.GetCamera?.();
    if (cam) animateZoom(cam.zoom / 1.3);
  }, [animateZoom]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || !dxfUrl) return;

    // Clean up previous viewer
    if (viewerRef.current) {
      viewerRef.current.Destroy();
      viewerRef.current = null;
    }

    setLoading(true);
    setLoadPhase(null);
    setLoadProgress(0);
    setError(null);

    let active = true;
    let viewer;
    try {
      viewer = new DxfViewer(container, {
        autoResize: true,
        clearColor: new Color(isDark ? '#1a1a2e' : '#ffffff'),
        antialias: true,
        colorCorrection: true,
        blackWhiteInversion: true,
      });
    } catch (err) {
      console.error('[DxfViewer] WebGL init failed:', err);
      setError('WebGL unavailable — try a different browser');
      setLoading(false);
      return;
    }

    if (!viewer.HasRenderer()) {
      setError('WebGL unavailable — try a different browser');
      setLoading(false);
      return;
    }

    viewerRef.current = viewer;

    // Dismiss focus-highlight and bump view version so selection overlays recompute
    const handleViewChanged = () => {
      clearHighlight();
      setViewVersion(v => v + 1);
    };
    viewer.Subscribe('viewChanged', handleViewChanged);

    const progressCbk = (phase, processedSize, totalSize) => {
      if (!active) return;
      const labels = { font: 'Loading fonts', fetch: 'Downloading', parse: 'Parsing', prepare: 'Preparing' };
      setLoadPhase(labels[phase] || phase);
      if (phase === 'fetch' && totalSize > 0) {
        setLoadProgress(Math.round((processedSize / totalSize) * 100));
      } else if (phase === 'prepare') {
        setLoadProgress(90);
      }
    };

    const workerFactory = () =>
      new Worker(new URL('../workers/dxf-viewer-worker.js', import.meta.url), { type: 'module' });

    viewer
      .Load({ url: dxfUrl, fonts: ['/fonts/NotoSans-Regular.ttf'], progressCbk, workerFactory })
      .then(() => {
        if (!active) return;
        setLoading(false);
        // Auto fit after load
        const bounds = viewer.GetBounds();
        if (bounds) {
          const origin = viewer.GetOrigin();
          viewer.FitView(
            bounds.minX - origin.x,
            bounds.maxX - origin.x,
            bounds.minY - origin.y,
            bounds.maxY - origin.y,
            0.1,
          );
        }
      })
      .catch((err) => {
        if (!active) return;
        console.error('[DxfViewer] Load failed:', err);
        setError('Failed to load DXF');
        setLoading(false);
      });

    return () => {
      active = false;
      if (zoomAnimRef.current) cancelAnimationFrame(zoomAnimRef.current);
      viewer.Unsubscribe('viewChanged', handleViewChanged);
      const canvas = viewer.GetCanvas();
      viewer.Destroy();
      canvas.remove();
      viewerRef.current = null;
    };
  }, [dxfUrl]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || !dxfUrl) return;
    const pick = ({ detail }) => {
      const origin = viewer.GetOrigin();
      const cam = viewer.GetCamera();
      const event = detail?.domEvent;
      const canvas = event?.target;
      if (!origin || !cam || !canvas?.clientWidth || !canvas.clientHeight || event.button !== 0) return;

      // Canvas-local CSS pixels also account for rotation of the containing DOM element.
      const scene = new Vector3(
        2 * event.offsetX / canvas.clientWidth - 1,
        1 - 2 * event.offsetY / canvas.clientHeight,
        1,
      ).unproject(cam);
      const position = { x: scene.x + origin.x, y: scene.y + origin.y };
      if (pickingMode) onPointClick?.(position);
      if (onEntityClick) {
        const unitsPerPixel = (cam.right - cam.left) / (cam.zoom * canvas.clientWidth);
        onEntityClick(position, event.ctrlKey || event.metaKey, 8 * unitsPerPixel);
      }
    };
    viewer.Subscribe('pointerdown', pick);
    return () => {
      if (viewerRef.current === viewer) viewer.Unsubscribe('pointerdown', pick);
    };
  }, [dxfUrl, onEntityClick, onPointClick, pickingMode]);

  // Clean up timer on unmount
  useEffect(() => {
    return () => clearTimeout(highlightTimerRef.current);
  }, []);

  return (
    <div
      className={`dxf-viewer ${className || ''} ${pickingMode ? 'dxf-viewer--picking' : ''}${onEntityClick ? ' dxf-viewer--selectable' : ''}`}
      data-testid="dxf-viewer"
    >
      <div className="dxf-viewer__canvas" ref={containerRef} />

      {loading && (
        <div className="dxf-viewer__overlay">
          <div className="spinner" aria-hidden="true" />
          <span className="dxf-viewer__overlay-text">
            {loadPhase ? `${loadPhase}…` : 'Loading drawing…'}
          </span>
          {loadProgress > 0 && (
            <div className="dxf-viewer__progress">
              <div
                className="dxf-viewer__progress-bar"
                style={{ width: `${loadProgress}%` }}
                role="progressbar"
                aria-valuenow={loadProgress}
                aria-valuemin={0}
                aria-valuemax={100}
              />
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="dxf-viewer__overlay dxf-viewer__overlay--error">
          <span className="dxf-viewer__overlay-text">{error}</span>
        </div>
      )}

      {highlightRect && (
        <div
          className="viewer-focus-highlight"
          data-testid="viewer-focus-highlight"
          style={{
            left: highlightRect.left,
            top: highlightRect.top,
            width: highlightRect.width,
            height: highlightRect.height,
          }}
        />
      )}

      {/* viewVersion state changes on pan/zoom force a re-render so
          computeScreenRect recalculates overlay positions with the updated camera. */}
      {controlPoints?.map((pair, i) => {
        const point = pair[controlSide];
        const pos = point && toPixel(point.x, point.y);
        return pos && <div key={i} className={`control-point-marker control-point-marker--${controlSide}`}
          style={{ left: pos.px, top: pos.py }} title={`Point ${i + 1}`}>{i + 1}</div>;
      })}
      {selectedEntities?.map((entity, index) => {
        if (!entity.bounds) return null;
        const rect = computeScreenRect(entity.bounds);
        if (!rect) return null;
        const color = SELECTION_COLORS[index % SELECTION_COLORS.length];
        return (
          <div
            key={entity.handle}
            className="viewer-entity-highlight"
            data-testid="viewer-entity-highlight"
            style={{
              left: rect.left,
              top: rect.top,
              width: rect.width,
              height: rect.height,
              borderColor: color.border,
              backgroundColor: color.bg,
              boxShadow: `0 0 8px ${color.shadow}`,
            }}
          />
        );
      })}

      <div className="viewer-toolbar">
        <button
          className="viewer-toolbar__btn"
          onClick={handleZoomIn}
          title="Zoom in"
          aria-label="Zoom in"
        >
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
            <circle cx="8" cy="8" r="5" />
            <path d="M8 5.5v5M5.5 8h5" />
          </svg>
        </button>
        <button
          className="viewer-toolbar__btn"
          onClick={handleZoomOut}
          title="Zoom out"
          aria-label="Zoom out"
        >
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
            <circle cx="8" cy="8" r="5" />
            <path d="M5.5 8h5" />
          </svg>
        </button>
        <button
          className="viewer-toolbar__btn"
          onClick={handleFitView}
          title="Fit to view"
          aria-label="Fit drawing to view"
        >
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
            <rect x="2" y="2" width="12" height="12" rx="1" />
            <path d="M2 6h4V2M14 6h-4V2M2 10h4v4M14 10h-4v4" />
          </svg>
        </button>
      </div>
      <span className="viewer-toolbar__hint">Scroll to zoom · Drag to pan</span>
    </div>
  );
});

export default DxfViewerComponent;
