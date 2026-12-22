import { useEffect } from 'react';
import { useToast } from 'shared/components/Toast';
import { STORAGE_ERROR_EVENT } from 'features/core/settings/logic/appState';

/** Tells the user when the browser refused to store a plugin. */
export function usePluginStorageNotice() {
  const { showToast } = useToast();

  // A plugin / config write the browser refused (quota) must reach the user.
  useEffect(() => {
    const onStorageError = (event: Event) => {
      const detail = (event as CustomEvent<string>).detail;
      showToast(typeof detail === 'string' ? detail : 'Browser storage refused a write.', 'error');
    };
    window.addEventListener(STORAGE_ERROR_EVENT, onStorageError);
    return () => window.removeEventListener(STORAGE_ERROR_EVENT, onStorageError);
  }, [showToast]);
}
