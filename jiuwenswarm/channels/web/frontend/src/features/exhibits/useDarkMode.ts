import { useEffect, useState } from 'react';

/** Whether the app shows its dark theme (the html element's data-color-mode), kept up to date. */
export function useDarkMode(): boolean {
  const read = () => document.documentElement.dataset.colorMode === 'dark';
  const [dark, setDark] = useState(read);
  useEffect(() => {
    const observer = new MutationObserver(() => setDark(read()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-color-mode'] });
    return () => observer.disconnect();
  }, []);
  return dark;
}
