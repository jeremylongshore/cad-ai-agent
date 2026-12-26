import { useState, useCallback, useEffect, useRef } from 'react';
import {
  listDocuments,
  uploadDocument,
  deleteDocument,
  loadDocument,
  getStorageUsage,
  reconnectSession,
  compareLibraryDocuments,
} from '../lib/api';

export function useDocumentLibrary(isAuthenticated) {
  const [documents, setDocuments] = useState(null);
  const [listError, setListError] = useState(null);
  const latestListRequest = useRef(0);
  const [activeDocumentId, setActiveDocumentId] = useState(null);
  const [storageUsage, setStorageUsage] = useState(null);
  const [libraryLoading, setLibraryLoading] = useState(false);
  const [libraryError, setLibraryError] = useState(null);

  const fetchDocuments = useCallback(async () => {
    if (!isAuthenticated) return;
    const request = ++latestListRequest.current;
    setLibraryLoading(true);
    try {
      const data = await listDocuments();
      if (request !== latestListRequest.current) return;
      if (!Array.isArray(data?.documents)) {
        throw new Error('Could not read the document list. Please retry.');
      }
      setDocuments(data.documents);
      setListError(null);
    } catch (err) {
      if (request === latestListRequest.current) setListError(err.message);
    } finally {
      if (request === latestListRequest.current) setLibraryLoading(false);
    }
  }, [isAuthenticated]);

  const fetchUsage = useCallback(async () => {
    if (!isAuthenticated) return;
    try {
      const data = await getStorageUsage();
      setStorageUsage(data);
    } catch (err) {
      console.warn('[cad] Storage usage fetch failed:', err.message);
    }
  }, [isAuthenticated]);

  const refreshLibrary = useCallback(
    () => Promise.all([fetchDocuments(), fetchUsage()]),
    [fetchDocuments, fetchUsage]
  );

  // Fetch on mount when authenticated
  useEffect(() => {
    if (isAuthenticated) {
      refreshLibrary();
    }
  }, [isAuthenticated, refreshLibrary]);

  const uploadToLibrary = useCallback(async (file) => {
    if (!file.name.toLowerCase().endsWith('.dxf')) {
      setLibraryError('Choose a DXF file for the document library.');
      return null;
    }
    const limit = storageUsage?.max_file_size_bytes;
    if (limit && file.size > limit) {
      setLibraryError(`This DXF exceeds the ${limit / (1024 * 1024)} MB library upload limit.`);
      return null;
    }
    setLibraryLoading(true);
    setLibraryError(null);
    try {
      const data = await uploadDocument(file);
      await refreshLibrary();
      return data;
    } catch (err) {
      setLibraryError(err.message);
      return null;
    } finally {
      setLibraryLoading(false);
    }
  }, [refreshLibrary, storageUsage]);

  const deleteFromLibrary = useCallback(async (docId) => {
    setLibraryError(null);
    try {
      await deleteDocument(docId);
      if (activeDocumentId === docId) {
        setActiveDocumentId(null);
        localStorage.removeItem('intentcad_active_document_id');
      }
      await refreshLibrary();
    } catch (err) {
      setLibraryError(err.message);
    }
  }, [activeDocumentId, refreshLibrary]);

  const loadFromLibrary = useCallback(async (docId) => {
    setLibraryLoading(true);
    setLibraryError(null);
    try {
      const data = await loadDocument(docId);
      setActiveDocumentId(docId);
      localStorage.setItem('intentcad_active_document_id', docId);
      return data;
    } catch (err) {
      setLibraryError(err.message);
      throw err;
    } finally {
      setLibraryLoading(false);
    }
  }, []);

  // Reconnect on mount (refresh survival)
  const tryReconnect = useCallback(async () => {
    const savedDocId = localStorage.getItem('intentcad_active_document_id');
    if (!savedDocId || !isAuthenticated) return null;
    try {
      const data = await reconnectSession(savedDocId);
      if (localStorage.getItem('intentcad_active_document_id') !== savedDocId) return null;
      setActiveDocumentId(savedDocId);
      return data;
    } catch (err) {
      if (localStorage.getItem('intentcad_active_document_id') !== savedDocId) return null;
      if (err.status === 404) localStorage.removeItem('intentcad_active_document_id');
      setLibraryError(err.message);
      return null;
    }
  }, [isAuthenticated]);

  const compareDocuments = useCallback(async (masterDocId, revisionDocId, profile = null) => {
    setLibraryLoading(true);
    setLibraryError(null);
    try {
      return await compareLibraryDocuments(masterDocId, revisionDocId, profile);
    } catch (err) {
      setLibraryError(err.message);
      throw err;
    } finally {
      setLibraryLoading(false);
    }
  }, []);

  const clearLibraryError = useCallback(() => setLibraryError(null), []);

  return {
    documents: documents ?? [],
    listLoaded: documents !== null && !listError,
    retryList: listError && !libraryError ? refreshLibrary : null,
    activeDocumentId,
    setActiveDocumentId,
    storageUsage,
    libraryLoading,
    libraryError: libraryError || listError,
    clearLibraryError,
    refreshLibrary,
    fetchDocuments,
    fetchUsage,
    uploadToLibrary,
    deleteFromLibrary,
    loadFromLibrary,
    tryReconnect,
    compareDocuments,
  };
}
