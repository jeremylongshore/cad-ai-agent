import { useState, useRef, useCallback } from 'react';

const ACCEPTED_TYPES = ['.dxf', '.pdf', '.dwg'];
const MAX_SIZE_MB = 25;

export default function FileUpload({ onUpload, loading }) {
  const [dragActive, setDragActive] = useState(false);
  const [error, setError] = useState(null);
  const inputRef = useRef(null);

  const validate = useCallback((file) => {
    const ext = '.' + file.name.split('.').pop().toLowerCase();
    if (!ACCEPTED_TYPES.includes(ext)) {
      return `Unsupported file type: ${ext}. Use .dxf, .dwg, or .pdf`;
    }
    if (file.size > MAX_SIZE_MB * 1024 * 1024) {
      return `File too large (max ${MAX_SIZE_MB}MB)`;
    }
    return null;
  }, []);

  const handleFile = useCallback((file) => {
    if (loading) return;
    const err = validate(file);
    if (err) {
      setError(err);
      return;
    }
    setError(null);
    onUpload(file);
  }, [loading, validate, onUpload]);

  const handleDrop = useCallback((e) => {
    e.preventDefault();
    setDragActive(false);
    const file = e.dataTransfer.files[0];
    if (file) handleFile(file);
  }, [handleFile]);

  const handleDragOver = useCallback((e) => {
    e.preventDefault();
    setDragActive(true);
  }, []);

  const handleDragLeave = useCallback(() => {
    setDragActive(false);
  }, []);

  const handleInputChange = useCallback((e) => {
    const file = e.target.files[0];
    if (file) handleFile(file);
  }, [handleFile]);

  return (
    <div>
      <div
        className={`upload-zone${dragActive ? ' upload-zone--active' : ''}`}
        data-testid="file-upload-dropzone"
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onClick={() => { if (!loading) inputRef.current?.click(); }}
        role="button"
        tabIndex={loading ? -1 : 0}
        aria-disabled={loading}
        aria-label="Upload a DXF or PDF file"
        onKeyDown={(e) => { if (!loading && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); inputRef.current?.click(); } }}
      >
        {loading ? (
          <div className="flex flex-col items-center gap-2">
            <div className="spinner spinner--lg" aria-hidden="true" />
            <p className="upload-zone__text">Opening drawing…</p>
          </div>
        ) : (
          <>
            <div className="upload-zone__icon" aria-hidden="true">&#8679;</div>
            <p className="upload-zone__text">
              Drag and drop your file here, or click to browse
            </p>
            <p className="upload-zone__formats">.dxf, .dwg, .pdf &mdash; up to {MAX_SIZE_MB}MB</p>
          </>
        )}
        <input
          ref={inputRef}
          type="file"
          disabled={loading}
          accept=".dxf,.dwg,.pdf"
          data-testid="file-upload-input"
          onChange={handleInputChange}
          style={{ display: 'none' }}
          aria-hidden="true"
        />
      </div>
      <p className="upload-zone__hint">
        Accepts .dxf, .dwg, and .pdf files.
      </p>
      {error && <p className="input-group__error mt-2" role="alert">{error}</p>}
    </div>
  );
}
